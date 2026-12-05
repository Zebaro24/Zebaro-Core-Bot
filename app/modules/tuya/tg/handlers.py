"""/tuya — the bot's sign-in to the owner's Smart Life (the lights on the watch): status, QR, sign-out.

`/tuya` shows the state; `/tuya <User Code>` sends the QR and waits for the scan in the background;
`/tuya off` signs out.
"""

import asyncio
import io
import logging

import segno
from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, Message

from app.interfaces.tg.middlewares.admin import AdminMiddleware
from app.modules.tuya import client, lights
from app.modules.tuya.client import TuyaError
from app.modules.tuya.tg.formatters import (
    HOW,
    format_linked,
    format_refused,
    format_scan,
    format_signed_out,
    format_timeout,
)

logger = logging.getLogger("tg.handlers.admin.tuya")

router = Router()
router.message.middleware(AdminMiddleware())

# The waits under way: a task with no reference may be collected before it ends.
_waiting: set[asyncio.Task[None]] = set()


def _png(text: str) -> bytes:
    out = io.BytesIO()
    segno.make(text, error="m").save(out, kind="png", scale=10, border=3)
    return out.getvalue()


async def _status(message: Message) -> None:
    session = await client.session()
    if session is None:
        await message.answer(HOW)
        return
    found = await lights.lights()
    try:
        read = await found.read() if found else None
        await message.answer(format_linked(session, read))
    except TuyaError as e:
        await message.answer(format_linked(session, None, str(e)))


async def _finish(photo: Message, user_code: str, qr_text: str) -> None:
    """Wait for the scan; then the photo's caption says how it went."""
    try:
        session = await client.wait(user_code, qr_text)
        lights.forget()
        if session is None:
            text = format_timeout()
        else:
            found = await lights.lights()
            try:
                text = format_linked(session, await found.read() if found else None)
            except TuyaError as e:
                text = format_linked(session, None, str(e))
        await photo.edit_caption(caption=text)
    except TelegramAPIError as e:
        logger.warning("Could not tell how the Tuya sign-in went: %s", e)
    except Exception:
        logger.exception("Tuya sign-in failed")


@router.message(Command("tuya"))
async def tuya_command(message: Message, command: CommandObject) -> None:
    arg = (command.args or "").strip()
    if not arg:
        await _status(message)
        return
    if arg.lower() == "off":
        await client.sign_out()
        lights.forget()
        await message.answer(format_signed_out())
        return
    try:
        qr_text = await client.qr(arg)
    except TuyaError as e:
        await message.answer(format_refused(str(e)))
        return
    photo = await message.answer_photo(
        BufferedInputFile(_png(qr_text), filename="tuya.png"), caption=format_scan(client.WAIT_S)
    )
    task = asyncio.create_task(_finish(photo, arg, qr_text))
    _waiting.add(task)
    task.add_done_callback(_waiting.discard)
