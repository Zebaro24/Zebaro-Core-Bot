import hashlib
import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest

if "app.core.config" not in sys.modules:
    sys.modules["app.core.config"] = MagicMock(settings=MagicMock())

import httpx
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.modules.analytics import agent, api, registry, service, snapshot
from app.modules.analytics.models import AnalyticsEvent
from app.modules.site_contact.service import ContactRateLimit

TOKEN = "analytics-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
IP = "203.0.113.7"
CHROME = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.1 Mobile/15E148 Safari/604.1"
)
GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


@pytest.fixture(autouse=True)
def _fresh(mocker):
    mocked = mocker.patch.object(api, "settings")
    mocked.site_analytics_token = TOKEN
    mocked.debug = False
    for limit in api.rate_limits.values():
        limit.reset()
    service._salt = None
    yield mocked
    for limit in api.rate_limits.values():
        limit.reset()
    service._salt = None


@pytest.fixture
def send(sql_db):
    app = FastAPI()
    app.include_router(api.router, prefix="/analytics")

    async def _send(content: bytes, headers: dict[str, str]) -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://zebaro-core-bot:8000") as client:
            return await client.post("/analytics/event", content=content, headers=headers)

    return _send


@pytest.fixture
def post(send):
    async def _post(headers=None, event=None, **overrides) -> httpx.Response:
        body: dict[str, Any] = {"origin": "https://zebaro.dev", "ip": IP, "agent": CHROME, "country": "AT"}
        body |= {"event": {"name": "view", "path": "/", **(event or {})}, **overrides}
        response: httpx.Response = await send(json.dumps(body).encode(), AUTH if headers is None else headers)
        return response

    return _post


async def _rows() -> list[AnalyticsEvent]:
    from app.core import sql

    async with sql.session() as s:
        return list((await s.scalars(select(AnalyticsEvent).order_by(AnalyticsEvent.id))).all())


@pytest.mark.asyncio
async def test_a_view_is_kept_with_everything_but_the_address(post):
    event = {
        "path": "/work/bento?token=secret#x",
        "source": "www.LinkedIn.com",
        "ref": "cv-python",
        "utm": {"source": "djinni", "gclid": "personal"},
        "lang": "en-GB",
    }
    response = await post(event=event)
    assert (response.status_code, response.json()) == (202, {"counted": True})

    [row] = await _rows()
    assert (row.service, row.event, row.path) == ("zebaro-dev", "view", "/work/bento")
    assert (row.source, row.ref, row.utm) == ("linkedin.com", "cv-python", {"source": "djinni"})
    assert (row.country, row.device, row.browser, row.lang) == ("AT", "desktop", "Chrome", "en")
    assert row.day == service.berlin_day(datetime.now(UTC))
    assert row.visitor and len(row.visitor) == 16
    kept = " ".join(str(getattr(row, column.key)) for column in AnalyticsEvent.__table__.columns)
    assert IP not in kept
    assert "secret" not in kept


@pytest.mark.asyncio
async def test_one_person_is_one_visitor_across_sites_and_another_browser_is_not(post):
    await post()
    await post(origin="https://bento.zebaro.dev", event={"name": "demo_start", "props": {"locale": "ru"}})
    await post(agent=IPHONE)
    site, bento, phone = await _rows()
    assert (bento.service, bento.props) == ("bento", {"locale": "ru"})
    assert site.visitor == bento.visitor != phone.visitor
    assert (phone.device, phone.browser) == ("mobile", "Safari")


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "http://zebaro.dev", "https://zebaro.dev.evil.example", "null", "", None]
)
@pytest.mark.asyncio
async def test_a_foreign_origin_is_refused(post, origin):
    assert (await post(origin=origin)).status_code == 403
    assert await _rows() == []


@pytest.mark.asyncio
async def test_localhost_counts_only_in_debug(post, _fresh):
    assert (await post(origin="http://localhost:3000")).status_code == 403
    _fresh.debug = True
    assert (await post(origin="http://localhost:3000")).status_code == 202


@pytest.mark.parametrize("user_agent", [GOOGLEBOT, "curl/8.4.0", ""])
@pytest.mark.asyncio
async def test_a_bot_is_not_counted(post, user_agent):
    response = await post(agent=user_agent)
    assert (response.status_code, response.json()) == (202, {"counted": False})
    assert await _rows() == []


@pytest.mark.parametrize("value", [None, "Bearer wrong", "Bearer Привет".encode()])
@pytest.mark.asyncio
async def test_a_wrong_or_missing_token_is_refused(post, value):
    assert (await post(headers={"Authorization": value} if value else {})).status_code == 401


@pytest.mark.asyncio
async def test_an_unset_token_closes_the_endpoint(post, _fresh):
    _fresh.site_analytics_token = ""
    assert (await post(headers={"Authorization": "Bearer "})).status_code == 401


@pytest.mark.asyncio
async def test_the_public_tunnel_does_not_see_the_endpoint(send):
    assert (await send(b"{not json", {**AUTH, "Cf-Connecting-Ip": IP})).status_code == 404


@pytest.mark.parametrize(
    "event",
    [
        {"name": "demo_start"},  # Bento's, not the site's
        {"name": "Bad Name"},
        {"path": "work"},
        {"props": {f"k{i}": 1 for i in range(9)}},
        {"props": {"text": "x" * 101}},
        {"props": {"nested": {"a": 1}}},
    ],
)
@pytest.mark.asyncio
async def test_a_bad_event_is_a_422_that_does_not_repeat_the_address(post, event):
    response = await post(event=event)
    assert response.status_code == 422
    assert IP not in response.text
    assert await _rows() == []


@pytest.mark.asyncio
async def test_control_characters_and_long_marks_do_not_break_the_row(post):
    event = {"path": "/a\x00b", "ref": "\x00" + "r" * 200, "source": "not a host", "props": {"text": "a\x00b"}}
    assert (await post(event=event, country="XX")).status_code == 202
    [row] = await _rows()
    assert (row.path, row.ref, row.source, row.props) == ("/ab", "r" * 64, None, {"text": "ab"})
    assert row.country is None


@pytest.mark.asyncio
async def test_moving_inside_a_site_is_not_a_source_but_coming_from_another_is(post):
    await post(event={"source": "zebaro.dev"})
    await post(origin="https://bento.zebaro.dev", event={"source": "zebaro.dev"})
    assert [row.source for row in await _rows()] == [None, "zebaro.dev"]


@pytest.mark.asyncio
async def test_a_large_body_is_refused(send):
    assert (await send(b" " * (api.MAX_BODY + 1), AUTH)).status_code == 413


@pytest.mark.asyncio
async def test_one_address_is_limited_whatever_browser_it_claims_and_others_are_not(post):
    codes = [(await post(agent=f"{CHROME} v{i}")).status_code for i in range(121)]
    assert codes == [202] * 120 + [429]
    assert (await post(ip="198.51.100.1")).status_code == 202


@pytest.mark.asyncio
async def test_a_flood_of_one_service_leaves_the_others_open(post):
    api.rate_limits["zebaro-dev"].overall = 1
    try:
        assert [(await post(ip=f"198.51.100.{i}")).status_code for i in (1, 2)] == [202, 429]
        bento = await post(origin="https://bento.zebaro.dev", event={"name": "demo_start"})
        assert bento.status_code == 202
    finally:
        api.rate_limits["zebaro-dev"].overall = 600


@pytest.mark.asyncio
async def test_a_service_without_a_site_sends_its_key(post, monkeypatch):
    neko = registry.Service(
        slug="neko", title="Neko", events=("start",), key_sha256=hashlib.sha256(b"neko-key").hexdigest()
    )
    monkeypatch.setattr(registry, "SERVICES", (*registry.SERVICES, neko))
    monkeypatch.setitem(api.rate_limits, "neko", ContactRateLimit())
    sent = {"origin": None, "key": "neko-key", "agent": "python-httpx/0.28"}
    assert (await post(event={"name": "start", "user": "42"}, **sent)).status_code == 202
    assert (await post(event={"name": "view"}, **sent)).status_code == 422  # no site, no pages
    assert (await post(event={"name": "start"}, **{**sent, "key": "wrong"})).status_code == 403
    [row] = await _rows()
    # The address and the agent are the server's, not a person's.
    assert (row.service, row.device, row.browser, row.country) == ("neko", None, None, None)
    assert row.visitor


@pytest.mark.asyncio
async def test_the_database_down_is_a_503_and_the_address_stays_out_of_the_logs(post, mocker, caplog):
    broken = OperationalError(f"INSERT {IP}", {}, Exception("down"))
    mocker.patch.object(service.sql, "kv_get", side_effect=broken)
    with caplog.at_level(logging.DEBUG):
        assert (await post()).status_code == 503
    assert "OperationalError" in caplog.text
    assert IP not in caplog.text


@pytest.mark.asyncio
async def test_the_salt_survives_a_restart_and_the_new_day_overwrites_it(sql_db):
    first = await service.day_salt("2026-12-22")
    service._salt = None  # a restart
    assert await service.day_salt("2026-12-22") == first
    second = await service.day_salt("2026-12-23")
    assert second != first
    stored = await sql_db.kv_get(service.SALT_KEY)
    assert stored == {"day": "2026-12-23", "salt": second.hex()}
    # A request that read the clock a moment before midnight does not bring the old day back.
    assert await service.day_salt("2026-12-22") == second


@pytest.mark.asyncio
async def test_the_night_deletes_what_is_older_than_24_months(sql_db):
    today = service.berlin_day(datetime.now(UTC))
    async with sql_db.session() as s:
        for day in ("2020-01-01", today):
            s.add(AnalyticsEvent(at=0, day=day, service="zebaro-dev", event="view"))
        await s.commit()
    await snapshot.nightly()
    assert [row.day for row in await _rows()] == [today]
    assert (await sql_db.kv_get(service.SALT_KEY))["day"] == today


def test_the_day_is_berlins():
    assert service.berlin_day(datetime(2026, 12, 22, 23, 30, tzinfo=UTC)) == "2026-12-23"
    assert service.berlin_day(datetime(2026, 7, 1, 22, 30, tzinfo=UTC)) == "2026-07-02"


@pytest.mark.parametrize(
    "ip,kept",
    [
        ("203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("unknown", None),
    ],
)
def test_the_address_as_it_is_hashed(ip, kept):
    assert service.network(ip) == kept


@pytest.mark.parametrize(
    "user_agent,device,browser",
    [
        (CHROME, "desktop", "Chrome"),
        (CHROME + " Edg/131.0.0.0", "desktop", "Edge"),
        (IPHONE, "mobile", "Safari"),
        ("Mozilla/5.0 (Linux; Android 15; Pixel 9) Chrome/131.0.0.0 Mobile Safari/537.36", "mobile", "Chrome"),
        ("Mozilla/5.0 (Linux; Android 15; SM-X910) Chrome/131.0.0.0 Safari/537.36", "tablet", "Chrome"),
        ("Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0", "desktop", "Firefox"),
    ],
)
def test_device_and_browser(user_agent, device, browser):
    assert not agent.is_bot(user_agent)
    assert (agent.device(user_agent), agent.browser(user_agent)) == (device, browser)


def test_the_registry_is_consistent():
    slugs = [s.slug for s in registry.SERVICES]
    domains = [domain for s in registry.SERVICES for domain in s.domains]
    assert len(set(slugs)) == len(slugs)
    assert len(set(domains)) == len(domains)
