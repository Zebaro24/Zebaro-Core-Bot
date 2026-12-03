import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InputRichMessage

from app.core.config import settings
from app.modules.jobs.report.digest import get_digest
from app.modules.jobs.tg.formatters.stats import format_digest_plain, format_week_rich

logger = logging.getLogger("tg.notification.job_stats")


async def send_stats_digest(bot: Bot, chat_id: int, days: int = 7) -> None:
    """The digest for `days` into one chat — the Friday cron and /job_stats share this.

    One message (03.12.2026): the week's results and what to do; the two of before said nothing.
    """
    digest = await get_digest(days)
    try:
        await bot.send_rich_message(chat_id=chat_id, rich_message=InputRichMessage(html=format_week_rich(digest)))
    except TelegramBadRequest:
        logger.warning("Telegram refused the rich digest, sending the plain version", exc_info=True)
        await bot.send_message(chat_id=chat_id, text=format_digest_plain(digest))


async def job_stats_notification(bot: Bot) -> None:
    logger.info("Starting job weekly digest")
    await send_stats_digest(bot, settings.telegram_admin_id)
    logger.info("Job weekly digest sent")
