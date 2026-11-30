import logging
from collections.abc import Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, User

from app.core.config import settings

logger = logging.getLogger("tg.middleware.admin")


class AdminMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict], Awaitable],
        event: TelegramObject,
        data: dict,
    ):
        user: User | None = None
        if isinstance(event, (Message, CallbackQuery)):
            user = event.from_user

        # Deny by default: an event with no `from_user` is not the admin either, and is dropped
        # without an answer — there is nobody to answer.
        if user is None:
            logger.warning("Admin handler reached by an event without a sender: %s", type(event).__name__)
            return None

        if user.id != settings.telegram_admin_id:
            logger.warning("Unauthorized admin access from user_id=%s", user.id)
            if isinstance(event, CallbackQuery):
                await event.answer("⛔ Ты не админ", show_alert=True)
            elif isinstance(event, Message):
                await event.answer("⛔ Ты не админ")
            return None

        return await handler(event, data)
