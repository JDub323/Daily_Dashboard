"""Test day: the weekly battery, and the Capacity hex it fills.

Three pieces:

- `testday.toml` -- the protocol. What each test is: its unit, which stat it
  feeds, which way is better, how big a change is a real one. Hand-edited and
  tracked, read here and never written. Strict like the other two files: a
  misspelt key refuses to load.
- the database -- `test_day` (the conditions) and `test_result` (one number
  each), migration 49. Every result has a date and a unit; nothing measured is
  kept in a file.
- this module -- the phone's panel, the write, and the three things the
  profile reads off the rows: the Capacity hex, the body regions' current
  ratings, and the flags.

--- against his own first result ------------------------------------------

A spoke is never a population norm. Each test's first result scores 50, and
`step` percent better than that scores 100 (worse, 0). A stat is the plain
mean of whichever of its tests have a result, the rule the health rail
follows: no weights, no gaps filled. A stat no test on the day measures
(Craft, Recovery) is a dashed spoke with its own words from `[untested]`,
never a zero -- the opposite fact.

A unit is stored with every row and only rows in the protocol's current unit
are compared, so a test whose unit is changed in the file starts a new
baseline instead of comparing inches with centimetres.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import statistics
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import Field, model_validator

from .models import profile as p
from .models import testday as t
from .models.common import Base, HealthMetric

if TYPE_CHECKING:
    from .athlete import AthleteFile, StatsFile
    from .config import Settings
    from .db.repository import Repository

log = logging.getLogger(__name__)

KEY = r"^[a-z][a-z0-9_]*$"

RERATE = "body"
"""The test id a body re-rate is stored under; its `part` is the region."""

RERATE_UNIT = "0-10"
SIDES = ("left", "right")


# --- testday.toml ---------------------------------------------------------------


class TestSpec(Base):
    __test__ = False  # not a pytest class, whatever the name says

    id: str = Field(pattern=KEY, max_length=32)
    name: str = Field(min_length=1)
    stat: str | None = None
    unit: str = Field(min_length=1, max_length=16)
    better: Literal["higher", "lower"]
    step: float = Field(gt=0)
    sides: bool = False
    asymmetry: float | None = Field(default=None, gt=0, lt=100)
    """Percent apart, left against right, past which the profile flags it."""

    metric: HealthMetric | None = None
    """Also written to this health series (the jump, to `vert_jump`)."""

    how: str = ""

    @model_validator(mode="after")
    def _fits(self) -> TestSpec:
        if self.asymmetry is not None and not self.sides:
            raise ValueError(f"[[test]] {self.id!r}: asymmetry needs sides = true")
        if self.metric is not None and self.sides:
            raise ValueError(
                f"[[test]] {self.id!r}: a test with sides cannot feed one health series"
            )
        return self


class Rerate(Base):
    stat: str | None = None
    step: float = Field(default=1.0, gt=0)
    """Points of the regions' mean rating that move the spoke 50."""

    drop: float = Field(default=2.0, gt=0)
    """A region down this many points from its last rating is flagged."""


Weekday = Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


class DaySpec(Base):
    weekday: Weekday = "sunday"
    """The day the test tab is on the phone's bar."""

    minutes: int = Field(default=30, ge=5, le=120)


class TestdayFile(Base):
    day: DaySpec = Field(default_factory=DaySpec)
    test: list[TestSpec] = Field(default_factory=list)
    rerate: Rerate | None = None
    untested: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _ids(self) -> TestdayFile:
        ids = [spec.id for spec in self.test]
        if len(ids) != len(set(ids)):
            raise ValueError(f"[[test]] ids repeat: {ids}")
        if RERATE in ids:
            raise ValueError(f"[[test]] id {RERATE!r} is the body re-rate's")
        return self

    def spec(self, test: str) -> TestSpec | None:
        return next((spec for spec in self.test if spec.id == test), None)

    def against(self, feeds: StatsFile) -> TestdayFile:
        """Check the file against stats.toml: every stat named is a stat, and
        every stat has a test or an `[untested]` line -- the rule `[feeds]`
        follows, for the same reason. A stat left out would be a dashed spoke
        that says nothing about why."""
        known = [stat.id for stat in feeds.stat]
        named = {spec.stat for spec in self.test if spec.stat}
        if self.rerate and self.rerate.stat:
            named.add(self.rerate.stat)
        if unknown := (named | set(self.untested)) - set(known):
            raise ValueError(f"testday.toml names {sorted(unknown)}, not a [[stat]]")
        if both := named & set(self.untested):
            raise ValueError(f"testday.toml: {sorted(both)} has tests and an [untested] line")
        if missing := [s for s in known if s not in named and s not in self.untested]:
            raise ValueError(f"testday.toml says nothing about {missing}")
        return self


def load(path: Path) -> TestdayFile:
    """Read testday.toml. Tracked, so absent is a broken checkout and raises."""
    return TestdayFile(**tomllib.loads(path.read_text(encoding="utf-8")))


_cache: tuple[Path, float, TestdayFile] | None = None


def protocol(path: Path, feeds: StatsFile) -> TestdayFile:
    """`load`, cached on the file's mtime, checked against stats.toml every
    time (that file has its own cache)."""
    global _cache
    stamp = path.stat().st_mtime
    if _cache is None or _cache[:2] != (path, stamp):
        _cache = (path, stamp, load(path))
    return _cache[2].against(feeds)


# --- reading the rows -------------------------------------------------------------


def series(
    days: Sequence[t.TestDay], test: str, part: str, unit: str
) -> list[tuple[dt.date, float]]:
    """One test's results in one unit, oldest first."""
    return [
        (day.date, r.value)
        for day in days
        for r in day.results
        if r.test == test and r.part == part and r.unit == unit
    ]


def change(first: float, latest: float, better: str) -> float:
    """Percent better than the first result; negative is worse."""
    if first == 0:
        if latest == 0:
            return 0.0
        return math.inf if (latest > 0) == (better == "higher") else -math.inf
    pct = (latest - first) / abs(first) * 100.0
    return pct if better == "higher" else -pct


def score(pct: float, step: float) -> float:
    return max(0.0, min(100.0, 50.0 + 50.0 * pct / step))


def _pct(pct: float) -> str:
    if math.isinf(pct):
        return "new" if pct > 0 else "down"
    return f"{'+' if pct > 0 else ''}{pct:.0f}%"


def _trim(n: float) -> str:
    return f"{n:.1f}".rstrip("0").rstrip(".")


def _parts(spec: TestSpec) -> tuple[str, ...]:
    return SIDES if spec.sides else ("",)


def _label(spec: TestSpec, part: str) -> str:
    return f"{spec.name} {part[0].upper()}" if part else spec.name


def rerate_means(days: Sequence[t.TestDay]) -> tuple[dt.date, float, dt.date, float, int] | None:
    """The first and latest re-rate's mean, over the regions both rated:
    `(first_date, first_mean, latest_date, latest_mean, regions)`. Over the
    common regions only, so a region added to athlete.toml later does not
    move the mean by existing."""
    rated = [
        (
            day.date,
            {r.part: r.value for r in day.results if r.test == RERATE and r.unit == RERATE_UNIT},
        )
        for day in days
    ]
    rated = [(date, regions) for date, regions in rated if regions]
    if not rated:
        return None
    (d0, first), (d1, latest) = rated[0], rated[-1]
    common = sorted(set(first) & set(latest))
    if not common:
        return None
    return (
        d0,
        statistics.fmean(first[k] for k in common),
        d1,
        statistics.fmean(latest[k] for k in common),
        len(common),
    )


def capacity(file: TestdayFile, feeds: StatsFile, days: Sequence[t.TestDay]) -> p.Hex:
    """What you can do, from tests, each spoke against your own first result."""
    inputs: dict[str, list[tuple[float, str]]] = {stat.id: [] for stat in feeds.stat}
    for spec in file.test:
        if not spec.stat:
            continue
        for part in _parts(spec):
            points = series(days, spec.id, part, spec.unit)
            if not points:
                continue
            pct = change(points[0][1], points[-1][1], spec.better)
            words = f"{_label(spec, part)} {_trim(points[-1][1])} {spec.unit}"
            if len(points) > 1:
                words += f" ({_pct(pct)})"
            inputs[spec.stat].append((score(pct, spec.step), words))
    if file.rerate and file.rerate.stat and (means := rerate_means(days)):
        _, first, _, latest, n = means
        diff = latest - first
        words = f"body map {_trim(latest)} of 10, {n} regions"
        if diff:
            words += f" ({'+' if diff > 0 else ''}{_trim(diff)})"
        inputs[file.rerate.stat].append(
            (max(0.0, min(100.0, 50.0 + 50.0 * diff / file.rerate.step)), words)
        )

    axes = []
    for stat in feeds.stat:
        if stat.id in file.untested:
            axes.append(p.HexAxis(id=stat.id, label=stat.name, absent=file.untested[stat.id]))
        elif not inputs[stat.id]:
            axes.append(p.HexAxis(id=stat.id, label=stat.name, absent="no test yet"))
        else:
            axes.append(
                p.HexAxis(
                    id=stat.id,
                    label=stat.name,
                    value=round(statistics.fmean(s for s, _ in inputs[stat.id]), 1),
                    reading=" · ".join(w for _, w in inputs[stat.id]),
                )
            )

    tested = [day for day in days if day.results]
    if not tested:
        note = "no test day yet — the first one is the baseline"
        return p.Hex(axes=axes, note=note)
    first, last = tested[0].date, tested[-1].date
    if first == last:
        note = f"baseline {_day(first)} · 50 is your first result; the next test day moves it"
    else:
        note = f"{len(tested)} test days, {_day(first)}–{_day(last)} · 50 is your first result"
    return p.Hex(axes=axes, start=first, end=last, note=note)


def regions(file: AthleteFile, days: Sequence[t.TestDay]) -> list[t.RerateRegion]:
    """Each region's rating now: the latest re-rate, unless athlete.toml was
    edited on a later day, when the file's own score is newer and wins."""
    latest: dict[str, tuple[dt.date, float]] = {}
    for day in days:
        for r in day.results:
            if r.test == RERATE and r.unit == RERATE_UNIT:
                latest[r.part] = (day.date, r.value)
    out = []
    for key, region in file.body.items():
        typed = latest.get(key)
        if typed and typed[0] >= file.as_of:
            out.append(
                t.RerateRegion(
                    id=key,
                    health=typed[1],
                    file_health=region.health,
                    source="typed",
                    rated=typed[0],
                )
            )
        else:
            out.append(t.RerateRegion(id=key, health=region.health, file_health=region.health))
    return out


def flags(
    test_file: TestdayFile, file: AthleteFile, days: Sequence[t.TestDay]
) -> list[p.ProfileFlag]:
    """What the profile flags off test day: a region's re-rate down `drop`
    points from its rating before, and a test's sides further apart than its
    `asymmetry`. Each stands only while it is the latest word on the thing."""
    out: list[p.ProfileFlag] = []
    drop = test_file.rerate.drop if test_file.rerate else None
    if drop is not None:
        for key, region in file.body.items():
            rated = [
                (day.date, r.value)
                for day in days
                for r in day.results
                if r.test == RERATE and r.part == key and r.unit == RERATE_UNIT
            ]
            if not rated:
                continue
            date, now = rated[-1]
            if date < file.as_of:
                continue  # the file has been edited since: it is the latest word
            before = rated[-2][1] if len(rated) > 1 else region.health
            if before is not None and before - now >= drop:
                out.append(
                    p.ProfileFlag(
                        kind="region",
                        key=key,
                        date=date,
                        text=f"{key.replace('_', ' ')} {_trim(before)} → {_trim(now)}",
                    )
                )
    for spec in test_file.test:
        if spec.asymmetry is None:
            continue
        both = [
            (
                day.date,
                {r.part: r.value for r in day.results if r.test == spec.id and r.unit == spec.unit},
            )
            for day in days
        ]
        both = [(date, sides) for date, sides in both if all(s in sides for s in SIDES)]
        if not both:
            continue
        date, sides = both[-1]
        apart = asymmetry(sides["left"], sides["right"])
        if apart is not None and apart > spec.asymmetry:
            out.append(
                p.ProfileFlag(
                    kind="asymmetry",
                    key=spec.id,
                    date=date,
                    text=f"{spec.name} L {_trim(sides['left'])} · R {_trim(sides['right'])} "
                    f"{spec.unit}, {apart:.0f}% apart",
                )
            )
    return out


def asymmetry(left: float, right: float) -> float | None:
    """Percent apart, against the stronger side. None when both are 0."""
    top = max(left, right)
    return None if top <= 0 else abs(left - right) / top * 100.0


# --- the phone's panel, and the write ---------------------------------------------


def _files(cfg: Settings) -> tuple[TestdayFile, AthleteFile | None]:
    """The protocol and the athlete file, or ValueError naming which failed."""
    from . import athlete

    feeds = athlete.stats(cfg.path("stats"))
    try:
        test_file = protocol(cfg.path("testday"), feeds)
    except ValueError as error:
        raise ValueError(f"testday.toml does not load: {athlete._first_line(error)}") from error
    try:
        file = athlete.athlete(cfg.path("athlete"))
    except ValueError as error:
        raise ValueError(f"athlete.toml does not load: {athlete._first_line(error)}") from error
    return test_file, file


def panel(cfg: Settings, repo: Repository, date: dt.date) -> t.TestPanel:
    """Everything the phone needs to run a test day with the laptop off."""
    days = repo.test_days()
    try:
        test_file, file = _files(cfg)
    except ValueError as error:
        return t.TestPanel(date=date, days=days, error=str(error))
    sleep = repo.health_entry(HealthMetric.sleep_hours, date)
    return t.TestPanel(
        date=date,
        window=file.measuring.test_window if file else "",
        weekday=test_file.day.weekday,
        minutes=test_file.day.minutes,
        protocol=[
            t.TestDef(
                **spec.model_dump(
                    include={
                        "id",
                        "name",
                        "stat",
                        "unit",
                        "better",
                        "step",
                        "sides",
                        "how",
                        "asymmetry",
                    }
                )
            )
            for spec in test_file.test
        ],
        regions=regions(file, days) if file else [],
        rerate_drop=test_file.rerate.drop if test_file.rerate else None,
        days=days,
        sleep_watch=sleep.value if sleep else None,
    )


def write(cfg: Settings, repo: Repository, body: t.TestDayRequest) -> t.TestPanel:
    """One write from the phone, checked against the protocol, then the panel.

    A result for a test the file does not know, or a side a test does not
    have, is refused (409) rather than stored: a row the protocol cannot read
    is a number nothing will ever show."""
    test_file, file = _files(cfg)
    known_regions = set(file.body) if file else set()
    rows: list[tuple[str, str, float | None, str]] = []
    mirrors: list[tuple[HealthMetric, float | None]] = []
    before = {
        (r.test, r.part): r.value
        for day in repo.test_days()
        if day.date == body.date
        for r in day.results
    }
    for result in body.results:
        if result.test == RERATE:
            if result.part not in known_regions:
                raise ValueError(f"{result.part!r} is not a region in athlete.toml")
            if result.value is not None and result.value > 10:
                raise ValueError("a re-rate is 0-10")
            rows.append((RERATE, result.part, result.value, RERATE_UNIT))
            continue
        spec = test_file.spec(result.test)
        if spec is None:
            raise ValueError(f"{result.test!r} is not a test in testday.toml")
        if result.part not in _parts(spec):
            raise ValueError(f"{spec.id!r} takes parts {list(_parts(spec))}, not {result.part!r}")
        rows.append((spec.id, result.part, result.value, spec.unit))
        if spec.metric is not None:
            mirrors.append((spec.metric, result.value))
    conditions = body.model_dump(include={"sleep_h", "fed_h", "note"}, exclude_unset=True)
    if conditions.get("note") is None:
        conditions.pop("note", None)
    repo.write_test_day(body.date, conditions, rows)
    for metric, value in mirrors:
        if value is not None:
            repo.log_health(metric, body.date, value)
        elif (old := before.get((_mirror_test(test_file, metric), ""))) is not None:
            repo.drop_manual_health(metric, body.date, old)
    return panel(cfg, repo, body.date)


def _mirror_test(file: TestdayFile, metric: HealthMetric) -> str:
    return next(spec.id for spec in file.test if spec.metric == metric)


def _day(date: dt.date) -> str:
    return f"{date.day} {date.strftime('%b')}"
