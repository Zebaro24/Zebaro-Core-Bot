"""/tuya screens: the home card (lights, sensors), the watch's choice of devices, and the sign-in —
rich HTML in the style of /vpn and /server_status, one message edited in place."""

from html import escape
from typing import Any

_TABLE = "<table bordered striped compact>"

ZONE_NAMES = {"dome": "купол", "sides": "бока", "down": "низ"}
MODE_NAMES = {"white": "белый", "colour": "цвет", "scene": "сцена", "music": "музыка"}

# Hue (0–360) → a colour's name, red at both ends.
_HUES = ((15, "красный"), (45, "оранжевый"), (70, "жёлтый"), (170, "зелёный"), (200, "голубой"),
         (260, "синий"), (300, "фиолетовый"), (345, "розовый"), (361, "красный"))  # fmt: skip


def light_emoji(light: dict[str, Any]) -> str:
    if not light["online"]:
        return "⚠️"
    return "🟢" if light["on"] else "⚫"


def _hue(h: int) -> str:
    return next(name for top, name in _HUES if h % 360 < top)


def _what(light: dict[str, Any]) -> str:
    """What the light is doing: its zones, its colour, its white, or its mode."""
    if not light["online"]:
        return "нет связи"
    if not light["on"]:
        return "выключен"
    if light.get("zones"):
        return " · ".join(f"{ZONE_NAMES.get(z['id'], z['id'])} {'✓' if z['on'] else '—'}" for z in light["zones"])
    if light.get("colour"):
        return _hue(int(light["colour"]["h"]))
    if light.get("mode") in ("scene", "music"):
        return MODE_NAMES[light["mode"]]
    warm = light.get("warm")
    if warm is None:
        return "белый"
    return "тёплый" if warm >= 67 else "холодный" if warm <= 33 else "нейтральный"


def _bright(light: dict[str, Any]) -> str:
    return f"{light['bright']}%" if light["online"] and light["on"] and light.get("bright") is not None else "—"


def _sensor_line(sensor: dict[str, Any], hidden: set[str]) -> str:
    temp = f"<b>{sensor['temp']:g}°</b>" if sensor["temp"] is not None else "—"
    humidity = f" · {sensor['humidity']:g}%" if sensor["humidity"] is not None else ""
    battery = sensor.get("battery")
    low = f" · 🪫 {battery}%" if isinstance(battery, int) and battery < 20 else ""
    away = " · <i>нет связи</i>" if not sensor["online"] else ""
    seen = " 🙈" if sensor["id"] in hidden else ""
    return f"🌡 {escape(str(sensor['name']))}{seen} {temp}{humidity}{low}{away}"


def _accounts(session: dict[str, Any], app: dict[str, Any] | None) -> str:
    who = escape(str(session.get("username") or "аккаунт"))
    return f"Smart Life: <b>{who}</b> · зоны ламп {'✓' if app else '—'}"


def format_home(
    session: dict[str, Any] | None,
    app: dict[str, Any] | None,
    read: dict[str, Any] | None,
    hidden: set[str],
    error: str | None = None,
) -> str:
    """The home card: the sensors, a table of the lights (🙈 — hidden on the watch), the accounts."""
    if session is None:
        return (
            "<h3>🏠 Дом</h3>"
            "<p>Smart Life не подключён. «🔑 Вход» — и бот проведёт по шагам: свет и датчики "
            "появятся здесь и на часах.</p>"
        )
    parts = []
    if read is None:
        parts.append("<h3>🏠 Дом</h3>")
    else:
        lights = [x for x in read["lights"] if x["id"] != "all"]
        lit = sum(1 for x in lights if x["online"] and x["on"])
        parts.append(f"<h3>🏠 Дом · горит {lit} из {len(lights)}</h3>")
        if read["sensors"]:
            parts.append("<p>" + "<br>".join(_sensor_line(s, hidden) for s in read["sensors"]) + "</p>")
        if lights:
            rows = "".join(
                f"<tr><td>{light_emoji(x)} {escape(str(x['name']))}{' 🙈' if x['id'] in hidden else ''}</td>"
                f'<td align="right">{_bright(x)}</td><td>{_what(x)}</td></tr>'
                for x in lights
            )
            parts.append(f"{_TABLE}<tr><th>Свет</th><th>%</th><th>Сейчас</th></tr>{rows}</table>")
        else:
            parts.append("<p>Света в Smart Life нет.</p>")
    if error:
        parts.append(f"<p>⚠️ Tuya не отвечает: {escape(error)}. Долго так — войди заново («🔑 Вход»).</p>")
    parts.append(f"<p>{_accounts(session, app)}</p>")
    return "".join(parts)


def format_watch(devices: list[dict[str, Any]]) -> str:
    """Which devices the watch shows: each with what it can and whether it is reachable."""
    rows = []
    for d in devices:
        name = escape(str(d["name"]))
        seen = "🙈 скрыт" if d["hidden"] else "✅"
        if d["sensor"]:
            what = "датчик" + (" · ⭐ первый" if d["main"] else "")
        else:
            can = [MODE_NAMES[m] for m in d["modes"] if m in MODE_NAMES] or (["цвет"] if d["can_colour"] else [])
            if d["can_warm"]:
                can.append("тёплый↔холодный")
            what = ", ".join(can) or "вкл/выкл, яркость"
        away = " · <i>нет связи</i>" if not d["online"] else ""
        rows.append(f"<tr><td>{'🌡' if d['sensor'] else '💡'} {name}</td><td>{what}{away}</td><td>{seen}</td></tr>")
    table = f"{_TABLE}<tr><th>Устройство</th><th>Умеет</th><th>На часах</th></tr>{''.join(rows)}</table>"
    return (
        f"<h3>⌚ Дом на часах</h3>{table}"
        "<p>Кнопка — показать или скрыть на часах. ⭐ — датчик, который часы показывают первым.</p>"
    )


def format_signin(session: dict[str, Any] | None, app: dict[str, Any] | None) -> str:
    """The two sign-ins and what each gives."""
    account = f"✓ <b>{escape(str(session.get('username') or 'аккаунт'))}</b>" if session else "— не подключён"
    zones = f"✓ {escape(str(app.get('email') or ''))}" if app else "— нет"
    table = f"{_TABLE}<tr><th>Аккаунт</th><td>{account}</td></tr><tr><th>Зоны ламп</th><td>{zones}</td></tr></table>"
    return (
        f"<h3>🔑 Вход в Smart Life</h3>{table}"
        "<p><b>Аккаунт</b> — свет и датчики здесь и на часах: User Code из приложения и QR.<br>"
        "<b>Зоны</b> — купол, бока и низ «Прикроватной» по отдельности: код на почту того же аккаунта.</p>"
    )


ASK_USER_CODE = (
    "<h3>🔑 Шаг 1 из 2 · User Code</h3>"
    "<p>В Smart Life: <b>Я → ⚙️ Настройки → Аккаунт и безопасность → User Code</b>.<br>"
    "Скопируй и пришли сюда одним сообщением.</p>"
)

ASK_EMAIL = (
    "<h3>🧩 Зоны ламп · шаг 1 из 2</h3>"
    "<p>Пришли почту аккаунта Smart Life — того, в котором лампа. Smart Life пришлёт на неё код.</p>"
)


def ask_mail_code(email: str) -> str:
    return (
        "<h3>🧩 Зоны ламп · шаг 2 из 2</h3>"
        f"<p>Код отправлен на <b>{escape(email)}</b> (бывает, что в «Спам»). Пришли его сюда.</p>"
    )


def format_scan(wait_s: int) -> str:
    return (
        "🔑 <b>Шаг 2 из 2 · QR</b>\n"
        "В Smart Life на главной — сканер (⊕ вверху справа → Сканировать). Наведи на этот QR и подтверди "
        f"вход. Жду {wait_s // 60} мин."
    )


def format_timeout() -> str:
    return "⌛ Время вышло, вход не подтверждён. «🔑 Вход» в /tuya — и новый QR."


def format_refused(error: str) -> str:
    return f"❌ Tuya не дала QR: {escape(error)}. Проверь User Code и пришли его ещё раз."


def format_app_refused(error: str) -> str:
    return f"❌ Smart Life не пустил: {escape(error)}. Пришли ещё раз."


CONFIRM_OUT = {
    "account": "<h3>🚪 Отключить Smart Life?</h3><p>Свет и датчики пропадут здесь и на часах до нового входа.</p>",
    "zones": "<h3>🚪 Отключить зоны ламп?</h3><p>Лампы останутся, но целиком: без купола, боков и низа.</p>",
}
