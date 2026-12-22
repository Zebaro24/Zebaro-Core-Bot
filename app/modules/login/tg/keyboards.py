from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


class LoginCallback(CallbackData, prefix="login"):
    approve: bool
    public_id: str


def login_kb(public_id: str) -> InlineKeyboardMarkup:
    def button(text: str, approve: bool) -> InlineKeyboardButton:
        return InlineKeyboardButton(text=text, callback_data=LoginCallback(approve=approve, public_id=public_id).pack())

    return InlineKeyboardMarkup(inline_keyboard=[[button("✅ Войти", True), button("⛔ Отклонить", False)]])
