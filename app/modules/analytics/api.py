"""The analytics API — the contract in docs/contracts/analytics.md, for zebaro.dev's server.

Every browser and every service sends to zebaro.dev/api/z; the site's server passes it on here with
the sender's address, inside the compose network only.
"""

import logging
import secrets
import time
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.core.config import settings
from app.core.sql import UNAVAILABLE
from app.modules.analytics import agent, registry, service
from app.modules.analytics.models import Delivery
from app.modules.site_contact.service import ContactRateLimit

logger = logging.getLogger("webhooks.analytics")

router = APIRouter()

MAX_BODY = 8192  # the site cuts the browser's part at 2 KB; the rest is the envelope

# Per network: a few people of one office fit, a loop on a page or a script stops here. Every service has
# its own overall budget, so a flood of one does not silence the others.
rate_limits = {s.slug: ContactRateLimit(window_s=60, per_sender=120, overall=600) for s in registry.SERVICES}


def _check_access(request: Request) -> None:
    # Through the public tunnel this endpoint does not exist, as /site/contact.
    if request.headers.get("Cf-Connecting-Ip"):
        raise HTTPException(status_code=404)
    authorization = (request.headers.get("Authorization") or "").encode()
    # An empty token closes the endpoint: "Bearer " must not match an unset secret.
    if not settings.site_analytics_token or not secrets.compare_digest(
        authorization, f"Bearer {settings.site_analytics_token}".encode()
    ):
        raise HTTPException(status_code=401, detail="Invalid or missing token")


async def _read(request: Request) -> Delivery:
    body = await request.body()
    if len(body) > MAX_BODY:
        raise HTTPException(status_code=413, detail="Too large")
    try:
        return Delivery.model_validate_json(body)
    except ValidationError as e:
        # Without the input: it holds the visitor's address.
        raise RequestValidationError(e.errors(include_url=False, include_input=False, include_context=False)) from None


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
    _check_access(request)
    delivery = await _read(request)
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
