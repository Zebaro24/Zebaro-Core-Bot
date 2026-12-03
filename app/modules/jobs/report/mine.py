"""The weekly digest's "me" part: the owner's decisions and their outcomes, per search and per CV.

See digest.py for the whole digest. Decisions are counted by when the button was pressed, not when the
vacancy was found.
"""

from collections import Counter
from datetime import datetime
from statistics import median
from typing import Any
from urllib.parse import parse_qs, urlparse

from app.modules.jobs.report.market import MAX_INSIGHTS, MIN_FOR_SHARE, SURFACED
from app.modules.jobs.select import cv

DECISIONS = ("applied", "mismatch", "not_interested", "blocked")
MIN_SEARCH_DECISIONS = 8
PENDING_OLD_DAYS = 3
# Applications per CV before their answers are compared (the owner's CV plan: ~20 each, then
# the worst CV is reworked first — headline, summary, the first two points).
CV_COMPARE_MIN = 20
# A gap in reply rates smaller than this between CVs is noise at these numbers.
CV_REPLY_GAP = 0.1


# --- me ------------------------------------------------------------------------------------

_SITES = {
    "jobs.dou.ua": "DOU", "djinni.co": "Djinni", "www.work.ua": "Work.ua", "robota.ua": "Robota.ua",
    "nofluffjobs.com": "No Fluff Jobs", "happymonday.ua": "HappyMonday", "app.bazait.com": "BazaIT",
    "wellfound.com": "Wellfound", "www.linkedin.com": "LinkedIn",
}  # fmt: skip
_PATH_NOISE = ("jobs", "vacancies", "zapros", "role", "l", "jobs-search", "search", "ua-ru", "viddalena-robota")


def search_label(url: str | None) -> str:
    """A search URL in a few words: "Djinni · python", "DOU · Fullstack remote"."""
    if not url:
        return "?"
    parsed = urlparse(url)
    site = _SITES.get(parsed.netloc, parsed.netloc)
    query = parse_qs(parsed.query, keep_blank_values=True)
    words: list[str] = []
    for key in ("category", "all_keywords", "any_of_keywords", "primary_keyword", "criteria", "keywords"):
        words += query.get(key, [])
    words += [key for key in ("remote", "relocation") if key in query]
    # The second page of a search is a search of its own in the stats.
    words += [f"p{page}" for page in query.get("page", []) if page != "1"]
    path = [part for part in parsed.path.split("/") if part and part not in _PATH_NOISE and ";" not in part]
    if not words:
        words = [part.removeprefix("keyword-").replace("jobs-remote-", "remote ") for part in path[:2]]
    text = " ".join(words).replace("jobPosition=", "").replace("'", "").replace('"', "").replace("+", " ")
    return f"{site} · {text}".strip(" ·")


def _rate(docs: list[dict[str, Any]]) -> float | None:
    return sum(doc.get("user_status") == "applied" for doc in docs) / len(docs) if docs else None


def _counts(docs: list[dict[str, Any]]) -> dict[str, int]:
    counter = Counter(doc.get("user_status") for doc in docs)
    return {status: counter.get(status, 0) for status in DECISIONS}


def _funnel(found: list[dict[str, Any]]) -> dict[str, int]:
    """Of this week's vacancies: found, sent to the chat, opened by the link, applied to."""
    surfaced = [doc for doc in found if doc.get("moderation") in SURFACED]
    return {
        "found": len(found),
        "surfaced": len(surfaced),
        "opened": sum(int(doc.get("click_count") or 0) > 0 for doc in surfaced),
        "applied": sum(doc.get("user_status") == "applied" for doc in surfaced),
    }


# How far an application got (the buttons under it after "applied"). Each step counts the
# ones that went further too: an interview had a reply before it.
_REPLIED = ("reply", "interview", "offer")
_INTERVIEWED = ("interview", "offer")


def outcome_stats(applied: list[dict[str, Any]]) -> dict[str, Any] | None:
    """What came of the applications of the window, overall and per site; None before any answer."""
    if not any(doc.get("outcome") for doc in applied):
        return None

    def steps(docs: list[dict[str, Any]]) -> dict[str, int]:
        outcomes = [doc.get("outcome") for doc in docs]
        return {
            "applied": len(docs),
            "replied": sum(outcome in _REPLIED for outcome in outcomes),
            "interview": sum(outcome in _INTERVIEWED for outcome in outcomes),
            "offer": outcomes.count("offer"),
            "rejected": outcomes.count("rejected"),
        }

    by_platform: dict[str, list[dict[str, Any]]] = {}
    for doc in applied:
        by_platform.setdefault(doc.get("platform_name") or "?", []).append(doc)
    return {
        **steps(applied),
        "by_platform": [
            {"platform": name, **steps(docs)} for name, docs in sorted(by_platform.items(), key=lambda i: -len(i[1]))
        ],
    }


def my_stats(
    this_week: list[dict[str, Any]],
    last_week: list[dict[str, Any]],
    window: list[dict[str, Any]],
    pending: list[dict[str, Any]],
    now: datetime,
    found: list[dict[str, Any]] | None = None,
    current_searches: set[str] | None = None,
) -> dict[str, Any]:
    """`current_searches`: the searches in urls.py now. A search removed within the four-week
    window is not compared (26.11.2026): the review kept advising to remove what was gone."""
    by_platform: dict[str, list[dict[str, Any]]] = {}
    for doc in this_week:
        by_platform.setdefault(doc.get("platform_name") or "?", []).append(doc)
    platforms = [
        {"platform": name, "decided": len(docs), "applied": _counts(docs)["applied"], "rate": _rate(docs),
         "blocked": _counts(docs)["blocked"]}
        for name, docs in sorted(by_platform.items(), key=lambda item: -len(item[1]))
    ]  # fmt: skip

    by_search: dict[str, list[dict[str, Any]]] = {}
    for doc in window:
        if doc.get("search_url") and (current_searches is None or doc["search_url"] in current_searches):
            by_search.setdefault(search_label(doc["search_url"]), []).append(doc)
    searches: list[dict[str, Any]] = [
        {"label": label, "n": len(docs), "rate": _rate(docs) or 0.0}
        for label, docs in by_search.items()
        if len(docs) >= MIN_SEARCH_DECISIONS
    ]
    searches.sort(key=lambda item: -float(item["rate"]))

    by_tier = {
        tier: _rate(docs) if len(docs := [doc for doc in window if doc.get("moderation") == tier]) >= MIN_FOR_SHARE
        else None
        for tier in SURFACED
    }  # fmt: skip
    mismatch = [doc for doc in this_week if doc.get("user_status") in ("mismatch", "blocked")]
    mismatch_reasons = Counter(
        "site" if doc.get("user_status") == "blocked" else doc.get("status_reason") or "other" for doc in mismatch
    )
    rejected = [doc for doc in this_week if doc.get("user_status") == "not_interested"]
    mismatch_years = [doc["required_years"] for doc in mismatch if isinstance(doc.get("required_years"), int)]
    # The filter promised a fit and he could not apply: a rule to fix.
    promised = [doc for doc in this_week if doc.get("moderation") in ("top", "sent")]
    promised_mismatch = [doc for doc in promised if doc.get("user_status") in ("mismatch", "blocked")]
    promised_reasons = Counter(
        "site" if doc.get("user_status") == "blocked" else doc.get("status_reason") or "other"
        for doc in promised_mismatch
    )
    old = [doc for doc in pending if (now - doc["found_at"]).days >= PENDING_OLD_DAYS]
    hours = [
        (doc["status_updated_at"] - doc["found_at"]).total_seconds() / 3600
        for doc in this_week
        if doc.get("found_at") and doc["status_updated_at"] >= doc["found_at"]
    ]
    applied = [doc for doc in window if doc.get("user_status") == "applied"]
    return {
        "decisions": _counts(this_week),
        "prev": _counts(last_week),
        "apply_rate": _rate(this_week),
        "apply_rate_prev": _rate(last_week),
        "funnel": _funnel(found or []),
        "pending": {"count": len(pending), "old": len(old)},
        "by_platform": platforms,
        "outcomes": outcome_stats(applied),
        "by_tier_rate": by_tier,
        "searches": _best_and_worst(searches),
        "dead_searches": [s["label"] for s in searches if s["rate"] == 0.0],
        "mismatch_reasons": dict(mismatch_reasons.most_common()),
        "mismatch_years_median": round(median(mismatch_years)) if mismatch_years else None,
        "not_interested_reasons": dict(Counter(doc.get("status_reason") or "other" for doc in rejected).most_common()),
        "filter_misses": (
            {"mismatch": len(promised_mismatch), "promised": len(promised), "reasons": dict(promised_reasons)}
            if promised
            else None
        ),
        "avg_hours_to_action": median(hours) if hours else None,
        # What the vacancies he applies to have in common (four weeks): his real profile.
        "applied_tech": [
            {"name": name, "share": count / len(applied)}
            for name, count in Counter(
                name for doc in applied for name in (doc.get("matched_stack") or []) + (doc.get("matched_bonus") or [])
            ).most_common(5)
        ]
        if len(applied) >= MIN_FOR_SHARE
        else [],
    }


def _best_and_worst(searches: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]] | None:
    """The best searches are the ones that brought applications; the worst, the bottom of the rest.

    Never the same search on both lists, and never a 0% search under a thumbs-up.
    """
    if len(searches) < 2:
        return None
    best = [s for s in searches if s["rate"] > 0][:3]
    worst = [s for s in searches if s not in best][-3:][::-1]
    return {"best": best, "worst": worst}


def cv_used(doc: dict[str, Any]) -> str:
    """The CV an application went with: the one stored, or the one it would have gone with."""
    stored = doc.get("cv_sent")
    return stored if stored in cv.CV_KEYS else cv.sent_with(doc.get("cv_track"), doc.get("status_updated_at"))


def cv_stats(
    applied_all: list[dict[str, Any]], window: list[dict[str, Any]], found: list[dict[str, Any]]
) -> dict[str, Any]:
    """Per CV: the applications it went with and what came of them (all time), how often a
    vacancy routed to it got an application (four weeks), and how many it got this week."""
    by_cv: dict[str, list[dict[str, Any]]] = {}
    for doc in applied_all:
        by_cv.setdefault(cv_used(doc), []).append(doc)
    sent = []
    for key in cv.CV_KEYS:
        docs = by_cv.get(key, [])
        if not docs:
            continue
        outcomes = [doc.get("outcome") for doc in docs]
        replied = sum(outcome in _REPLIED for outcome in outcomes)
        sent.append(
            {
                "cv": key,
                "applied": len(docs),
                "replied": replied,
                "interview": sum(outcome in _INTERVIEWED for outcome in outcomes),
                "offer": outcomes.count("offer"),
                "rejected": outcomes.count("rejected"),
                "reply_rate": replied / len(docs) if len(docs) >= MIN_FOR_SHARE else None,
            }
        )
    apply_rate = []
    for key in cv.TRACKS:
        docs = [doc for doc in window if doc.get("cv_track") == key]
        if docs:
            applied = sum(doc.get("user_status") == "applied" for doc in docs)
            rate = applied / len(docs) if len(docs) >= MIN_FOR_SHARE else None
            apply_rate.append({"cv": key, "decided": len(docs), "applied": applied, "rate": rate})
    surfaced = Counter(doc.get("cv_track") for doc in found if doc.get("moderation") in SURFACED)
    return {
        "sent": sent,
        "apply_rate": apply_rate,
        "market": {key: surfaced.get(key, 0) for key in cv.TRACKS},
    }


def _cv_insight(by_cv: dict[str, Any] | None) -> dict[str, Any] | None:
    """The CV to rework first: its replies lag the others' once each has enough applications."""
    rows = [row for row in (by_cv or {}).get("sent", []) if row["cv"] in cv.TRACKS]
    ready = [row for row in rows if row["applied"] >= CV_COMPARE_MIN]
    if len(ready) < 2:
        return None
    best = max(ready, key=lambda row: row["replied"] / row["applied"])
    worst = min(ready, key=lambda row: row["replied"] / row["applied"])
    gap = best["replied"] / best["applied"] - worst["replied"] / worst["applied"]
    if gap < CV_REPLY_GAP:
        return None
    return {
        "kind": "cv_gap",
        "worst": worst["cv"], "worst_rate": worst["replied"] / worst["applied"], "worst_n": worst["applied"],
        "best": best["cv"], "best_rate": best["replied"] / best["applied"],
    }  # fmt: skip


def my_insights(me: dict[str, Any], market: dict[str, Any]) -> list[dict[str, Any]]:
    """What his own numbers say, most useful first."""
    insights: list[dict[str, Any]] = []
    if cv_gap := _cv_insight(me.get("by_cv")):
        insights.append(cv_gap)
    platforms = [p for p in me["by_platform"] if p["decided"] >= MIN_FOR_SHARE and p["rate"] is not None]
    if len(platforms) >= 2:
        best = max(platforms, key=lambda p: p["rate"])
        worst = min(platforms, key=lambda p: p["rate"])
        if best["rate"] - worst["rate"] >= 0.25:
            insights.append(
                {"kind": "platform_gap", "best": best["platform"], "best_rate": best["rate"],
                 "worst": worst["platform"], "worst_rate": worst["rate"], "worst_blocked": worst["blocked"]}
            )  # fmt: skip
    tiers = me["by_tier_rate"]
    if tiers.get("top") is not None and tiers.get("review") is not None:
        insights.append({"kind": "tiers", "top": tiers["top"], "review": tiers["review"]})
    if me["mismatch_reasons"]:
        reason, count = next(iter(me["mismatch_reasons"].items()))
        total = sum(me["mismatch_reasons"].values())
        if total >= 3:
            insights.append(
                {"kind": "main_gap", "reason": reason, "share": count / total, "years": me["mismatch_years_median"]}
            )
    misses = me["filter_misses"]
    if misses and misses["mismatch"] >= 2:
        reason = max(misses["reasons"], key=misses["reasons"].get) if misses["reasons"] else None
        insights.append(
            {"kind": "filter_miss", "count": misses["mismatch"], "of": misses["promised"], "reason": reason}
        )
    hours = me["avg_hours_to_action"]
    if hours is not None and hours >= 12 and market.get("applicants"):
        insights.append({"kind": "speed", "hours": hours, "applicants": market["applicants"]["median"]})
    if me["pending"]["old"]:
        insights.append({"kind": "backlog", "old": me["pending"]["old"]})
    if me["dead_searches"]:
        insights.append({"kind": "dead_search", "labels": me["dead_searches"][:3]})
    now, before = me["decisions"]["applied"], me["prev"]["applied"]
    if before and abs(now - before) / before >= 0.3:
        insights.append({"kind": "trend", "now": now, "before": before, "market_change": _change(market)})
    return insights[:MAX_INSIGHTS]


def _change(market: dict[str, Any]) -> float | None:
    prev = market.get("in_field_prev")
    return market["in_field"] / prev - 1 if prev else None


# --- the week's results and what to do (03.12.2026) ------------------------------------------
# The Telegram digest is these lines now: what came of the applications, and the few things to
# do next week. The charts of the market and of his decisions said nothing he could act on.

FOLLOW_UP_DAYS = 7  # an application this old with no answer: worth a reminder
INTERVIEW_FRESH_DAYS = 30  # an interview older than this with no later outcome is not "in progress"
NO_RESPONSE = "no_response"  # status/silence.py: closed by the bot after the silence, not an answer
_ANSWERED = (*_REPLIED, "rejected")
_REFS = 3


def _ref(doc: dict[str, Any]) -> dict[str, Any]:
    return {"title": doc.get("title"), "company": doc.get("company"), "link": doc.get("link")}


def _days(later: datetime, earlier: datetime) -> float:
    return (later - earlier).total_seconds() / 86400


def _first_answer_days(doc: dict[str, Any], window_start: datetime) -> float | None:
    """Days from the application to its first answer, if that came in the window. From the history:
    `outcome_at` is the latest step (reply → interview → rejected), not the first answer."""
    if doc.get("history"):
        from app.modules.jobs.report import events  # events → funnel → mine: imported when used

        answers = events.reply_hours(events.counted(doc["history"]))
        return answers[0][1] / 24 if answers and answers[0][0] >= window_start else None
    applied_at, answered_at = doc.get("status_updated_at"), doc["outcome_at"]
    if answered_at < window_start or not applied_at or answered_at < applied_at:
        return None
    return _days(answered_at, applied_at)


def week_results(
    applied_all: list[dict[str, Any]], since: datetime, now: datetime, window_start: datetime, silence_days: int
) -> dict[str, Any]:
    """Every application ever, read for the week: the answers that came in it (to older applications
    too — an answer comes days after), how long answers take, the applications to remind of (before
    the silence closes them at `silence_days`) and the interviews going on."""
    answered = [
        doc
        for doc in applied_all
        if doc.get("outcome") in _ANSWERED and doc.get("outcome_at") and doc.get("status_reason") != NO_RESPONSE
    ]
    week = [doc for doc in answered if doc["outcome_at"] >= since]
    waits = [days for doc in answered if (days := _first_answer_days(doc, window_start)) is not None]
    follow_up = sorted(
        (
            doc
            for doc in applied_all
            if not doc.get("outcome")
            and doc.get("status_updated_at")
            and FOLLOW_UP_DAYS <= _days(now, doc["status_updated_at"]) < silence_days
        ),
        key=lambda doc: doc["status_updated_at"],
    )
    interviewing = [
        doc
        for doc in applied_all
        if doc.get("outcome") == "interview"
        and doc.get("outcome_at")
        and _days(now, doc["outcome_at"]) < INTERVIEW_FRESH_DAYS
    ]
    return {
        "answers": len(week),
        "positive": sum(doc["outcome"] in _REPLIED for doc in week),
        "rejected": sum(doc["outcome"] == "rejected" for doc in week),
        "interviews": sum(doc["outcome"] == "interview" for doc in week),
        "offers": sum(doc["outcome"] == "offer" for doc in week),
        "late": sum(bool(doc.get("status_updated_at")) and doc["status_updated_at"] < since for doc in week),
        "closed_silent": sum(
            doc.get("status_reason") == NO_RESPONSE and bool(doc.get("outcome_at")) and doc["outcome_at"] >= since
            for doc in applied_all
        ),
        "reply_days_median": round(median(waits), 1) if len(waits) >= 3 else None,
        "follow_up": {"count": len(follow_up), "items": [_ref(doc) for doc in follow_up[:_REFS]]},
        "interviewing": [
            _ref(doc) for doc in sorted(interviewing, key=lambda d: d["outcome_at"], reverse=True)[:_REFS]
        ],
    }
