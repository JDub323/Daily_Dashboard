"""The athlete: who is training, for what, and what is in the way.

Two hand-edited files, both read-only to the server:

- `athlete.toml` -- the slow facts. Gitignored, because it holds weight and
  injury history; `athlete.example.toml` is its committed shape, and the one
  the tests read.
- `stats.toml` -- the six stats on the profile's hexes and which logged
  training feeds which. Nothing personal, so tracked.

And one builder, `profile`, which joins them to the database for the laptop's
profile view. Everything with a date and a number in it comes from the
database, never from the file: the file says the class is 175, the scale says
what you weigh.

--- absent and malformed are different ------------------------------------

A missing `athlete.toml` is a normal state. A fresh clone has none, the file is
gitignored, and the view says which file it wants in one line.

A malformed one is not swallowed into "missing". The profile prints the error,
in red, because a profile that quietly stopped reading the file would go on
showing last month's hamstring. What it does *not* do is take the rest of the
dashboard down with it: the plan's fight date falls back to `training.toml`
(see `bout_one`), and the log says why.

--- the file is strict -----------------------------------------------------

Every table forbids keys it does not know, like `training.toml`. A typo
(`helth = 6`) is a file that refuses to load, not a region that silently loses
its score. The price is that a new kind of fact needs a field here first; the
free-text keys (`note`, `now`, `watch`) are what absorb the rest.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import re
import statistics
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from . import filecache, health, testday
from .config import Settings
from .db.repository import Repository
from .models import domain as d
from .models import profile as p
from .models import testday as t
from .models.common import SESSION_FOCUS, Base, ClockTime, HealthMetric, InputState, SessionKind

log = logging.getLogger(__name__)

Key = str
"""A lower_snake key: a region (`ankle_right`), a constraint id, a stat id."""

KEY = r"^[a-z][a-z0-9_]*$"

WATER_CUT_LB = 3.0
"""What the walk-around sits above the class when the file names no target.

Three pounds is a cut done with the scale's timing and a little water, made
the day before a weigh-in -- against the close to ten of 2026. It matters more
than it did: three weigh-ins in five weeks, two of them the night before, and
a cut that big cannot be made three times."""

WALK_AROUND_LEAD = dt.timedelta(days=7)
"""How long before bout 1 the walk-around should be reached, by default. A
week leaves the first weigh-in -- "a few days before" -- with room to spare."""

WEIGHT_DAYS = 120
"""How much of the scale the chart draws. Long enough to show the shape of a
term, short enough that August is not the story."""


# --- athlete.toml -------------------------------------------------------------


class Athlete(Base):
    age: int = Field(ge=0, le=120)
    height_in: float = Field(ge=0, le=100)
    reach_in: float | None = Field(default=None, ge=0, le=120)
    stance: Literal["orthodox", "southpaw", "switch"]
    hand: Literal["right", "left"]
    style: str = ""
    style_note: str = ""
    seasons: int = Field(default=0, ge=0)
    lifting_since_age: int | None = Field(default=None, ge=0)
    plays: list[str] = Field(default_factory=list)


class Coaching(Base):
    mentor: str = ""
    note: str = ""
    wants_help_with: list[str] = Field(default_factory=list)


class PastBout(Base):
    year: int
    event: str = ""
    round: int | None = Field(default=None, ge=1)
    result: Literal["win", "loss"]
    weigh_in_lb: float | None = Field(default=None, gt=0)
    decided_by: list[str] = Field(default_factory=list)
    first_to_go: str = ""
    opponent_note: str = ""
    after: str = ""


class Record(Base):
    bouts: int = Field(default=0, ge=0)
    wins: int = Field(default=0, ge=0)
    losses: int = Field(default=0, ge=0)
    bout: list[PastBout] = Field(default_factory=list)

    @model_validator(mode="after")
    def _adds_up(self) -> Record:
        if self.wins + self.losses > self.bouts:
            raise ValueError(
                f"[record] has {self.wins} wins and {self.losses} losses in {self.bouts} bouts"
            )
        if len(self.bout) > self.bouts:
            raise ValueError(f"[[record.bout]] lists {len(self.bout)} of {self.bouts} bouts")
        return self


class Bout(Base):
    n: int = Field(ge=1)
    date: dt.date
    confirmed: bool = False
    rounds: int = Field(ge=1, le=12)
    round_s: int = Field(gt=0, le=600)
    rest_s: int = Field(ge=0, le=600)
    weigh_in: str = ""


class Tournament(Base):
    name: str = ""
    format: str = ""
    wins_to_title: int = Field(default=0, ge=0)
    gloves_oz: int = Field(default=16, gt=0)
    headgear: bool = True
    good: str = ""
    goal: str = ""
    bout: list[Bout] = Field(default_factory=list)

    @model_validator(mode="after")
    def _in_order(self) -> Tournament:
        # Bout 1 is the date the whole camp counts down to, and "the first
        # table" is how it is found. A file whose bouts are out of order would
        # move the fight without anybody editing the fight.
        for i, bout in enumerate(self.bout, start=1):
            if bout.n != i:
                raise ValueError(f"[[tournament.bout]] number {i} says n = {bout.n}")
        for before, after in zip(self.bout, self.bout[1:], strict=False):
            if after.date <= before.date:
                raise ValueError(
                    f"bout {after.n} ({after.date}) is not after bout {before.n} ({before.date})"
                )
        return self


class Weight(Base):
    class_lb: float = Field(ge=0)
    weigh_ins: str = ""
    cutting: bool = False
    might_go_lower: str = ""
    lowest_trained_well_lb: float | None = Field(default=None, ge=0)
    last_cut: str = ""
    alcohol: str = ""
    walk_around_lb: float | None = Field(default=None, gt=0)
    """Optional. Without it the target is the class plus `WATER_CUT_LB`."""
    walk_around_by: dt.date | None = None
    """Optional. Without it the date is `WALK_AROUND_LEAD` before bout 1."""


class Region(Base):
    """One body region. `health` is his own 0-10 for how it is right now;
    a region tracked by a gate instead (see `Constraint`) leaves it out."""

    health: float | None = Field(default=None, ge=0, le=10)
    history: list[str] = Field(default_factory=list)
    now: str = ""
    watch: str = ""
    trigger: str = ""
    fix: str = ""
    note: str = ""
    # The two numbers one region carries. Named rather than allowed as any
    # extra key, so a misspelt `health` still refuses to load.
    rdl_ceiling_lb: float | None = Field(default=None, gt=0)
    rdl_working_lb: float | None = Field(default=None, gt=0)


class Gate(Base):
    n: int = Field(ge=1)
    unlocks: str = ""
    check: str = ""


class Constraint(Base):
    id: Key = Field(pattern=KEY)
    region: Key = Field(pattern=KEY)
    kind: Literal["injury", "illness", "travel", "exams"]
    since: dt.date
    status: str = ""
    gate_passed: int = Field(default=0, ge=0)
    gate_as_of: dt.date | None = None
    pain_as_of: dt.date | None = None
    pain: dict[str, float] = Field(default_factory=dict)
    blocks: list[str] = Field(default_factory=list)
    feels: str = ""
    rehab: str = ""
    gates: list[Gate] = Field(default_factory=list)

    @model_validator(mode="after")
    def _gates(self) -> Constraint:
        for i, gate in enumerate(self.gates, start=1):
            if gate.n != i:
                raise ValueError(f"constraint {self.id!r}: gate {i} says n = {gate.n}")
        if self.gate_passed > len(self.gates):
            raise ValueError(
                f"constraint {self.id!r} has passed gate {self.gate_passed} of {len(self.gates)}"
            )
        return self


class Lifts(Base):
    lower: list[str] = Field(default_factory=list)
    upper: list[str] = Field(default_factory=list)
    sets: int = Field(default=3, ge=1)
    variations: list[str] = Field(default_factory=list)


NUMBER_KEY = re.compile(r"^[a-z][a-z_]*_(max|best|[0-9]+)$")
"""`bench_max`, `squat_best`, `deadlift_5`: the lift, then what kind of number."""


class Numbers(Base):
    """`[training.numbers]`: an `as_of` and any number of lift figures.

    Open-ended by design -- `ohp_5 = 115` should not need a code change -- but
    each key still has to read as a lift and a rep count, so a typo is caught.
    """

    as_of: dt.date
    lifts: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _collect(cls, data: object) -> object:
        if not isinstance(data, Mapping) or "lifts" in data:
            return data
        rest = {k: v for k, v in data.items() if k != "as_of"}
        for key in rest:
            if not NUMBER_KEY.match(key):
                raise ValueError(
                    f"[training.numbers] {key!r} is not <lift>_<max|best|reps>, e.g. squat_5"
                )
        return {"as_of": data.get("as_of"), "lifts": rest}


class MittsCircuit(Base):
    people: str = ""
    rounds: int = Field(ge=1)
    round_s: int = Field(gt=0)
    rest_s: int = Field(ge=0)
    format: str = ""


class RoundsNow(Base):
    shadow: int = Field(default=0, ge=0)
    bag: int = Field(default=0, ge=0)
    mitts: int = Field(default=0, ge=0)
    partner_drill_hours: str = ""


class IdealWeek(Base):
    am: str = ""
    pm: str = ""
    spar: str = ""
    lift: str = ""


class Training(Base):
    practice: str = ""
    practice_style: str = ""
    lift_days: int = Field(default=0, ge=0, le=7)
    lift_days_max: int = Field(default=0, ge=0, le=7)
    am_sessions: int = Field(default=0, ge=0, le=14)
    spar_max: int = Field(default=0, ge=0, le=7)
    spar_rule: str = ""
    plan_followed: bool | None = None
    records: str = ""
    lifts: Lifts = Field(default_factory=Lifts)
    numbers: Numbers | None = None
    mitts_circuit: MittsCircuit | None = None
    rounds_now: RoundsNow = Field(default_factory=RoundsNow)
    ideal_week: IdealWeek | None = None


class Goals(Base):
    ranked: list[str] = Field(default_factory=list)
    strength_target: str = ""


class Window(Base):
    name: str = ""
    start: dt.date
    end: dt.date | None = None
    note: str = ""

    @model_validator(mode="after")
    def _ends_after(self) -> Window:
        if self.end is not None and self.end < self.start:
            raise ValueError(f"window {self.name!r} ends ({self.end}) before it starts")
        return self


class Schedule(Base):
    am_done_by: ClockTime | None = None
    lift_before: ClockTime | None = None
    lift_max_min: int | None = Field(default=None, gt=0)
    best_window: str = ""
    pre_fuel: str = ""
    saturday: str = ""


class Kit(Base):
    school_gym: list[str] = Field(default_factory=list)
    pit: list[str] = Field(default_factory=list)
    home: list[str] = Field(default_factory=list)
    own: list[str] = Field(default_factory=list)
    could_buy: list[str] = Field(default_factory=list)
    have_not: list[str] = Field(default_factory=list)
    filming: str = ""


class Food(Base):
    hall: str = ""
    meals_a_day: int = Field(default=3, ge=1, le=10)
    breakfast: str = ""
    lunch: str = ""
    out: str = ""
    caffeine: str = ""
    supplements: list[str] = Field(default_factory=list)
    creatine: str = ""
    avoid_before_training: list[str] = Field(default_factory=list)
    would_log: str = ""


class Measuring(Base):
    test_window: str = ""
    limits: str = ""
    film: str = ""
    sleep_log: str = ""
    fatigue_first: str = ""


class AthleteFile(Base):
    as_of: dt.date
    athlete: Athlete
    coaching: Coaching = Field(default_factory=Coaching)
    record: Record = Field(default_factory=Record)
    tournament: Tournament = Field(default_factory=Tournament)
    weight: Weight
    body: dict[Key, Region] = Field(default_factory=dict)
    constraint: list[Constraint] = Field(default_factory=list)
    training: Training = Field(default_factory=Training)
    goals: Goals = Field(default_factory=Goals)
    window: list[Window] = Field(default_factory=list)
    schedule: Schedule = Field(default_factory=Schedule)
    kit: Kit = Field(default_factory=Kit)
    food: Food = Field(default_factory=Food)
    measuring: Measuring = Field(default_factory=Measuring)

    @field_validator("body")
    @classmethod
    def _region_keys(cls, body: dict[str, Region]) -> dict[str, Region]:
        for key in body:
            if not re.match(KEY, key):
                raise ValueError(f"[body.{key}] is not a lower_snake region key")
        return body

    @model_validator(mode="after")
    def _constraints_name_regions(self) -> AthleteFile:
        # A region is a key that a constraint, a lift and the body map all
        # name. A constraint on a region the body does not have would draw on
        # nothing.
        for item in self.constraint:
            if item.region not in self.body:
                raise ValueError(
                    f"constraint {item.id!r} names region {item.region!r}, "
                    "which has no [body] table"
                )
        return self


def load_athlete(path: Path) -> AthleteFile | None:
    """Read athlete.toml. None when there is no file; raises when it does not
    load -- `ValueError`, which both the TOML and the pydantic errors are."""
    if not path.exists():
        return None
    return AthleteFile(**tomllib.loads(path.read_text(encoding="utf-8")))


#: `load_athlete`, re-read only when the file changes -- see `filecache`.
athlete = filecache.on_mtime(load_athlete)


def bout_one(path: Path) -> dt.date | None:
    """Bout 1's date: the one fight date the camp counts down to.

    None when the file is absent or names no bout, and the caller falls back
    to `training.toml`'s `[program].fight`. A file that does not load also
    falls back, with a warning in the log, rather than failing every
    `/api/state` -- the profile view is where that error is shown.
    """
    try:
        found = athlete(path)
    except ValueError:
        log.warning("athlete.toml does not load; the fight falls back to training.toml")
        return None
    if found is None or not found.tournament.bout:
        return None
    return found.tournament.bout[0].date


def check(path: Path) -> None:
    """Load the file once at startup, so a bad edit is in the log from boot
    rather than first noticed on the profile."""
    try:
        athlete(path)
    except ValueError as error:
        log.warning("athlete.toml does not load: %s", _first_line(error))


# --- stats.toml ---------------------------------------------------------------


class Stat(Base):
    id: Key = Field(pattern=KEY)
    name: str = Field(min_length=1)
    question: str = ""
    why: str = ""
    free: str = ""
    tested_by: str = ""
    old_school: str = ""
    moves_with: str = ""
    unfed: str = ""
    """What the Investment hex prints for a stat no training feeds."""


Feed = str | dict[str, float]
"""One stat, or a split across several that sums to 1."""


class StatsFile(Base):
    stat: list[Stat] = Field(min_length=1)
    feeds: dict[str, Feed] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _feeds(self) -> StatsFile:
        ids = [stat.id for stat in self.stat]
        if len(set(ids)) != len(ids):
            raise ValueError(f"[[stat]] ids repeat: {ids}")
        known = set(ids)
        for key, feed in self.feeds.items():
            if key not in SessionKind.__members__ and key not in SESSION_FOCUS:
                raise ValueError(f"[feeds] {key!r} is neither a session kind nor a leaf")
            split = {feed: 1.0} if isinstance(feed, str) else feed
            if unknown := set(split) - known:
                raise ValueError(f"[feeds] {key!r} feeds {sorted(unknown)}, not a [[stat]]")
            if not math.isclose(sum(split.values()), 1.0, abs_tol=1e-6):
                raise ValueError(f"[feeds] {key!r} splits to {sum(split.values())}, not 1")
        # Every kind has a home, or its minutes leave the hex unannounced.
        if missing := [kind.value for kind in SessionKind if kind.value not in self.feeds]:
            raise ValueError(f"[feeds] says nothing about {missing}")
        return self

    def split(self, kind: SessionKind, focus: str | None) -> dict[str, float]:
        """Where one session's minutes go. The leaf wins over its kind."""
        feed = self.feeds.get(focus) if focus else None
        if feed is None:
            feed = self.feeds[kind.value]
        return {feed: 1.0} if isinstance(feed, str) else dict(feed)

    def fed(self) -> set[str]:
        return {
            stat
            for feed in self.feeds.values()
            for stat in ([feed] if isinstance(feed, str) else feed)
        }


def load_stats(path: Path) -> StatsFile:
    """Read stats.toml. Unlike athlete.toml it is tracked, so absent is a
    broken checkout and raises like any other bad file."""
    return StatsFile(**tomllib.loads(path.read_text(encoding="utf-8")))


#: `load_stats`, re-read only when the file changes -- see `filecache`.
stats = filecache.on_mtime(load_stats)


# --- the hexes ----------------------------------------------------------------


def investment(
    sessions: Sequence[d.TrainingSession],
    feeds: StatsFile,
    today: dt.date,
    days: int = health.CHRONIC_DAYS,
) -> p.Hex:
    """The share of logged training minutes each stat received.

    Over the last `days` days. When nothing at all was logged in them, the
    window slides back to end on the last session there is, and the note says
    so: a hex of the last month you *did* log, clearly dated, says more than an
    empty one -- and "nothing since" is the sentence worth reading.

    A stat no training feeds is a dashed spoke carrying its `unfed` words;
    a fed stat that got no minutes is a real zero. Those are opposite facts.
    """
    past = [s for s in sessions if s.date <= today]
    end, stale = today, False
    start = today - dt.timedelta(days=days - 1)
    window = [s for s in past if start <= s.date <= end]
    if not window and past:
        end, stale = past[-1].date, True
        start = end - dt.timedelta(days=days - 1)
        window = [s for s in past if start <= s.date <= end]

    minutes: dict[str, float] = {stat.id: 0.0 for stat in feeds.stat}
    kinds: dict[str, set[str]] = {stat.id: set() for stat in feeds.stat}
    for session in window:
        for stat, share in feeds.split(session.kind, session.focus).items():
            minutes[stat] += session.minutes * share
            kinds[stat].add(session.kind.value)
    total = sum(minutes.values())
    fed = feeds.fed()

    axes = []
    for stat in feeds.stat:
        if stat.id not in fed:
            axes.append(
                p.HexAxis(id=stat.id, label=stat.name, absent=stat.unfed or "no training feeds it")
            )
            continue
        if not total:
            axes.append(p.HexAxis(id=stat.id, label=stat.name, absent="nothing logged"))
            continue
        axes.append(
            p.HexAxis(
                id=stat.id,
                label=stat.name,
                value=round(minutes[stat.id] / total * 100.0, 1),
                reading=f"{minutes[stat.id]:,.0f} min"
                + (f" · {', '.join(sorted(kinds[stat.id]))}" if kinds[stat.id] else ""),
            )
        )

    if not past:
        note = "no session logged yet"
    else:
        note = f"{total:,.0f} min logged, {_span(start, end)}"
        if stale:
            note += f". Nothing logged since {_day(end)}"
    return p.Hex(axes=axes, start=start if past else None, end=end if past else None, note=note)


def capacity(cfg: Settings, feeds: StatsFile, days: Sequence[t.TestDay]) -> p.Hex:
    """What you can do, from test day -- see `dashboard/testday.py`. A
    testday.toml that does not load is every spoke's absence and the note
    says why, rather than a profile that fails."""
    try:
        test_file = testday.protocol(cfg.path("testday"), feeds)
    except ValueError as error:
        return p.Hex(
            axes=[p.HexAxis(id=s.id, label=s.name, absent="testday.toml") for s in feeds.stat],
            note=f"testday.toml does not load: {_first_line(error)}",
        )
    return testday.capacity(test_file, feeds, days)


def _test_flags(
    cfg: Settings, feeds: StatsFile, file: AthleteFile, days: Sequence[t.TestDay]
) -> list[p.ProfileFlag]:
    try:
        test_file = testday.protocol(cfg.path("testday"), feeds)
    except ValueError:
        return []  # the capacity hex already says so
    return testday.flags(test_file, file, days)


def _gut(visits: Sequence[d.BathroomLog], today: dt.date) -> tuple[float | None, str | None, str]:
    """The share of the week's stools that were not liquid.

    Gated like the rest of the bathroom log: under `MIN_LOGGED_DAYS` days with
    any row, an absence of liquid stools says nothing."""
    if health.logged_days(visits, today) < health.MIN_LOGGED_DAYS:
        return None, None, "not logged"
    start = today - dt.timedelta(days=health.ACUTE_DAYS - 1)
    stools = [v for v in visits if start <= v.date <= today and v.kind == "stool"]
    if not stools:
        return None, None, "no stool logged"
    formed = sum(1 for v in stools if v.solidity != "liquid")
    return formed / len(stools) * 100.0, f"{formed} of {len(stools)} not liquid", ""


def fuel_plan(
    file: AthleteFile,
    meals: Sequence[d.MealLog],
    weights: Sequence[tuple[dt.date, float]],
    burn: Sequence[tuple[dt.date, float]],
    today: dt.date,
    gaps: health.Gaps | None = None,
) -> p.FuelPlan:
    """This week's target: maintenance, less the pace to the walk-around,
    split into grams. Worked out as of the Sunday and held all week, so the
    number eaten to on Thursday is the one set on Sunday.

    The pace is what is left to lose over the weeks left, from the scale's
    trend on the Sunday; past the walk-around, or with none set, it is zero
    and the target is maintenance."""
    sunday = health.week_of(today)
    start = sunday - dt.timedelta(days=health.CHRONIC_DAYS)
    end = sunday - dt.timedelta(days=1)
    target, _, by = _walk_around(file)
    trend = health.weight_trend([(day, lb) for day, lb in weights if day <= sunday])
    watch = [kcal for day, kcal in burn if start <= day <= end]
    plan = p.FuelPlan(
        week_of=sunday,
        window_start=start,
        window_end=end,
        watch_kcal=round(statistics.fmean(watch)) if watch else None,
        now_lb=round(trend[0], 1) if trend else None,
        walk_around_lb=target,
        walk_around_by=by,
        fat_share=health.FAT_SHARE_OF_GRAMS,
    )

    if trend is not None and target is not None and by is not None and by > sunday:
        pace = (trend[0] - target) / ((by - sunday).days / 7)
        plan.pace_lb_week = round(pace, 2)
        wanted = max(pace, 0.0) * health.KCAL_PER_LB / 7
        plan.deficit_kcal = round(min(wanted, health.MAX_DEFICIT))
        plan.capped = wanted > health.MAX_DEFICIT

    base = health.maintenance(meals, weights, sunday, gaps)
    if base is None:
        plan.absent = (
            f"needs {health.MIN_DAYS_FOR_MAINTENANCE} logged days and "
            f"{health.MIN_POINTS_FOR_WEIGHT} weigh-ins in the four weeks before"
            f" {sunday:%b} {sunday.day}"
        )
        return plan
    kcal, plan.intake_kcal, plan.intake_days, slope, plan.weighings = base
    plan.maintenance_kcal = round(kcal)
    plan.intake_kcal = round(plan.intake_kcal)
    plan.weight_lb_week = round(slope, 2)
    plan.target_kcal = plan.maintenance_kcal - plan.deficit_kcal
    split = health.macro_split(plan.target_kcal)
    if split is None:
        plan.absent = f"{health.PROTEIN_TARGET:.0f} g of protein is over {plan.target_kcal:,} kcal"
        return plan
    plan.protein_g, plan.carbs_g, plan.fat_g = (round(g) for g in split)
    return plan


def fuel(
    meals: Sequence[d.MealLog],
    drinks: Sequence[d.DrinkLog],
    visits: Sequence[d.BathroomLog],
    calories: Sequence[tuple[dt.date, float]],
    sweat: Sequence[tuple[dt.date, float]],
    today: dt.date,
    gaps: health.Gaps | None = None,
    plan: p.FuelPlan | None = None,
) -> p.Hex:
    """The seven-day diet, on six spokes.

    Built from the health rail's own inputs rather than a second reading of
    the same logs, so an energy figure here and on the fuel zoom cannot
    disagree -- the morning-after answers about empty slots included. Protein
    is the rail's own input; carbs are the same mean of whole days, scored
    against this week's `plan` the way protein is against its 180 g.
    """
    intake = health.intake_mean(meals, today, gaps)
    spend = health.expenditure_mean(calories, today)
    balance = intake - spend if intake is not None and spend is not None else None
    zone = {i.key: i for i in health.fuel_score(meals, balance, today, gaps).inputs}
    water = {
        i.key: i
        for i in health.hydration_score(
            health.fluid_mean(drinks, today),
            health.scalar_mean(sweat, today),
            visits,
            health.caffeine_mean(drinks, today),
            health.alcohol_week(drinks, today),
            today,
        ).inputs
    }

    def axis(id: str, label: str, item) -> p.HexAxis:
        if item.value is None:
            return p.HexAxis(
                id=id, label=label, absent=health.ABSENT_WORDS.get(item.state, "no input")
            )
        return p.HexAxis(id=id, label=label, value=item.value, reading=item.reading)

    # Hydration is what went in and what came out: the fluid and the urine,
    # the plain mean of whichever scored.
    wet = [water[k] for k in ("fluid", "urine") if water[k].value is not None]
    hydration = (
        p.HexAxis(
            id="hydration",
            label="Hydration",
            value=round(statistics.fmean(i.value for i in wet), 1),
            reading=" · ".join(i.reading for i in wet if i.reading),
        )
        if wet
        else p.HexAxis(id="hydration", label="Hydration", absent="not logged")
    )
    gut, gut_reading, gut_absent = _gut(visits, today)
    carbs = _carbs(meals, today, plan)
    return p.Hex(
        axes=[
            axis("energy", "Energy", zone["balance"]),
            axis("protein", "Protein", zone["protein"]),
            carbs,
            hydration,
            axis("quality", "Quality", zone["quality"]),
            p.HexAxis(id="gut", label="Gut", value=round(gut, 1), reading=gut_reading)
            if gut is not None
            else p.HexAxis(id="gut", label="Gut", absent=gut_absent),
        ],
        start=today - dt.timedelta(days=health.ACUTE_DAYS - 1),
        end=today,
        note=f"last 7 days · meals logged {zone['meals'].reading}",
    )


def _carbs(meals: Sequence[d.MealLog], today: dt.date, plan: p.FuelPlan | None) -> p.HexAxis:
    """Carbs against the week's target, over the same finished whole days as
    protein: full near it, falling to zero at half of it and at half again --
    over is scored like under (`health.carbs_score`)."""
    if plan is None or plan.carbs_g is None:
        return p.HexAxis(id="carbs", label="Carbs", absent="no target this week")
    mean = health.macro_mean(meals, today, "carbs")
    if mean is None:
        absent = health.ABSENT_WORDS[InputState.not_logged]
        return p.HexAxis(id="carbs", label="Carbs", absent=absent)
    return p.HexAxis(
        id="carbs",
        label="Carbs",
        value=round(health.carbs_score(mean[0], plan.carbs_g), 1),
        reading=f"{mean[0]:.0f} g a day of {plan.carbs_g:.0f}, over {mean[1]} whole days",
    )


# --- the rest of the profile ---------------------------------------------------


def _walk_around(file: AthleteFile) -> tuple[float | None, p.Source, dt.date | None]:
    """`(lb, source, by)`: where the weight is headed, and by when.

    A class of 0 is the example file's placeholder: no class is set, so there
    is nothing to glide to and the chart draws the scale alone."""
    target, source = file.weight.walk_around_lb, "file"
    if target is None and file.weight.class_lb > 0:
        target, source = file.weight.class_lb + WATER_CUT_LB, "estimate"
    bouts = [b.date for b in file.tournament.bout]
    by = file.weight.walk_around_by or (bouts[0] - WALK_AROUND_LEAD if bouts else None)
    return target, source, by if target is not None else None


def _weight(file: AthleteFile, entries: Sequence[d.HealthEntry], today: dt.date) -> p.WeightView:
    points = [e for e in entries if e.date <= today]
    trend = health.weight_trend([(e.date, e.value) for e in points])
    shown = [e for e in points if e.date > today - dt.timedelta(days=WEIGHT_DAYS)]
    bouts = [b.date for b in file.tournament.bout]

    target, source, by = _walk_around(file)
    needs = None
    if trend is not None and target is not None and by is not None and by > today:
        needs = (trend[0] - target) / ((by - today).days / 7)

    weighed = [b.weigh_in_lb for b in file.record.bout if b.weigh_in_lb]
    return p.WeightView(
        points=[
            p.WeightPoint(
                date=e.date, lb=e.value, source="watch" if e.source == "garmin" else "typed"
            )
            for e in shown
        ],
        now_lb=round(trend[0], 1) if trend else None,
        rate_lb_week=round(trend[1], 2) if trend else None,
        class_lb=file.weight.class_lb,
        walk_around_lb=target,
        walk_around_by=by,
        walk_around_source=source,
        needs_lb_week=round(needs, 2) if needs is not None else None,
        lowest_trained_well_lb=file.weight.lowest_trained_well_lb,
        last_weigh_in_lb=weighed[-1] if weighed else None,
        bouts=bouts,
    )


def _watch(repo: Repository, today: dt.date) -> p.Watch:
    def series(metric: HealthMetric) -> list[d.HealthEntry]:
        return [e for e in repo.health_series(metric, 400) if e.date <= today]

    def source(entries: Sequence[d.HealthEntry]) -> p.Source:
        return "watch" if entries and entries[-1].source == "garmin" else "typed"

    def mean(metric: HealthMetric, days: int, minimum: int) -> p.Figure | None:
        entries = series(metric)
        start = today - dt.timedelta(days=days - 1)
        inside = [e for e in entries if e.date >= start]
        if len(inside) < minimum:
            return None
        return p.Figure(
            value=round(statistics.fmean(e.value for e in inside), 1),
            source=source(inside),
            date=inside[-1].date,
            count=len(inside),
        )

    vo2 = series(HealthMetric.vo2max)
    return p.Watch(
        resting_hr=mean(HealthMetric.resting_hr, health.ACUTE_DAYS, 3),
        sleep_hours=mean(HealthMetric.sleep_hours, health.CHRONIC_DAYS, health.ACUTE_DAYS),
        vo2max=p.Figure(value=vo2[-1].value, source=source(vo2), date=vo2[-1].date)
        if vo2
        else None,
    )


def _body(
    file: AthleteFile, days: Sequence[t.TestDay] = ()
) -> tuple[list[p.RegionView], list[p.ConstraintView]]:
    gated = {c.region: c for c in file.constraint if c.gates}
    # A test-day re-rate newer than the file is the rating now.
    now = {r.id: r for r in testday.regions(file, days)}
    regions = [
        p.RegionView(
            id=key,
            health=now[key].health,
            source=now[key].source,
            rated=now[key].rated,
            gate=f"G{gated[key].gate_passed}" if key in gated and region.health is None else None,
            history=region.history,
            now=region.now,
            watch=region.watch,
            trigger=region.trigger,
            fix=region.fix,
            note=region.note,
        )
        for key, region in file.body.items()
    ]
    constraints = [
        p.ConstraintView(
            **c.model_dump(exclude={"gates"}),
            gates=[
                p.GateView(
                    n=g.n,
                    unlocks=g.unlocks,
                    check=g.check,
                    passed=g.n <= c.gate_passed,
                    next=g.n == c.gate_passed + 1,
                )
                for g in c.gates
            ],
        )
        for c in file.constraint
    ]
    return regions, constraints


def profile(cfg: Settings, repo: Repository, today: dt.date) -> p.AthleteProfile:
    """The profile view, assembled. Never raises over athlete.toml: a bad
    file is a state the view names."""
    path = cfg.path("athlete")
    feeds = stats(cfg.path("stats"))
    defs = [p.StatDef(**s.model_dump(exclude={"unfed"})) for s in feeds.stat]
    try:
        file = athlete(path)
    except ValueError as error:
        return p.AthleteProfile(
            state=p.ProfileState.invalid, file=path.name, error=_first_line(error), stats=defs
        )
    if file is None:
        return p.AthleteProfile(state=p.ProfileState.missing, file=path.name, stats=defs)

    days = repo.test_days()
    regions, constraints = _body(file, days)
    # A week longer than the rail's four, because the plan's window ends the
    # Saturday before this week's Sunday.
    meals = repo.meal_history(health.CHRONIC_DAYS + health.ACUTE_DAYS, before=today)
    gaps = repo.meal_gaps(today - dt.timedelta(days=health.CHRONIC_DAYS + health.ACUTE_DAYS), today)
    weights = repo.health_series(HealthMetric.weight, 400)
    drinks = repo.drink_history(health.CHRONIC_DAYS, before=today)
    visits = repo.bathroom_history(health.CHRONIC_DAYS, before=today)

    def points(metric: HealthMetric) -> list[tuple[dt.date, float]]:
        return [(e.date, e.value) for e in repo.health_series(metric, 90) if e.date <= today]

    plan = fuel_plan(
        file,
        meals,
        [(e.date, e.value) for e in weights if e.date <= today],
        points(HealthMetric.calories_out),
        today,
        gaps,
    )

    return p.AthleteProfile(
        state=p.ProfileState.ok,
        file=path.name,
        as_of=file.as_of,
        athlete=file.athlete.model_dump(mode="json"),
        record=file.record.model_dump(mode="json"),
        tournament=file.tournament.model_dump(mode="json", exclude={"bout"}),
        training=file.training.model_dump(mode="json", exclude={"numbers"}),
        goals=file.goals.model_dump(mode="json"),
        numbers=file.training.numbers.model_dump(mode="json") if file.training.numbers else None,
        card=[
            p.CardBout(
                **b.model_dump(),
                days_out=(b.date - today).days if b.date >= today else None,
            )
            for b in file.tournament.bout
        ],
        watch=_watch(repo, today),
        weight=_weight(file, weights, today),
        regions=regions,
        constraints=constraints,
        flags=_test_flags(cfg, feeds, file, days),
        capacity=capacity(cfg, feeds, days),
        investment=investment(repo.sessions(), feeds, today),
        fuel=fuel(
            meals,
            drinks,
            visits,
            points(HealthMetric.calories_out),
            points(HealthMetric.sweat_loss_ml),
            today,
            gaps,
            plan,
        ),
        fuel_plan=plan,
        stats=defs,
    )


# --- words --------------------------------------------------------------------


def _first_line(error: Exception) -> str:
    """A pydantic error is a paragraph; the view wants the first fault."""
    if isinstance(error, ValidationError):
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        return f"{where}: {first['msg']}" if where else first["msg"]
    return str(error).splitlines()[0]


def _day(date: dt.date) -> str:
    return f"{date.day} {date.strftime('%b')}"


def _span(start: dt.date, end: dt.date) -> str:
    return f"{_day(start)}–{_day(end)}"
