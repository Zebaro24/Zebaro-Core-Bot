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
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import settings
from app.modules.site_contact.service import ContactRateLimit
from app.modules.tuya import lights as tuya
from app.modules.tuya.app import AppError
from app.modules.tuya.client import TuyaError
from app.modules.watch import jobs, service

logger = logging.getLogger("webhooks.watch")

router = APIRouter()

# A leaked token must not loop restarts of the database; the owner taps far less than this.
action_limit = ContactRateLimit(window_s=3600, per_sender=30, overall=30)
# Lights are tapped far more often than containers; still a ceiling for a leaked token.
light_limit = ContactRateLimit(window_s=3600, per_sender=300, overall=300)


class Colour(BaseModel):
    model_config = ConfigDict(extra="ignore")

    h: int = Field(ge=0, le=360)
    s: int = Field(ge=0, le=100)


class LightBody(BaseModel):
    """What to change; anything left out stays as it is."""

    model_config = ConfigDict(extra="ignore")

    on: bool | None = None
    bright: int | None = Field(default=None, ge=1, le=100)
    colour: Colour | None = None
    white: bool = False
    # 0 cold … 100 warm: the white's warmth (switches to white); a mode: white, colour, scene, music.
    warm: int | None = Field(default=None, ge=0, le=100)
    mode: Literal["white", "colour", "scene", "music"] | None = None
    # One zone of a lamp that has them (`zones` in its read): the change goes to that zone only; the
    # dome takes a preset, its lights 1–8.
    zone: Literal["dome", "sides", "down"] | None = None
    preset: int | None = Field(default=None, ge=1, le=8)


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


async def _jobs_glance() -> dict[str, Any] | None:
    try:
        return await jobs.glance()
    except Exception:
        logger.exception("The job search is unreachable for the watch glance")
        return None


# A Tuya read takes a second or two (kept 15 s after): the glance waits for it no longer than this.
CLIMATE_WAIT_S = 4.0


async def _climate_glance() -> dict[str, Any] | None:
    """The room's temperature and humidity for the widget; null when Smart Life is not signed in,
    slow or failing — the rest of the glance never waits on it past CLIMATE_WAIT_S."""
    try:
        found = await tuya.lights()
        if found is None:
            return None
        return await asyncio.wait_for(found.climate(), CLIMATE_WAIT_S)
    except Exception as e:
        logger.warning("No climate for the watch glance: %s", e)
        return None


@router.get("/glance")
async def glance(request: Request) -> dict[str, Any]:
    _check_token(request)
    server, job_search, climate = await asyncio.gather(
        asyncio.to_thread(service.glance), _jobs_glance(), _climate_glance()
    )
    return {**server, "jobs": job_search, "lights": climate}


async def _jobs(build: Callable[[], Any]) -> dict[str, Any]:
    """The job search's database failing is 503, never zeros a watch would read as a quiet day."""
    try:
        result: dict[str, Any] = await build()
        return result
    except Exception:
        logger.exception("The job search is unreachable for the watch")
        raise HTTPException(status_code=503, detail="The job search is unreachable") from None


@router.get("/jobs")
async def jobs_day(request: Request) -> dict[str, Any]:
    _check_token(request)
    return await _jobs(jobs.day)


@router.get("/jobs/stats")
async def jobs_stats(request: Request, days: int = Query(7, ge=0, le=3650)) -> dict[str, Any]:
    _check_token(request)
    return await _jobs(lambda: jobs.stats(days))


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


@router.get("/server/containers/{name}")
async def container(request: Request, name: str) -> dict[str, Any]:
    _check_token(request)
    try:
        return await _docker(service.container, name)
    except service.UnknownContainer:
        raise HTTPException(status_code=404, detail=f"No container {name}") from None


async def _act(request: Request, action: str) -> dict[str, Any]:
    _check_token(request)
    try:
        body = RestartBody.model_validate_json(await request.body())
    except ValidationError as e:
        raise RequestValidationError(e.errors(include_url=False)) from e
    # One limit for every action: a leaked token must not loop them either.
    if not action_limit.allow("watch", time.monotonic()):
        raise HTTPException(status_code=429, detail="Too many actions")
    try:
        return await _docker(service.act, action, body.name)
    except service.UnknownContainer:
        raise HTTPException(status_code=404, detail=f"No container {body.name}") from None
    except service.OwnContainer:
        raise HTTPException(status_code=409, detail="The bot does not stop or restart itself") from None


@router.post("/server/restart")
async def restart(request: Request) -> dict[str, Any]:
    return await _act(request, "restart")


@router.post("/server/stop")
async def stop(request: Request) -> dict[str, Any]:
    return await _act(request, "stop")


@router.post("/server/start")
async def start(request: Request) -> dict[str, Any]:
    return await _act(request, "start")


async def _lights() -> tuya.Lights:
    found = await tuya.lights()
    if found is None:
        raise HTTPException(status_code=503, detail="Tuya is not signed in (/tuya in Telegram)")
    return found


async def _tuya(build: Callable[[], Any]) -> dict[str, Any]:
    """Tuya failing (unreachable, a refused call, a sign-in it no longer takes) is 502, with Tuya's own code."""
    try:
        result: dict[str, Any] = await build()
        return result
    except TuyaError as e:
        logger.warning("Tuya refused the watch: %s", e)
        raise HTTPException(status_code=502, detail=f"Tuya: {e}") from None
    except AppError as e:
        # A zone through the Smart Life app's API: not signed in there, or refused.
        logger.warning("Smart Life app refused the watch: %s", e)
        raise HTTPException(status_code=502, detail=f"Smart Life app: {e}") from None


@router.get("/lights")
async def lights_read(request: Request) -> dict[str, Any]:
    _check_token(request)
    found = await _lights()
    return await _tuya(found.read)


@router.post("/lights/{light_id}")
async def lights_set(request: Request, light_id: str) -> dict[str, Any]:
    _check_token(request)
    try:
        body = LightBody.model_validate_json(await request.body())
    except ValidationError as e:
        raise RequestValidationError(e.errors(include_url=False)) from e
    found = await _lights()
    if not light_limit.allow("watch", time.monotonic()):
        raise HTTPException(status_code=429, detail="Too many light changes")
    colour = body.colour.model_dump() if body.colour else None
    try:
        return await _tuya(
            lambda: found.set(
                light_id,
                on=body.on,
                bright=body.bright,
                colour=colour,
                white=body.white,
                warm=body.warm,
                mode=body.mode,
                zone=body.zone,
                preset=body.preset,
            )
        )
    except tuya.UnknownLight:
        raise HTTPException(status_code=404, detail=f"No light {light_id}") from None
