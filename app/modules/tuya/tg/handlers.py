"""/tuya (/home) — the owner's Smart Life in one message: the home card (sensors, the lights, a tap
switches one), the devices the watch shows, and the sign-in, each edited in place.

The sign-in is two steps, the bot asking for each: the account (User Code → a QR scanned in Smart
Life; client.py) and, for the lamps' zones, the Smart Life app (a code mailed to the account's
address; app.py). Everything goes through the card's buttons: the command takes no arguments.
"""

import asyncio
import io
import logging

import segno
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardMarkup, Message

from app.interfaces.tg.middlewares.admin import AdminMiddleware
from app.interfaces.tg.rich import answer_rich, show_rich
from app.modules.tuya import app, client, lights
from app.modules.tuya.app import AppError
from app.modules.tuya.client import TuyaError
from app.modules.tuya.tg.formatters import (
    ASK_EMAIL,
    ASK_USER_CODE,
    CONFIRM_OUT,
    ask_mail_code,
    format_app_refused,
    format_home,
    format_refused,
    format_scan,
    format_signin,
    format_timeout,
    format_watch,
)
from app.modules.tuya.tg.keyboards import (
    TuyaCallback,
    cancel_kb,
    confirm_out_kb,
    home_kb,
    signin_kb,
    watch_kb,
)

logger = logging.getLogger("tg.handlers.admin.tuya")

router = Router()
router.message.middleware(AdminMiddleware())
router.callback_query.middleware(AdminMiddleware())

# The waits under way: a task with no reference may be collected before it ends.
_waiting: set[asyncio.Task[None]] = set()

# A command typed in the middle of a form is a command, not an answer.
_FORM_TEXT = F.text & ~F.text.startswith("/")


class TuyaForm(StatesGroup):
    user_code = State()
    email = State()
    mail_code = State()


def _png(text: str) -> bytes:
    out = io.BytesIO()
    segno.make(text, error="m").save(out, kind="png", scale=10, border=3)
    return out.getvalue()


# ── Screens ──────────────────────────────────────────────────────────────────


async def _home() -> tuple[str, InlineKeyboardMarkup]:
    session = await client.session()
    zones = await app.session()
    if session is None:
        return format_home(None, zones, None, set()), home_kb(None, signed_in=False)
    hidden = set((await lights.prefs()).get("hidden") or [])
    found = await lights.lights()
    try:
        read = await found.read(everything=True) if found else None
    except TuyaError as e:
        return format_home(session, zones, None, hidden, str(e)), home_kb(None, signed_in=True)
    return format_home(session, zones, read, hidden), home_kb(read, signed_in=True)


async def _signin() -> tuple[str, InlineKeyboardMarkup]:
    session, zones = await client.session(), await app.session()
    return format_signin(session, zones), signin_kb(session is not None, zones is not None, await app.last_email())


async def _watch() -> tuple[str, InlineKeyboardMarkup] | None:
    found = await lights.lights()
    if found is None:
        return None
    devices = await found.devices()
    return format_watch(devices), watch_kb(devices)


# ── The card ─────────────────────────────────────────────────────────────────


@router.message(Command("tuya", "home"))
async def tuya_command(message: Message, state: FSMContext) -> None:
    await state.clear()
    await answer_rich(message, *await _home())


@router.callback_query(TuyaCallback.filter())
async def tuya_callback(call: CallbackQuery, callback_data: TuyaCallback, state: FSMContext) -> None:
    message = call.message
    if not isinstance(message, Message):
        await call.answer()
        return
    action, device, arg = callback_data.action, callback_data.device, callback_data.arg
    try:
        if action in ("toggle", "all"):
            await call.answer(await _switch(device, arg))
            await show_rich(message, *await _home())
        elif action == "home":
            await state.clear()
            await call.answer()
            await show_rich(message, *await _home())
        elif action in ("watch", "show", "main"):
            try:
                if action == "show":
                    hidden = set((await lights.prefs()).get("hidden") or [])
                    await lights.set_hidden(device, device not in hidden)
                elif action == "main":
                    await lights.set_sensor(device)
            except Exception:
                logger.exception("Could not keep the watch's choice of Tuya devices")
                await call.answer("Не сохранилось: база недоступна", show_alert=True)
                return
            screen = await _watch()
            if screen is None:
                await call.answer("Smart Life не подключён", show_alert=True)
                return
            await call.answer()
            await show_rich(message, *screen)
        elif action == "signin":
            await state.clear()
            await call.answer()
            await show_rich(message, *await _signin())
        elif action == "account":
            await _ask(call, message, state, TuyaForm.user_code, ASK_USER_CODE)
        elif action == "zones":
            await _ask(call, message, state, TuyaForm.email, ASK_EMAIL)
        elif action == "resend":
            email = await app.last_email()
            await app.send_code(email)
            await _ask(call, message, state, TuyaForm.mail_code, ask_mail_code(email))
        elif action == "out":
            await call.answer()
            await show_rich(message, CONFIRM_OUT.get(arg, CONFIRM_OUT["account"]), confirm_out_kb(arg))
        elif action == "out_yes":
            if arg == "zones":
                await app.sign_out()
            else:
                await client.sign_out()
                lights.forget()
            await call.answer("Отключено")
            await show_rich(message, *await _signin())
        else:
            await call.answer()
    except (TuyaError, AppError, lights.UnknownLight) as e:
        await call.answer(f"Smart Life не отвечает: {e}", show_alert=True)
    except TelegramAPIError as e:
        logger.warning("Could not redraw /tuya: %s", e)


async def _switch(device: str, arg: str) -> str:
    """One light flipped, or every one on/off ("all"); the toast that says what happened."""
    found = await lights.lights()
    if found is None:
        return "Smart Life не подключён"
    read = await found.read(everything=True)
    if device == "":
        # Every light the card shows — hidden on the watch or not; one that fails leaves the rest.
        on = arg == "on"
        targets = [x for x in read["lights"] if x["id"] != lights.ALL and x["online"] and x["on"] != on]
        failed = 0
        for x in targets:
            try:
                await found.set(x["id"], on=on)
            except Exception as e:
                failed += 1
                logger.warning("Could not switch %s: %s", x["name"], e)
        said = "💡 Всё включено" if on else "🌑 Всё выключено"
        return said + (f" (не ответили: {failed})" if failed else "")
    light = next((x for x in read["lights"] if x["id"] == device), None)
    if light is None:
        return "Этого света больше нет"
    if not light["online"]:
        return f"⚠️ {light['name']}: нет связи"
    on = not light["on"]
    await found.set(device, on=on)
    return f"{'💡' if on else '🌑'} {light['name']}: {'включён' if on else 'выключен'}"


# ── The sign-in, a step a message ────────────────────────────────────────────


async def _ask(call: CallbackQuery, message: Message, state: FSMContext, step: State, html: str) -> None:
    """The card turns into the question; the answer comes as a message, and the card moves under it."""
    await state.set_state(step)
    await call.answer()
    shown = await show_rich(message, html, cancel_kb())
    await state.update_data(card=shown.message_id)


async def _clean(message: Message, state: FSMContext) -> None:
    """The answer and the card that asked for it go: the chat keeps one card."""
    card = (await state.get_data()).get("card")
    for gone in (message.message_id, card):
        if gone and message.bot:
            try:
                await message.bot.delete_message(message.chat.id, gone)
            except TelegramAPIError:
                pass


async def _next(message: Message, state: FSMContext, html: str, keyboard: InlineKeyboardMarkup) -> None:
    """The answer read: it and the old card go, the next card comes under (and is the one to go next)."""
    await _clean(message, state)
    sent = await answer_rich(message, html, keyboard)
    await state.update_data(card=sent.message_id)


@router.message(TuyaForm.user_code, _FORM_TEXT)
async def user_code_form(message: Message, state: FSMContext) -> None:
    code = (message.text or "").strip()
    try:
        qr_text = await client.qr(code)
    except TuyaError as e:
        await message.answer(format_refused(str(e)))
        return
    await _clean(message, state)
    await state.clear()
    await _qr(message, code, qr_text)


async def _qr(message: Message, user_code: str, qr_text: str) -> None:
    """The QR to scan; the wait runs in the background and ends in the home card."""
    photo = await message.answer_photo(
        BufferedInputFile(_png(qr_text), filename="tuya.png"), caption=format_scan(client.WAIT_S)
    )
    task = asyncio.create_task(_finish(photo, user_code, qr_text))
    _waiting.add(task)
    task.add_done_callback(_waiting.discard)


async def _finish(photo: Message, user_code: str, qr_text: str) -> None:
    """Wait for the scan: signed in — the QR goes and the home card comes; not — the caption says so."""
    try:
        session = await client.wait(user_code, qr_text)
        lights.forget()
        if session is None:
            await photo.edit_caption(caption=format_timeout())
            return
        try:
            await photo.delete()
        except TelegramAPIError:
            pass
        await answer_rich(photo, *await _home())
    except TelegramAPIError as e:
        logger.warning("Could not tell how the Tuya sign-in went: %s", e)
    except Exception:
        logger.exception("Tuya sign-in failed")


@router.message(TuyaForm.email, _FORM_TEXT)
async def email_form(message: Message, state: FSMContext) -> None:
    email = (message.text or "").strip()
    if "@" not in email:
        await message.answer("Это не почта. Пришли адрес вида <code>name@mail.com</code>")
        return
    try:
        await app.send_code(email)
    except AppError as e:
        await message.answer(format_app_refused(str(e)))
        return
    except Exception:
        logger.exception("Smart Life app code failed")
        await message.answer(format_app_refused("ошибка в боте, см. логи"))
        return
    await state.set_state(TuyaForm.mail_code)
    await _next(message, state, ask_mail_code(email), cancel_kb())


@router.message(TuyaForm.mail_code, _FORM_TEXT)
async def mail_code_form(message: Message, state: FSMContext) -> None:
    try:
        await app.sign_in((message.text or "").strip())
    except AppError as e:
        await message.answer(format_app_refused(str(e)))
        return
    except Exception:
        logger.exception("Smart Life app sign-in failed")
        await message.answer(format_app_refused("ошибка в боте, см. логи"))
        return
    await _next(message, state, *await _home())
    await state.clear()
