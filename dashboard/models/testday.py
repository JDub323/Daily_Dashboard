"""What crosses HTTP for test day: `GET` and `POST /api/testday`.

Its own module for the reason `profile.py` is: several branches edit `api.py`
at once and none of them needs to see this.

The phone gets everything it needs to run the day with the laptop off: the
battery (from testday.toml), the regions to re-rate (from athlete.toml), and
every past test day. The change from the last result and from the first is
worked out on the phone as each number is typed, from those days -- weekly
rows, so all of them is a few kilobytes for a year.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import Field, model_validator

from .common import Base

Better = Literal["higher", "lower"]


class TestResult(Base):
    __test__ = False  # not a pytest class, whatever the name says

    test: str
    part: str = ""
    """`left` / `right` for a test with sides, a region key for a re-rate,
    '' otherwise."""

    value: float
    unit: str


class TestDay(Base):
    __test__ = False  # not a pytest class, whatever the name says

    date: dt.date
    sleep_h: float | None = None
    fed_h: float | None = None
    note: str = ""
    results: list[TestResult] = Field(default_factory=list)


class TestDef(Base):
    """One test from testday.toml, as the phone draws it."""

    __test__ = False  # not a pytest class, whatever the name says

    id: str
    name: str
    stat: str | None = None
    unit: str
    better: Better
    step: float
    sides: bool = False
    asymmetry: float | None = None
    """Percent apart, left against right, past which it is flagged."""

    how: str = ""


class RerateRegion(Base):
    id: str
    """The region's key in athlete.toml."""

    health: float | None = None
    """What it is rated now: the latest re-rate, or the file's own score when
    that is newer or there is none. None for a region tracked by a gate that
    was never re-rated."""

    file_health: float | None = None
    """athlete.toml's own score, which the first re-rate is read against."""

    source: Literal["file", "typed"] = "file"
    rated: dt.date | None = None
    """The re-rate's date, when `source` is `typed`."""


class TestPanel(Base):
    __test__ = False  # not a pytest class, whatever the name says

    date: dt.date
    window: str = ""
    """athlete.toml's `[measuring].test_window`, in its own words."""

    weekday: str | None = None
    """testday.toml's `[day].weekday`, lower case: the day the phone puts the
    tab on its bar. None when the file does not load."""

    minutes: int = 30
    protocol: list[TestDef] = Field(default_factory=list)
    regions: list[RerateRegion] = Field(default_factory=list)
    rerate_drop: float | None = None
    """A region re-rated this many points under its last rating is flagged."""

    days: list[TestDay] = Field(default_factory=list)
    """Every test day on record, oldest first, `date` among them if it has
    anything yet."""

    sleep_watch: float | None = None
    """The watch's sleep for the night before `date`, to start the box at."""

    error: str | None = None
    """Why the battery is empty: testday.toml or athlete.toml does not load."""


class ResultWrite(Base):
    test: str = Field(min_length=1, max_length=32)
    part: str = Field(default="", max_length=32)
    value: float | None = Field(default=None, ge=0)
    """None deletes the result: a number typed into the wrong box."""


class TestDayRequest(Base):
    """One write to a test day. Every field but the date is optional, and an
    absent one is left alone: the phone posts each test as it is done, and a
    heart check posted at 3pm must not blank the conditions posted at 2:55."""

    __test__ = False  # not a pytest class, whatever the name says

    date: dt.date
    sleep_h: float | None = Field(default=None, ge=0, le=16)
    fed_h: float | None = Field(default=None, ge=0, le=24)
    note: str | None = Field(default=None, max_length=280)
    results: list[ResultWrite] = Field(default_factory=list, max_length=64)

    @model_validator(mode="after")
    def _says_something(self) -> TestDayRequest:
        keys = [(r.test, r.part) for r in self.results]
        if len(keys) != len(set(keys)):
            raise ValueError("a result is named twice")
        return self
