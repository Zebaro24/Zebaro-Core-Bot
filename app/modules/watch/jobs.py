"""The job search on the watch: the day at a glance and the funnel of a period, as plain dicts.

The day is the one the 👀 message in Telegram heads with its figures (collect/runs.py `day_stats`);
the period is the Jobs API's funnel (report/funnel.py) for one group. What waits for the owner is a
vacancy the bot sent him (🔥 or 👀) and he has not decided — found in the last WAITING_DAYS, as an
older one left alone is one he let go (the 👀 are a side list, 16.11.2026). Nothing here knows HTTP.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import and_

from app.modules.jobs import store
from app.modules.jobs.collect import runs
from app.modules.jobs.report.funnel import funnel
from app.modules.jobs.report.query import Filters, status_condition
from app.modules.jobs.store import J

WAITING_DAYS = 7
CHART_DAYS = 14
# An employer's answer on the chart: a reply, an interview, an offer (a refusal is not good news).
ANSWERS = ("reply", "interview", "offer")
HOT = ("top", "sent")
REVIEW = "review"
# "All time" for the funnel: before the first vacancy the bot stored.
EPOCH = datetime(2020, 1, 1)


async def waiting() -> dict[str, int]:
    """Sent to the owner and not decided yet: 🔥 (on target) and 👀 (partial matches)."""
    since = datetime.utcnow() - timedelta(days=WAITING_DAYS)
    undecided = and_(J.found_at >= since, status_condition("new"))
    return {
        "hot": await store.count(and_(undecided, store.in_(J.moderation, HOT))),
        "review": await store.count(and_(undecided, J.moderation == REVIEW)),
    }


def _down(stats: dict[str, Any]) -> str | None:
    """Why the search itself failed today, as a code the watch words: browser, crash, boards."""
    runs_count = stats["runs"]
    if stats["browser_down"] and stats["browser_down"] >= runs_count:
        return "browser"
    if stats.get("crashed"):
        return "crash"
    searched = any(b["searches"] for b in stats["platforms"])
    if runs_count and not stats["browser_down"] and not searched and not stats["skipped"]:
        return "boards"
    return None


async def today() -> dict[str, Any]:
    """The owner's day so far; `runs` 0 and zeros before its first recorded run."""
    stats = await runs.day_stats(runs.local_day())
    if not stats:
        return {"runs": 0, "last_run": None, "cards": 0, "new": 0, "filtered": 0, "hot": 0, "review": 0,
                "down": None, "broken": [], "skipped": []}  # fmt: skip
    tiers = stats["by_tier"]
    return {
        "runs": stats["runs"],
        "last_run": stats.get("last_run"),
        "cards": stats["cards"],
        "new": stats["new"],
        "filtered": stats["filtered_out"],
        "hot": tiers.get("top", 0) + tiers.get("sent", 0),
        "review": tiers.get(REVIEW, 0),
        "down": _down(stats),
        "broken": stats["broken"],
        "skipped": stats["skipped"],
    }


def _local_day(at: datetime) -> date:
    """The owner's day of a stored time (naive UTC, as the vacancies keep it)."""
    aware = at if at.tzinfo else at.replace(tzinfo=UTC)
    return aware.astimezone().date()  # the process's clock is the owner's (TZ)


async def chart() -> dict[str, list[int]]:
    """The last CHART_DAYS of the owner's days, oldest first, today last: 🔥 vacancies sent (by when
    found), applications made (when the status became applied), employers' answers (when they came)."""
    today_ = datetime.now().date()
    days = [today_ - timedelta(days=CHART_DAYS - 1 - i) for i in range(CHART_DAYS)]
    since = datetime.utcnow() - timedelta(days=CHART_DAYS + 1)

    def per_day(times: list[datetime | None]) -> list[int]:
        counts = dict.fromkeys(days, 0)
        for at in times:
            if at is not None and (d := _local_day(at)) in counts:
                counts[d] += 1
        return [counts[d] for d in days]

    hot = await store.values(J.found_at, and_(J.found_at >= since, store.in_(J.moderation, HOT)))
    applied = await store.values(J.status_updated_at, and_(J.status_updated_at >= since, J.user_status == "applied"))
    answers = await store.values(J.outcome_at, and_(J.outcome_at >= since, store.in_(J.outcome, ANSWERS)))
    return {"hot": per_day(hot), "applied": per_day(applied), "answers": per_day(answers)}


async def day() -> dict[str, Any]:
    return {"today": await today(), "waiting": await waiting(), "chart": await chart()}


async def stats(days: int) -> dict[str, Any]:
    """The funnel of the last `days` (0 — all time) by when a vacancy was found."""
    end = datetime.utcnow()
    start = end - timedelta(days=days) if days else EPOCH
    group = (await funnel(Filters(start=start, end=end), "none"))["groups"][0]
    reached = group["reached"]
    return {
        "days": days,
        "found": group["found"],
        "filtered": group["filtered_out"],
        "sent": group["surfaced"],
        "applied": reached["applied"],
        "replied": reached["replied"],
        "interview": reached["interview"],
        "offer": reached["offer"],
        "reply_rate": group["reply_rate"],
    }


async def glance() -> dict[str, Any]:
    """The widget's part: what waits, and whether today's search broke."""
    now = await today()
    return {**await waiting(), "alert": bool(now["down"] or now["broken"])}
