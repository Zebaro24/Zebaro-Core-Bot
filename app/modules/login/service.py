"""Sign-in without a password: the site shows a code, the owner confirms the same code in Telegram.

A request lives five minutes in memory (one process; a restart only means pressing the button again).
The browser that started it holds a secret the Telegram link does not carry, so a link sent to the
owner by someone else signs nobody in without the owner's own tap — and the code tells it apart.
Sessions are in SQL, as SHA-256: the database does not hold anything one could sign in with.
"""

import hashlib
import secrets
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Literal

from sqlalchemy import BigInteger, String, delete
from sqlalchemy.orm import Mapped, mapped_column

from app.core import sql
from app.core.sql import Base

REQUEST_TTL_S = 300
MAX_WAITING = 100
SESSION_TTL = timedelta(days=30)
_LETTERS = "ABCEHKMPTX"  # read the same in Latin and Cyrillic

State = Literal["pending", "approved", "denied"]


class LoginSession(Base):
    __tablename__ = "login_sessions"

    token_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)
    label: Mapped[str] = mapped_column(String(80))


@dataclass
class LoginRequest:
    label: str  # "Chrome, компьютер"
    country: str | None
    public_id: str = field(default_factory=lambda: secrets.token_urlsafe(16))  # in the Telegram link
    secret: str = field(default_factory=lambda: secrets.token_urlsafe(32))  # in the browser's cookie
    code: str = field(default_factory=lambda: f"{secrets.choice(_LETTERS)}{secrets.randbelow(1000):03d}")
    started: float = field(default_factory=time.monotonic)
    state: State = "pending"


_waiting: dict[str, LoginRequest] = {}


def _sweep() -> None:
    now = time.monotonic()
    for public_id in [key for key, request in _waiting.items() if now - request.started > REQUEST_TTL_S]:
        del _waiting[public_id]


def start(label: str, country: str | None) -> LoginRequest:
    _sweep()
    while len(_waiting) >= MAX_WAITING:
        del _waiting[next(iter(_waiting))]  # the oldest
    request = LoginRequest(label=label, country=country)
    _waiting[request.public_id] = request
    return request


def find(public_id: str) -> LoginRequest | None:
    _sweep()
    return _waiting.get(public_id)


def decide(public_id: str, approved: bool) -> LoginRequest | None:
    """The owner's answer; None if the request is gone or already answered."""
    request = find(public_id)
    if request is None or request.state != "pending":
        return None
    request.state = "approved" if approved else "denied"
    return request


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def poll(secret: str) -> tuple[Literal["pending", "denied", "expired", "approved"], str | None]:
    """What the waiting browser asks. An approval is spent here, once: it turns into a session token."""
    _sweep()
    request = next((r for r in _waiting.values() if secrets.compare_digest(r.secret, secret)), None)
    if request is None:
        return "expired", None
    if request.state == "pending":
        return "pending", None
    del _waiting[request.public_id]
    if request.state == "denied":
        return "denied", None
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    try:
        async with sql.session() as s:
            await s.execute(delete(LoginSession).where(LoginSession.expires_at <= now))
            expires = now + int(SESSION_TTL.total_seconds())
            s.add(LoginSession(token_sha256=_digest(token), created_at=now, expires_at=expires, label=request.label))
            await s.commit()
    except sql.UNAVAILABLE:
        _waiting[request.public_id] = request  # the owner has already agreed: the next poll tries again
        raise
    return "approved", token


async def valid(token: str) -> bool:
    if not token:
        return False
    async with sql.session() as s:
        row = await s.get(LoginSession, _digest(token))
        return row is not None and row.expires_at > time.time()


async def sign_out(token: str) -> None:
    async with sql.session() as s:
        await s.execute(delete(LoginSession).where(LoginSession.token_sha256 == _digest(token)))
        await s.commit()
