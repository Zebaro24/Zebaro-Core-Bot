"""The weekly digest's market part: what the vacancies of the owner's field ask for, and the insights.

See digest.py for the whole digest; every share is computed here, a figure with too little behind it is None.
"""

import re
from collections import Counter
from statistics import median
from typing import Any

from app.modules.jobs import extract
from app.modules.jobs.extract import english_rank
from app.modules.jobs.keywords import contains_any, found
from app.modules.jobs.select import cv

SURFACED = ("top", "sent", "review")
# Not his field: these say nothing about what *his* market wants.
_OUTSIDE_FIELD = (
    "other stack", "not a developer role", "military", "company", "location", "frontend", "no python",
    "no stack match", "muted company", "off track",
)  # fmt: skip
# Why a vacancy of his field is out of reach — his limits, as the filter names them.
_REACH_REASONS = ("senior", "experience", "lead", "english", "office", "country")

# The owner's own figures, for "where you stand" marks (06.10.2026).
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
        # What the vacancies sent to him ask for and his CVs lack (03.12.2026): the one market
        # figure he can act on — learn it, or put it in the CV if he has it. Read from the texts by
        # cv.LEARN since 22.12.2026: the routed CV's gaps knew 24 technologies and showed 3.
        "missing_skills": _missing_skills(surfaced),
    }


MISSING_MIN_SHARE = 0.1
MISSING_SHOWN = 10


def _missing_skills(surfaced: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(surfaced) < MIN_FOR_SHARE:
        return []
    required: Counter[str] = Counter()
    plus: Counter[str] = Counter()
    for doc in surfaced:
        description = doc.get("description")
        text = f"{(doc.get('title') or '').lower()}\n{(description or '').lower()}"
        for name in found(text, cv.LEARN):
            (plus if extract.only_as_plus(description, cv.LEARN[name]) else required)[name] += 1
    asked = [name for name in cv.LEARN if (required[name] + plus[name]) / len(surfaced) >= MISSING_MIN_SHARE]
    asked.sort(key=lambda name: (-required[name], -plus[name]))
    return [
        {"name": name, "count": required[name], "plus": plus[name], "share": required[name] / len(surfaced)}
        for name in asked[:MISSING_SHOWN]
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


# --- demand: what the developer vacancies of his searches ask for (03.12.2026) ------------------
# The weekly analytics message: plain counts — who is looked for, with what experience, English,
# format and technologies. Over every developer vacancy the searches found, not only his field:
# "how many want Python, how many TypeScript" means nothing over a field cut to Python.

# Not a developer vacancy, or not one he could take whatever his skills.
_NOT_DEV = ("not a developer role", "military", "company", "muted company", "location")
OTHER_ROLE = "Другое"
_FULLSTACK = ("fullstack", "full stack", "full-stack", "фулстек", "фуллстек")  # not bare "full": "Full-time"
_FRONTEND = ("frontend", "front-end", "front end", "react", "vue", "angular", "next.js", "javascript")
_BACKEND = (*cv.BACKEND_TITLE, "java", "golang", "go", "php", ".net", "c#", "node.js", "nodejs", "ruby", "rust",
            "scala", "kotlin")  # fmt: skip
_DATA = ("data engineer", "data scientist", "data science", "ml", "machine learning", "computer vision", "nlp", "etl")
_DEVOPS = ("devops", "sre", "infrastructure", "cloud engineer", "platform engineer", "mlops")
_MOBILE = ("ios", "android", "flutter", "mobile", "react native")


def _role(title: str | None) -> str:
    """By the title. AI first ("AI/ML Engineer"); both sides named is full-stack ("Python/React
    Developer"); mobile and frontend only with no backend word ("Kotlin Backend" is backend)."""
    text = (title or "").lower()
    backend = contains_any(text, _BACKEND)
    if contains_any(text, cv.AI_TITLE):
        return "AI / LLM"
    if contains_any(text, _FULLSTACK) or (backend and contains_any(text, _FRONTEND)):
        return "Fullstack"
    if contains_any(text, _DATA):
        return "Data / ML"
    if contains_any(text, _DEVOPS):
        return "DevOps / Cloud"
    if not backend and contains_any(text, _MOBILE):
        return "Mobile"
    if not backend and contains_any(text, _FRONTEND):
        return "Frontend"
    return "Backend" if backend else OTHER_ROLE


YEARS_DETAIL = ("≤1", "2", "3", "4", "5+", "?")
ENGLISH_BUCKETS = ("≤B1", "B2", "C1+", "?")
FORMATS = ("remote", "hybrid", "office_or_remote", "office", "?")
TECH: dict[str, tuple[str, ...]] = {**cv.SKILLS, **cv.GAPS}
IN_CV = frozenset(skill for resume in cv.CVS.values() for skill in resume.skills)
DEMAND_TECH = 12


def _years_detail(years: int | None) -> str:
    if years is None:
        return "?"
    return "≤1" if years <= 1 else "5+" if years >= 5 else str(years)


def _required(doc: dict[str, Any]) -> list[str]:
    """The technologies the vacancy asks for, not only as a plus — by its title and text."""
    description = doc.get("description")
    text = f"{(doc.get('title') or '').lower()}\n{(description or '').lower()}"
    return [name for name in found(text, TECH) if not extract.only_as_plus(description, TECH[name])]


def demand(found_docs: list[dict[str, Any]], found_prev: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Counts over the developer vacancies found; `found_docs` need their descriptions for `tech`."""
    dev = [doc for doc in found_docs if doc.get("filter_reason") not in _NOT_DEV]
    prev = [doc for doc in found_prev or [] if doc.get("filter_reason") not in _NOT_DEV]
    roles = Counter(_role(doc.get("title")) for doc in dev)
    years = Counter(_years_detail(doc.get("required_years")) for doc in dev)
    english = Counter(_english_bucket(doc.get("english")) for doc in dev)
    formats = Counter(doc.get("work_format") if doc.get("work_format") in FORMATS else "?" for doc in dev)
    tech = Counter(name for doc in dev for name in _required(doc))
    return {
        "total": len(dev),
        "total_prev": len(prev) if found_prev is not None else None,
        "fit": sum(doc.get("moderation") in SURFACED for doc in dev),
        "roles": dict(roles.most_common()),
        "years": {bucket: years.get(bucket, 0) for bucket in YEARS_DETAIL},
        "english": {bucket: english.get(bucket, 0) for bucket in ENGLISH_BUCKETS},
        "work_format": {bucket: formats.get(bucket, 0) for bucket in FORMATS},
        "tech": [
            {"name": name, "count": count, "in_cv": name in IN_CV} for name, count in tech.most_common(DEMAND_TECH)
        ],
    }
