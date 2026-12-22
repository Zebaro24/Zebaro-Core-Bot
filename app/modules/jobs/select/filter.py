"""Relevance of a vacancy for the owner: skip, "partial", "your stack" or "right on target".

Two passes, because the full description costs a page load:

1. `prefilter_all` — the list card only: title, company, location, date and whatever the board
   shows apart from the text (Djinni's work format, countries, years and English; DOU's
   cities). Seniority that does not fit, internships, roles that are not development, a title
   built on another main stack or on the frontend alone, military units, an office, a country
   list without Austria and months-old postings are rejected here, and their vacancy pages are
   never opened.
2. `classify_all` — after the parser fetched full descriptions. Reads what the card did not
   say out of the text (modules/jobs/extract.py), rejects what asks for too much,
   then looks for the core stack and puts the vacancy into a tier.

Python is required (22.10.2026): a vacancy that never names it is not sent, whatever else it
has — frontend, JS/TS full-stack, Node backends. AI titles are the one exception: their texts
often skip the language, and the owner applied to such. One that names a coding job of his level
is "sent", any other is "review" (22.12.2026).

Every vacancy that passes gets one of the owner's three CVs (modules/jobs/select/cv.py, since
13.11.2026), and the tier says how well it fits *that* CV — a Python backend position is as
much "on target" for the Backend CV as a Python + React one is for the Fullstack CV.

Tiers (stored in `Job.moderation`, the values stats and the API use):
  "top"                 🔥🔥🔥 right on target: the CV's core (Backend: a Python position or a
                        Python framework; Fullstack: Python and React / Next.js; AI: an AI title,
                        Python and LLM work), the title names the CV's role, the level fits, at
                        most one technology the CV lacks is required, and nothing in the
                        conditions needs a second look
  "sent"                🔥 the CV's core is there, but something above is not; or an AI developer /
                        engineer title without Python, junior / middle or up to two years
  "review"              👀 partial: Python somewhere in the text, or another AI title without it
  "rejected_by_filter"  not sent; `Job.filter_reason` says why

`Job.warnings` lists what may not fit and is worth a look before applying — B2 English,
remote without "за кордоном", a line about living in Ukraine, Python only as a plus. A warning
keeps a vacancy out of "top" but never rejects it. An early startup (founding / seed / stealth)
goes further down, to "review": the target since 05.11.2026 is companies of ~50 people and more.

The owner's limits (06.10.2026): remote only, from Austria; English B1 (B2 in his Djinni
profile); up to three years of experience asked.
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime

from app.modules.jobs import extract
from app.modules.jobs.container import Job, JobStorage
from app.modules.jobs.extract import required_years
from app.modules.jobs.keywords import contains_any as _contains_any
from app.modules.jobs.keywords import found as _found
from app.modules.jobs.keywords import pattern as _pattern
from app.modules.jobs.select import cv
from app.modules.jobs.select.rules import (
    _DEVELOPER_WORK,
    _NOT_FRONTEND_ONLY,
    _OFF_TRACK_RESCUE,
    AI_CODER_WORDS,
    AI_NO_PYTHON_MAX_YEARS,
    AI_TITLE_WORDS,
    BONUS_STACK,
    CORE_STACK,
    DEV_TITLE_WORDS,
    EARLY_STARTUP_WORDS,
    FAR_LOCATION_WORDS,
    FRONTEND_TITLE_WORDS,
    HARDWARE_WORDS,
    INTERN_WORDS,
    JUNIOR_WORDS,
    LEAD_WORDS,
    MAX_AGE_DAYS,
    MAX_ENGLISH,
    MAX_GAPS,
    MAX_YEARS,
    MIDDLE_WORDS,
    MILITARY_WORDS,
    MIN_DESCRIPTION,
    NOT_CODING_WORDS,
    OFF_TRACK_WORDS,
    OTHER_STACK_WORDS,
    OTHER_TRADE_WORDS,
    PYTHON_WORDS,
    REJECTED,
    REMOTE_WORDS,
    REVIEW,
    SENIOR_WORDS,
    SENT,
    SUPPORT_WORDS,
    TIER_ORDER,
    TOP,
    WARN_ABROAD,
    WARN_EARLY_STARTUP,
    WARN_ENGLISH,
    WARN_NO_DESCRIPTION,
    WARN_NO_PYTHON,
    WARN_PYTHON_PLUS,
    WARN_UKRAINE,
    WRONG_COMPANY_WORDS,
    WRONG_ROLE_WORDS,
)

logger = logging.getLogger("job_searcher.filter")

__all__ = ["required_years"]  # re-exported: the tests and older callers import it from here


def keyword_pattern(keyword: str) -> str:
    """The regex a keyword is matched with — the formatter highlights by the same rules."""
    return _pattern(keyword)


@dataclass
class Verdict:
    moderation: str
    score: int = 0
    stack: list[str] = field(default_factory=list)
    bonus: list[str] = field(default_factory=list)
    reason: str | None = None
    years: int | None = None
    english: str | None = None
    warnings: list[str] = field(default_factory=list)
    cv_track: str | None = None
    cv_fit: cv.Fit | None = None


_LEVELS = (("Junior", JUNIOR_WORDS), ("Middle", MIDDLE_WORDS), ("Senior", SENIOR_WORDS))


def title_level(title: str | None) -> str | None:
    """The seniority the title names, "Junior/Middle" for a range, None if it says nothing."""
    title = (title or "").lower()
    found = [name for name, words in _LEVELS if _contains_any(title, words)]
    return "/".join(found) or None


# "Right Hand to the CTO" reports to a lead; it is not one.
_REPORTS_TO = re.compile(r"\b(?:to|for|with)\s+(?:the\s+|our\s+)?(?:cto|ceo|head|lead)\b")


def frontend_title(title: str) -> bool:
    """A frontend title with no Python, no backend side and no AI named in it."""
    if any(_contains_any(title, words) for words in (PYTHON_WORDS, _NOT_FRONTEND_ONLY, AI_TITLE_WORDS)):
        return False
    return _contains_any(title, FRONTEND_TITLE_WORDS)


def title_reject_reason(title: str | None, company: str | None) -> str | None:
    title = (title or "").lower()
    company = (company or "").lower()
    # "Middle/Senior" and "Junior–Senior" still hire below a senior.
    has_lower = _contains_any(title, MIDDLE_WORDS) or _contains_any(title, JUNIOR_WORDS)

    if _contains_any(title, MILITARY_WORDS) or _contains_any(company, MILITARY_WORDS):
        return "military"
    if _contains_any(company, WRONG_COMPANY_WORDS):
        return "company"
    if _contains_any(title, WRONG_ROLE_WORDS):
        return "not a developer role"
    if _contains_any(title, OTHER_STACK_WORDS):
        return "other stack"
    if _contains_any(title, OFF_TRACK_WORDS) and not _contains_any(title, _OFF_TRACK_RESCUE):
        return "off track"
    if _contains_any(title, NOT_CODING_WORDS):
        return "not a developer role"
    if _contains_any(title, HARDWARE_WORDS + OTHER_TRADE_WORDS) and not _contains_any(title, PYTHON_WORDS):
        return "not a developer role"
    if _contains_any(_REPORTS_TO.sub("", title), LEAD_WORDS):
        return "lead"
    if _contains_any(title, SENIOR_WORDS) and not has_lower:
        return "senior"
    if _contains_any(title, INTERN_WORDS):
        return "intern"
    if frontend_title(title):
        return "frontend"
    if title and not _contains_any(title, DEV_TITLE_WORDS) and not _contains_any(title, AI_TITLE_WORDS):
        return "not a developer role"
    return None


def _is_stale(date: str | datetime | None) -> bool:
    # Listeners that could not parse the site's date return its raw string — no way to tell.
    return isinstance(date, datetime) and (datetime.now() - date).days > MAX_AGE_DAYS


def _too_much(years: int | None, english: str | None) -> str | None:
    if years is not None and years > MAX_YEARS:
        return "experience"
    rank, limit = extract.english_rank(english), extract.english_rank(MAX_ENGLISH)
    if rank is not None and limit is not None and rank > limit:
        return "english"
    return None


def reject_before_opening(job: Job) -> str | None:
    """Everything that can be decided from the list card, before the page costs a load."""
    reason = title_reject_reason(job.title, job.company)
    if reason:
        return reason
    location = (job.location or "").lower()
    if _contains_any(location, FAR_LOCATION_WORDS):
        return "location"
    if location and not _contains_any(location, REMOTE_WORDS):
        return "office"
    if job.work_format in ("office", "hybrid"):
        return "office"
    if extract.abroad_ok(job.countries) is False:
        return "country"  # "Україна", "Польща" — Djinni does not let an application from Austria in
    if reason := _too_much(job.required_years, job.english):
        return reason
    if _is_stale(job.date):
        return "stale"
    return None


def _plain_support(title: str, description: str) -> bool:
    return _contains_any(title, SUPPORT_WORDS) and _DEVELOPER_WORK.search(description) is None


def _warnings(job: Job, description: str, english: str | None) -> list[str]:
    warnings = []
    if english == MAX_ENGLISH:
        warnings.append(WARN_ENGLISH)
    if job.platform_name == "Dou" and job.work_format == "remote" and not job.countries:
        warnings.append(WARN_ABROAD)
    if extract.ukraine_only_text(description):
        warnings.append(WARN_UKRAINE)
    if _contains_any(f"{(job.title or '').lower()}\n{description}", EARLY_STARTUP_WORDS):
        warnings.append(WARN_EARLY_STARTUP)
    return warnings


def _level_fits(job: Job, years: int | None) -> bool:
    """The level is known and is the owner's: years asked, or the title saying junior / middle."""
    if years is not None:
        return years <= MAX_YEARS
    level = title_level(job.title) or ""
    return "Junior" in level or "Middle" in level


def _ai_coder_of_his_level(title: str, years: int | None) -> bool:
    """An AI title worth sending without Python in the text. The years asked decide when they are
    known: "Middle/Senior AI Engineer" asking for three is not his level."""
    if not _contains_any(title, AI_CODER_WORDS):
        return False
    if years is not None:
        return years <= AI_NO_PYTHON_MAX_YEARS
    return _contains_any(title, JUNIOR_WORDS) or _contains_any(title, MIDDLE_WORDS)


def evaluate(job: Job) -> Verdict:
    reason = reject_before_opening(job)
    if reason:
        return Verdict(REJECTED, reason=reason)

    description = (job.description or "").lower()
    title = (job.title or "").lower()
    # The card's figures first: they are the ones the site checks an application against.
    years = job.required_years if job.required_years is not None else required_years(job.description)
    english = job.english or extract.english_level(job.description)

    def rejected(why: str) -> Verdict:
        return Verdict(REJECTED, reason=why, years=years, english=english)

    if reason := _too_much(years, english):
        return rejected(reason)
    if extract.senior_in_description(job.description):
        return rejected("senior")
    if extract.office_only(job.description):
        return rejected("office")
    if _plain_support(title, description):
        return rejected("not a developer role")

    text = f"{title}\n{description}"
    stack = _found(text, CORE_STACK)
    bonus = _found(text, BONUS_STACK)
    title_python = _contains_any(title, PYTHON_WORDS)
    track = cv.route(job.title, job.description)
    fit = cv.fit(track, job.title, job.description)
    named = cv.title_names(track, job.title)
    # Inside a tier: the CV's skills the vacancy names, its role in the title, minus what the CV lacks.
    score = 3 * len(fit.match) + (10 if named else 0) + 5 * len(_found(title, CORE_STACK)) - 4 * len(fit.gaps)
    warnings = _warnings(job, description, english)

    def verdict(moderation: str) -> Verdict:
        if moderation in (TOP, SENT) and WARN_EARLY_STARTUP in warnings:
            moderation = REVIEW
        return Verdict(
            moderation, score, stack, bonus, years=years, english=english, warnings=warnings,
            cv_track=track, cv_fit=fit,
        )  # fmt: skip

    if len(description) < MIN_DESCRIPTION and title:
        # The page did not load (a bot check, a timeout): years, level and office went unchecked,
        # so the warning keeps it out of the top — and without Python in the title it is the
        # owner's call, not a rejection ("no python" here used to hide plain "Full Stack Developer").
        warnings.append(WARN_NO_DESCRIPTION)
        if not _contains_any(text, PYTHON_WORDS):
            return verdict(REVIEW)
    if not _contains_any(text, PYTHON_WORDS):
        # An AI position is worth a look on its title alone: the owner applied to "AI Engineer"
        # and "Agentic AI Engineer" whose text named neither Python nor a framework.
        if _contains_any(title, AI_TITLE_WORDS):
            warnings.append(WARN_NO_PYTHON)
            return verdict(SENT if _ai_coder_of_his_level(title, years) else REVIEW)
        return Verdict(REJECTED, 0, stack, bonus, reason="no python", years=years, english=english)

    if not title_python and extract.only_as_plus(job.description, PYTHON_WORDS):
        # "Node.js developer, Python is a plus": Python is there, but it is not the job.
        warnings.append(WARN_PYTHON_PLUS)
        return verdict(REVIEW)

    if not cv.core_fits(track, job.title, job.description, fit.match):
        return verdict(REVIEW)
    blocking = [warning for warning in warnings if warning != WARN_ABROAD]
    on_target = not blocking and _level_fits(job, years) and named and len(fit.gaps) <= MAX_GAPS
    return verdict(TOP if on_target else SENT)


class JobFilter:
    def __init__(self, job_storage: JobStorage) -> None:
        self.job_storage = job_storage

    def prefilter_all(self) -> list[Job]:
        """Reject by the list card. Returns the vacancies worth opening."""
        survivors = []
        for job in self.job_storage.jobs:
            reason = reject_before_opening(job)
            if reason:
                job.moderation, job.relevance_score, job.filter_reason = REJECTED, 0, reason
            else:
                survivors.append(job)
        logger.info("Card filter: %d of %d left", len(survivors), len(self.job_storage.jobs))
        return survivors

    def classify_all(self) -> None:
        counts = {TOP: 0, SENT: 0, REVIEW: 0, REJECTED: 0}
        for job in self.job_storage.jobs:
            verdict = evaluate(job)
            apply_verdict(job, verdict)
            counts[verdict.moderation] += 1
        # Messages go out best first: the tier, then the score inside it.
        self.job_storage.jobs.sort(key=lambda j: (TIER_ORDER.get(j.moderation or REJECTED, 3), -j.relevance_score))
        logger.info(
            "Classified %d jobs: on target=%d your stack=%d partial=%d rejected=%d",
            len(self.job_storage.jobs),
            counts[TOP],
            counts[SENT],
            counts[REVIEW],
            counts[REJECTED],
        )

    @staticmethod
    def classify_job(job: Job) -> tuple[str, int]:
        verdict = evaluate(job)
        return verdict.moderation, verdict.score


def apply_verdict(job: Job, verdict: Verdict) -> None:
    job.moderation = verdict.moderation
    job.relevance_score = verdict.score
    job.matched_stack = verdict.stack
    job.matched_bonus = verdict.bonus
    job.required_years = verdict.years if verdict.years is not None else job.required_years
    job.english = verdict.english or job.english
    job.warnings = verdict.warnings
    job.filter_reason = verdict.reason
    fit = verdict.cv_fit or cv.Fit()
    job.cv_track = verdict.cv_track
    job.cv_match, job.cv_gaps, job.cv_gaps_plus = fit.match, fit.gaps, fit.gaps_plus
