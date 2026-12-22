"""The analytics API — the contract in docs/contracts/analytics.md, for zebaro.dev's server.

Every browser and every service sends to zebaro.dev/api/z; the site's server passes it on here with
the sender's address, inside the compose network only.
"""

import logging
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import settings
from app.core.sql import UNAVAILABLE
from app.modules.analytics import agent, registry, report, service, snapshot
from app.modules.analytics.access import check_site
from app.modules.analytics.models import Delivery
from app.modules.jobs import store as jobs
from app.modules.jobs.api import ApiError
from app.modules.jobs.store import J
from app.modules.login import service as login
from app.modules.site_contact.service import ContactRateLimit

T = TypeVar("T", bound=BaseModel)

logger = logging.getLogger("webhooks.analytics")

router = APIRouter()

MAX_SNAPSHOT = 262_144
MAX_BODY = 8192  # the site cuts the browser's part at 2 KB; the rest is the envelope

# Per network: a few people of one office fit, a loop on a page or a script stops here. Every service has
# its own overall budget, so a flood of one does not silence the others.
rate_limits = {s.slug: ContactRateLimit(window_s=60, per_sender=120, overall=600) for s in registry.SERVICES}


async def _read(request: Request, model: type[T], limit: int) -> T:
    check_site(request, settings.site_analytics_token)
    body = await request.body()
    if len(body) > limit:
        raise HTTPException(status_code=413, detail="Too large")
    try:
        return model.model_validate_json(body)
    except ValidationError as e:
        # Without the input: it holds the visitor's address.
        raise RequestValidationError(e.errors(include_url=False, include_input=False, include_context=False)) from None


snapshot_limit = ContactRateLimit(window_s=60, per_sender=10, overall=60)


class StatsQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")
    service: str | None = Field(default=None, max_length=40)  # none — the overview
    days: Literal[0, 1, 7, 30] = 30  # 0 — all time
    field: Literal["ref", "source", "path", "country", "device", "lang"] | None = None
    value: str = Field(default="", max_length=300)


def _sender(delivery: Delivery) -> registry.Service:
    if delivery.key:
        found = registry.by_key(delivery.key)
    else:
        found = registry.by_origin(delivery.origin or "", debug=settings.debug is True)
    if found is None:
        raise HTTPException(status_code=403, detail="Unknown service")
    return found


@router.post("/event", status_code=status.HTTP_202_ACCEPTED)
async def analytics_event(request: Request) -> dict[str, bool]:
    """Keep one view or event. `counted` is false for a bot: it learns nothing it could use."""
    delivery = await _read(request, Delivery, MAX_BODY)
    sender = _sender(delivery)
    if not sender.accepts(delivery.event.name):
        raise HTTPException(status_code=422, detail="Unknown event")
    if not delivery.key and agent.is_bot(delivery.agent):
        return {"counted": False}

    now = datetime.now(UTC)
    try:
        day = service.berlin_day(now)
        if not rate_limits[sender.slug].allow(await service.limit_key(sender, delivery, day), time.monotonic()):
            raise HTTPException(status_code=429, detail="Too many events")
        visitor = await service.visitor_of(sender, delivery, day)
        await service.record(sender, delivery, visitor, now)
    except UNAVAILABLE as e:
        # Only the kind of error: SQLAlchemy's text carries the row.
        logger.warning("An event of %s was lost: %s", sender.slug, type(e).__name__)
        raise HTTPException(status_code=503, detail="Storage is unavailable") from None
    return {"counted": True}


@router.post("/snapshot", status_code=status.HTTP_202_ACCEPTED)
async def analytics_snapshot(request: Request) -> dict[str, bool]:
    """A service's own numbers and people, with its key. Kept as the day's latest."""
    delivery = await _read(request, snapshot.SnapshotDelivery, MAX_SNAPSHOT)
    sender = registry.by_key(delivery.key)
    if sender is None:
        raise HTTPException(status_code=403, detail="Unknown service")
    if not snapshot_limit.allow(sender.slug, time.monotonic()):
        raise HTTPException(status_code=429, detail="Too many snapshots")
    try:
        await snapshot.keep(sender.slug, delivery.snapshot, datetime.now(UTC))
    except UNAVAILABLE as e:
        logger.warning("A snapshot of %s was lost: %s", sender.slug, type(e).__name__)
        raise HTTPException(status_code=503, detail="Storage is unavailable") from None
    return {"kept": True}


async def _applications(period: dict[str, Any]) -> list[int] | None:
    """The owner's job applications in the chart's columns: do they bring visits?"""
    since = datetime.combine(date.fromisoformat(period["from"]), datetime.min.time()) - timedelta(days=1)
    try:
        moments = await jobs.values(J.status_updated_at, (J.status_updated_at >= since) & (J.user_status == "applied"))
    except UNAVAILABLE as e:
        logger.warning("No applications for the chart: %s", type(e).__name__)
        return None
    return report.spread([moment for moment in moments if moment], period)


async def _stats(query: StatsQuery) -> dict[str, Any]:
    if query.service is None:
        return await report.overview(query.days)
    found = registry.by_slug(query.service)
    if found is None:
        known = ", ".join(service.slug for service in registry.SERVICES)
        raise ApiError(404, "unknown_service", f"No service {query.service!r}. Services: {known}.")
    where = (query.field, query.value) if query.field else None
    result = await report.one_service(found, query.days, where)
    result["applications"] = await _applications(result["period"]) if found is registry.SITE else None
    result["snapshot"] = await snapshot.read(found.slug)
    return result


def _unavailable(e: Exception) -> HTTPException:
    logger.warning("Statistics are unavailable: %s", type(e).__name__)
    return HTTPException(status_code=503, detail="Storage is unavailable")


@router.post("/stats")
async def analytics_stats(request: Request) -> dict[str, Any]:
    """The dashboard's data, for the signed-in owner: the session is checked here, by the side that has the data."""
    query = await _read(request, StatsQuery, MAX_BODY)
    try:
        if not await login.valid(request.headers.get("X-Session") or ""):
            raise HTTPException(status_code=403, detail="Not signed in")
        return await _stats(query)
    except UNAVAILABLE as e:
        raise _unavailable(e) from None


@router.get("/report")
async def analytics_report(request: Request) -> dict[str, Any]:
    """The same data for the owner's MCP server: its own token (the Jobs API's), inside the compose network."""
    check_site(request, settings.jobs_api_token)
    params: dict[str, Any] = dict(request.query_params)
    if str(params.get("days", "")).isdecimal():
        params["days"] = int(params["days"])
    try:
        query = StatsQuery.model_validate(params)
    except ValidationError as e:
        raise RequestValidationError(e.errors(include_url=False, include_context=False)) from None
    try:
        return await _stats(query)
    except UNAVAILABLE as e:
        raise _unavailable(e) from None
