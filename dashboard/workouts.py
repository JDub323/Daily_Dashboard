"""The workouts: what a prescribed block consists of, row by row.

`trainplan.py` answers "what does today ask for" with a list of blocks -- `POW`,
`N`, practice. This answers the next question, which is what `POW` actually is
on the Monday of camp week 12: the PDF's day table, with that week's loads.

Pure over its inputs, like `trainplan.py`: no database and no clock. It is
handed the week and the day's blocks and returns one `Workout` per block it
knows about, keyed by the block's plan key. A block this file says nothing
about gets nothing, which is the common case -- neck, mitts and practice carry
their whole meaning in the library's `detail`.

--- why a second file ------------------------------------------------------

`training.toml` is the schedule, written in one line a week, and it was a
decision (2026-10-25) that the loads stay out of it. That still holds: the
schedule is the thing re-translated and re-arranged, and twenty rows of a day
table under every `[[block]]` would bury the one line a week that gets edited.
The tables are a different kind of thing -- a transcription that is written
once and then only read -- so they live apart, and the two meet on
`(week, day, token)` and nothing else.

--- what is checked at load ----------------------------------------------

The same bargain the plan makes: a typo is a file that refuses to load on the
laptop, not a row that silently never draws in a gym. A per-week value keyed by
a week its workout does not cover, a `how` with no note behind it, and one lift
id logged as two different measures are all refused here.
"""

from __future__ import annotations

import datetime as dt
import re
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import TypeVar

from pydantic import Field, model_validator

from .models.common import Base
from .models.domain import LiftMeasure, LiftTarget, PrescribedBlock, Workout, WorkoutRow
from .trainplan import DAY_KEYS

Text = str | dict[int, str]
"""A value, or one per week: `{ 12 = "205 (75%)", 13 = "220 (80%)" }`."""

Count = int | dict[int, int]

T = TypeVar("T")


def _at(value: T | dict[int, T] | None, week: int) -> T | None:
    """`value` for `week`. A week left out of a per-week table has no value."""
    if isinstance(value, dict):
        return value.get(week)
    return value


def _per_week(value: object) -> set[int]:
    return set(value) if isinstance(value, dict) else set()


class RowSpec(Base):
    tag: Text | None = None
    name: Text
    sets: Count | None = None
    reps: Text | None = None
    effort: Text | None = None
    load: Text | None = None
    between: bool = False
    how: str | None = None
    lift: str | None = Field(default=None, pattern=r"^[a-z][a-z_]{1,31}$")
    measure: LiftMeasure | None = None
    only: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def _measure_needs_a_lift(self) -> RowSpec:
        if self.measure and not self.lift:
            raise ValueError(f"{self.name!r}: `measure` without a `lift` has nothing to measure")
        return self

    def keyed_weeks(self) -> set[int]:
        """Every week a per-week table on this row names."""
        fields = (self.tag, self.name, self.sets, self.reps, self.effort, self.load)
        return set().union(*(_per_week(f) for f in fields), self.only)

    @property
    def measured(self) -> LiftMeasure | None:
        return (self.measure or "load") if self.lift else None


class WorkoutSpec(Base):
    weeks: str = Field(pattern=r"^\d+(-\d+)?$")
    day: str
    token: str = Field(min_length=1)
    title: Text | None = None
    summary: Text | None = None
    note: Text | None = None
    rows: list[RowSpec] = Field(default_factory=list)

    def week_numbers(self) -> list[int]:
        first, _, last = self.weeks.partition("-")
        return list(range(int(first), int(last or first) + 1))

    @model_validator(mode="after")
    def _check(self) -> WorkoutSpec:
        where = f"{self.token} on {self.day}, week {self.weeks}"
        if self.day not in DAY_KEYS:
            raise ValueError(f"{where}: {self.day!r} is not one of {list(DAY_KEYS)}")
        if not self.rows and self.summary is None:
            raise ValueError(f"{where}: a workout needs `rows`, a `summary`, or both")
        # A per-week value for a week this workout does not cover is a value
        # that can never be shown -- almost always a week typed wrong, which
        # would otherwise leave the right week silently blank.
        keyed = set().union(
            *(_per_week(f) for f in (self.title, self.summary, self.note)),
            *(row.keyed_weeks() for row in self.rows),
        )
        if stray := keyed - set(self.week_numbers()):
            raise ValueError(f"{where}: names week {sorted(stray)}, which it does not cover")
        return self


class Workouts(Base):
    rest: str | None = None
    """The PDF's rest rule, printed under every table."""

    howto: dict[str, str] = Field(default_factory=dict)
    workout: list[WorkoutSpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> Workouts:
        seen: set[tuple[int, str, str]] = set()
        measures: dict[str, LiftMeasure] = {}
        for spec in self.workout:
            for week in spec.week_numbers():
                key = (week, spec.day, spec.token)
                if key in seen:
                    raise ValueError(f"{spec.token} on {spec.day} of week {week} is written twice")
                seen.add(key)
            for row in spec.rows:
                if row.how and row.how not in self.howto:
                    raise ValueError(f"{row.name!r}: no [howto] entry {row.how!r}")
                # "Last time" is looked up by the id alone, so one id logged as
                # seconds on Tuesday and as pounds on Thursday would print a
                # hold as the last weight lifted.
                if row.lift and measures.setdefault(row.lift, row.measured) != row.measured:
                    raise ValueError(
                        f"lift {row.lift!r} is measured as both "
                        f"{measures[row.lift]} and {row.measured}"
                    )
        return self


def load_workouts(path: Path) -> Workouts | None:
    """Read `workouts.toml`. None when there is no file: no tables, not an error."""
    if not path.exists():
        return None
    return Workouts(**tomllib.loads(path.read_text(encoding="utf-8")))


_cache: tuple[Path, float, Workouts | None] | None = None


def workouts(path: Path) -> Workouts | None:
    """`load_workouts`, cached on the file's mtime -- see `trainplan.program`.
    A malformed file raises, for the reason that one gives."""
    global _cache
    stamp = path.stat().st_mtime if path.exists() else 0.0
    if _cache is not None and _cache[0] == path and _cache[1] == stamp:
        return _cache[2]
    loaded = load_workouts(path)
    _cache = (path, stamp, loaded)
    return loaded


# --- compiling a day -------------------------------------------------------

_REPS = re.compile(r"^(\d+)(?:/side)?$")
_SECONDS = re.compile(r"^(\d+) ?s(?:/side)?$")
_WEIGHT = re.compile(r"^(\d+(?:\.\d+)?)\b")


def _target(
    measure: LiftMeasure, sets: int | None, reps: str | None, load: str | None
) -> LiftTarget:
    """The exact parts of a row's target. A range, an RPE or a word fills
    nothing -- "as written" means as written, and "8-10 s" does not say which."""

    def number(pattern: re.Pattern[str], text: str | None) -> float | None:
        match = pattern.match(text) if text else None
        return float(match.group(1)) if match else None

    reps_n = number(_REPS, reps) if measure != "hold" else None
    seconds = number(_SECONDS, reps) if measure == "hold" else None
    return LiftTarget(
        sets=sets,
        reps=int(reps_n) if reps_n is not None else None,
        seconds=int(seconds) if seconds is not None else None,
        weight=number(_WEIGHT, load) if measure == "load" else None,
    )


def _row(row: RowSpec, week: int, howto: dict[str, str]) -> WorkoutRow:
    sets, reps, load = _at(row.sets, week), _at(row.reps, week), _at(row.load, week)
    measure = row.measured
    return WorkoutRow(
        tag=_at(row.tag, week),
        name=_at(row.name, week) or "",
        sets=sets,
        reps=reps,
        effort=_at(row.effort, week),
        load=load,
        between=row.between,
        how=howto.get(row.how) if row.how else None,
        lift=row.lift,
        measure=measure,
        target=_target(measure, sets, reps, load) if measure else None,
    )


def workout(book: Workouts, spec: WorkoutSpec, week: int) -> Workout:
    rows = [_row(row, week, book.howto) for row in spec.rows if not row.only or week in row.only]
    return Workout(
        title=_at(spec.title, week),
        summary=_at(spec.summary, week),
        note=_at(spec.note, week),
        # The rest rule belongs to a table. A one-line bike session has no sets
        # to rest between.
        rest=book.rest if rows else None,
        rows=rows,
    )


def for_blocks(
    book: Workouts | None,
    week: int | None,
    today: dt.date,
    blocks: Sequence[PrescribedBlock],
) -> dict[str, Workout]:
    """Today's workouts, by plan key. Empty outside the camp, on a paused day
    (there are no blocks), and for every block the file does not describe."""
    if book is None or week is None:
        return {}
    day = DAY_KEYS[today.weekday()]
    index = {
        (number, spec.day, spec.token): spec
        for spec in book.workout
        for number in spec.week_numbers()
    }
    out: dict[str, Workout] = {}
    for block in blocks:
        spec = index.get((week, day, block.token))
        if spec is not None:
            out[block.key] = workout(book, spec, week)
    return out


def lifts_in(found: dict[str, Workout]) -> list[str]:
    """Every lift id today's tables give a box to, for the "last time" read."""
    return sorted({row.lift for w in found.values() for row in w.rows if row.lift})
