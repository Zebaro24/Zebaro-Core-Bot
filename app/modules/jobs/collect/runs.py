"""The search runs of a day, counted per board (26.11.2026).

A vacancy row says what was found and kept; it cannot say a board was opened and showed nothing,
or was not opened at all because the home PC was off. The owner could not tell a quiet market from
a broken parser ("no vacancies all day — is something broken?"), and the weekly review called
boards silent that were only skipped. So every run adds its figures to the day's kv row
`job_day:<YYYY-MM-DD>` (the owner's clock):

* `runs`, `browser_down` (Playwright was not there), `home_down` (the PC did not answer),
  `crashed` (the run stopped on an error);
* per board: `searches` opened, `cards` on their list pages (known ones included), `failed`
  pages, `blocked` pages (a bot check stayed in place of the list — the board turned us away, the
  parser is fine; 08.12.2026), `skipped` searches (the home PC did not answer);
* `seen`: per board, the ids of the cards on its list pages (03.12.2026). An hourly run sees mostly
  the same cards again, so the summed `cards` read 863 on a day of 200 distinct ones: the day's
  figure is the count of distinct ids, and `cards` stays as the total of views. Days recorded
  before keep the sum (no `seen`).

`day_stats` puts that next to the day's stored vacancies (new, filtered out and why, surfaced) for
the day's Telegram message; `period_sources` sums it for the digest. Both are None when nothing was
recorded — before this release, or with the DB down — so a missing count is never read as zero.
"""

import logging
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import and_

from app.core import sql
from app.modules.jobs import store

logger = logging.getLogger("job_searcher.runs")

KEY = "job_day:{}"
COUNTS = ("searches", "cards", "failed", "blocked", "skipped")
SURFACED = ("top", "sent", "review")
REJECTED = "rejected_by_filter"
DUPLICATE = "duplicate"


def new_counts() -> dict[str, int]:
    return dict.fromkeys(COUNTS, 0)


def local_day(now: datetime | None = None) -> str:
    return (now or datetime.now()).date().isoformat()  # the process's clock is the owner's (TZ)


def utc_bounds(day: str) -> tuple[datetime, datetime]:
    """The owner's day as naive UTC, the way `found_at` is stored."""
    start = datetime.combine(date.fromisoformat(day), time()).astimezone()  # local midnight
    end = start + timedelta(days=1)
    return start.astimezone(UTC).replace(tzinfo=None), end.astimezone(UTC).replace(tzinfo=None)


async def record_run(
    counts: dict[str, dict[str, int]],
    *,
    browser_down: bool,
    home_down: bool,
    crashed: bool = False,
    seen: dict[str, set[str]] | None = None,
    now: datetime | None = None,
) -> None:
    """Add one run to its day. Runs never overlap (job_notification's lock), so read-then-write is safe."""
    now = now or datetime.now()
    key = KEY.format(local_day(now))
    try:
        day = await sql.kv_get(key) or {}
        platforms: dict[str, dict[str, int]] = {name: dict(c) for name, c in (day.get("platforms") or {}).items()}
        for name, run in counts.items():
            total = platforms.setdefault(name, new_counts())
            for field in COUNTS:
                total[field] = total.get(field, 0) + run.get(field, 0)
        ids = {name: set(found) for name, found in (day.get("seen") or {}).items()}
        for name, found in (seen or {}).items():
            ids.setdefault(name, set()).update(found)
        # Ids are kept from a day's first run only: a day already counted without them (a deploy
        # mid-day) would read its later runs' few distinct cards as the whole day's.
        counted = "seen" in day or (seen is not None and not day.get("runs"))
        known = {"seen": {name: sorted(found) for name, found in ids.items()}} if counted else {}
        await sql.kv_merge(
            key,
            {
                **known,
                "runs": int(day.get("runs") or 0) + 1,
                "browser_down": int(day.get("browser_down") or 0) + browser_down,
                "home_down": int(day.get("home_down") or 0) + home_down,
                "crashed": int(day.get("crashed") or 0) + crashed,
                "last_run": now.strftime("%H:%M"),
                "platforms": platforms,
            },
        )
    except Exception as e:  # a lost count is a gap in the day's figures, never a failed run
        logger.warning("Run figures not recorded: %s", e)


def _board(name: str, run: dict[str, int], seen: set[str] | None, docs: list[dict[str, Any]]) -> dict[str, Any]:
    kept = [doc for doc in docs if doc.get("user_status") != DUPLICATE]
    counts = {field: int(run.get(field, 0)) for field in COUNTS}
    return {
        "platform": name,
        **counts,
        # Distinct cards; a day recorded before `seen` has only the views.
        "cards": len(seen) if seen is not None else counts["cards"],
        "views": counts["cards"],
        "new": len(kept),
        "repeats": len(docs) - len(kept),
        "filtered_out": sum(doc.get("moderation") == REJECTED for doc in kept),
        "surfaced": sum(doc.get("moderation") in SURFACED for doc in kept),
    }


def _summarise(
    platforms: dict[str, dict[str, int]], seen: dict[str, set[str]] | None, docs: list[dict[str, Any]]
) -> dict[str, Any]:
    by_platform: dict[str, list[dict[str, Any]]] = {}
    for doc in docs:
        by_platform.setdefault(doc.get("platform_name") or "?", []).append(doc)
    names = sorted(set(platforms) | set(by_platform), key=lambda n: -int((platforms.get(n) or {}).get("cards", 0)))
    boards = [
        _board(
            name, platforms.get(name) or {}, None if seen is None else seen.get(name, set()), by_platform.get(name, [])
        )
        for name in names
    ]
    kept = [doc for doc in docs if doc.get("user_status") != DUPLICATE]
    tiers = Counter(doc.get("moderation") for doc in kept)
    reasons = Counter(doc.get("filter_reason") or "?" for doc in kept if doc.get("moderation") == REJECTED)
    return {
        "platforms": boards,
        "cards": sum(board["cards"] for board in boards),
        "views": sum(board["views"] for board in boards),
        "new": len(kept),
        "repeats": len(docs) - len(kept),
        "filtered_out": tiers.get(REJECTED, 0),
        "reasons": dict(reasons.most_common()),
        "by_tier": {tier: tiers.get(tier, 0) for tier in SURFACED},
        # Pages loaded, and not one card on any: a broken selector. A board whose every page failed
        # to load or stayed behind a bot check is not this — it shows as `failed` / `blocked`.
        "broken": [b["platform"] for b in boards if b["searches"] > b["failed"] + b["blocked"] and not b["views"]],
        "blocked": [b["platform"] for b in boards if b["blocked"]],
        # Not opened at all this period: every search of it waited for the home PC.
        "not_searched": [b["platform"] for b in boards if b["skipped"] and not b["searches"]],
        "skipped": [b["platform"] for b in boards if b["skipped"]],
    }


def _seen(day: dict[str, Any]) -> dict[str, set[str]] | None:
    seen = day.get("seen")
    return None if seen is None else {name: set(ids) for name, ids in seen.items()}


async def day_stats(day: str) -> dict[str, Any] | None:
    """The day's runs and vacancies; None before the day's first recorded run or with the DB down."""
    try:
        recorded = await sql.kv_get(KEY.format(day))
        if not recorded:
            return None
        start, end = utc_bounds(day)
        docs = await store.find(and_(store.J.found_at >= start, store.J.found_at < end), description=False)
    except Exception as e:
        logger.warning("Day figures unavailable: %s", e)
        return None
    return {
        "day": day,
        "runs": int(recorded.get("runs") or 0),
        "last_run": recorded.get("last_run"),
        "browser_down": int(recorded.get("browser_down") or 0),
        "home_down": int(recorded.get("home_down") or 0),
        "crashed": int(recorded.get("crashed") or 0),
        **_summarise(recorded.get("platforms") or {}, _seen(recorded), docs),
    }


async def period_sources(since: datetime, until: datetime, found: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Per board over [since, until] (naive UTC): the recorded runs next to the vacancies `found` in it.
    None when no day of the period has a record."""
    platforms: dict[str, dict[str, int]] = {}
    seen: dict[str, set[str]] | None = {}  # distinct over the period; None once a day has no ids
    recorded = 0
    first = since.replace(tzinfo=UTC).astimezone().date()
    last = until.replace(tzinfo=UTC).astimezone().date()
    try:
        for offset in range((last - first).days + 1):
            day = await sql.kv_get(KEY.format((first + timedelta(days=offset)).isoformat()))
            if not day:
                continue
            recorded += 1
            for name, run in (day.get("platforms") or {}).items():
                total = platforms.setdefault(name, new_counts())
                for field in COUNTS:
                    total[field] += int(run.get(field, 0))
            ids = _seen(day)
            if ids is None or seen is None:
                seen = None
                continue
            for name, cards in ids.items():
                seen.setdefault(name, set()).update(cards)
    except Exception as e:
        logger.warning("Run figures unavailable for the digest: %s", e)
        return None
    if not recorded:
        return None
    return {"days_recorded": recorded, **_summarise(platforms, seen, found)}
