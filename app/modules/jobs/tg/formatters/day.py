"""The day's messages about the search: the review summary of the vacancies sent, and the day's
figures at the head of the 👀 message (distinct cards seen, how many runs, new, filtered out and why,
sent, the verdict).
"""

import html
from datetime import datetime
from typing import Any

from app.modules.jobs.container import Job
from app.modules.jobs.select import cv
from app.modules.jobs.tg.formatters.card import BLOCKERS_SHORT, WARNINGS
from app.modules.jobs.tg.formatters.stats import REASONS as FILTER_REASONS


def _summary_item(job: Job, rich: bool) -> str:
    """ "AI Engineer — Acme · Dou · Python, LLM · ⚠️ 1 · 📌" in one line."""
    stack = [*job.matched_stack, *job.matched_bonus]
    resume = cv.get(job.cv_track)
    bits = [
        html.escape(job.company) if job.company else None,
        html.escape(job.platform_name or "") or None,
        f"📎 {html.escape(resume.short)}" if resume else None,
        html.escape(", ".join(stack)) if stack else None,
        "⛔ " + html.escape(", ".join(BLOCKERS_SHORT[w] for w in job.warnings if w in BLOCKERS_SHORT))
        if any(w in BLOCKERS_SHORT for w in job.warnings)
        else None,
        "⚠️ " + html.escape(", ".join(WARNINGS[w] for w in job.warnings if w in WARNINGS))
        if any(w in WARNINGS for w in job.warnings)
        else None,
        "🔁" if job.similar_to else None,
        "📌 компания знакома" if job.company_history else None,
    ]
    title = html.escape(job.title or "Без названия")
    head = f"<b>{title}</b>" if rich else title
    return head + " — " + " · ".join(bit for bit in bits if bit)


def _summary_head(total: int, day: str | None, decided: int) -> str:
    if not total:
        return "👀 Частичных совпадений пока нет"
    when = f" за {day}" if day else ""
    done = f" (решено {decided})" if decided else ""
    return f"👀 Частичные совпадения{when} — {total}{done}"


def _marked(job: Job, mark: str | None, rich: bool) -> str:
    item = _summary_item(job, rich)
    return f"{mark} {item}" if mark else item


def review_summary_html(
    jobs: list[Job],
    first_number: int = 1,
    total: int | None = None,
    *,
    day: str | None = None,
    decided: int = 0,
    marks: list[str | None] | None = None,
) -> str:
    """The day's 👀 tier as one message (16.11.2026; a message per run before): partial matches
    never arrive one by one between the vacancies on target. A decided one shows its status mark;
    a button under the message opens any of them in full."""
    total = total if total is not None else len(jobs)
    marks = marks if marks is not None else [None for _ in jobs]
    # Numbered by hand, not <ol>: the numbers are the buttons', and a later part starts past 1.
    items = "".join(
        f"<p>{n}. {_marked(job, m, rich=True)}</p>"
        for n, (job, m) in enumerate(zip(jobs, marks, strict=True), first_number)
    )
    return f"<h3>{_summary_head(total, day, decided)}</h3>{items}"


def review_summary_plain(
    jobs: list[Job],
    first_number: int = 1,
    total: int | None = None,
    *,
    day: str | None = None,
    decided: int = 0,
    marks: list[str | None] | None = None,
) -> str:
    total = total if total is not None else len(jobs)
    marks = marks if marks is not None else [None for _ in jobs]
    lines = [
        f"{n}. {_marked(job, m, rich=False)}" for n, (job, m) in enumerate(zip(jobs, marks, strict=True), first_number)
    ]
    return f"<b>{_summary_head(total, day, decided)}</b>\n" + "\n".join(lines)


# --- the day's search figures, at the head of the 👀 message (26.11.2026) --------------------

_REASONS_SHOWN = 3


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


def _reasons(reasons: dict[str, int], limit: int | None = None) -> str:
    items = list(reasons.items())
    shown = items[:limit] if limit else items
    text = " · ".join(f"{FILTER_REASONS.get(reason, reason)} {count}" for reason, count in shown)
    rest = sum(count for _, count in items[len(shown) :])
    return text + (f" · другие {rest}" if rest else "")


def _verdict(stats: dict[str, Any]) -> list[str]:
    """Whether a quiet day is the market or the bot: what failed, what was skipped, or that all answered."""
    lines, broken = [], False
    runs, down = stats["runs"], stats["browser_down"]
    if down:
        broken = True
        lines.append(
            "❗ Браузер недоступен — сегодня поиск не шёл"
            if down >= runs
            else f"❗ Браузер был недоступен в {down} из {runs} прогонов"
        )
    if crashed := stats.get("crashed", 0):
        broken = True
        lines.append(f"❗ Прогон упал с ошибкой: {crashed} из {runs} — смотри логи бота")
    if runs and not down and not any(b["searches"] for b in stats["platforms"]) and not stats["skipped"]:
        broken = True
        lines.append("❗ Ни одна площадка сегодня не открылась")
    if stats["broken"]:
        broken = True
        lines.append(
            f"❗ <b>{html.escape(', '.join(stats['broken']))}</b>: страницы открылись, но без единой карточки — "
            "похоже, сломался парсер или блокируют"
        )
    failed = [f"{html.escape(b['platform'])} {b['failed']}" for b in stats["platforms"] if b["failed"]]
    if failed:
        lines.append("⚠️ Не открылись страницы: " + ", ".join(failed))
    if [b for b in stats["platforms"] if b["searches"] and b["failed"] >= b["searches"] and not b["cards"]]:
        broken = True  # a board that never loaded is not a quiet market either
    blocked = [f"{html.escape(b['platform'])} {b['blocked']}" for b in stats["platforms"] if b.get("blocked")]
    if blocked:
        # The board's bot check turned us away — the parser is fine, and it often lets us in next run.
        lines.append("🛡 Не пустила проверка Cloudflare: " + ", ".join(blocked) + " — парсер цел, это блок")
    if stats["skipped"]:
        names = html.escape(", ".join(stats["skipped"]))
        home = stats["home_down"]
        when = "весь день" if home >= runs else f"в {home} из {runs} прогонов"
        lines.append(f"🏠 ПК не отвечал {when} — пропущены: {names}. LinkedIn догонит до 7 дней, когда ПК вернётся")
    if not broken:
        rest = "Остальные площадки" if stats["skipped"] else "Площадки"
        quiet = " — под тебя пока ничего нового: это рынок, а не поломка" if not stats["surfaced_total"] else ""
        lines.append(f"✅ {rest} отвечают{quiet}")
    return lines


def _board_line(board: dict[str, Any]) -> str:
    name = html.escape(board["platform"])
    if not board["searches"]:
        return f"{name} — не искали (ПК)"
    cards = board["cards"]
    return (
        f"{name} — {cards} {_plural(cards, 'карточка', 'карточки', 'карточек')} · новых {board['new']} · "
        f"отсеяно {board['filtered_out']} · прислано {board['surfaced']}"
    )


def _day_parts(stats: dict[str, Any]) -> tuple[str, str, list[str], list[str]]:
    """(head, figures, verdict lines, detail lines) of the day's figures."""
    tiers = stats["by_tier"]
    stats = {**stats, "surfaced_total": sum(tiers.values())}
    runs = stats["runs"]
    when = f" · обновлено {stats['last_run']}" if stats.get("last_run") else ""
    day = datetime.fromisoformat(stats["day"]).strftime("%d.%m")
    cards = stats["cards"]  # distinct over the day's runs, not summed per run (03.12.2026)
    figures = (
        f"Уникальных карточек <b>{cards}</b> · "
        f"новых <b>{stats['new']}</b> · "
        f"отсеяно <b>{stats['filtered_out']}</b> · прислано <b>{stats['surfaced_total']}</b> "
        f"(🔥 {tiers['top'] + tiers['sent']} · 👀 {tiers['review']})"
    )
    if stats["reasons"]:
        figures += "\nОтсеяно: " + html.escape(_reasons(stats["reasons"], _REASONS_SHOWN))
    details = [_board_line(board) for board in stats["platforms"]]
    if stats["reasons"]:
        details.append("Все фильтры: " + html.escape(_reasons(stats["reasons"])))
    repeats = f" · повторов с других площадок {stats['repeats']}" if stats["repeats"] else ""
    views = stats.get("views", cards)
    seen = f" · всего просмотров карточек {views}" if views != cards else ""
    details.append(f"Прогонов {runs}{seen}{repeats}")
    head = f"📊 Поиск за {day} · {runs} {_plural(runs, 'прогон', 'прогона', 'прогонов')}{when}"
    return head, figures, _verdict(stats), details


def day_stats_html(stats: dict[str, Any]) -> str:
    head, figures, verdict, details = _day_parts(stats)
    return (
        f"<h3>{head}</h3><p>{figures.replace(chr(10), '<br>')}</p><p>{'<br>'.join(verdict)}</p>"
        f"<details><summary>📋 По площадкам и всем фильтрам</summary><p>{'<br>'.join(details)}</p></details>"
    )


def day_stats_plain(stats: dict[str, Any]) -> str:
    head, figures, verdict, details = _day_parts(stats)
    return (
        f"<b>{head}</b>\n{figures}\n"
        + "\n".join(verdict)
        + "\n<blockquote expandable>"
        + "\n".join(details)
        + "</blockquote>"
    )
