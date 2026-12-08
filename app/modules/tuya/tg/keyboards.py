"""/tuya buttons: which Smart Life devices the watch shows, and its main sensor.

One row per device: a light's button shows or hides it; a sensor's row adds a ⭐ that makes it the
one the watch shows first. Callback data carries the device id (Tuya's ids are 20–22 characters).
"""

from typing import Any

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


class TuyaShow(CallbackData, prefix="tys"):
    device: str


class TuyaMain(CallbackData, prefix="tym"):
    device: str


def devices_keyboard(devices: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    sizes = []
    for d in devices:
        icon = "🌡" if d["sensor"] else "💡"
        seen = "🙈 скрыт" if d["hidden"] else "✅"
        kb.button(text=f"{icon} {d['name']} · {seen}", callback_data=TuyaShow(device=d["id"]))
        if d["sensor"]:
            kb.button(text="⭐" if d["main"] else "☆", callback_data=TuyaMain(device=d["id"]))
            sizes.append(2)
        else:
            sizes.append(1)
    kb.adjust(*sizes)
    return kb.as_markup()
