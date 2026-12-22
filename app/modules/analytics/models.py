"""An event as it arrives and as it is kept (docs/contracts/analytics.md)."""

import re
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import BigInteger, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.sql import Base, Json

UTM = ("source", "medium", "campaign", "term", "content")
MARK_LENGTH = 64

# PostgreSQL refuses NUL in text; the rest of the control characters have no business here either.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_HOST = re.compile(r"^[a-z0-9.-]+$")

Name = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
PropKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,23}$")]
PropText = Annotated[str, StringConstraints(max_length=100)]
PropFloat = Annotated[float, Field(allow_inf_nan=False)]


def clean(value: str, length: int) -> str | None:
    return _CONTROL.sub("", value).strip()[:length] or None


class Event(BaseModel):
    """What the script on a page (or a service) says. Unknown fields are ignored: the contract only adds."""

    model_config = ConfigDict(extra="ignore")

    name: Name
    path: str | None = Field(default=None, max_length=500, pattern=r"^/")
    source: str | None = Field(default=None, max_length=255)
    ref: str | None = Field(default=None, max_length=500)
    utm: dict[str, str] = Field(default_factory=dict, max_length=10)
    lang: str | None = Field(default=None, max_length=35)
    props: dict[PropKey, bool | int | PropFloat | PropText] = Field(default_factory=dict, max_length=8)
    # A service without a site: its own id of the person, hashed like everything else.
    user: str | None = Field(default=None, max_length=128)

    @field_validator("path")
    @classmethod
    def _path_only(cls, value: str | None) -> str | None:
        # The script sends no query; whatever comes, none is kept (it may hold a token or an e-mail).
        return None if value is None else clean(re.split(r"[?#]", value, maxsplit=1)[0], 300)

    @field_validator("source")
    @classmethod
    def _host_only(cls, value: str | None) -> str | None:
        host = (value or "").lower().removeprefix("www.")
        return host if _HOST.match(host) else None

    @field_validator("ref")
    @classmethod
    def _mark(cls, value: str | None) -> str | None:
        return None if value is None else clean(value, MARK_LENGTH)

    @field_validator("utm")
    @classmethod
    def _known_utm(cls, value: dict[str, str]) -> dict[str, str]:
        marks = {key: clean(value[key], MARK_LENGTH) for key in UTM if key in value}
        return {key: mark for key, mark in marks.items() if mark}

    @field_validator("lang")
    @classmethod
    def _language(cls, value: str | None) -> str | None:
        found = re.match(r"^([a-z]{2,3})\b", (value or "").lower())
        return found[1] if found else None

    @field_validator("props")
    @classmethod
    def _clean_props(cls, value: dict[str, Any]) -> dict[str, Any]:
        return {key: _CONTROL.sub("", item) if isinstance(item, str) else item for key, item in value.items()}


class Delivery(BaseModel):
    """The body of POST /analytics/event: the event and what the site's server knows about its sender."""

    model_config = ConfigDict(extra="ignore")

    event: Event
    origin: str | None = Field(default=None, max_length=255)
    key: str | None = Field(default=None, max_length=200)
    ip: str | None = Field(default=None, max_length=64)
    agent: str = Field(default="", max_length=1000)
    country: str | None = Field(default=None, max_length=8)

    @field_validator("country")
    @classmethod
    def _country(cls, value: str | None) -> str | None:
        # Cloudflare's XX is "unknown", T1 is Tor.
        return value if value and re.match(r"^[A-Z]{2}$", value) and value != "XX" else None


class AnalyticsEvent(Base):
    """One view or event. `visitor` is a day's hash: the same person tomorrow is another one."""

    __tablename__ = "analytics_events"
    __table_args__ = (
        Index("ix_analytics_events_day", "day", "service"),
        Index("ix_analytics_events_event", "service", "event", "day"),
        Index("ix_analytics_events_visitor", "day", "visitor"),
    )

    # SQLite counts up only an INTEGER key.
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    at: Mapped[int] = mapped_column(BigInteger)
    day: Mapped[str] = mapped_column(String(10))  # YYYY-MM-DD, Europe/Berlin
    service: Mapped[str] = mapped_column(String(40))
    event: Mapped[str] = mapped_column(String(40))
    path: Mapped[str | None] = mapped_column(String(300))
    source: Mapped[str | None] = mapped_column(String(255))
    ref: Mapped[str | None] = mapped_column(String(MARK_LENGTH))
    utm: Mapped[Any] = mapped_column(Json, nullable=True)
    country: Mapped[str | None] = mapped_column(String(2))
    device: Mapped[str | None] = mapped_column(String(10))
    browser: Mapped[str | None] = mapped_column(String(20))
    lang: Mapped[str | None] = mapped_column(String(3))
    props: Mapped[Any] = mapped_column(Json, nullable=True)
    visitor: Mapped[str | None] = mapped_column(String(16))
