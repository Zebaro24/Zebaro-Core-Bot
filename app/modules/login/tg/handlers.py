"""The bot's half of the sign-in: /start login_<id> from the site's button, then the owner's tap.

Included before the plain /start, which would swallow the payload."""

import logging

from aiogram import F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import CallbackQuery, Message

from app.core.config import settings
from app.modules.login import service
from app.modules.login.tg import formatters as fmt
from app.modules.login.tg.keyboards import LoginCallback, login_kb

logger = logging.getLogger("tg.handlers.login")

router = Router()

PREFIX = "login_"


@router.message(CommandStart(deep_link=True, magic=F.args.startswith(PREFIX)))
async def ask(message: Message, command: CommandObject) -> None:
    if message.from_user is None or message.from_user.id != settings.telegram_admin_id:
        await message.answer(fmt.OWNER_ONLY)
        return
    request = service.find((command.args or "")[len(PREFIX) :])
    if request is None or request.state != "pending":
        await message.answer(fmt.GONE)
        return
    await message.answer(fmt.request_html(request), reply_markup=login_kb(request.public_id))


@router.callback_query(LoginCallback.filter())
async def answer(query: CallbackQuery, callback_data: LoginCallback) -> None:
    # Checked here, not only by who saw the buttons: this tap is the sign-in.
    if query.from_user.id != settings.telegram_admin_id:
        await query.answer("⛔ Ты не админ", show_alert=True)
        return
    request = service.decide(callback_data.public_id, callback_data.approve)
    logger.info("Sign-in to zebaro.dev: %s", request.state if request else "already answered or expired")
    if request is None:
        # A second tap, or a late one: what the message says stays, "подтверждён" above all.
        await query.answer(fmt.GONE, show_alert=True)
        return
    await query.answer()
    if isinstance(query.message, Message):
        await query.message.edit_text(fmt.answered_html(request))
