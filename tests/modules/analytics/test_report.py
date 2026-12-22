import sys
from datetime import UTC, date, datetime, timedelta
from unittest.mock import MagicMock

import pytest
import pytest_asyncio

if "app.core.config" not in sys.modules:
    sys.modules["app.core.config"] = MagicMock(settings=MagicMock())

from app.modules.analytics import registry, report, snapshot
from app.modules.analytics.models import AnalyticsEvent
from app.modules.analytics.service import BERLIN

TODAY = datetime.now(UTC).astimezone(BERLIN).date()
BENTO = registry.SERVICES[1]


def _event(who, name="view", *, ago=0, service="zebaro-dev", **fields):
    day = TODAY - timedelta(days=ago)
    at = int(datetime(day.year, day.month, day.day, 12, tzinfo=BERLIN).timestamp())
    fields = {"device": "desktop", "country": "AT", "lang": "en", **fields}
    return AnalyticsEvent(at=at, day=day.isoformat(), service=service, event=name, visitor=who, **fields)


@pytest_asyncio.fixture
async def visits(sql_db):
    """anna: CV → site → Bento's case → demo; boris: LinkedIn, only looks; clara: straight to Bento; anna again
    40 days ago (another person then)."""
    rows = [
        _event("anna", path="/", ref="cv-python", source="linkedin.com"),
        _event("anna", path="/uk/work/bento"),
        _event("anna", "project_open", path="/work/bento", props={"project": "bento", "kind": "demo"}),
        _event("anna", path="/", service="bento", source="zebaro.dev"),
        _event("anna", "demo_start", path="/", service="bento", props={"locale": "uk"}),
        _event("boris", path="/", ref="linkedin", source="linkedin.com", device="mobile", ago=1),
        _event("boris", path="/work", device="mobile", ago=1),
        _event("clara", path="/", service="bento", country=None),
        _event(None, "project_open", props={"project": "pixel-battle", "kind": "repo"}),
        _event("anna", path="/", ago=40),
        _event("dan", path="/", ago=70),
    ]
    async with sql_db.session() as s:
        s.add_all(rows)
        await s.commit()


def _values(table):
    return {row["value"]: row["visitors"] for row in table}


@pytest.mark.asyncio
async def test_the_overview_keeps_the_services_apart(visits):
    data = await report.overview(30)
    site, bento = data["services"]
    assert (site["slug"], site["now"]["visitors"], site["now"]["views"]) == ("zebaro-dev", 2, 4)
    assert (site["before"]["visitors"], len(site["series"])) == (1, 30)
    # Bento has been counted for one day: nothing to compare with yet.
    assert bento["before"] is None
    assert bento["series"][0]["previous"] is None
    assert (bento["now"]["visitors"], bento["now"]["events"], bento["from_site"]) == (2, {"demo_start": 1}, 1)
    assert data["links"] == [
        {"ref": "cv-python", "visitors": 1, "acted": 1, "service": "zebaro-dev"},
        {"ref": "linkedin", "visitors": 1, "acted": 0, "service": "zebaro-dev"},
    ]
    [journey] = data["journeys"]
    assert [step["visitors"] for step in journey["steps"]] == [2, 1, 1, 1]


@pytest.mark.asyncio
async def test_a_service_page(visits):
    data = await report.one_service(registry.SITE, 30)
    assert _values(data["pages"]) == {"/": 2, "/work/bento": 1, "/work": 1}
    assert _values(data["devices"]) == {"desktop": 1, "mobile": 1}
    assert [step["visitors"] for step in data["funnel"]] == [2, 1, 1]
    [bento] = data["projects"]
    assert bento == {"slug": "bento", "interested": 1, "followed": 1, "goal": 1}
    # Pixel Battle was followed by nobody known: an event without a visitor is an event, not a person.
    assert data["now"]["events"]["project_open"] == 2
    assert data["series"][-1] == {"at": TODAY.isoformat(), "visitors": 1, "previous": 0}
    assert sum(column["previous"] for column in data["series"]) == 1


@pytest.mark.asyncio
async def test_bento_knows_where_its_people_came_from(visits):
    data = await report.one_service(BENTO, 7)
    assert _values(data["sources"]) == {"zebaro.dev": 1, "": 1}
    assert _values(data["refs"]) == {"cv-python": 1}  # the mark of the link that opened the site that day
    assert _values(data["countries"]) == {"AT": 1, "": 1}
    assert data["goal_props"] == [{"value": "locale=uk", "events": 1}]
    assert data["projects"] is None


@pytest.mark.parametrize(
    "field,value,visitors,views",
    [
        ("ref", "cv-python", 1, 2),
        ("path", "/work", 1, 2),
        ("device", "mobile", 1, 2),
        ("country", "", 0, 0),
        ("ref", "x", 0, 0),
    ],
)
@pytest.mark.asyncio
async def test_a_filter_keeps_whole_people(visits, field, value, visitors, views):
    data = await report.one_service(registry.SITE, 30, (field, value))
    assert (data["now"]["visitors"], data["now"]["views"]) == (visitors, views)


@pytest.mark.asyncio
async def test_a_mark_follows_the_person_to_another_service(visits):
    data = await report.one_service(BENTO, 30, ("ref", "cv-python"))
    assert (data["now"]["visitors"], data["now"]["events"]["demo_start"]) == (1, 1)


@pytest.mark.parametrize("days,columns", [(1, 24), (7, 7), (0, 11)])
@pytest.mark.asyncio
async def test_periods(visits, days, columns):
    data = await report.one_service(registry.SITE, days)
    assert len(data["series"]) == columns
    assert (data["before"] is None) == (days == 0)
    assert sum(column["visitors"] for column in data["series"]) == data["now"]["visitors"]


@pytest.mark.asyncio
async def test_nothing_yet(sql_db):
    data = await report.one_service(registry.SITE, 0)
    assert (data["now"]["visitors"], len(data["series"]), data["feed"]) == (0, 1, [])
    assert (await report.overview(7))["links"] == []


@pytest.mark.asyncio
async def test_today_is_compared_with_yesterday_by_this_time(sql_db):
    now = datetime.now(UTC)
    yesterday = now - timedelta(days=1)
    rows = [_event("old", path="/", ago=5), _event("today", path="/")]
    rows += [_event("then", path="/", ago=1), _event("later", path="/", ago=1)]
    rows[2].at = int((yesterday - timedelta(seconds=60)).timestamp())
    rows[3].at = int((yesterday + timedelta(seconds=60)).timestamp())
    async with sql_db.session() as s:
        s.add_all(rows)
        await s.commit()
    data = await report.one_service(registry.SITE, 1)
    assert data["before"]["visitors"] == 1
    assert sum(column["previous"] for column in data["series"]) == 2  # the chart shows the whole of yesterday


@pytest.mark.asyncio
async def test_people_who_only_open_and_people_who_only_follow_are_different_people(sql_db):
    follow = {"props": {"project": "bento", "kind": "demo"}}
    async with sql_db.session() as s:
        s.add_all([_event(f"open{i}", path="/work/bento") for i in range(5)])
        s.add_all([_event(f"follow{i}", "project_open", path="/", **follow) for i in range(3)])
        await s.commit()
    [bento] = (await report.one_service(registry.SITE, 7))["projects"]
    assert (bento["interested"], bento["followed"]) == (8, 3)


@pytest.mark.asyncio
async def test_a_mark_that_leads_past_the_site_points_at_its_service(sql_db):
    async with sql_db.session() as s:
        s.add(_event("dora", path="/", service="bento", ref="chat"))
        await s.commit()
    [link] = (await report.overview(30))["links"]
    assert (link["ref"], link["service"]) == ("chat", "bento")


@pytest.mark.asyncio
async def test_invented_addresses_do_not_flood_the_projects(sql_db):
    async with sql_db.session() as s:
        s.add_all([_event(f"v{i}", path=f"/work/made-up-{i}") for i in range(200)])
        s.add(_event("x", path="/work/a/b c"))
        await s.commit()
    projects = (await report.one_service(registry.SITE, 7))["projects"]
    assert len(projects) <= report.PROJECTS + 1
    assert "bento" in {p["slug"] for p in projects}


def test_a_long_time_is_drawn_by_weeks():
    period = report.Period(0, date(2026, 1, 1), date(2026, 12, 31), {})
    labels, index = report._buckets(period)
    assert len(labels) == 53
    assert index(date(2026, 12, 31), 0) == 52


def test_applications_fall_into_the_charts_columns():
    period = {"days": 7, "from": "2026-12-16", "to": "2026-12-22"}
    # Stored naive UTC: 23:30 on the 21st is already the 22nd in Berlin.
    moments = [datetime(2026, 12, 16, 9), datetime(2026, 12, 21, 23, 30), datetime(2026, 12, 1)]
    assert report.spread(moments, period) == [1, 0, 0, 0, 0, 0, 1]
    assert report.spread(moments, {**period, "days": 1}) is None


def _snapshot(clients, people=()):
    metrics = [
        {"key": "clients", "title": "Клиенты", "value": clients},
        {"key": "active", "title": "Активны", "value": 1},
    ]
    columns = [{"key": "tasks", "title": "Задачи"}]
    body = {"metrics": metrics, "chart": "active", "columns": columns, "people": list(people)}
    return snapshot.Snapshot.model_validate(body)


@pytest.mark.asyncio
async def test_a_snapshot_shows_growth_and_only_the_people_last_sent(sql_db):
    now = datetime.now(UTC)
    assert await snapshot.read("bento") is None
    anna = {"name": "@anna", "last_active": "2026-12-22", "values": {"tasks": 5}}
    await snapshot.keep("bento", _snapshot(3, [anna, {"name": "@gone"}]), now - timedelta(days=31))
    await snapshot.keep("bento", _snapshot(4, [anna]), now)
    await snapshot.keep("bento", _snapshot(5, [anna]), now)
    data = await snapshot.read("bento")
    assert data is not None
    assert (data["metrics"][0]["value"], data["metrics"][0]["before"]) == (5, 3)
    assert [person["name"] for person in data["people"]] == ["@anna"]
    assert data["chart"]["title"] == "Активны"
    assert len(data["chart"]["weeks"]) == 2
