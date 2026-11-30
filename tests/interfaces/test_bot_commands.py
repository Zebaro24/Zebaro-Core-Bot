import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

if "app.core.config" not in sys.modules:
    sys.modules["app.core.config"] = MagicMock(settings=MagicMock())

from app.interfaces.tg import commands


@pytest.fixture
def ids(mocker):
    settings = MagicMock(telegram_admin_id=1, telegram_docker_access_ids=[1, 2])
    mocker.patch.object(commands, "settings", settings)


def test_three_menus_everyone_server_and_admin(ids):
    menus = {chat_id: [command.command for command in menu] for menu, chat_id in commands.menus()}

    assert menus[None] == ["start", "get_chat_id"]
    assert "server_status" in menus[2] and "job_stats" not in menus[2]
    assert {"server_status", "job_stats", "vpn"} <= set(menus[1])


@pytest.mark.asyncio
async def test_one_refused_menu_does_not_cost_the_others(ids):
    bot = MagicMock()
    bot.set_my_commands = AsyncMock(side_effect=[None, Exception("chat not found"), None])

    await commands.set_commands(bot)

    assert bot.set_my_commands.await_count == 3


# ── Who reaches an admin handler ─────────────────────────────────────────────


def _message(user_id: int | None) -> MagicMock:
    from aiogram.types import Message

    message = MagicMock(spec=Message)
    message.from_user = None if user_id is None else MagicMock(id=user_id)
    message.answer = AsyncMock()
    return message


@pytest.mark.asyncio
@pytest.mark.parametrize(("user_id", "reaches", "answered"), [(1, True, False), (7, False, True), (None, False, False)])
async def test_only_the_admin_reaches_an_admin_handler(mocker, user_id, reaches, answered):
    from app.interfaces.tg.middlewares import admin

    mocker.patch.object(admin, "settings", MagicMock(telegram_admin_id=1))
    handler = AsyncMock(return_value="handled")
    event = _message(user_id)

    result = await admin.AdminMiddleware()(handler, event, {})

    assert handler.await_count == int(reaches) and (result == "handled") is reaches
    assert event.answer.await_count == int(answered)  # a stranger is told; a sender-less event has nobody to tell
