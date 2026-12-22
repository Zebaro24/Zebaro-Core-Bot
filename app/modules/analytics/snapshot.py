"""What a service says about itself: its people and how much they use it (docs/contracts/analytics.md → Snapshot).

Separate from the visits on purpose: these are signed-in accounts the service knows by name, and nothing
ties them to an anonymous visitor. The service names its own numbers, so a new one needs no code here.
The totals of each day are kept, for growth; the list of people only as last sent, so whoever deleted
the account is gone with the next snapshot.
"""

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import BigInteger, Index, String, delete, select
from sqlalchemy.orm import Mapped, mapped_column

from app.core import sql
from app.core.sql import Base, Json
from app.modules.analytics.models import AnalyticsEvent, PropFloat, PropKey
from app.modules.analytics.service import KEEP_DAYS, berlin_day, day_salt

logger = logging.getLogger("services.analytics")

WEEKS = 12
GROWTH_DAYS = 30

Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40, pattern=r"^[^\x00-\x1f]+$")
]
Number = Annotated[int, Field(ge=0, le=10**12)] | PropFloat


class Metric(BaseModel):
    model_config = ConfigDict(extra="ignore")
    key: PropKey
    title: Label
    value: Number


class Step(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: Label
    value: Annotated[int, Field(ge=0)]


class Column(BaseModel):
    model_config = ConfigDict(extra="ignore")
    key: PropKey
    title: Label


class PersonIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00-\x1f]+$")
    ]
    last_active: date | None = None
    values: dict[PropKey, Number] = Field(default_factory=dict, max_length=8)


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="ignore")
    metrics: list[Metric] = Field(min_length=1, max_length=12)
    chart: PropKey | None = None  # the metric drawn by weeks
    funnel: list[Step] = Field(default_factory=list, max_length=6)
    columns: list[Column] = Field(default_factory=list, max_length=8)
    people: list[PersonIn] = Field(default_factory=list, max_length=500)


class SnapshotDelivery(BaseModel):
    model_config = ConfigDict(extra="ignore")
    key: str = Field(min_length=1, max_length=200)
    snapshot: Snapshot


class AnalyticsSnapshot(Base):
    """The last snapshot of a day, without the people."""

    __tablename__ = "analytics_snapshots"
    __table_args__ = (Index("ix_analytics_snapshots_day", "day"),)

    service: Mapped[str] = mapped_column(String(40), primary_key=True)
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    at: Mapped[int] = mapped_column(BigInteger)
    data: Mapped[Any] = mapped_column(Json, nullable=False)


def _people_key(slug: str) -> str:
    return f"analytics_people:{slug}"


async def keep(slug: str, snapshot: Snapshot, now: datetime) -> None:
    data = snapshot.model_dump(mode="json", exclude={"people"})
    day = berlin_day(now)
    async with sql.session() as s:
        row = await s.get(AnalyticsSnapshot, (slug, day))
        if row is None:
            s.add(AnalyticsSnapshot(service=slug, day=day, at=int(now.timestamp()), data=data))
        else:
            row.at, row.data = int(now.timestamp()), data
        await s.commit()
    await sql.kv_merge(_people_key(slug), {"people": snapshot.model_dump(mode="json")["people"]})


async def read(slug: str) -> dict[str, Any] | None:
    """The latest snapshot with growth and the chart, or None if the service has never sent one."""
    today = datetime.now(UTC)
    since = berlin_day(today - timedelta(weeks=WEEKS))
    async with sql.session() as s:
        rows = list(
            await s.scalars(
                select(AnalyticsSnapshot)
                .where(AnalyticsSnapshot.service == slug, AnalyticsSnapshot.day >= since)
                .order_by(AnalyticsSnapshot.day)
            )
        )
        if not rows:
            return None
    last = rows[-1]
    past_day = berlin_day(today - timedelta(days=GROWTH_DAYS))
    past = next((row for row in reversed(rows) if row.day <= past_day), None)
    before = {metric["key"]: metric["value"] for metric in past.data["metrics"]} if past else {}

    weeks: dict[str, Any] = {}
    for row in rows:
        monday = date.fromisoformat(row.day) - timedelta(days=date.fromisoformat(row.day).weekday())
        value = next((m["value"] for m in row.data["metrics"] if m["key"] == last.data["chart"]), None)
        if value is not None:
            weeks[monday.isoformat()] = value  # the week's last snapshot wins

    stored = await sql.kv_get(_people_key(slug))
    return {
        "at": last.at,
        "metrics": [{**metric, "before": before.get(metric["key"])} for metric in last.data["metrics"]],
        "chart": {
            "title": next((m["title"] for m in last.data["metrics"] if m["key"] == last.data["chart"]), None),
            "weeks": [{"at": at, "value": value} for at, value in weeks.items()],
        },
        "funnel": last.data["funnel"],
        "columns": last.data["columns"],
        "people": (stored or {}).get("people", []),
    }


async def nightly() -> None:
    """Just after midnight: yesterday's salt goes even if nobody comes today, and so do old events."""
    now = datetime.now(UTC)
    oldest = berlin_day(now - timedelta(days=KEEP_DAYS))
    try:
        await day_salt(berlin_day(now))
        async with sql.session() as s:
            await s.execute(delete(AnalyticsEvent).where(AnalyticsEvent.day < oldest))
            await s.execute(delete(AnalyticsSnapshot).where(AnalyticsSnapshot.day < oldest))
            await s.commit()
    except sql.UNAVAILABLE as e:
        logger.warning("Analytics clean-up failed: %s", type(e).__name__)
