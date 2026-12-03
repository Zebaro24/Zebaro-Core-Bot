"""The Watch API — the contract in docs/contracts/watch-api.md, for the side service of the owner's watch.

Public, through the tunnel (the side service runs in Zepp on the owner's phone), so the token is the
only gate. The body is parsed by hand after the token check, as in notify: a tokenless request learns
nothing but 401.
"""

import asyncio
import logging
import secrets
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import settings
from app.modules.site_contact.service import ContactRateLimit
from app.modules.watch import service

logger = logging.getLogger("webhooks.watch")

router = APIRouter()

# A leaked token must not loop restarts of the database; the owner taps far less than this.
action_limit = ContactRateLimit(window_s=3600, per_sender=30, overall=30)


class RestartBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # Docker's own name pattern: no `/` or `..` that would turn into another Docker API path.
    name: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")


def _check_token(request: Request) -> None:
    authorization = request.headers.get("Authorization") or ""
    if not settings.watch_api_token or not secrets.compare_digest(authorization, f"Bearer {settings.watch_api_token}"):
        raise HTTPException(status_code=401, detail="Invalid or missing token")


_KNOWN = (service.UnknownProject, service.UnknownContainer, service.OwnContainer)


async def _docker(fn: Callable[..., dict[str, Any]], *args: Any) -> dict[str, Any]:
    """Run a blocking Docker read in a thread; Docker failing is 503, the service's own refusals pass on."""
    try:
        return await asyncio.to_thread(fn, *args)
    except _KNOWN:
        raise
    except Exception:
        logger.exception("Docker is unreachable for the watch")
        raise HTTPException(status_code=503, detail="Docker is unreachable") from None


@router.get("/glance")
async def glance(request: Request) -> dict[str, Any]:
    _check_token(request)
    return await asyncio.to_thread(service.glance)


@router.get("/server")
async def server(request: Request) -> dict[str, Any]:
    _check_token(request)
    return await _docker(service.server)


@router.get("/server/projects/{name}")
async def project(request: Request, name: str) -> dict[str, Any]:
    _check_token(request)
    try:
        return await _docker(service.project, name)
    except service.UnknownProject:
        raise HTTPException(status_code=404, detail=f"No project {name}") from None


@router.post("/server/restart")
async def restart(request: Request) -> dict[str, Any]:
    _check_token(request)
    try:
        body = RestartBody.model_validate_json(await request.body())
    except ValidationError as e:
        raise RequestValidationError(e.errors(include_url=False)) from e
    if not action_limit.allow("watch", time.monotonic()):
        raise HTTPException(status_code=429, detail="Too many restarts")
    try:
        return await _docker(service.restart, body.name)
    except service.UnknownContainer:
        raise HTTPException(status_code=404, detail=f"No container {body.name}") from None
    except service.OwnContainer:
        raise HTTPException(status_code=409, detail="The bot does not restart itself") from None
