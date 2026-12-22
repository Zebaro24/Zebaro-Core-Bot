"""The dashboard's numbers (docs/contracts/analytics.md → Reading): an overview and one service.

A person is a visitor within one day, so "visitors in 30 days" is a sum over days, and a filter keeps
whole people: everything they did that day, on every service, not only the row that matched. The rows
of a period are read once and counted in Python, off the event loop: one code for PostgreSQL and SQLite,
quick enough for the tens of thousands of rows a personal site makes in its two years of keeping.
"""

import asyncio
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, NamedTuple

from sqlalchemy import func, select

from app.core import sql
from app.modules.analytics.models import AnalyticsEvent as E
from app.modules.analytics.registry import SERVICES, SITE, VIEW, Service
from app.modules.analytics.service import BERLIN

DAILY_UP_TO = 62  # days; a longer period is drawn by weeks
TOP = 10
FEED = 30
PROJECTS = 30
# What a table groups people by and a filter takes; `path` is "opened this page", the rest have one value each.
FIELDS = ("ref", "source", "country", "device", "lang")

_SLUG = re.compile(r"^[a-z0-9-]{1,60}$")
_PROJECT_PAGE = re.compile(r"^/work/([a-z0-9-]{1,60})$")

Person = tuple[str, str]  # (day, visitor)


class Row(NamedTuple):
    at: int
    day: str
    service: str
    event: str
    path: str | None
    source: str | None
    ref: str | None
    country: str | None
    device: str | None
    lang: str | None
    props: dict[str, Any] | None
    visitor: str | None

    @property
    def person(self) -> Person | None:
        return (self.day, self.visitor) if self.visitor else None


@dataclass(frozen=True)
class Period:
    days: int  # 0 — all time
    start: date
    end: date  # today, included
    first: dict[str, str]  # each service's first day with an event

    @property
    def before(self) -> date | None:
        """The first day of the equally long period before this one; all time has none."""
        return self.start - timedelta(days=self.days) if self.days else None

    def comparable(self, service: Service) -> bool:
        """Growth against days when nothing was counted yet is not growth."""
        first = self.first.get(service.slug)
        return self.before is not None and first is not None and first <= self.before.isoformat()


def _path(path: str | None) -> str | None:
    """The page without its language: /uk/work and /work are one page."""
    return None if path is None else re.sub(r"^/(uk|en)(?=/|$)", "", path) or "/"


async def _load(since: date | None) -> list[Row]:
    query = select(E.at, E.day, E.service, E.event, E.path, E.source, E.ref, E.country, E.device, E.lang, E.props,
                   E.visitor).order_by(E.id)  # fmt: skip
    if since:
        query = query.where(E.day >= since.isoformat())
    async with sql.session() as s:
        found = [Row._make(row) for row in (await s.execute(query)).all()]
    return [row._replace(path=_path(row.path)) for row in found]


def _people(rows: Iterable[Row], test: Callable[[Row], bool] = lambda row: True) -> set[Person]:
    return {row.person for row in rows if row.person and test(row)}


def _first(rows: Iterable[Row], field: str) -> dict[Person, str]:
    """Each person's first known value of a field; someone without one is "" — "no source", "no mark"."""
    found: dict[Person, str] = {}
    for row in rows:
        if row.person and not found.get(row.person):
            found[row.person] = getattr(row, field) or ""
    return found


def _top(values: Iterable[str]) -> list[dict[str, Any]]:
    return [{"value": value, "visitors": count} for value, count in Counter(values).most_common(TOP)]


def _goal(service: Service) -> Callable[[Row], bool]:
    return lambda row: row.service == service.slug and row.event in service.goals


def _acted(row: Row) -> bool:
    return any(_goal(service)(row) for service in SERVICES)


def _buckets(period: Period) -> tuple[list[str], Callable[[date, int], int]]:
    """The chart's columns and which one a (day, hour) falls into, counted from the period's first day."""
    if period.days == 1:
        return [f"{hour:02d}" for hour in range(24)], lambda day, hour: hour
    length = (period.end - period.start).days + 1
    if length <= DAILY_UP_TO:
        days = [(period.start + timedelta(days=i)).isoformat() for i in range(length)]
        return days, lambda day, hour: (day - period.start).days
    weeks = [(period.start + timedelta(days=i)).isoformat() for i in range(0, length, 7)]
    return weeks, lambda day, hour: (day - period.start).days // 7


def _series(rows: list[Row], previous: list[Row] | None, period: Period) -> list[dict[str, Any]]:
    labels, index = _buckets(period)

    def count(source: list[Row], shift: int) -> list[int]:
        counts = [0] * len(labels)
        seen: set[Person] = set()
        for row in source:
            if row.person is None or row.person in seen:
                continue
            seen.add(row.person)
            hour = datetime.fromtimestamp(row.at, BERLIN).hour
            counts[index(date.fromisoformat(row.day) + timedelta(days=shift), hour)] += 1
        return counts

    now = count(rows, 0)
    then: list[int | None] = [None] * len(labels) if previous is None else [*count(previous, period.days)]
    return [{"at": label, "visitors": a, "previous": b} for label, a, b in zip(labels, now, then, strict=True)]


def _totals(rows: list[Row], service: Service) -> dict[str, Any]:
    events = Counter(row.event for row in rows)
    return {
        "visitors": len(_people(rows)),
        "views": events[VIEW],
        "events": {name: events[name] for name in service.events},
    }


def _steps(*sets: tuple[str, set[Person]]) -> list[dict[str, Any]]:
    """A funnel: each step only of the people who took all the steps before it."""
    left, steps = sets[0][1], []
    for key, people in sets:
        left = left & people
        steps.append({"step": key, "visitors": len(left)})
    return steps


def _funnel(rows: list[Row], service: Service) -> list[dict[str, Any]]:
    visited = ("visited", _people(rows))
    if service is not SITE:
        return _steps(visited, ("goal", _people(rows, _goal(service))))
    opened = _people(rows, lambda row: row.event == VIEW and (row.path or "").startswith("/work/"))
    return _steps(visited, ("project", opened), ("action", _people(rows, lambda row: row.event in SITE.events)))


def _projects(rows: list[Row], everything: list[Row]) -> list[dict[str, Any]]:
    """By slug; the site adds the titles and the projects nobody opened. `goal` is null for a project that is
    not a connected service."""
    connected = {service.slug: service for service in SERVICES if service is not SITE}
    opened: dict[str, set[Person]] = {slug: set() for slug in connected}
    followed: dict[str, set[Person]] = {}
    # One pass: the addresses are the visitors' to invent, and there may be thousands of them.
    for row in rows:
        if row.person is None:
            continue
        if row.event == VIEW and (page := _PROJECT_PAGE.match(row.path or "")):
            opened.setdefault(page[1], set()).add(row.person)
        elif row.event == "project_open" and _SLUG.match(slug := str((row.props or {}).get("project"))):
            followed.setdefault(slug, set()).add(row.person)
    result: list[dict[str, Any]] = [
        {
            "slug": slug,
            # The project's link is on the home page too: some follow it without opening the page.
            "interested": len(opened.get(slug, set()) | followed.get(slug, set())),
            "followed": len(followed.get(slug, set())),
            "goal": len(_people(everything, _goal(connected[slug]))) if slug in connected else None,
        }
        for slug in opened.keys() | followed.keys()
    ]
    result.sort(key=lambda p: (-p["interested"], p["slug"]))
    return [p for i, p in enumerate(result) if i < PROJECTS or p["slug"] in connected]


def _feed(rows: list[Row]) -> list[dict[str, Any]]:
    fields = ("at", "service", "event", "path", "source", "ref", "country", "device", "props")
    return [{field: getattr(row, field) for field in fields} for row in reversed(rows[-FEED:])]


def _split(rows: list[Row], period: Period) -> tuple[list[Row], list[Row]]:
    start = period.start.isoformat()
    return [r for r in rows if r.day >= start], [r for r in rows if r.day < start]


def _by_now(before: list[Row], period: Period) -> list[Row]:
    """Today is not over: its totals are compared with yesterday up to the same time, not with the whole of it."""
    if period.days != 1:
        return before
    limit = int(datetime.now(UTC).timestamp()) - 86400
    return [row for row in before if row.at <= limit]


def _keep(rows: list[Row], service: Service, field: str, value: str) -> list[Row]:
    """Everything the matching people did. A mark belongs to a person on any service; the rest is read on this one."""
    own = [row for row in rows if row.service == service.slug]
    if field == "path":
        people = _people(own, lambda row: row.event == VIEW and row.path == value)
    else:
        people = {person for person, found in _first(rows if field == "ref" else own, field).items() if found == value}
    return [row for row in rows if row.person in people]


def _head(period: Period) -> dict[str, Any]:
    length = (period.end - period.start).days + 1
    unit = "hour" if period.days == 1 else "day" if length <= DAILY_UP_TO else "week"
    return {"days": period.days, "unit": unit, "from": period.start.isoformat(), "to": period.end.isoformat()}


def _build_service(rows: list[Row], service: Service, period: Period, where: tuple[str, str] | None) -> dict[str, Any]:
    if where:
        rows = _keep(rows, service, *where)
    everything, earlier = _split(rows, period)
    now = [row for row in everything if row.service == service.slug]
    before = [row for row in earlier if row.service == service.slug] if period.comparable(service) else None
    here = _people(now)
    marks = {person: ref for person, ref in _first(everything, "ref").items() if person in here}
    goal_props = [
        f"{key}={value}" for row in now if row.event in service.goals for key, value in (row.props or {}).items()
    ]
    return {
        "period": _head(period),
        "service": service.slug,
        "title": service.title,
        "now": _totals(now, service),
        "before": None if before is None else _totals(_by_now(before, period), service),
        "series": _series(now, before, period),
        "funnel": _funnel(now, service),
        "refs": _top(ref for ref in marks.values() if ref),
        "sources": _top(_first(now, "source").values()),
        "pages": _top(path for _, path in {(r.person, r.path) for r in now if r.person and r.event == VIEW and r.path}),
        "countries": _top(_first(now, "country").values()),
        "devices": _top(_first(now, "device").values()),
        "langs": _top(_first(now, "lang").values()),
        "goal_props": [{"value": value, "events": count} for value, count in Counter(goal_props).most_common(TOP)],
        "projects": _projects(now, everything) if service is SITE else None,
        "feed": _feed(now),
    }


def _build_overview(rows: list[Row], period: Period) -> dict[str, Any]:
    everything, earlier = _split(rows, period)
    on_site = _people(everything, lambda row: row.service == SITE.slug)
    services, journeys = [], []
    for service in SERVICES:
        now = [row for row in everything if row.service == service.slug]
        before = [row for row in earlier if row.service == service.slug] if period.comparable(service) else None
        here = _people(now)
        services.append(
            {
                "slug": service.slug,
                "title": service.title,
                "goals": list(service.goals),
                "now": _totals(now, service),
                "before": None if before is None else _totals(_by_now(before, period), service),
                "series": _series(now, before, period),
                "from_site": None if service is SITE else len(here & on_site),
            }
        )
        if service is not SITE:
            case = _people(everything, lambda row, s=service: row.event == VIEW and row.path == f"/work/{s.slug}")  # type: ignore[misc]
            steps = (("site", on_site), ("case", case), ("visited", here), ("goal", _people(now, _goal(service))))
            journeys.append({"slug": service.slug, "title": service.title, "steps": _steps(*steps)})
    acted = _people(everything, _acted)
    links: dict[str, set[Person]] = {}
    for person, ref in _first(everything, "ref").items():
        if ref:
            links.setdefault(ref, set()).add(person)
    ranked = sorted(((ref, len(people), len(people & acted)) for ref, people in links.items()),
                    key=lambda link: (-link[2], -link[1], link[0]))  # fmt: skip
    # Where to look closer: a mark may lead straight to a service, past the site.
    present = {service.slug: _people(everything, lambda row, s=service: row.service == s.slug) for service in SERVICES}  # type: ignore[misc]
    top = [
        {"ref": ref, "visitors": visitors, "acted": did,
         "service": max(present, key=lambda slug, r=ref: len(links[r] & present[slug]))}  # type: ignore[misc]
        for ref, visitors, did in ranked[:TOP]
    ]  # fmt: skip
    return {"period": _head(period), "services": services, "links": top, "journeys": journeys}


async def _period(days: int) -> tuple[Period, list[Row]]:
    today = datetime.now(UTC).astimezone(BERLIN).date()
    async with sql.session() as s:
        days_of = await s.execute(select(E.service, func.min(E.day)).group_by(E.service))
        first: dict[str, str] = dict(row._tuple() for row in days_of)
    start = (
        today - timedelta(days=days - 1) if days else date.fromisoformat(min(first.values(), default=today.isoformat()))
    )
    period = Period(days, start, today, first)
    return period, await _load(period.before)


async def overview(days: int) -> dict[str, Any]:
    period, rows = await _period(days)
    return await asyncio.to_thread(_build_overview, rows, period)


async def one_service(service: Service, days: int, where: tuple[str, str] | None = None) -> dict[str, Any]:
    period, rows = await _period(days)
    return await asyncio.to_thread(_build_service, rows, service, period, where)


def spread(moments: Iterable[datetime], period: dict[str, Any]) -> list[int] | None:
    """Other times of the owner's (applications sent) in the same columns as `series`; none within one day."""
    span = Period(period["days"], date.fromisoformat(period["from"]), date.fromisoformat(period["to"]), {})
    if span.days == 1:
        return None
    labels, index = _buckets(span)
    counts = [0] * len(labels)
    for moment in moments:
        local = (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(BERLIN)
        if span.start <= local.date() <= span.end:
            counts[index(local.date(), local.hour)] += 1
    return counts
