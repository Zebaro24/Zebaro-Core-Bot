import asyncio
import hashlib
import hmac
import logging

from aiogram import Bot, Dispatcher
from aiogram.types import Update
from fastapi import APIRouter, HTTPException, Request, Response

logger = logging.getLogger("webhooks.telegram")

router = APIRouter()

# Strong references to running update tasks: the event loop keeps only weak ones,
# so an unreferenced task can be garbage-collected mid-handler.
_update_tasks: set[asyncio.Task[None]] = set()


def webhook_secret(bot_token: str) -> str:
    """What Telegram repeats in every request, so an update is known to be Telegram's: the route is public,
    and an update names its own sender — unchecked, anyone could write "from the owner". Made from the
    token: nothing more to configure, and it changes with it."""
    return hmac.new(bot_token.encode(), b"telegram-webhook", hashlib.sha256).hexdigest()


async def _process_update(bot: Bot, dp: Dispatcher, update: Update) -> None:
    try:
        await dp.feed_update(bot, update)
    except Exception:
        logger.exception("Unhandled error while processing update id=%s", update.update_id)


@router.post("")
async def telegram_webhook(request: Request) -> Response:
    bot: Bot | None = getattr(request.app.state, "bot", None)
    dp: Dispatcher | None = getattr(request.app.state, "dp", None)

    if not bot or not dp:
        logger.error("Telegram bot/dispatcher not initialized in app.state")
        raise HTTPException(status_code=503, detail="Bot not ready")

    sent = request.headers.get("X-Telegram-Bot-Api-Secret-Token") or ""
    if not hmac.compare_digest(sent.encode(), webhook_secret(bot.token).encode()):
        raise HTTPException(status_code=401, detail="Not from Telegram")

    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON") from None

    try:
        update = Update.model_validate(data)
    except Exception:
        raise HTTPException(status_code=422, detail="Invalid update payload") from None

    # Answer at once and handle the update in the background. Telegram does not send
    # the next update until this one is answered, so a long handler (a job search takes
    # ~45 s) froze the whole bot and its buttons expired while waiting. Always 200 as
    # well: on a 5xx Telegram redelivers the same update over and over.
    task = asyncio.create_task(_process_update(bot, dp, update))
    _update_tasks.add(task)
    task.add_done_callback(_update_tasks.discard)
    return Response(status_code=200)
