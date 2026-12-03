"""The weekly digest: who the companies are looking for, and how the owner's search went.

Two parts, each in its own module — market.py and mine.py; this one reads the period and puts
them together. The Jobs API returns all of it; Telegram (03.12.2026) shows one short message of
what came of the applications and what to do next (`me.week`, `market.missing_skills`, the
actionable insights) and a second one of plain counts over the developer vacancies found
(`market.demand`: roles, experience, English, format, technologies) — the bar charts and the
insights about the market before led to no action:

* market — the vacancies in his field found this period (not those built on another stack,
  not a non-developer role): what experience, English, work format and technologies they ask
  for, what they pay, how many apply, what keeps him out — and how that moved since last week;
* me — his decisions this period (counted by the moment he pressed the button, not when the
  vacancy was found, or late answers fall out of every week): the funnel from found to
  applied, the answers and their trend, conversion per site, tier and search, what he lacks;
  and per CV (13.11.2026) — how many of each the market brought, how often he applies with it,
  and what came of the applications it went with, against the single CV of before.

Both end in insights: the few conclusions worth acting on, picked by rules over the numbers
(`market_insights`, `my_insights`). They are data — a kind and its figures; the formatter
words them. Every share is computed here; a figure with too little behind it is None and is
not shown — with ~100 decisions a week, a percentage over four answers is noise.
"""

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_

from app.core.config import settings
from app.modules.jobs import store
from app.modules.jobs.collect import runs
from app.modules.jobs.report.market import demand, market_insights, market_stats
from app.modules.jobs.report.mine import DECISIONS, cv_stats, my_insights, my_stats, week_results
from app.modules.jobs.store import J

logger = logging.getLogger("job_searcher.digest")
AWAITING = ("top", "sent")  # the tiers whose vacancies wait for an answer

# Searches are compared over four weeks: one week gives a search 1-5 answers.
SEARCH_WINDOW_DAYS = 28


async def _find(query: ColumnElement[bool], strict: bool = False, description: bool = False) -> list[dict[str, Any]]:
    try:
        return await store.find(query, description=description)
    except Exception as e:
        if strict:
            raise
        logger.warning("DB unavailable for the digest: %s", e)
        return []


async def get_digest(days: int = 7, *, strict: bool = False) -> dict[str, Any]:
    """The digest for `days`. Telegram gets zeros when the DB is down; `strict` (the Jobs API)
    gets the error instead, so a dead database is never read as an empty week."""
    now = datetime.utcnow()
    since, before = now - timedelta(days=days), now - timedelta(days=2 * days)
    # With the texts: the technologies the market asks for are read from them (`demand`).
    found_both = await _find(and_(J.found_at >= before, store.ne(J.user_status, "duplicate")), strict, True)
    found = [doc for doc in found_both if doc["found_at"] >= since]
    found_prev = [doc for doc in found_both if doc["found_at"] < since]
    decided = await _find(and_(J.status_updated_at >= before, store.in_(J.user_status, DECISIONS)), strict)
    window_start = now - timedelta(days=max(days, SEARCH_WINDOW_DAYS))
    window = await _find(and_(J.status_updated_at >= window_start, store.in_(J.user_status, DECISIONS)), strict)
    # 👀 are a side list, looked through and answered only when one catches the eye (16.11.2026):
    # one left alone is not a vacancy waiting for an answer.
    pending = await _find(
        and_(store.in_(J.moderation, AWAITING), J.user_status == "pending", J.found_at >= since), strict
    )
    # Every application ever: what each CV brought, the single one of before included.
    applied_all = await _find(J.user_status == "applied", strict)
    this_week = [doc for doc in decided if doc["status_updated_at"] >= since]
    last_week = [doc for doc in decided if doc["status_updated_at"] < since]
    market = market_stats(found, found_prev)
    market["demand"] = demand(found, found_prev)
    from app.modules.jobs.collect.urls import urls

    me = my_stats(this_week, last_week, window, pending, now, found, current_searches=set(urls))
    me["by_cv"] = cv_stats(applied_all, window, found)
    me["week"] = week_results(applied_all, since, now, window_start, settings.no_response_days)
    # The boards as the runs saw them (26.11.2026); before the first recorded day, the old guess.
    sources = await runs.period_sources(since, now, found)
    return {
        "period_days": days,
        "since": since,
        "until": now,
        "market": market,
        "me": me,
        "market_insights": market_insights(market),
        "my_insights": my_insights(me, market),
        "silent_sources": sources["broken"] if sources else _silent(found),
        "sources": sources,
    }


def _silent(found: list[dict[str, Any]]) -> list[str]:
    """Platforms that are searched but brought nothing — a broken selector or a block. The guess
    for a period with no recorded runs: a board skipped for the home PC looks the same here.

    With nothing found at all (an empty period, or the DB down) every source would be
    reported as silent, which says nothing.
    """
    from app.modules.jobs.collect.parser import platform_names

    if not found:
        return []
    seen = {doc.get("platform_name") for doc in found}
    return sorted(name for name in platform_names() if name not in seen)
