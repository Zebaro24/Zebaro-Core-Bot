import logging
from collections.abc import Callable
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InputRichMessage

from app.core.config import settings
from app.modules.jobs.report.digest import get_digest
from app.modules.jobs.tg.formatters.stats import (
    format_digest_plain,
    format_market_plain,
    format_market_rich,
    format_week_rich,
)

logger = logging.getLogger("tg.notification.job_stats")


async def send_stats_digest(bot: Bot, chat_id: int, days: int = 7) -> None:
    """The digest for `days` into one chat — the Friday cron and /job_stats share this.

    Two messages (03.12.2026): the week's results and what to do, then the market in counts.
    """
    digest = await get_digest(days)
    messages: list[tuple[Callable[[dict[str, Any]], str | None], Callable[[dict[str, Any]], str | None]]] = [
        (format_week_rich, format_digest_plain),
        (format_market_rich, format_market_plain),
    ]
    for rich, plain in messages:
        html = rich(digest)
        if html is None:
            continue
        try:
            await bot.send_rich_message(chat_id=chat_id, rich_message=InputRichMessage(html=html))
        except TelegramBadRequest:
            logger.warning("Telegram refused a rich digest message, sending the plain version", exc_info=True)
            await bot.send_message(chat_id=chat_id, text=plain(digest) or "")


async def job_stats_notification(bot: Bot) -> None:
    logger.info("Starting job weekly digest")
    await send_stats_digest(bot, settings.telegram_admin_id)
    logger.info("Job weekly digest sent")
