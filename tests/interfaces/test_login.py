import hashlib
import json
import logging
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

if "app.core.config" not in sys.modules:
    sys.modules["app.core.config"] = MagicMock(settings=MagicMock())

import httpx
from aiogram.filters import CommandObject
from aiogram.types import Message
from fastapi import FastAPI
from sqlalchemy import select

from app.modules.analytics import api as analytics
from app.modules.analytics import registry
from app.modules.jobs.api import ApiError, api_error_handler
from app.modules.login import api, service
from app.modules.login.tg import handlers
from app.modules.login.tg.keyboards import LoginCallback

OWNER = 42
TOKEN = "site-token"
MCP_TOKEN = "mcp-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"


@pytest.fixture(autouse=True)
def _fresh(mocker):
    for module in (api, analytics):
        fake = MagicMock(site_analytics_token=TOKEN, jobs_api_token=MCP_TOKEN, debug=False)
        mocker.patch.object(module, "settings", fake)
    mocker.patch.object(handlers, "settings", MagicMock(telegram_admin_id=OWNER))
    service._waiting.clear()
    api.start_limit.reset()
    analytics.snapshot_limit.reset()


@pytest.fixture
def post(sql_db):
    app = FastAPI()
    app.state.bot = MagicMock(me=AsyncMock(return_value=MagicMock(username="zebaro_bot")))
    app.include_router(api.router, prefix="/login")
    app.include_router(analytics.router, prefix="/analytics")
    app.add_exception_handler(ApiError, api_error_handler)

    async def _post(path, body, headers=None, method="POST"):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://zebaro-core-bot:8000") as client:
            if method == "GET":
                return await client.get(path, params=body, headers=headers or {})
            return await client.post(path, content=json.dumps(body).encode(), headers={**AUTH, **(headers or {})})

    return _post


async def _start(post):
    response = await post("/login/start", {"agent": CHROME, "ip": "203.0.113.7", "country": "AT"})
    assert response.status_code == 200
    return response.json()


def _payload(started):
    return started["link"].split("?start=")[1]


def _query(user_id, public_id, approve=True):
    query = MagicMock(answer=AsyncMock(), from_user=MagicMock(id=user_id))
    query.message = MagicMock(spec=Message, edit_text=AsyncMock())
    return query, LoginCallback(approve=approve, public_id=public_id)


async def _open(user_id, payload):
    message = MagicMock(answer=AsyncMock(), from_user=MagicMock(id=user_id))
    await handlers.ask(message, CommandObject(command="start", args=payload))
    return message.answer.await_args


async def _sign_in(post):
    started = await _start(post)
    await handlers.answer(*_query(OWNER, _payload(started).removeprefix(handlers.PREFIX)))
    return started, (await post("/login/poll", {"token": started["secret"]})).json()


@pytest.mark.asyncio
async def test_the_owner_signs_in_reads_and_signs_out(post, sql_db):
    started = await _start(post)
    assert started["link"].startswith("https://t.me/zebaro_bot?start=login_")
    assert started["secret"] not in started["link"]
    assert (await post("/login/poll", {"token": started["secret"]})).json()["state"] == "pending"

    asked = await _open(OWNER, _payload(started))
    assert started["code"] in asked.args[0]
    assert "Chrome, компьютер · AT" in asked.args[0]
    await handlers.answer(*_query(OWNER, _payload(started).removeprefix(handlers.PREFIX)))

    got = (await post("/login/poll", {"token": started["secret"]})).json()
    assert got["state"] == "approved"
    # Spent: the same secret gives no second session.
    assert (await post("/login/poll", {"token": started["secret"]})).json() == {"state": "expired", "session": None}

    async with sql_db.session() as s:
        [row] = list(await s.scalars(select(service.LoginSession)))
    assert row.token_sha256 == hashlib.sha256(got["session"].encode()).hexdigest()

    session = {"X-Session": got["session"]}
    assert (await post("/analytics/stats", {"days": 7}, session)).status_code == 200
    assert (await post("/analytics/stats", {"service": "bento"}, session)).json()["snapshot"] is None
    assert (await post("/analytics/stats", {"service": "nope"}, session)).status_code == 404
    assert (await post("/analytics/stats", {"days": 5}, session)).status_code == 422
    await post("/login/out", {"token": got["session"]})
    assert (await post("/analytics/stats", {}, session)).status_code == 403


@pytest.mark.asyncio
async def test_statistics_need_the_session_and_the_sites_token(post):
    assert (await post("/analytics/stats", {})).status_code == 403
    assert (await post("/analytics/stats", {}, {"X-Session": "x" * 43})).status_code == 403
    for path in ("/analytics/stats", "/login/start", "/login/poll", "/login/out", "/analytics/snapshot"):
        assert (await post(path, {}, {"Authorization": "Bearer wrong"})).status_code == 401, path
        assert (await post(path, {}, {"Cf-Connecting-Ip": "1.2.3.4"})).status_code == 404, path


@pytest.mark.asyncio
async def test_a_session_ends_by_itself(post, mocker):
    _, got = await _sign_in(post)
    assert await service.valid(got["session"])
    mocker.patch.object(
        service.time, "time", return_value=service.time.time() + service.SESSION_TTL.total_seconds() + 1
    )
    assert not await service.valid(got["session"])


@pytest.mark.asyncio
async def test_nobody_else_can_approve(post):
    started = await _start(post)
    asked = await _open(7, _payload(started))
    assert started["code"] not in asked.args[0]
    assert "reply_markup" not in asked.kwargs
    query, data = _query(7, _payload(started).removeprefix(handlers.PREFIX))
    await handlers.answer(query, data)
    query.message.edit_text.assert_not_awaited()
    assert (await post("/login/poll", {"token": started["secret"]})).json()["state"] == "pending"


@pytest.mark.asyncio
async def test_a_refusal_and_a_late_answer(post, mocker):
    started = await _start(post)
    public_id = _payload(started).removeprefix(handlers.PREFIX)
    await handlers.answer(*_query(OWNER, public_id, approve=False))
    query, data = _query(OWNER, public_id)
    await handlers.answer(query, data)  # a second tap does not turn "no" into "yes", nor rewrites the message
    query.message.edit_text.assert_not_awaited()
    assert "уже ответили" in query.answer.await_args.args[0]
    assert (await post("/login/poll", {"token": started["secret"]})).json()["state"] == "denied"

    late = await _start(post)
    mocker.patch.object(service.time, "monotonic", return_value=service.time.monotonic() + 301)
    assert "устарел" in (await _open(OWNER, _payload(late))).args[0]
    assert (await post("/login/poll", {"token": late["secret"]})).json()["state"] == "expired"


@pytest.mark.asyncio
async def test_a_database_hiccup_does_not_lose_the_owners_yes(post, mocker):
    started = await _start(post)
    await handlers.answer(*_query(OWNER, _payload(started).removeprefix(handlers.PREFIX)))
    broken = mocker.patch.object(service.sql, "session", side_effect=OSError("down"))
    assert (await post("/login/poll", {"token": started["secret"]})).status_code == 503
    mocker.stop(broken)
    assert (await post("/login/poll", {"token": started["secret"]})).json()["state"] == "approved"


@pytest.mark.asyncio
async def test_starting_is_limited_and_memory_is_bounded(post):
    for _ in range(10):
        await _start(post)
    assert (await post("/login/start", {"agent": CHROME, "ip": "203.0.113.7"})).status_code == 429
    for _ in range(service.MAX_WAITING + 5):
        service.start("Chrome", None)
    assert len(service._waiting) == service.MAX_WAITING


@pytest.mark.asyncio
async def test_secrets_stay_out_of_the_logs(post, caplog):
    with caplog.at_level(logging.DEBUG, logger="webhooks"), caplog.at_level(logging.DEBUG, logger="tg"):
        started, got = await _sign_in(post)
    for secret in (started["secret"], got["session"], started["code"], "203.0.113.7"):
        assert secret not in caplog.text


@pytest.mark.asyncio
async def test_a_service_sends_its_snapshot_with_its_key(post, monkeypatch):
    neko = registry.Service(slug="neko", title="Neko", key_sha256=hashlib.sha256(b"neko-key").hexdigest())
    monkeypatch.setattr(registry, "SERVICES", (*registry.SERVICES, neko))
    body = {"metrics": [{"key": "clients", "title": "Клиенты", "value": 2}], "people": [{"name": "@anna"}]}
    assert (await post("/analytics/snapshot", {"key": "neko-key", "snapshot": body})).status_code == 202
    assert (await post("/analytics/snapshot", {"key": "wrong", "snapshot": body})).status_code == 403
    assert (await post("/analytics/snapshot", {"key": "neko-key", "snapshot": {"metrics": []}})).status_code == 422
    big = {**body, "people": [{"name": "x" * 64, "values": {"tasks": 1}}] * 5000}
    assert (await post("/analytics/snapshot", {"key": "neko-key", "snapshot": big})).status_code == 413
    _, got = await _sign_in(post)
    page = await post("/analytics/stats", {"service": "neko"}, {"X-Session": got["session"]})
    assert page.json()["snapshot"]["people"][0]["name"] == "@anna"


@pytest.mark.asyncio
async def test_the_mcp_reads_the_same_numbers_with_its_own_token(post):
    async def get(params, headers=None):
        return await post("/analytics/report", params, headers or {"Authorization": f"Bearer {MCP_TOKEN}"}, "GET")

    assert len((await get({})).json()["services"]) == 2
    assert (await get({"service": "bento", "days": "7", "field": "ref", "value": "x"})).json()["period"]["days"] == 7
    assert (await get({"days": "5"})).status_code == 422
    unknown = await get({"service": "nope"})
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, "unknown_service")
    assert "bento" in unknown.json()["error"]["message"]
    # The site's token is not the MCP's, and from outside the route does not exist.
    assert (await get({}, AUTH)).status_code == 401
    assert (await get({}, {"Authorization": f"Bearer {MCP_TOKEN}", "Cf-Connecting-Ip": "1.2.3.4"})).status_code == 404
