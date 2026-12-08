"""/tuya texts: the sign-in to Smart Life and its state."""

import html
from typing import Any

HOW = (
    "💡 <b>Smart Life</b> — не подключён\n\n"
    "1. Smart Life → Я → ⚙️ Настройки → Аккаунт и безопасность → <b>User Code</b>\n"
    "2. Пришли сюда: <code>/tuya КОД</code>\n"
    "3. Отсканируй QR в Smart Life (кнопка сканера на главной) и подтверди"
)


def format_scan(wait_s: int) -> str:
    return f"📷 Отсканируй в Smart Life и подтверди вход. Жду {wait_s // 60} мин."


APP_HOW = (
    "🧩 Зоны ламп (купол, бока, низ «Прикроватной») — через приложение Smart Life, вход по почте:\n"
    "<code>/tuya mail ПОЧТА</code> — Smart Life пришлёт код, затем <code>/tuya mail КОД</code>"
)


def format_app(app: dict[str, Any] | None) -> str:
    if app is None:
        return APP_HOW
    return f"🧩 Зоны ламп: вход есть ({html.escape(str(app.get('email') or ''))}). Выйти: <code>/tuya mail off</code>"


def format_app_sent(email: str) -> str:
    return f"📨 Код отправлен на {html.escape(email)}. Пришли: <code>/tuya mail КОД</code>"


def format_app_in(email: str) -> str:
    return f"🧩 Зоны ламп подключены ({html.escape(email)}): купол, бока и низ — на часах."


def format_app_refused(error: str) -> str:
    return f"❌ Smart Life не пустил: {html.escape(error)}"


def format_app_out() -> str:
    return "🧩 Вход в приложение Smart Life убран: зоны ламп на часах пропадут."


def format_linked(session: dict[str, Any], read: dict[str, Any] | None, error: str | None = None) -> str:
    who = html.escape(str(session.get("username") or "аккаунт"))
    lines = [f"💡 <b>Smart Life</b> — подключён: {who}"]
    if read is not None:
        lights = [light for light in read["lights"] if light["id"] != "all"]
        on = sum(1 for light in lights if light["on"])
        lines.append(f"Свет: {len(lights)} (горит {on}) · датчики: {len(read['sensors'])}")
        for sensor in read["sensors"]:
            lines.append(f"🌡 {html.escape(str(sensor['name']))}: {sensor['temp']}° · {sensor['humidity']}%")
    if error:
        lines.append(f"⚠️ Tuya не отвечает: {html.escape(error)}. Не проходит долго — войди заново: /tuya КОД")
    lines.append("\nВыйти: <code>/tuya off</code>")
    return "\n".join(lines)


MODE_NAMES = {"white": "белый", "colour": "цвет", "scene": "сцена", "music": "музыка"}


def format_devices(devices: list[dict[str, Any]]) -> str:
    """What the watch shows: each device, what it can, whether Smart Life reaches it now."""
    lines = ["⌚ <b>Устройства на часах</b>", "Кнопка — показать или скрыть, ⭐ — главный датчик.\n"]
    for d in devices:
        name = html.escape(str(d["name"]))
        where = "" if d["online"] else " · <i>нет связи</i>"
        if d["sensor"]:
            lines.append(f"🌡 <b>{name}</b>{' ⭐' if d['main'] else ''}{where}")
            continue
        can = [MODE_NAMES[m] for m in d["modes"] if m in MODE_NAMES] or (["цвет"] if d["can_colour"] else [])
        if d["can_warm"]:
            can.append("тёплый↔холодный")
        product = f" <i>({html.escape(str(d['product']))})</i>" if d["product"] else ""
        lines.append(f"💡 <b>{name}</b>{product}{where}\n    {', '.join(can) or 'вкл/выкл, яркость'}")
    return "\n".join(lines)


def format_timeout() -> str:
    return "⌛ Время вышло, вход не подтверждён. Ещё раз: <code>/tuya КОД</code>"


def format_refused(error: str) -> str:
    return f"❌ Tuya не дала QR: {html.escape(error)}. Проверь User Code."


def format_signed_out() -> str:
    return "💡 Smart Life отключён. Свет на часах — до нового входа (/tuya)."
