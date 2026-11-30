from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.core.config import settings
from app.modules.jobs.select import cv


class JobActionCallback(CallbackData, prefix="job"):
    # "apply" | "mismatch" / "reject" (with a reason: the answer; without: open the reasons) |
    # "back" (the reasons → the main buttons) | "block" (old messages: "the site will not let me") |
    # "outcome" (after applying: what came of it, the reason field) | "open" (a vacancy of the 👀
    # summary as its own message) | "undo" (take a change back; the reason field is the event id) |
    # "letter" (the cover letter of the vacancy's CV, as a message of its own) | "cv" (after
    # applying: the CV it went with, the reason field) | "hide" (delete the letter's message) |
    # "notes" / "notes_back" (the AI's changes: show / hide the undo choice) | "undo_note" (take
    # one of them back; the reason field is the event id)
    action: str
    job_id: str
    reason: str = ""


class LegacyJobCallback(CallbackData, prefix="job"):
    """Buttons of messages sent before the reasons (06.10.2026): "job:apply|reject|block:<id>".

    The reason field made the new class expect three parts, and aiogram's filter silently
    drops data with two — every vacancy already in the chat would have stopped answering.
    """

    action: str
    job_id: str


# Two different "no"s (06.10.2026): "I do not meet the requirements" is the filter's mistake —
# it tunes the parsers; "not interested" is taste — it tunes the scoring. The reason is one tap
# more, in the same message.
MISMATCH_REASONS = (
    ("experience", "🎓 Опыт / уровень"),
    ("location", "📍 Офис / страна"),
    ("english", "🗣 Английский"),
    ("stack", "🧰 Не знаю стек"),
    # The site refused the application (Djinni checks the profile): the group stays open and a
    # copy from another site is still sent.
    ("site", "⛔ Сайт не пускает"),
    ("other", "🤷 Другое"),
)
REJECT_REASONS = (
    ("role", "🎯 Не та роль"),
    ("stack", "🧰 Не тот стек"),
    ("domain", "🏭 Домен / компания"),
    ("conditions", "💸 Условия"),
    ("position_closed", "🚪 Уже закрыта"),
    ("other", "🤷 Просто нет"),
    # The company is never sent again (modules/jobs/select/dedup.py, "muted").
    ("muted", "🔕 Компанию не присылать"),
)
REASON_TEXTS = {
    "mismatch": dict(MISMATCH_REASONS),
    "reject": dict(REJECT_REASONS),
}
# What came of an application (22.10.2026): the digest counts how far each site and stack gets.
OUTCOMES = (
    ("reply", "📨 Ответили"),
    ("interview", "🗓 Интервью"),
    ("offer", "🎉 Оффер"),
    ("rejected", "❌ Отказ"),
)
OUTCOME_TEXTS = dict(OUTCOMES)


def get_job_link_kb(link: str) -> InlineKeyboardMarkup:
    # Резервный вариант на случай, если save_jobs_to_db() не вернул job_id (БД недоступна) —
    # без него в сообщении вообще не было бы способа дойти до вакансии.
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔗 Вакансия", url=link, style="primary")]])


def _link(job_id: str) -> str:
    return f"{settings.webhook_url}/jobs/r/{job_id}"


def _link_rows(job_id: str, copies: list[dict] | None) -> list[list[InlineKeyboardButton]]:
    links = [InlineKeyboardButton(text="🔗 Вакансия", url=_link(job_id), style="primary")]
    links += [
        InlineKeyboardButton(text=f"🔗 {copy['platform']}", url=_link(copy["id"]))
        for copy in (copies or [])
        if copy.get("id") and copy.get("platform")
    ]
    return [links[i : i + 3] for i in range(0, len(links), 3)]


def _button(text: str, action: str, job_id: str, reason: str = "", style: str | None = None) -> InlineKeyboardButton:
    data = JobActionCallback(action=action, job_id=job_id, reason=reason).pack()
    return InlineKeyboardButton(text=text, callback_data=data, style=style)


def get_job_action_kb(job_id: str, copies: list[dict] | None = None) -> InlineKeyboardMarkup:
    """The vacancy link, the same vacancy on other sites, and the owner's answer."""
    rows = _link_rows(job_id, copies)
    rows.append([_button("✅ Откликнулся", "apply", job_id, style="success"), _button("✉️ Письмо", "letter", job_id)])
    rows.append(
        [
            _button("🚫 Не прохожу", "mismatch", job_id, style="danger"),
            _button("👎 Не интересно", "reject", job_id),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_job_reason_kb(job_id: str, action: str, copies: list[dict] | None = None) -> InlineKeyboardMarkup:
    """The reasons for one "no", two per row, under the same links."""
    reasons = MISMATCH_REASONS if action == "mismatch" else REJECT_REASONS
    buttons = [_button(text, action, job_id, reason) for reason, text in reasons]
    rows = _link_rows(job_id, copies) + [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    rows.append([_button("↩️ Назад", "back", job_id)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _cv_row(job_id: str, cv_sent: str | None) -> list[InlineKeyboardButton]:
    """The CV the application went with, marked; another one pressed when it was not the routed one.
    The single CV of the old applications is not offered: it is out of use."""
    return [
        _button(f"• 📎 {cv.CVS[key].short}" if key == cv_sent else f"📎 {cv.CVS[key].short}", "cv", job_id, key)
        for key in cv.TRACKS
    ]


def get_job_outcome_kb(
    job_id: str, copies: list[dict] | None = None, current: str | None = None, cv_sent: str | None = None
) -> InlineKeyboardMarkup:
    """After "applied": the link stays, what came of it — pressed again as it moves on — and the CV
    it went with."""
    buttons = [
        _button(f"• {text}" if outcome == current else text, "outcome", job_id, outcome) for outcome, text in OUTCOMES
    ]
    rows = _link_rows(job_id, copies) + [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    if cv_sent != cv.UNIVERSAL:
        rows.append(_cv_row(job_id, cv_sent))
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_letter_kb(job_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_button("🗑 Убрать", "hide", job_id)]])


# A public status after "applied" → the outcome button marked on it.
_APPLIED_FAMILY: dict[str, str | None] = {
    "applied": None, "replied": "reply", "interview": "interview", "offer": "offer", "rejected_by_employer": "rejected",
}  # fmt: skip


def get_job_status_kb(
    job_id: str, status: str, copies: list[dict] | None = None, cv_sent: str | None = None
) -> InlineKeyboardMarkup | None:
    """The buttons a vacancy's message has at a public status — as if it had been pressed there."""
    if status == "new":
        return get_job_action_kb(job_id, copies)
    if status in _APPLIED_FAMILY:
        return get_job_outcome_kb(job_id, copies, current=_APPLIED_FAMILY[status], cv_sent=cv_sent)
    return None


def get_job_undo_kb(job_id: str, event_id: str, with_link: bool = False) -> InlineKeyboardMarkup:
    """Under a change note: take it back. Without the vacancy's message to reply to, its link too."""
    rows = [[_button("↩️ Отменить", "undo", job_id, event_id)]]
    if with_link:
        rows.append([InlineKeyboardButton(text="🔗 Вакансия", url=_link(job_id), style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


NOTES_BUTTON_TITLE = 22
# The AI notes' buttons have no vacancy of their own: the message's state is found by its id.
NOTES_JOB = "-"


def get_notes_kb(open_entries: int) -> InlineKeyboardMarkup | None:
    """Under the AI's changes: one button that asks which one to take back."""
    if not open_entries:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[_button("↩️ Отменить…", "notes", NOTES_JOB)]])


def get_notes_pick_kb(entries: list[tuple[int, str, str, str]]) -> InlineKeyboardMarkup:
    """Which change to undo: (number, company or title, vacancy id, event id), then "back"."""
    buttons = []
    for number, name, job_id, event_id in entries:
        short = name if len(name) <= NOTES_BUTTON_TITLE else name[: NOTES_BUTTON_TITLE - 1] + "…"
        buttons.append(_button(f"↩️ {number}. {short}", "undo_note", job_id, event_id))
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    rows.append([_button("✖️ Назад", "notes_back", NOTES_JOB)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


SUMMARY_BUTTON_TITLE = 22


def get_job_summary_kb(entries: list[tuple[int, str, str]]) -> InlineKeyboardMarkup:
    """One button per vacancy of the 👀 summary: (number, title, id) → the vacancy in full."""
    buttons = []
    for number, title, job_id in entries:
        short = title if len(title) <= SUMMARY_BUTTON_TITLE else title[: SUMMARY_BUTTON_TITLE - 1] + "…"
        buttons.append(_button(f"{number}. {short}", "open", job_id))
    return InlineKeyboardMarkup(inline_keyboard=[buttons[i : i + 2] for i in range(0, len(buttons), 2)])
