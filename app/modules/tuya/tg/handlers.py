"""/tuya — the bot's sign-in to the owner's Smart Life (the lights on the watch): status, QR, sign-out,
and which devices the watch shows.

`/tuya` shows the state and the devices, a button each to show or hide one on the watch (⭐ — the
sensor it shows first); `/tuya <User Code>` sends the QR and waits for the scan in the background;
`/tuya off` signs out. `/tuya mail <email>` / `/tuya mail <code>` / `/tuya mail off`: the sign-in to the
Smart Life app's own API, for the lamps' zones (app.py).
"""

import asyncio
import io
import logging

import segno
from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from app.interfaces.tg.middlewares.admin import AdminMiddleware
from app.modules.tuya import app, client, lights
from app.modules.tuya.app import AppError
from app.modules.tuya.client import TuyaError
from app.modules.tuya.tg.formatters import (
    HOW,
    format_app,
    format_app_in,
    format_app_out,
    format_app_refused,
    format_app_sent,
    format_devices,
    format_linked,
    format_refused,
    format_scan,
    format_signed_out,
    format_timeout,
)
from app.modules.tuya.tg.keyboards import TuyaMain, TuyaShow, devices_keyboard

logger = logging.getLogger("tg.handlers.admin.tuya")

router = Router()
router.message.middleware(AdminMiddleware())
router.callback_query.middleware(AdminMiddleware())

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
    await message.answer(format_app(await app.session()))
    found = await lights.lights()
    try:
        read = await found.read(everything=True) if found else None
        await message.answer(format_linked(session, read))
        if found:
            devices = await found.devices()
            await message.answer(format_devices(devices), reply_markup=devices_keyboard(devices))
    except TuyaError as e:
        await message.answer(format_linked(session, None, str(e)))


async def _redraw(call: CallbackQuery) -> None:
    """The devices message again, after a choice."""
    found = await lights.lights()
    if found is None or not isinstance(call.message, Message):
        await call.answer("Smart Life не подключён", show_alert=True)
        return
    try:
        devices = await found.devices()
    except TuyaError as e:
        await call.answer(f"Tuya не отвечает: {e}", show_alert=True)
        return
    await call.answer()
    try:
        await call.message.edit_text(format_devices(devices), reply_markup=devices_keyboard(devices))
    except TelegramAPIError as e:
        logger.warning("Could not redraw the Tuya devices: %s", e)


@router.callback_query(TuyaShow.filter())
async def tuya_show(call: CallbackQuery, callback_data: TuyaShow) -> None:
    try:
        hidden = set((await lights.prefs()).get("hidden") or [])
        await lights.set_hidden(callback_data.device, callback_data.device not in hidden)
    except Exception:
        logger.exception("Could not show or hide a Tuya device")
        await call.answer("Не сохранилось: база недоступна", show_alert=True)
        return
    await _redraw(call)


@router.callback_query(TuyaMain.filter())
async def tuya_main(call: CallbackQuery, callback_data: TuyaMain) -> None:
    try:
        await lights.set_sensor(callback_data.device)
    except Exception:
        logger.exception("Could not choose the main Tuya sensor")
        await call.answer("Не сохранилось: база недоступна", show_alert=True)
        return
    await _redraw(call)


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


async def _mail(message: Message, arg: str) -> None:
    """The Smart Life app's sign-in: an address asks for a code, the code signs in, `off` signs out."""
    if not arg:
        await message.answer(format_app(await app.session()))
        return
    try:
        if arg.lower() == "off":
            await app.sign_out()
            await message.answer(format_app_out())
        elif "@" in arg:
            await app.send_code(arg)
            await message.answer(format_app_sent(arg))
        else:
            made = await app.sign_in(arg)
            await message.answer(format_app_in(str(made.get("email") or "")))
    except AppError as e:
        await message.answer(format_app_refused(str(e)))
    except Exception:
        logger.exception("Smart Life app sign-in failed")
        await message.answer(format_app_refused("ошибка в боте, см. логи"))


@router.message(Command("tuya"))
async def tuya_command(message: Message, command: CommandObject) -> None:
    arg = (command.args or "").strip()
    if not arg:
        await _status(message)
        return
    if arg.lower().startswith("mail"):
        await _mail(message, arg[4:].strip())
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
