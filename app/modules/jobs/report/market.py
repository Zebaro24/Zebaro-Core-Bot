"""The weekly digest's market part: what the vacancies of the owner's field ask for, and the insights.

See digest.py for the whole digest; every share is computed here, a figure with too little behind it is None.
"""

import re
from collections import Counter
from statistics import median
from typing import Any

from app.modules.jobs.extract import english_rank

SURFACED = ("top", "sent", "review")
# Not his field: these say nothing about what *his* market wants.
_OUTSIDE_FIELD = (
    "other stack", "not a developer role", "military", "company", "location", "frontend", "no python",
    "no stack match", "muted company", "off track",
)  # fmt: skip
# Why a vacancy of his field is out of reach — his limits, as the filter names them.
_REACH_REASONS = ("senior", "experience", "lead", "english", "office", "country")

# The owner's own figures, for "where you stand" marks (06.10.2026).
OWNER_YEARS_BUCKET = "3"
OWNER_ENGLISH_BUCKET = "≤B1"
MIN_SALARIES = 5
MIN_FOR_SHARE = 5
TOP_TECH = 8
# A tech share has to move by this much week to week to count as a trend, not noise.
TREND_POINTS = 0.08
# Insights shown at most: the point is the few that matter.
MAX_INSIGHTS = 5


# --- market --------------------------------------------------------------------------------


def _years_bucket(years: int | None) -> str:
    if years is None:
        return "?"
    return "≤1" if years <= 1 else "4+" if years >= 4 else str(years)


def _english_bucket(level: str | None) -> str:
    rank = english_rank(level)
    if rank is None:
        return "?"
    return "≤B1" if rank <= (english_rank("B1") or 0) else "B2" if level == "B2" else "C1+"


_MONEY = re.compile(r"\d[\d\s]*")


def salary_value(text: str | None) -> int | None:
    """ "$3500–4500" → 4000, "до $2500" → 2500, "від $3000" → 3000; None without dollars."""
    if not text or "$" not in text:
        return None
    numbers = [int(re.sub(r"\s", "", match)) for match in _MONEY.findall(text)]
    numbers = [number for number in numbers if 100 <= number <= 50_000]
    return round(sum(numbers) / len(numbers)) if numbers else None


def _field(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [doc for doc in found if doc.get("filter_reason") not in _OUTSIDE_FIELD]


def _tech_shares(surfaced: list[dict[str, Any]]) -> dict[str, float]:
    if not surfaced:
        return {}
    tech = Counter(
        name for doc in surfaced for name in (doc.get("matched_stack") or []) + (doc.get("matched_bonus") or [])
    )
    return {name: count / len(surfaced) for name, count in tech.most_common()}


def _known_share(counter: Counter, bucket: str) -> float | None:
    known = sum(count for name, count in counter.items() if name != "?")
    return counter.get(bucket, 0) / known if known >= MIN_FOR_SHARE else None


def market_stats(found: list[dict[str, Any]], found_prev: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    field = _field(found)
    surfaced = [doc for doc in field if doc.get("moderation") in SURFACED]
    prev_field = _field(found_prev or [])
    prev_surfaced = [doc for doc in prev_field if doc.get("moderation") in SURFACED]

    years = Counter(_years_bucket(doc.get("required_years")) for doc in field)
    english = Counter(_english_bucket(doc.get("english")) for doc in field)
    formats = Counter(doc.get("work_format") for doc in field if doc.get("work_format"))
    shares, prev_shares = _tech_shares(surfaced), _tech_shares(prev_surfaced)
    salaries = sorted(value for doc in field if (value := salary_value(doc.get("salary"))) is not None)
    applicants = [doc["applicants"] for doc in surfaced if isinstance(doc.get("applicants"), int)]
    blockers = Counter(doc.get("filter_reason") for doc in field if doc.get("moderation") == "rejected_by_filter")
    known_english = sum(count for bucket, count in english.items() if bucket != "?")
    known_years = sum(count for bucket, count in years.items() if bucket != "?")
    filtered = Counter(doc.get("filter_reason") for doc in found if doc.get("moderation") == "rejected_by_filter")
    filtered_prev = Counter(
        doc.get("filter_reason") for doc in found_prev or [] if doc.get("moderation") == "rejected_by_filter"
    )
    return {
        # Everything found, the field and the filtered out alike: a fall here is the market, a fall
        # of `in_field` alone may be a filter the bot got (26.11.2026: "off track" in W47).
        "found_total": len(found),
        "found_total_prev": len(found_prev) if found_prev is not None else None,
        # Filter reasons that took nothing last period and at least MIN_FOR_SHARE now: a new rule.
        "new_filters": (
            {r: n for r, n in filtered.most_common() if r and n >= MIN_FOR_SHARE and not filtered_prev.get(r)}
            if found_prev
            else {}
        ),
        "in_field": len(field),
        "in_field_prev": len(prev_field) if found_prev is not None else None,
        "surfaced": len(surfaced),
        "surfaced_prev": len(prev_surfaced) if found_prev is not None else None,
        "reach_share": len(surfaced) / len(field) if field else None,
        "by_tier": {tier: sum(doc.get("moderation") == tier for doc in surfaced) for tier in SURFACED},
        "years": {bucket: years.get(bucket, 0) for bucket in ("≤1", "2", "3", "4+", "?")},
        "years_known": known_years,
        "years_over_share": _known_share(years, "4+"),
        "english": {bucket: english.get(bucket, 0) for bucket in ("≤B1", "B2", "C1+", "?")},
        "english_known": known_english,
        # Of the vacancies that name a level, how many his B1 passes without a question.
        "english_b1_share": _known_share(english, "≤B1"),
        "english_b2_count": english.get("B2", 0),
        "work_format": dict(formats.most_common()),
        "top_tech": [
            # No last week at all: no trend. Absent last week: it came from nothing.
            {"name": name, "share": share, "delta": share - prev_shares.get(name, 0.0) if prev_shares else None}
            for name, share in list(shares.items())[:TOP_TECH]
        ],
        "salary": (
            {
                "median": round(median(salaries)),
                "low": salaries[len(salaries) // 4],
                "high": salaries[(3 * len(salaries)) // 4],
                "n": len(salaries),
            }
            if len(salaries) >= MIN_SALARIES
            else None
        ),
        "applicants": (
            {"median": round(median(applicants)), "max": max(applicants), "n": len(applicants)}
            if len(applicants) >= MIN_FOR_SHARE
            else None
        ),
        "blockers": {reason: blockers[reason] for reason in _REACH_REASONS if blockers.get(reason)},
        # What the vacancies sent to him require and his CV lacks (03.12.2026): the one market
        # figure he can act on — learn it, or put it in the CV if he has it.
        "missing_skills": _missing_skills(surfaced),
    }


MISSING_MIN_SHARE = 0.1
MISSING_SHOWN = 3


def _missing_skills(surfaced: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(surfaced) < MIN_FOR_SHARE:
        return []
    gaps = Counter(name for doc in surfaced for name in dict.fromkeys(doc.get("cv_gaps") or []))
    return [
        {"name": name, "share": count / len(surfaced)}
        for name, count in gaps.most_common(MISSING_SHOWN)
        if count / len(surfaced) >= MISSING_MIN_SHARE
    ]


def market_insights(market: dict[str, Any]) -> list[dict[str, Any]]:
    """What the market numbers say, most important first."""
    insights: list[dict[str, Any]] = []
    blockers = market["blockers"]
    seniority = blockers.get("senior", 0) + blockers.get("experience", 0) + blockers.get("lead", 0)
    if market["in_field"] and seniority / market["in_field"] >= 0.25:
        insights.append({"kind": "seniority_wall", "count": seniority, "share": seniority / market["in_field"]})
    if market["english_b1_share"] is not None and market["english_b2_count"]:
        insights.append(
            {"kind": "english_gate", "b1_share": market["english_b1_share"], "b2_count": market["english_b2_count"]}
        )
    rising = [tech for tech in market["top_tech"] if tech["delta"] is not None and tech["delta"] >= TREND_POINTS]
    falling = [tech for tech in market["top_tech"] if tech["delta"] is not None and tech["delta"] <= -TREND_POINTS]
    if rising:
        insights.append({"kind": "tech_rising", "names": [tech["name"] for tech in rising[:3]]})
    if falling:
        insights.append({"kind": "tech_falling", "names": [tech["name"] for tech in falling[:3]]})
    if market["in_field_prev"]:
        change = market["in_field"] / market["in_field_prev"] - 1
        prev_total = market.get("found_total_prev")
        total_change = market["found_total"] / prev_total - 1 if prev_total else None
        new_filters = market.get("new_filters") or {}
        if abs(change) >= 0.2 and new_filters and total_change is not None and abs(total_change) < 0.2:
            # The boards brought as much as before: the field shrank by the bot's new rule, not the market.
            insights.append(
                {"kind": "filter_change", "change": change, "total_change": total_change, "filters": new_filters}
            )
        elif abs(change) >= 0.2:
            insights.append(
                {"kind": "volume", "change": change, "now": market["in_field"], "total_change": total_change}
            )
    if market["applicants"] and market["applicants"]["median"] >= 100:
        insights.append({"kind": "competition", "median": market["applicants"]["median"]})
    return insights[:MAX_INSIGHTS]
