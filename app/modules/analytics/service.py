"""Keeping an event: the visitor's hash of the day, its salt, and what is deleted when.

The visitor is HMAC(salt of the day, IP + User-Agent). The IP itself is never stored or logged. One
salt for all services: within a day the path CV → zebaro.dev → Bento's demo is one visitor. The new
day's salt overwrites the old one, and then nobody — the owner included — can tie a hash to an IP.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import logging
import secrets
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete

from app.core import sql
from app.modules.analytics import agent
from app.modules.analytics.models import AnalyticsEvent, Delivery
from app.modules.analytics.registry import Service

logger = logging.getLogger("services.analytics")

BERLIN = ZoneInfo("Europe/Berlin")
KEEP_DAYS = 730  # 24 months
SALT_KEY = "analytics_salt"
NIGHTLY_JOB_ID = "analytics_nightly"

_salt: tuple[str, bytes] | None = None  # (day, salt), as in the database
_salt_lock = asyncio.Lock()


def berlin_day(now: datetime) -> str:
    return now.astimezone(BERLIN).date().isoformat()


async def day_salt(day: str) -> bytes:
    """The salt of `day`, made on its first event. Kept in the database: a deploy at noon must not
    turn everyone into new visitors. One row, so a new salt is the end of the old one."""
    global _salt
    async with _salt_lock:
        # Only forward: a request that read the clock just before midnight must not undo the new salt.
        if _salt is None or _salt[0] < day:
            stored = await sql.kv_get(SALT_KEY)
            if stored is None or stored["day"] < day:
                stored = {"day": day, "salt": secrets.token_hex(32)}
                await sql.kv_merge(SALT_KEY, stored)
            _salt = (stored["day"], bytes.fromhex(stored["salt"]))
        return _salt[1]


def network(ip: str) -> str | None:
    """The address as it is hashed: IPv4 whole, IPv6 by its /64 — a device changes the rest by itself."""
    try:
        address = ipaddress.ip_address(ip.strip())
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


def visitor_hash(salt: bytes, *parts: str) -> str:
    return hmac.new(salt, "\n".join(parts).encode(), hashlib.sha256).hexdigest()[:16]


async def limit_key(service: Service, delivery: Delivery, day: str) -> str:
    """Who the rate limit counts: the network alone, since a sender picks their own User-Agent. Lives in
    memory only. Without an address, or for a service with a key, it is the service itself."""
    address = None if delivery.key else network(delivery.ip or "")
    return visitor_hash(await day_salt(day), "limit", address) if address else service.slug


async def visitor_of(service: Service, delivery: Delivery, day: str) -> str | None:
    if delivery.key:
        # The address is the service's own server, not a person's: only its user id counts.
        user = delivery.event.user
        return visitor_hash(await day_salt(day), "user", service.slug, user) if user else None
    address = network(delivery.ip or "")
    return visitor_hash(await day_salt(day), address, delivery.agent) if address else None


async def record(service: Service, delivery: Delivery, visitor: str | None, now: datetime) -> None:
    event = delivery.event
    from_page = not delivery.key
    async with sql.session() as s:
        s.add(
            AnalyticsEvent(
                at=int(now.timestamp()),
                day=berlin_day(now),
                service=service.slug,
                event=event.name,
                path=event.path,
                # Moving around inside one site is not a source.
                source=None if event.source in service.domains else event.source,
                ref=event.ref,
                utm=event.utm or None,
                country=delivery.country if from_page else None,
                device=agent.device(delivery.agent) if from_page else None,
                browser=agent.browser(delivery.agent) if from_page else None,
                lang=event.lang,
                props=event.props or None,
                visitor=visitor,
            )
        )
        await s.commit()


async def nightly() -> None:
    """Just after midnight: yesterday's salt goes even if nobody comes today, and so do old events."""
    now = datetime.now(UTC)
    oldest = berlin_day(now - timedelta(days=KEEP_DAYS))
    try:
        await day_salt(berlin_day(now))
        async with sql.session() as s:
            await s.execute(delete(AnalyticsEvent).where(AnalyticsEvent.day < oldest))
            await s.commit()
    except sql.UNAVAILABLE as e:
        logger.warning("Analytics clean-up failed: %s", type(e).__name__)
