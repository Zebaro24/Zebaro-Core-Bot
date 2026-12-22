from html import escape

from app.modules.login.service import LoginRequest

GONE = "⌛ На этот запрос уже ответили или он устарел. Если вход не прошёл, начни его на сайте ещё раз."
OWNER_ONLY = "🔐 Вход на zebaro.dev пока открыт только владельцу."


def _where(request: LoginRequest) -> str:
    return escape(request.label) + (f" · {escape(request.country)}" if request.country else "")


def request_html(request: LoginRequest) -> str:
    return (
        f"🔐 <b>Вход на zebaro.dev</b>\n\nКод: <code>{escape(request.code)}</code>\n{_where(request)}\n\n"
        "Сверь код с экраном. Если он другой или вход начал не ты — отклони."
    )


def answered_html(request: LoginRequest) -> str:
    verdict = "✅ <b>Вход подтверждён</b>" if request.state == "approved" else "⛔ <b>Вход отклонён</b>"
    return f"{verdict}\n{_where(request)}"
