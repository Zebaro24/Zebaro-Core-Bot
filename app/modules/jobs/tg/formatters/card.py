""""""

import html
from datetime import UTC, datetime

from app.modules.jobs.container import Job
from app.modules.jobs.select import cv, letters
from app.modules.jobs.select.filter import title_level
from app.modules.jobs.select.rules import BACKEND_CORE, FRONTEND_CORE
from app.modules.jobs.text import BULLET
from app.modules.jobs.tg.formatters.description import (
    PLAIN_DESCRIPTION_LIMIT,
    PLAIN_MARKS,
    PREVIEW_LIMIT,
    description_to_rich_html,
    highlight,
    truncate,
)

_TIERS = {
    "top": "🔥🔥🔥",
    "sent": "🔥",
    "review": "👀",
}

_FORMATS = {"remote": "Удалённо", "office_or_remote": "Офис или удалённо", "hybrid": "Гибрид", "office": "Офис"}
WARNINGS = {
    "english": "просят английский B2",
    "ukraine": "в тексте про нахождение в Украине",
    "no_description": "стек не проверен — сужу только по названию",
    "python_plus": "Python только «будет плюсом» — основной стек другой",
    "early_startup": "ранний стартап (founding / seed) — сейчас цель от ~50 человек",
}
# Warnings that stop an application until checked, on a line of their own above the reasons
# (26.11.2026): a ⚠️ among the others let Gismart through with no Python in it.
_BLOCKERS = {"no_python": "Python в тексте нет — проверь стек до отклика"}
BLOCKERS_SHORT = {"no_python": "Python нет"}


def _date(job: Job) -> str | None:
    if not job.date:
        return None
    if not isinstance(job.date, datetime):
        return str(job.date)
    # Stored as naive UTC: Djinni's "23:40" in Kyiv is the previous day in UTC. The process's
    # own zone (TZ of the container) is the owner's — and needs no settings at import time.
    return job.date.replace(tzinfo=UTC).astimezone().strftime("%d.%m.%Y")


def _years(years: int) -> str:
    if years == 0:
        return "без опыта"
    return f"от {years} года" if years % 10 == 1 and years % 100 != 11 else f"от {years} лет"


def _applicants(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        word = "отклик"
    elif count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        word = "отклика"
    else:
        word = "откликов"
    return f"{count} {word}"


def conditions_line(job: Job) -> str | None:
    """What the vacancy asks and offers, in one line: 📍 Удалённо · Весь світ · 🗣 B2 · 💰 до $2500."""
    # DOU without "за кордоном": usually a forgotten tick, worth a glance, not an alarm.
    abroad = "за кордон не отмечен" if "abroad" in job.warnings else ""
    place = [_FORMATS.get(job.work_format or "", ""), job.countries or abroad]
    english = "без английского" if job.english == "none" else job.english
    items = [
        "📍 " + " · ".join(item for item in place if item) if any(place) else None,
        f"🗣 {english}" if english else None,
        f"💰 {job.salary}" if job.salary else None,
        f"👥 {_applicants(job.applicants)}" if job.applicants is not None else None,
    ]
    line = " · ".join(item for item in items if item)
    return html.escape(line) if line else None


def blocker_line(job: Job) -> str | None:
    texts = [_BLOCKERS[warning] for warning in job.warnings if warning in _BLOCKERS]
    return "⛔ <b>" + html.escape("; ".join(texts)) + "</b>" if texts else None


def warnings_line(job: Job) -> str | None:
    texts = [WARNINGS[warning] for warning in job.warnings if warning in WARNINGS]
    return "⚠️ " + html.escape("; ".join(texts)) if texts else None


def _why_lines(job: Job, emoji: str, mark: bool) -> list[str]:
    """Why the vacancy came, in two or three short lines (the owner's pick, 23.09.2026):

    🔥 Бэк + фронт — Python, FastAPI · React
    ➕ TypeScript, Docker, LLM
    🎓 от 3 лет · Middle
    """

    def names(items: list[str]) -> str:
        if mark:
            # <mark> makes the reason the vacancy arrived readable at a glance while scrolling.
            return ", ".join(f"<mark>{html.escape(name)}</mark>" for name in items)
        return html.escape(", ".join(items))

    backend = [name for name in job.matched_stack if name in BACKEND_CORE]
    frontend = [name for name in job.matched_stack if name in FRONTEND_CORE]
    bonus = list(job.matched_bonus)
    if backend and frontend:
        head, groups = "Бэк + фронт", [backend, frontend]
    elif backend:
        head, groups = "Бэкенд", [backend]
    elif frontend:
        head, groups = "Фронтенд", [frontend]
    else:
        # Two bonus technologies with no core one: they are the whole reason, not an extra.
        head, groups, bonus = "Смежный стек", [bonus], []

    lines = []
    if any(groups):
        lines.append(f"{emoji} <b>{head}</b> — " + " · ".join(names(group) for group in groups if group))
    if bonus:
        lines.append("➕ " + html.escape(", ".join(bonus)))
    experience = [_years(job.required_years) if job.required_years is not None else None, title_level(job.title)]
    if any(experience):
        lines.append("🎓 " + html.escape(" · ".join(item for item in experience if item)))
    return lines


def cv_line(job: Job) -> str | None:
    """ "📎 CV: Python Backend Engineer · на Djinni выбери его" — what to send with the application."""
    resume = cv.get(job.cv_track)
    if resume is None or job.cv_track == cv.UNIVERSAL:
        return None
    hint = None
    if job.platform_name == "Djinni" and job.cv_track != cv.DJINNI_MAIN:
        hint = "на Djinni выбери его вместо основного"
    elif job.platform_name == "Dou":
        hint = "приложи PDF"
    return f"📎 <b>CV: {html.escape(resume.title)}</b>" + (f" · {hint}" if hint else "")


def gaps_line(job: Job) -> str | None:
    """ "🧩 Нет в CV: Celery, AWS · плюсом: Kafka" — what the CV will not answer."""
    parts = []
    if job.cv_gaps:
        parts.append("Нет в CV: " + ", ".join(job.cv_gaps))
    if job.cv_gaps_plus:
        parts.append(("плюсом: " if job.cv_gaps else "Нет в CV, но плюсом: ") + ", ".join(job.cv_gaps_plus))
    return "🧩 " + html.escape(" · ".join(parts)) if parts else None


def cover_letter_html(job: Job) -> str:
    """The letter of the vacancy's CV in its language: a tap on the block copies it whole."""
    track = job.cv_track if job.cv_track in cv.TRACKS else cv.FULLSTACK
    resume = cv.CVS[track]
    lang = letters.language(job.description or job.title)
    salary, theirs = cv.salary_ask(track, job.salary)
    where = "середина их вилки" if theirs else "без вилки — по треку"
    money = f"{salary:,}".replace(",", " ")
    return (
        f"✉️ <b>{html.escape(resume.title)}</b> · {'UA' if lang == letters.UK else 'EN'}\n"
        f"<pre>{html.escape(letters.letter(track, lang))}</pre>\n"
        f"💵 Если спросят: ${money} net ({where}) · 📄 <code>{html.escape(resume.file)}</code>"
    )


def repeat_line(job: Job) -> str | None:
    """What the owner already saw of this vacancy (modules/jobs/select/dedup.py)."""
    if not job.similar_to or not job.similar_to_platform:
        return None
    platform = html.escape(job.similar_to_platform)
    when = f" {job.similar_seen_at:%d.%m}" if isinstance(job.similar_seen_at, datetime) else ""
    opened = " · 👁 ссылку уже открывал" if job.similar_clicked else ""
    if job.similar_status == "blocked":
        return f"⛔ На {platform}{when} не пустило — это та же вакансия здесь{opened}"
    if job.similar_status == "pending":
        return f"🔁 Уже присылал{when} с {platform} — без ответа, кнопки отметят обе{opened}"
    # Documents from before groups: only that a copy existed.
    return f"🔁 Похоже, уже было на {platform}{opened}"


_HISTORY_STATUS = {
    "applied": "✅ откликался",
    "not_interested": "👎 отказался",
    "mismatch": "🚫 не прошёл",
    "blocked": "⛔ сайт не пустил",
    "pending": "👁 открывал",
}
HISTORY_SHOWN = 3


def history_lines(job: Job) -> list[str]:
    """What the owner did with this company's other vacancies (modules/jobs/select/dedup.py)."""
    lines = []
    for entry in job.company_history[:HISTORY_SHOWN]:
        status = _HISTORY_STATUS.get(entry.get("status") or "", "")
        when = f" {entry['at']:%d.%m}" if isinstance(entry.get("at"), datetime) else ""
        same = " — похоже, это она же" if entry.get("similar") else ""
        lines.append(f"📌 {status}{when}: «{html.escape(entry.get('title') or '')}»{same}")
    if len(job.company_history) > HISTORY_SHOWN:
        lines.append(f"📌 …и ещё {len(job.company_history) - HISTORY_SHOWN} в этой компании")
    return lines


def job_status_html(emoji: str, text: str, when: datetime) -> str:
    return f"{emoji} <b>{html.escape(text)}</b> — {when:%d.%m.%Y %H:%M}"


def _preview(description: str) -> str:
    """The first lines of the description as one flat paragraph to decide by."""
    return truncate(" ".join(description.replace(BULLET, "").split()), PREVIEW_LIMIT)


def job_to_rich_html(job: Job, status: str | None = None) -> str:
    """A vacancy as a Telegram rich message (sendRichMessage, HTML style).

    The conditions can be read without leaving Telegram: a short preview is visible, the full
    description is one tap away in a collapsed block, so a batch of vacancies stays scannable.
    """
    emoji = _TIERS.get(job.moderation or "", "💼")
    parts = [f"<h3>{emoji} {html.escape(job.title or 'Без названия')}</h3>"]

    date = _date(job)
    meta = [
        f"<b>{html.escape(job.company)}</b>" if job.company else None,
        html.escape(job.platform_name or ""),
        html.escape(job.location) if job.location else None,
        html.escape(date) if date else None,  # some listeners return the site's raw date string
    ]
    parts.append("<p>" + " · ".join(item for item in meta if item) + "</p>")

    if status:
        parts.append(f"<p>{status}</p>")

    if job.moderation in _TIERS:
        lines = [line for line in (blocker_line(job),) if line] + _why_lines(job, emoji, mark=True)
        lines += [line for line in (cv_line(job), gaps_line(job), conditions_line(job), warnings_line(job)) if line]
        if lines:
            parts.append("<p>" + "<br>".join(lines) + "</p>")

    seen = [line for line in (repeat_line(job), *history_lines(job)) if line]
    if seen:
        parts.append("<p>" + "<br>".join(seen) + "</p>")

    parts.append("<hr/>")

    if job.description:
        # The same for every tier: a preview to decide by, the full text folded. Open descriptions
        # took a whole screen each and a batch became a wall (the owner's call, 17.09.2026).
        parts.append(f"<blockquote>{highlight(_preview(job.description))}</blockquote>")
        body = description_to_rich_html(job.description, marked=True)
        parts.append(f"<details><summary>📄 Описание полностью</summary>{body}</details>")
    else:
        parts.append("<p><i>Описание не подтянулось — открой его кнопкой «Вакансия» ниже.</i></p>")

    return "".join(parts)


def job_to_html(job: Job) -> str:
    """Plain HTML fallback for when Telegram refuses the rich message."""
    title = html.escape(job.title or "")
    platform = html.escape(job.platform_name or "")
    company = html.escape(job.company or "")

    emoji = _TIERS.get(job.moderation or "", "")
    text = f"{emoji} {title} - {platform}\n" if emoji else f"{title} - {platform}\n"
    text += f"Company: <b>{company}</b>"

    if job.location:
        text += f" 📍 {html.escape(job.location)}"

    if date := _date(job):
        text += f" Date: <i>{html.escape(date)}</i>"

    if emoji:
        extra = (cv_line(job), gaps_line(job), conditions_line(job), warnings_line(job))
        why = [line for line in (blocker_line(job),) if line] + _why_lines(job, emoji, mark=False)
        why += [line for line in extra if line]
        if why:
            text += "\n" + "\n".join(why)

    for line in (repeat_line(job), *history_lines(job)):
        if line:
            text += f"\n{line}"

    if job.description:
        marked = highlight(truncate(job.description, PLAIN_DESCRIPTION_LIMIT), PLAIN_MARKS)
        description_text = "\n".join(marked.splitlines())
        text += f"\nDescription:\n<blockquote expandable>{description_text}</blockquote>"

    return text
