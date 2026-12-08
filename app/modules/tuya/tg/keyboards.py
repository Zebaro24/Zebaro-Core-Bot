"""/tuya buttons: one message, three screens — home (a light a button: tap switches it), the watch's
devices (show/hide, ⭐ the first sensor), the sign-in. Callback data carries the device id (Tuya's ids
are 20–22 characters)."""

from typing import Any

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.interfaces.tg.keyboards.grid import button_grid
from app.modules.tuya.tg.formatters import light_emoji


class TuyaCallback(CallbackData, prefix="ty"):
    action: str
    device: str = ""
    arg: str = ""


def _button(text: str, action: str, device: str = "", arg: str = "", style: str | None = None) -> InlineKeyboardButton:
    data = TuyaCallback(action=action, device=device, arg=arg).pack()
    return InlineKeyboardButton(text=text, callback_data=data, style=style)


def lit(light: dict[str, Any]) -> bool:
    return bool(light["online"] and light["on"])


def home_kb(read: dict[str, Any] | None, signed_in: bool) -> InlineKeyboardMarkup:
    if not signed_in:
        return InlineKeyboardMarkup(inline_keyboard=[[_button("🔑 Вход", "signin", style="primary")]])
    rows: list[list[InlineKeyboardButton]] = []
    lights = [x for x in (read or {}).get("lights", []) if x["id"] != "all"]
    buttons = [
        _button(f"{light_emoji(x)} {x['name']}", "toggle", x["id"], style="success" if lit(x) else None) for x in lights
    ]
    rows += button_grid(buttons)
    if len(lights) > 1:
        every = _button("🌑 Выключить всё", "all", arg="off") if any(map(lit, lights)) else None
        rows.append([every or _button("💡 Включить всё", "all", arg="on")])
    rows.append([_button("⌚ На часах", "watch"), _button("🔑 Вход", "signin"), _button("🔄", "home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def watch_kb(devices: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    rows = []
    for d in devices:
        icon = "🌡" if d["sensor"] else "💡"
        seen = "🙈" if d["hidden"] else "✅"
        row = [_button(f"{seen} {icon} {d['name']}", "show", d["id"])]
        if d["sensor"]:
            row.append(_button("⭐" if d["main"] else "☆", "main", d["id"]))
        rows.append(row)
    rows.append([_button("Вернуться 🔙", "home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def signin_kb(signed_in: bool, zones: bool, email: str) -> InlineKeyboardMarkup:
    rows = []
    if signed_in:
        rows.append([_button("🔁 Войти заново", "account"), _button("🚪 Отключить", "out", arg="account")])
    else:
        rows.append([_button("🔑 Подключить Smart Life", "account", style="primary")])
    if zones:
        rows.append([_button("🚪 Отключить зоны", "out", arg="zones")])
    elif signed_in:
        start = [_button("🧩 Подключить зоны ламп", "zones", style="primary")]
        if email:
            # The address used before: a code straight to it, no typing.
            start.append(_button(f"📨 Код на {email}", "resend"))
        rows.append(start)
    rows.append([_button("Вернуться 🔙", "home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_out_kb(which: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("🚪 Да, отключить", "out_yes", arg=which, style="danger"), _button("Отмена", "signin")]
        ]
    )


def cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_button("Отмена", "signin")]])
