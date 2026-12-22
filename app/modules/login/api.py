"""The sign-in API — the contract in docs/contracts/login.md, for zebaro.dev's server only."""

import logging
import secrets
import time
from typing import TypeVar

from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import settings
from app.core.sql import UNAVAILABLE
from app.modules.analytics import agent
from app.modules.analytics.access import check_site
from app.modules.analytics.service import network, visitor_hash
from app.modules.login import service
from app.modules.login.tg.handlers import PREFIX
from app.modules.site_contact.service import ContactRateLimit

T = TypeVar("T", bound=BaseModel)

logger = logging.getLogger("webhooks.login")

router = APIRouter()

start_limit = ContactRateLimit(window_s=600, per_sender=10, overall=100)
_limit_salt = secrets.token_bytes(16)  # an address is counted as a hash, in memory only

_DEVICES = {"desktop": "компьютер", "mobile": "телефон", "tablet": "планшет"}


class StartBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    ip: str | None = Field(default=None, max_length=64)
    agent: str = Field(default="", max_length=1000)
    country: str | None = Field(default=None, pattern=r"^[A-Z0-9]{2}$")


class TokenBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    token: str = Field(min_length=20, max_length=100)


async def _read(request: Request, model: type[T]) -> T:
    check_site(request, settings.site_analytics_token)
    try:
        return model.model_validate_json(await request.body())
    except ValidationError as e:
        raise RequestValidationError(e.errors(include_url=False, include_input=False, include_context=False)) from None


@router.post("/start")
async def login_start(request: Request) -> dict[str, str]:
    body = await _read(request, StartBody)
    sender = visitor_hash(_limit_salt, network(body.ip or "") or "unknown")
    if not start_limit.allow(sender, time.monotonic()):
        raise HTTPException(status_code=429, detail="Too many sign-ins")
    bot = request.app.state.bot
    if bot is None:
        raise HTTPException(status_code=503, detail="Bot is not ready")
    label = f"{agent.browser(body.agent)}, {_DEVICES[agent.device(body.agent)]}"
    started = service.start(label, body.country)
    username = (await bot.me()).username
    return {
        "secret": started.secret,
        "code": started.code,
        "link": f"https://t.me/{username}?start={PREFIX}{started.public_id}",
    }


@router.post("/poll")
async def login_poll(request: Request) -> dict[str, str | None]:
    body = await _read(request, TokenBody)
    try:
        state, session = await service.poll(body.token)
    except UNAVAILABLE as e:
        logger.warning("A sign-in was lost: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail="Storage is unavailable") from None
    return {"state": state, "session": session}


@router.post("/out")
async def login_out(request: Request) -> dict[str, bool]:
    body = await _read(request, TokenBody)
    try:
        await service.sign_out(body.token)
    except UNAVAILABLE:
        raise HTTPException(status_code=503, detail="Storage is unavailable") from None
    return {"ok": True}
