"""The weekly digest in Telegram (03.12.2026), two messages:

* the week — what came of the applications, and what to do next week;
* the market — plain counts in tables: who the developer vacancies of his searches look for,
  with what experience, English, format and technologies (and whether his CV has them).

The bar charts and the insights in words that were here led to no action; the daily message
already says how the boards are doing.

modules/jobs/report/digest.py computes everything (the Jobs API returns all of it); here the few
lines are picked and worded. A "to do" line appears only when it has something to say.
"""

import html
from datetime import datetime
from typing import Any

from app.modules.jobs.select import cv

# Why the filter did not send a vacancy. Old reasons stay: the API reports stored documents.
REASONS = {
    "senior": "senior в названии/тексте",
    "experience": "просят от 4 лет",
    "english": "английский выше B2",
    "lead": "lead / head / architect",
    "intern": "стажировка / trainee",
    "junior": "junior (старое правило)",
    "not a developer role": "не разработка",
    "other stack": "другой основной стек",
    "off track": "data / ML / DevOps — не под резюме",
    "office": "офис или гибрид",
    "country": "не берут из-за границы",
    "company": "ФОП / школа",
    "military": "воинская часть",
    "location": "другой континент",
    "stale": "висит больше двух месяцев",
    "no stack match": "стек не совпал (старое правило)",
    "no python": "нет Python",
    "frontend": "фронтенд без Python",
    "muted company": "компания в 🔕",
}
# Why he could not apply to a vacancy the filter promised: the filter's weak spot.
MISMATCH_REASONS = {
    "experience": "опыт",
    "location": "офис / страна",
    "english": "английский",
    "stack": "стек",
    "site": "сайт не пустил",
    "other": "другое",
}


def _pct(value: float | None) -> str:
    return f"{value:.0%}" if value is not None else "—"


def _period(digest: dict[str, Any]) -> str:
    since, until = digest.get("since"), digest.get("until")
    if isinstance(since, datetime) and isinstance(until, datetime):
        return f"{since:%d.%m} — {until:%d.%m}"
    return f"за {digest['period_days']} дней"


def _before(digest: dict[str, Any]) -> str:
    return "неделей раньше" if digest.get("period_days") == 7 else "периодом раньше"


def _cv_name(key: str) -> str:
    resume = cv.get(key)
    return resume.short if resume else key


def _ref(item: dict[str, Any], rich: bool) -> str:
    name = html.escape(item.get("company") or item.get("title") or "?")
    link = item.get("link")
    return f'<a href="{html.escape(link, quote=True)}">{name}</a>' if rich and link else name


def _refs(items: list[dict[str, Any]], total: int, rich: bool) -> str:
    more = f" +{total - len(items)}" if total > len(items) else ""
    return ", ".join(_ref(item, rich) for item in items) + more


def _results(digest: dict[str, Any]) -> list[str]:
    """The week: applications sent, the answers that came, and the last four weeks in one line."""
    me = digest["me"]
    week = me.get("week") or {}
    applied, before = me["decisions"]["applied"], me["prev"]["applied"]
    lines = [f"✅ Откликов <b>{applied}</b>" + (f" · {_before(digest)} {before}" if before or applied else "")]
    if answers := week.get("answers"):
        split = " · ".join(
            part
            for part in (
                f"🎉 оффер {week['offers']}" if week.get("offers") else "",
                f"👍 {week['positive']}" if week.get("positive") else "",
                f"🗓 интервью {week['interviews']}" if week.get("interviews") else "",
                f"❌ {week['rejected']}" if week.get("rejected") else "",
            )
            if part
        )
        late = f", из них на старые отклики {week['late']}" if week.get("late") else ""
        lines.append(f"📨 Ответов <b>{answers}</b> ({split}){late}")
    else:
        lines.append("📨 Ответов за неделю нет")
    if week.get("closed_silent"):
        lines[-1] += f" · 🔇 закрыто без ответа {week['closed_silent']}"
    if outcomes := me.get("outcomes"):
        steps = " · ".join(
            part
            for part in (
                f"👍 {outcomes['replied']}",
                f"🗓 {outcomes['interview']}" if outcomes["interview"] else "",
                f"🎉 {outcomes['offer']}" if outcomes["offer"] else "",
                f"❌ {outcomes['rejected']}" if outcomes["rejected"] else "",
            )
            if part
        )
        wait = week.get("reply_days_median")
        when = f" · отвечают обычно через {wait:.0f} дн" if wait is not None else ""
        lines.append(f"📊 За 4 недели: {outcomes['applied']} откликов → {steps}{when}")
    return lines


def _to_do(digest: dict[str, Any], rich: bool) -> list[str]:
    """What to do next week; each line only when there is something to do."""
    me = digest["me"]
    week = me.get("week") or {}
    lines = []
    if interviewing := week.get("interviewing"):
        lines.append("🗓 Идут интервью: " + _refs(interviewing, len(interviewing), rich))
    follow = week.get("follow_up") or {}
    if follow.get("count"):
        lines.append(
            f"📬 Без ответа больше недели — напомнить о себе: <b>{follow['count']}</b> · "
            + _refs(follow["items"], follow["count"], rich)
        )
    if old := (me.get("pending") or {}).get("old"):
        lines.append(f"⏳ 🔥 ждут решения дольше 3 дней: <b>{old}</b> — разбери, их могут закрыть")
    if dead := me.get("dead_searches"):
        lines.append("🗑 Поиски без единого отклика за 4 недели — убрать: " + html.escape(", ".join(dead[:3])))
    misses = me.get("filter_misses")
    if misses and misses["mismatch"] >= 2:
        reasons: dict[str, int] = misses.get("reasons") or {}
        top = max(reasons.items(), key=lambda item: item[1])[0] if reasons else ""
        reason = MISMATCH_REASONS.get(top, "")
        why = f", чаще всего — {reason}" if reason else ""
        lines.append(f"🔧 Фильтр прислал 🔥, куда ты не прошёл: {misses['mismatch']} из {misses['promised']}{why}")
    gap = next((item for item in digest.get("my_insights") or [] if item.get("kind") == "cv_gap"), None)
    if gap:
        lines.append(
            f"📎 На CV {html.escape(_cv_name(gap['worst']))} отвечают реже — {_pct(gap['worst_rate'])} из "
            f"{gap['worst_n']}, у {html.escape(_cv_name(gap['best']))} {_pct(gap['best_rate'])}: править его первым"
        )
    return lines


def _skills(digest: dict[str, Any]) -> str | None:
    market = digest.get("market") or {}
    missing = market.get("missing_skills") or []
    if not missing:
        return None
    names = " · ".join(
        f"{html.escape(item['name'])} <b>{item['count']}</b>" + (f" +{item['plus']}" if item["plus"] else "")
        for item in missing
    )
    return f"🧩 Доучить — просят, а в CV нет (из {market['surfaced']} подходящих, +N — «будет плюсом»): {names}"


def _details(digest: dict[str, Any]) -> list[str]:
    """Behind the fold: the figures the "to do" lines come from."""
    me, lines = digest["me"], []
    if outcomes := me.get("outcomes"):
        boards = " · ".join(
            f"{html.escape(row['platform'])} {row['replied']}/{row['applied']}" for row in outcomes["by_platform"]
        )
        lines.append(f"Ответили по площадкам · 4 недели: {boards}")
    if sent := (me.get("by_cv") or {}).get("sent"):
        rows = " · ".join(
            f"{html.escape(_cv_name(row['cv']))} {row['replied']}/{row['applied']}"
            + (f" 🗓{row['interview']}" if row["interview"] else "")
            for row in sent
        )
        lines.append(f"По резюме · всё время: {rows}")
    if searches := me.get("searches"):
        best = " · ".join(f"{html.escape(s['label'])} {_pct(s['rate'])} из {s['n']}" for s in searches["best"])
        worst = " · ".join(f"{html.escape(s['label'])} {_pct(s['rate'])} из {s['n']}" for s in searches["worst"])
        lines.append(
            "Поиски · 4 недели: "
            + " · ".join(p for p in (f"👍 {best}" if best else "", f"👎 {worst}" if worst else "") if p)
        )
    if salary := (digest.get("market") or {}).get("salary"):
        lines.append(
            f"💰 Зарплаты в твоей области: медиана ${salary['median']}, "
            f"половина ${salary['low']}–{salary['high']} (по {salary['n']} с вилкой)"
        )
    return lines


def _parts(digest: dict[str, Any], rich: bool) -> tuple[str, list[str], list[str], str | None, list[str]]:
    head = f"📅 Неделя {_period(digest)}" if digest.get("period_days") == 7 else f"📅 {_period(digest)}"
    to_do = _to_do(digest, rich) or ["✅ Делать ничего не нужно — всё разобрано"]
    return head, _results(digest), to_do, _skills(digest), _details(digest)


def format_week_rich(digest: dict[str, Any]) -> str:
    head, results, to_do, skills, details = _parts(digest, rich=True)
    text = f"<h3>{head}</h3><p>{'<br>'.join(results)}</p><h4>✋ Сделать</h4><p>{'<br>'.join(to_do)}</p>"
    if skills:
        text += f"<p>{skills}</p>"
    if details:
        text += f"<details><summary>📋 Подробнее</summary><p>{'<br>'.join(details)}</p></details>"
    return text


def format_digest_plain(digest: dict[str, Any]) -> str:
    """The same lines as Telegram HTML, for when it refuses the rich message."""
    head, results, to_do, skills, details = _parts(digest, rich=False)
    text = f"<b>{head}</b>\n" + "\n".join(results) + "\n\n<b>✋ Сделать</b>\n" + "\n".join(to_do)
    if skills:
        text += f"\n\n{skills}"
    if details:
        text += "\n<blockquote expandable>" + "\n".join(details) + "</blockquote>"
    return text


# --- the market: counts in tables --------------------------------------------------------------

_TABLE = "<table bordered striped compact>"
# The owner's commercial experience is 2 years (03.12.2026); the filter still lets 3 through
# (rules.MAX_YEARS) — what he applies to, not what he has.
_YEARS = {"≤1": "≤1", "2": "2 · ты", "3": "3", "4": "4", "5+": "5+", "?": "не указ."}
_ENGLISH = {"≤B1": "до B1 · ты", "B2": "B2", "C1+": "C1+", "?": "не указ."}
_FORMATS = {
    "remote": "удалённо", "hybrid": "гибрид", "office_or_remote": "офис/удал.", "office": "офис", "?": "не указ.",
}  # fmt: skip


def _share(count: int, total: int) -> str:
    return f"{count / total:.0%}" if total else "—"


def _across(counts: dict[str, int], labels: dict[str, str], total: int) -> str:
    """One row of buckets across: the label, the count, its share. Empty buckets are left out."""
    cells = [(labels.get(key, key), count) for key, count in counts.items() if count]
    heads = "".join(f"<th>{html.escape(label)}</th>" for label, _ in cells)
    numbers = "".join(f'<td align="center"><b>{count}</b></td>' for _, count in cells)
    shares = "".join(f'<td align="center">{_share(count, total)}</td>' for _, count in cells)
    return f"{_TABLE}<tr>{heads}</tr><tr>{numbers}</tr><tr>{shares}</tr></table>"


def _down(rows: list[tuple[str, int, str | None]], heads: tuple[str, ...], total: int) -> str:
    """Rows down: the name, the count, its share — and a mark, when the rows have one."""
    marked = any(mark is not None for _, _, mark in rows)
    head = "".join(f"<th>{title}</th>" for title in (*heads[:2], "%", *heads[2:3])[: 4 if marked else 3])
    body = "".join(
        f'<tr><td>{html.escape(name)}</td><td align="right"><b>{count}</b></td>'
        f'<td align="right">{_share(count, total)}</td>'
        + (f'<td align="center">{mark}</td>' if marked else "")
        + "</tr>"
        for name, count, mark in rows
    )
    return f"{_TABLE}<tr>{head}</tr>{body}</table>"


def _market_head(digest: dict[str, Any]) -> tuple[str, str]:
    demand = digest["market"]["demand"]
    total, prev = demand["total"], demand.get("total_prev")
    trend = f" ({_before(digest)} {prev})" if prev is not None else ""
    head = f"🌍 Рынок · {_period(digest)}"
    line = (
        f"Вакансий разработчиков по твоим поискам: <b>{total}</b>{trend} · "
        f"подходят тебе <b>{demand['fit']}</b> ({_share(demand['fit'], total)})"
    )
    return head, line


def _money(digest: dict[str, Any]) -> list[str]:
    market, lines = digest["market"], []
    if salary := market.get("salary"):
        lines.append(
            f"💰 Зарплата в твоей области: медиана <b>${salary['median']}</b>, "
            f"половина ${salary['low']}–{salary['high']} (по {salary['n']} с вилкой)"
        )
    if applicants := market.get("applicants"):
        lines.append(f"👥 Откликов на вакансию (Djinni): медиана {applicants['median']}, максимум {applicants['max']}")
    return lines


def format_market_rich(digest: dict[str, Any]) -> str | None:
    """None when no vacancy was found: an empty table says nothing."""
    demand = (digest.get("market") or {}).get("demand")
    if not demand or not demand["total"]:
        return None
    total = demand["total"]
    head, line = _market_head(digest)
    roles: list[tuple[str, int, str | None]] = [(name, count, None) for name, count in demand["roles"].items()]
    tech: list[tuple[str, int, str | None]] = [
        (item["name"], item["count"], "✅" if item["in_cv"] else "❌") for item in demand["tech"]
    ]
    parts = [
        f"<h3>{head}</h3><p>{line}</p>",
        "<h4>👔 Кого ищут</h4>" + _down(roles, ("Роль", "Вакансий"), total),
        "<h4>🎓 Опыт, лет</h4>" + _across(demand["years"], _YEARS, total),
        "<h4>🗣 Английский</h4>" + _across(demand["english"], _ENGLISH, total),
        "<h4>📍 Формат</h4>" + _across(demand["work_format"], _FORMATS, total),
    ]
    if tech:
        parts.append("<h4>🧰 Требуют (не «будет плюсом»)</h4>" + _down(tech, ("Технология", "Вакансий", "В CV"), total))
    if money := _money(digest):
        parts.append(f"<p>{'<br>'.join(money)}</p>")
    return "".join(parts)


def _plain_counts(title: str, counts: dict[str, int], labels: dict[str, str], total: int) -> str:
    cells = " · ".join(f"{html.escape(labels.get(k, k))} {n} ({_share(n, total)})" for k, n in counts.items() if n)
    return f"{title}: {cells}"


def format_market_plain(digest: dict[str, Any]) -> str | None:
    demand = (digest.get("market") or {}).get("demand")
    if not demand or not demand["total"]:
        return None
    total = demand["total"]
    head, line = _market_head(digest)
    tech = " · ".join(f"{html.escape(t['name'])} {t['count']}{'' if t['in_cv'] else ' ❌'}" for t in demand["tech"])
    lines = [
        f"<b>{head}</b>",
        line,
        _plain_counts("👔 Кого ищут", demand["roles"], {}, total),
        _plain_counts("🎓 Опыт, лет", demand["years"], _YEARS, total),
        _plain_counts("🗣 Английский", demand["english"], _ENGLISH, total),
        _plain_counts("📍 Формат", demand["work_format"], _FORMATS, total),
        *([f"🧰 Требуют: {tech}"] if tech else []),
        *_money(digest),
    ]
    return "\n".join(lines)
