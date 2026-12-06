"""What crosses HTTP for the athlete profile: `GET /api/athlete`.

Its own module rather than more of `api.py`, for the plain reason that several
branches are editing `api.py` at once and none of them needs to see this. It
follows the same rules as `api.py`: a shape the panel reads, not a table.

The file's own sections (`Athlete`, `Training`, ...) are sent as they were
read -- the panel lays them out and nothing about them needs deriving. What is
derived is everything with a date and a number in it, which comes from the
database: the weight, the watch's figures, the hexes. Each of those carries
where it came from, because a number on this page is one of four things -- you
typed it, the watch measured it, the scale did, or it is an estimate -- and
they are not equally believable.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Literal

from pydantic import Field

from .common import Base

Source = Literal["file", "watch", "scale", "typed", "estimate"]
"""Where a number came from. `file` is athlete.toml; `typed` is a hand entry in
the database (a weigh-in typed on the phone); `watch` and `scale` are measured;
`estimate` is arithmetic on any of those."""


class ProfileState(StrEnum):
    ok = "ok"
    missing = "missing"
    """No athlete.toml. A normal state -- a fresh clone has none, since the
    file is gitignored -- and the view says so in one line rather than as an
    error."""

    invalid = "invalid"
    """The file is there and does not load. The view prints why, loudly,
    because the alternative is a profile that silently stops updating."""


class Figure(Base):
    """One measured number for the tale of the tape."""

    value: float
    source: Source
    date: dt.date | None = None
    """The latest reading the figure rests on."""

    count: int | None = None
    """How many readings it is a mean of, when it is one."""


class Watch(Base):
    """The tape's measured half. Each is None until there is enough of it."""

    resting_hr: Figure | None = None
    vo2max: Figure | None = None
    sleep_hours: Figure | None = None


class CardBout(Base):
    n: int
    date: dt.date
    confirmed: bool
    rounds: int
    round_s: int
    rest_s: int
    weigh_in: str = ""
    days_out: int | None = None
    """None once the bout has happened -- the same rule as the plan's
    countdown."""


class WeightPoint(Base):
    date: dt.date
    lb: float
    source: Source


class WeightView(Base):
    """The scale against the class, and the line from here to the walk-around.

    `now_lb` is the same smoothed figure the health panel shows, on purpose:
    two different "current weights" on one tab would be a question nobody
    should have to ask.
    """

    points: list[WeightPoint] = Field(default_factory=list)
    now_lb: float | None = None
    rate_lb_week: float | None = None
    """The four-week slope, as on the health panel. Negative is losing."""

    class_lb: float
    """0 when the file sets none -- the example's placeholder."""
    walk_around_lb: float | None = None
    """None when there is no class to sit above."""
    walk_around_by: dt.date | None = None
    walk_around_source: Source = "file"
    """`file` when athlete.toml names the target, `estimate` when it is the
    class plus a water cut."""

    needs_lb_week: float | None = None
    """What it takes to reach the walk-around by its date, from `now_lb`.
    Positive is a loss. None once the date has passed or with no weight."""

    lowest_trained_well_lb: float | None = None
    last_weigh_in_lb: float | None = None
    bouts: list[dt.date] = Field(default_factory=list)


class GateView(Base):
    n: int
    unlocks: str
    check: str
    passed: bool
    next: bool
    """The first gate not yet passed -- the one being worked toward."""


class ConstraintView(Base):
    id: str
    region: str
    kind: str
    since: dt.date
    status: str
    gate_passed: int
    gate_as_of: dt.date | None = None
    gates: list[GateView] = Field(default_factory=list)
    blocks: list[str] = Field(default_factory=list)
    pain: dict[str, float] = Field(default_factory=dict)
    pain_as_of: dt.date | None = None
    feels: str = ""
    rehab: str = ""


class RegionView(Base):
    id: str
    """The region's key in athlete.toml -- `wrists`, `ankle_right`. The panel
    places it on the body map from the key, so a region it has no place for
    still appears in the table."""

    health: float | None = None
    source: Source = "file"
    """`typed` when `health` is a test-day re-rate newer than the file."""

    rated: dt.date | None = None
    """The re-rate's date, when it is one."""

    gate: str | None = None
    """`G3` for a region tracked by a gate rather than a 0-10 score."""

    history: list[str] = Field(default_factory=list)
    now: str = ""
    watch: str = ""
    trigger: str = ""
    fix: str = ""
    note: str = ""


class ProfileFlag(Base):
    """One thing test day says is wrong: a region re-rated down two points, or
    a test's sides too far apart. Facts, said once, on the body panel."""

    kind: Literal["region", "asymmetry"]
    key: str
    """The region, or the test."""

    date: dt.date
    text: str


class HexAxis(Base):
    id: str
    label: str
    value: float | None = None
    """0-100. None is a spoke with no input, which is drawn dashed and is never
    the same picture as a zero."""

    absent: str | None = None
    """Which kind of nothing a None is, in words."""

    reading: str | None = None
    """What the value rests on, in words: `263 min`, `3.7 of 5`."""


class Hex(Base):
    axes: list[HexAxis]
    start: dt.date | None = None
    end: dt.date | None = None
    note: str | None = None
    """One line under the hex: the window, and anything wrong with it."""


class FuelPlan(Base):
    """The week's fuel target and the working behind it -- `athlete.fuel_plan`.

    Set on the Sunday and held to Saturday. Every figure is None when the logs
    are too thin to say it, and `absent` says which."""

    week_of: dt.date
    window_start: dt.date
    window_end: dt.date

    maintenance_kcal: float | None = None
    intake_kcal: float | None = None
    """Mean logged kcal a day over the window's logged days."""
    intake_days: int = 0
    weight_lb_week: float | None = None
    """The scale's slope over the window. Negative is losing."""
    weighings: int = 0
    watch_kcal: float | None = None
    """The watch's mean burn over the same days: a check, never an input."""

    now_lb: float | None = None
    walk_around_lb: float | None = None
    walk_around_by: dt.date | None = None
    pace_lb_week: float | None = None
    """What reaching the walk-around on time takes. Positive is a loss."""
    deficit_kcal: float = 0.0
    """kcal a day under maintenance, 0 to `health.MAX_DEFICIT`."""
    capped: bool = False
    """The pace asked for more than `MAX_DEFICIT` and got that instead."""

    target_kcal: float | None = None
    protein_g: float | None = None
    carbs_g: float | None = None
    fat_g: float | None = None
    fat_share: float
    """Fat's share of the day's grams."""

    absent: str | None = None


class StatDef(Base):
    """One stat from stats.toml, for its "why" box."""

    id: str
    name: str
    question: str
    why: str
    free: str = ""
    tested_by: str = ""
    old_school: str = ""
    moves_with: str = ""


class AthleteProfile(Base):
    state: ProfileState
    file: str
    """The file's name, so the missing state can say which file."""

    error: str | None = None
    as_of: dt.date | None = None

    # The file, as read. `dict` rather than the file's own models so this
    # module does not import the loader -- the shapes are documented once, in
    # dashboard/athlete.py, and the panel reads them by name.
    athlete: dict | None = None
    record: dict | None = None
    tournament: dict | None = None
    training: dict | None = None
    goals: dict | None = None
    numbers: dict | None = None

    card: list[CardBout] = Field(default_factory=list)
    watch: Watch = Field(default_factory=Watch)
    weight: WeightView | None = None
    regions: list[RegionView] = Field(default_factory=list)
    constraints: list[ConstraintView] = Field(default_factory=list)
    flags: list[ProfileFlag] = Field(default_factory=list)

    capacity: Hex | None = None
    investment: Hex | None = None
    fuel: Hex | None = None
    fuel_plan: FuelPlan | None = None
    stats: list[StatDef] = Field(default_factory=list)
