"""The Jobs API's funnel: the stored vacancies of a period, counted per group (GET /jobs/funnel).

What reached which stage, why vacancies were turned down, how fast the owner decided — per board,
stack, week, tier, search or CV. The stage names and the filters are the list's (query.py).
"""

from collections import Counter
from datetime import UTC, datetime
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.modules.jobs import store
from app.modules.jobs.report.mine import search_label
from app.modules.jobs.report.query import (
    _REACHED,
    _REASONED,
    _STAGE_RANK,
    SCOPE,
    STATUSES,
    TIERS,
    Filters,
    public_status,
    stack,
    stage_rank,
    tier,
    utc,
)
from app.modules.jobs.select.dedup import DUPLICATE

UNKNOWN_SEARCH = "(unknown)"  # vacancies stored before 06.10.2026 keep no search


def _empty_group(key: str, label: str | None = None) -> dict[str, Any]:
    return {
        "key": key,
        "label": label or key,
        "found": 0, "repeats": 0, "filtered_out": 0, "surfaced": 0,
        "tiers": dict.fromkeys(TIERS, 0),
        "decided": 0, "new": 0, "opened": 0, "clicks": 0,
        "reached": dict.fromkeys(_REACHED, 0),
        "applied_with": {},
        "status": {status: 0 for status in STATUSES if status != "duplicate"},
        "rejected_after": {"applied": 0, "replied": 0, "interview": 0, "unknown": 0},
        "reasons": {"rejected_by_employer": {}, "mismatch": {}, "not_interested": {}, "filtered_out": {}},
        "apply_rate": None, "reply_rate": None, "median_hours_to_decision": None,
        "_hours": [],
    }  # fmt: skip


def _count(group: dict[str, Any], doc: dict[str, Any]) -> None:
    if doc.get("user_status") == DUPLICATE:
        group["repeats"] += 1  # counted apart: one vacancy, one decision
        return
    group["found"] += 1
    group["tiers"][tier(doc)] += 1
    if tier(doc) == "filtered_out":
        group["filtered_out"] += 1
        reasons = group["reasons"]["filtered_out"]
        reason = doc.get("filter_reason") or "unknown"
        reasons[reason] = reasons.get(reason, 0) + 1
        return
    group["surfaced"] += 1
    clicks = int(doc.get("click_count") or 0)
    group["clicks"] += clicks
    group["opened"] += clicks > 0
    status = public_status(doc)
    group["status"][status] = group["status"].get(status, 0) + 1
    group["new" if status == "new" else "decided"] += 1
    rank = stage_rank(status, doc.get("status_reason"))
    for stage in _REACHED:
        group["reached"][stage] += rank >= _STAGE_RANK[stage]
    if sent := doc.get("cv_sent"):  # set on an application only, its outcomes included
        group["applied_with"][sent] = group["applied_with"].get(sent, 0) + 1
    if status == "rejected_by_employer":
        group["rejected_after"]["unknown"] += 1  # the stage is known only from part B's history
    if status in _REASONED and (code := doc.get("status_reason")):
        reasons = group["reasons"][status]
        reasons[code] = reasons.get(code, 0) + 1
    decided_at, found_at = doc.get("status_updated_at"), doc.get("found_at")
    if not (status != "new" and isinstance(decided_at, datetime) and isinstance(found_at, datetime)):
        return
    if decided_at >= found_at:
        group["_hours"].append((decided_at - found_at).total_seconds() / 3600)


def _finish(group: dict[str, Any]) -> dict[str, Any]:
    group["reasons"] = {name: dict(Counter(counts).most_common()) for name, counts in group["reasons"].items()}
    reached, hours = group["reached"], group.pop("_hours")
    group["apply_rate"] = round(reached["applied"] / group["decided"], 3) if group["decided"] else None
    group["reply_rate"] = round(reached["replied"] / reached["applied"], 3) if reached["applied"] else None
    group["median_hours_to_decision"] = round(median(hours), 1) if hours else None
    return group


def group_keys(doc: dict[str, Any], group_by: str) -> list[str]:
    if group_by == "source":
        return [doc.get("platform_name") or "Unknown"]
    if group_by == "tier":
        return [tier(doc)]
    if group_by == "stack":
        return stack(doc) or ["(none)"]
    if group_by == "search":
        return [doc.get("search_url") or UNKNOWN_SEARCH]
    if group_by == "cv":
        # By the CV the vacancy fits, applications too (17.11.2026): grouping an application by the
        # CV it went with made "universal" (the one CV before 09.11) a group of applications only,
        # 100% applied, and left the tracks' older vacancies without their answers. The CV an
        # application went with is in `applied_with`.
        return [doc.get("cv_track") or "(none)"]
    if group_by == "week":
        found_at = doc["found_at"].replace(tzinfo=UTC).astimezone(ZoneInfo(settings.tz))
        year, week, _ = found_at.isocalendar()
        return [f"{year}-W{week:02d}"]
    return ["all"]


def group_label(key: str, group_by: str) -> str:
    return search_label(key) if group_by == "search" and key != UNKNOWN_SEARCH else key


def funnel_groups(docs: list[dict[str, Any]], group_by: str) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for doc in docs:
        for key in group_keys(doc, group_by):
            _count(groups.setdefault(key, _empty_group(key, group_label(key, group_by))), doc)
    finished = [_finish(group) for group in groups.values()]
    if group_by == "week":
        return sorted(finished, key=lambda group: group["key"])
    return sorted(finished, key=lambda group: (-group["found"], group["key"]))


async def funnel(filters: Filters, group_by: str) -> dict[str, Any]:
    # Every tier: the funnel reports what the filter dropped too. Repeats are only counted.
    query = filters.query(default_tiers=False, repeats=True)
    docs = await store.find(query, description=False)
    # An empty period is a real answer: zeros, not an empty list, when nothing is grouped.
    groups = funnel_groups(docs, group_by) or ([_finish(_empty_group("all"))] if group_by == "none" else [])
    return {
        "scope": SCOPE,
        "from": utc(filters.start),
        "to": utc(filters.end),
        "group_by": group_by,
        "groups": groups,
    }
