"""The Watch API — the contract in docs/contracts/watch-api.md, for the side service of the owner's watch.

Public, through the tunnel (the side service runs in Zepp on the owner's phone), so the token is the
only gate. The body is parsed by hand after the token check, as in notify: a tokenless request learns
nothing but 401.
"""

import asyncio
import logging
import secrets
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.config import settings
from app.core.service_manager import ServiceManager
from app.modules.github.client import GithubApp
from app.modules.site_contact.service import ContactRateLimit
from app.modules.watch import service

logger = logging.getLogger("webhooks.watch")

router = APIRouter()

# A leaked token must not loop restarts of the database or reruns; the owner taps far less than this.
action_limit = ContactRateLimit(window_s=3600, per_sender=30, overall=30)


class RestartBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # Docker's own name pattern: no `/` or `..` that would turn into another Docker API path.
    name: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")


class RerunBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # A repo of the owner's account, without the owner: GitHub's name characters only.
    name: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_.-]+$")
    run: int = Field(gt=0)

    @field_validator("name")
    @classmethod
    def _not_dots(cls, name: str) -> str:
        # "." and ".." are path segments, not repos (GitHub forbids such names).
        if set(name) == {"."}:
            raise ValueError("a repo name, not dots")
        return name


def _check_token(request: Request) -> None:
    authorization = request.headers.get("Authorization") or ""
    if not settings.watch_api_token or not secrets.compare_digest(authorization, f"Bearer {settings.watch_api_token}"):
        raise HTTPException(status_code=401, detail="Invalid or missing token")


def _github_app() -> GithubApp | None:
    """The GitHub service's App client, or None while the service is off."""
    sm = ServiceManager.get_instance()
    github = sm.all_services.get("github")
    if github is None or not sm.is_service_enabled("github"):
        return None
    return getattr(github, "app", None)


async def _body(request: Request, model: type[BaseModel]) -> Any:
    try:
        return model.model_validate_json(await request.body())
    except ValidationError as e:
        raise RequestValidationError(e.errors(include_url=False)) from e


def _limit() -> None:
    if not action_limit.allow("watch", time.monotonic()):
        raise HTTPException(status_code=429, detail="Too many actions")


@router.get("/glance")
async def glance(request: Request) -> dict[str, Any]:
    _check_token(request)
    return await service.glance(_github_app())


@router.get("/server")
async def server(request: Request) -> dict[str, Any]:
    _check_token(request)
    try:
        return await asyncio.to_thread(service.server)
    except Exception:
        logger.exception("Docker is unreachable for the watch")
        raise HTTPException(status_code=503, detail="Docker is unreachable") from None


@router.post("/server/restart")
async def restart(request: Request) -> dict[str, Any]:
    _check_token(request)
    body = await _body(request, RestartBody)
    _limit()
    try:
        return await asyncio.to_thread(service.restart, body.name)
    except service.UnknownContainer:
        raise HTTPException(status_code=404, detail=f"No container {body.name}") from None
    except service.OwnContainer:
        raise HTTPException(status_code=409, detail="The bot does not restart itself") from None
    except Exception:
        logger.exception("Restart of %s failed", body.name)
        raise HTTPException(status_code=503, detail="Docker refused the restart") from None


@router.get("/github")
async def github(request: Request) -> dict[str, Any]:
    _check_token(request)
    try:
        return await service.github(_github_app())
    except service.GithubUnavailable:
        raise HTTPException(status_code=503, detail="GitHub is off") from None
    except Exception:
        logger.exception("GitHub is unreachable for the watch")
        raise HTTPException(status_code=503, detail="GitHub is unreachable") from None


@router.post("/github/rerun")
async def rerun(request: Request) -> dict[str, bool]:
    _check_token(request)
    body = await _body(request, RerunBody)
    _limit()
    try:
        await service.rerun(_github_app(), str(settings.gh_owner), body.name, body.run)
    except service.GithubUnavailable:
        raise HTTPException(status_code=503, detail="GitHub is off") from None
    except Exception:
        logger.exception("Rerun of %s run %s failed", body.name, body.run)
        raise HTTPException(status_code=503, detail="GitHub refused the rerun") from None
    return {"ok": True}
