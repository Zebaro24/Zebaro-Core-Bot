import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.interfaces.webhooks.routes import telegram
from app.interfaces.webhooks.routes.telegram import telegram_webhook, webhook_secret

TOKEN = "42:TEST"


def _request(dp, secret=None):
    request = MagicMock()
    request.app.state.bot = MagicMock(token=TOKEN)
    request.headers = {"X-Telegram-Bot-Api-Secret-Token": webhook_secret(TOKEN) if secret is None else secret}
    request.app.state.dp = dp
    request.json = AsyncMock(return_value={"update_id": 213469186})
    return request


@pytest.mark.asyncio
async def test_telegram_webhook_answers_before_the_handler_finishes():
    release = asyncio.Event()

    async def slow_handler(*_):
        await release.wait()

    dp = MagicMock()
    dp.feed_update = AsyncMock(side_effect=slow_handler)

    response = await telegram_webhook(_request(dp))

    assert response.status_code == 200
    assert len(telegram._update_tasks) == 1
    release.set()
    await asyncio.gather(*telegram._update_tasks)
    await asyncio.sleep(0)
    assert not telegram._update_tasks


@pytest.mark.asyncio
async def test_telegram_webhook_logs_a_failing_handler_instead_of_raising(caplog):
    dp = MagicMock()
    dp.feed_update = AsyncMock(side_effect=RuntimeError("Playwright version mismatch"))

    with caplog.at_level(logging.ERROR, logger="webhooks.telegram"):
        response = await telegram_webhook(_request(dp))
        await asyncio.gather(*telegram._update_tasks)

    assert response.status_code == 200
    assert "update id=213469186" in caplog.text


@pytest.mark.parametrize("secret", ["", "wrong", "Привет", webhook_secret("43:OTHER")])
@pytest.mark.asyncio
async def test_an_update_that_telegram_did_not_send_is_refused(secret):
    """The route is public and an update names its own sender: unchecked, anyone could tap for the owner."""
    dp = MagicMock(feed_update=AsyncMock())
    request = _request(dp, secret)
    with pytest.raises(HTTPException) as refused:
        await telegram_webhook(request)
    assert refused.value.status_code == 401
    request.json.assert_not_awaited()
    dp.feed_update.assert_not_called()


def test_the_secret_is_one_telegram_accepts_and_does_not_show_the_token():
    secret = webhook_secret(TOKEN)
    assert len(secret) == 64
    assert secret.isalnum()
    assert TOKEN not in secret
