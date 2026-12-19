"""The goals board: results, as opposed to the habits the rest of the app counts.

"Sub-20 5k", "181.0 lb", "decide on ACE" -- things that are true or not by a
date, rather than things done every day. Asked for with the winter break
redesign (2026-12-18), and permanent: the board rolls over by season, and
winter break is only the first.

--- two halves -----------------------------------------------------------------

- `goals.toml` -- what the goals *are*: each season's dates, and each goal's
  target, steps or options. Hand-edited, read-only to the server, gitignored
  because it is a list of personal ambitions; `goals.example.toml` is its
  committed shape, and the one the tests read.
- `goal_progress` (migration 51) -- what he did about them on the dash: a
  step ticked, a number typed, an option chosen, a goal marked done.

--- the forcing rule -------------------------------------------------------------

The point of the feature. He asked to be made to turn vague goals into
specific ones, so every goal works out what it is missing -- a target, a
by-date, a done-condition, a next step with a date on it -- and while that
list is not empty the board says "unclear: needs …" in the alarm colour. A
goal can be written down half-formed; it cannot sit there looking like a plan.

--- a typo is shown, never thrown --------------------------------------------------

Strict like athlete.toml: every table forbids keys it does not know, so
`tagret = 181` is a file that refuses to load rather than a goal that quietly
has no target. But the refusal is the board's `error` line, never a failed
`/api/state` -- the rest of the dashboard does not depend on this file.
"""

from __future__ import annotations

import datetime as dt
import functools
import logging
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from . import activities, filecache, health, quotas
from .config import Settings
from .db.repository import Repository
from .models import domain as d
from .models import goals as g
from .models.common import Base, HealthMetric

log = logging.getLogger(__name__)

GOAL_ID = r"^[a-z0-9][a-z0-9_-]*$"
"""`weight`, `5k`, `apply-agent`: short, lower case, and safe in a URL."""

RUN_5K_MIN_M = 4900.0
"""The shortest run that counts as a 5k. A 5k course the watch measures at
4.93 km is still a 5k; its time is scaled up to 5000 m, so a short course
never flatters the number by more than the 2% it is short."""

M_PER_MILE = 1609.344


# --- goals.toml -----------------------------------------------------------------


class Season(Base):
    key: str = Field(pattern=GOAL_ID, max_length=64)
    name: str = Field(min_length=1)
    starts: dt.date
    ends: dt.date

    @model_validator(mode="after")
    def _ends_after(self) -> Season:
        if self.ends < self.starts:
            raise ValueError(f"season {self.key!r} ends ({self.ends}) before it starts")
        return self


class Step(Base):
    text: str = Field(min_length=1, max_length=195)
    by: dt.date | None = None


class _Goal(Base):
    id: str = Field(pattern=GOAL_ID, max_length=64)
    season: str
    title: str = Field(min_length=1)


class NumberGoal(_Goal):
    kind: Literal["number"]
    source: g.Source = "manual"
    start: float | None = None
    target: float | None = None
    by: dt.date | None = None
    lower_is_better: bool | None = None
    """Optional: without it, a target below the start (or the current
    reading) means lower is better, and a 5k time always is."""
    unit: str = Field(default="", max_length=8)
    """Printed after the target -- `lb`, `mi`, `h`. A `best5k` is seconds
    and is printed as m:ss without one."""


class StepsGoal(_Goal):
    kind: Literal["steps"]
    done_when: str = ""
    by: dt.date | None = None
    step: list[Step] = Field(default_factory=list)

    @field_validator("step")
    @classmethod
    def _distinct(cls, steps: list[Step]) -> list[Step]:
        # A tick is keyed by the step's words, so two steps with the same
        # words would tick together.
        texts = [s.text for s in steps]
        if len(set(texts)) != len(texts):
            raise ValueError(f"two steps have the same text: {texts}")
        return steps


class DecisionGoal(_Goal):
    kind: Literal["decision"]
    question: str = ""
    decide_by: dt.date | None = None
    options: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list)
    criteria: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)

    @field_validator("options")
    @classmethod
    def _distinct(cls, options: list[str]) -> list[str]:
        if len(set(options)) != len(options):
            raise ValueError(f"an option repeats: {options}")
        return options


Goal = Annotated[NumberGoal | StepsGoal | DecisionGoal, Field(discriminator="kind")]


class GoalsFile(Base):
    season: list[Season] = Field(default_factory=list)
    goal: list[Goal] = Field(default_factory=list)

    @model_validator(mode="after")
    def _names_agree(self) -> GoalsFile:
        keys = [s.key for s in self.season]
        if len(set(keys)) != len(keys):
            raise ValueError(f"[[season]] keys repeat: {keys}")
        ids = [goal.id for goal in self.goal]
        if dupes := sorted({i for i in ids if ids.count(i) > 1}):
            raise ValueError(f"[[goal]] ids repeat: {dupes}")
        for goal in self.goal:
            if goal.season not in keys:
                raise ValueError(f"goal {goal.id!r} names season {goal.season!r}, not a [[season]]")
        return self


def load_goals(path: Path) -> GoalsFile | None:
    """Read goals.toml. None when there is no file; `ValueError` with one
    readable line when it does not load."""
    if not path.exists():
        return None
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    try:
        return GoalsFile(**data)
    except ValidationError as error:
        raise ValueError(_explain(error, data)) from error


#: `load_goals`, re-read only when the file changes -- see `filecache`.
goals_file = filecache.on_mtime(load_goals)


def check(path: Path) -> None:
    """Load the file once at startup, so a bad edit is in the log from boot."""
    try:
        goals_file(path)
    except ValueError as error:
        log.warning("%s does not load: %s", path.name, _line(error))


def _explain(error: ValidationError, data: Mapping[str, Any]) -> str:
    """The first fault, named by the goal it is in rather than its index.

    Pydantic says `goal.3.number.tagret`; the person editing the file wants
    `goal 'weight': tagret`. The union's tag (`number`) is dropped from the
    path, since the goal's kind is not where the mistake is."""
    first = error.errors()[0]
    loc = list(first["loc"])
    msg = str(first["msg"]).removeprefix("Value error, ")
    where = ""
    if len(loc) >= 2 and loc[0] in ("goal", "season") and isinstance(loc[1], int):
        table, index = loc[0], loc[1]
        rows = data.get(table)
        row = rows[index] if isinstance(rows, list) and index < len(rows) else {}
        name = row.get("id" if table == "goal" else "key") if isinstance(row, Mapping) else None
        where = f"{table} {name!r}" if name else f"{table} #{index + 1}"
        rest = loc[2:]
        if rest and rest[0] in ("number", "steps", "decision"):
            rest = rest[1:]
        if rest:
            where += ": " + ".".join(str(part) for part in rest)
    elif loc:
        where = ".".join(str(part) for part in loc)
    return f"{where}: {msg}" if where else msg


def _line(error: Exception) -> str:
    return str(error).splitlines()[0] if str(error) else type(error).__name__


# --- the sources ------------------------------------------------------------------


def is_run(activity: d.WatchActivity) -> bool:
    """A run of any kind the watch records -- road, treadmill, track, trail.
    The list is `activities`' own, so a type it learns to call a run counts."""
    return activities.kind_of(activity.type).label == "run"


def best_5k(runs: Sequence[d.WatchActivity], start: dt.date, end: dt.date) -> float | None:
    """The fastest 5k-equivalent, in seconds, over runs of at least
    `RUN_5K_MIN_M` between `start` and `end` inclusive.

    A longer run counts at its average pace: a 6 km run in 24:00 is a 20:00
    5k. That flatters nobody -- holding a pace for longer is harder."""
    times = [
        a.seconds * 5000.0 / metres
        for a in runs
        if is_run(a)
        and start <= a.date <= end
        and (metres := quotas.run_distance_m(a)) >= RUN_5K_MIN_M
    ]
    return round(min(times), 1) if times else None


def run_miles(runs: Sequence[d.WatchActivity], start: dt.date, end: dt.date) -> float:
    """Miles run between `start` and `end` inclusive. Zero is an answer: a
    week with no run in it is a week of no miles, not a missing reading.
    A typed treadmill figure counts over the watch's -- see
    `quotas.run_distance_m`, which both of these read through."""
    metres = sum(quotas.run_distance_m(a) for a in runs if is_run(a) and start <= a.date <= end)
    return round(metres / M_PER_MILE, 1)


def weight_7d(entries: Sequence[d.HealthEntry], today: dt.date) -> float | None:
    """The scale's 7-day trend -- the same EMA the health rail and the fuel
    target read as "now". None below `health.MIN_POINTS_FOR_WEIGHT`
    weigh-ins, where a trend would be drawing the water."""
    trend = health.weight_trend([(e.date, e.value) for e in entries if e.date <= today])
    return round(trend[0], 1) if trend else None


class Readings:
    """The computed sources, each read at most once per board."""

    def __init__(self, repo: Repository, season: Season, today: dt.date) -> None:
        self.repo, self.season, self.today = repo, season, today

    @functools.cached_property
    def runs(self) -> list[d.WatchActivity]:
        start = min(self.season.starts, health.week_of(self.today))
        return [a for a in self.repo.activities_between(start, self.today) if is_run(a)]

    @functools.cached_property
    def weight(self) -> float | None:
        return weight_7d(self.repo.health_series(HealthMetric.weight, 400), self.today)

    def read(self, source: g.Source) -> float | None:
        if source == "weight7d":
            return self.weight
        if source == "best5k":
            return best_5k(self.runs, self.season.starts, min(self.season.ends, self.today))
        if source == "miles_week":
            return run_miles(self.runs, health.week_of(self.today), self.today)
        return None


# --- one goal's status --------------------------------------------------------------


def _number(
    goal: NumberGoal, saved: Mapping[str, str], season: Season, readings: Readings, today: dt.date
) -> g.GoalView:
    if goal.source == "manual":
        current = float(saved["value"]) if "value" in saved else None
    else:
        current = readings.read(goal.source)
    baseline = goal.start if goal.start is not None else current

    lower = goal.lower_is_better
    if lower is None:
        if goal.target is not None and baseline is not None and goal.target != baseline:
            lower = goal.target < baseline
        else:
            lower = goal.source == "best5k"

    missing = []
    if goal.target is None:
        missing.append("a target")
    if goal.by is None:
        missing.append("a by-date")
    # Something to measure from: the file's start, or failing that a first
    # reading -- the first 5k run, the first number typed. Miles a week
    # always has one, since a week with no runs is a reading of zero.
    if baseline is None:
        missing.append("a current value" if goal.source == "manual" else "a start")

    # The straight line from the start on the season's first day to the
    # target on the by-date. Not for a weekly figure, which starts again
    # every Sunday and has no line to be on.
    expected = None
    if (
        goal.start is not None
        and goal.target is not None
        and goal.by is not None
        and goal.source != "miles_week"
    ):
        span = (goal.by - season.starts).days
        share = 1.0 if span <= 0 else min(max((today - season.starts).days / span, 0.0), 1.0)
        expected = round(goal.start + (goal.target - goal.start) * share, 2)

    def worse(a: float, b: float) -> bool:
        return a > b if lower else a < b

    met = current is not None and goal.target is not None and not worse(current, goal.target)
    behind = current is not None and expected is not None and not met and worse(current, expected)
    return g.GoalView(
        id=goal.id,
        title=goal.title,
        kind="number",
        state=g.GoalState.behind if behind else g.GoalState.on_track,
        missing=missing,
        by=goal.by,
        source=goal.source,
        start=goal.start,
        target=goal.target,
        current=current,
        expected=expected,
        unit=goal.unit,
        lower_is_better=lower,
        time=goal.source == "best5k",
    )


def _steps(goal: StepsGoal, saved: Mapping[str, str], today: dt.date) -> g.GoalView:
    steps = [
        g.StepView(text=s.text, by=s.by, done=saved.get(f"step:{s.text}") == "1") for s in goal.step
    ]
    nxt = next((s for s in steps if not s.done), None)
    missing = []
    if not goal.done_when:
        missing.append("a done-when")
    if goal.by is None:
        missing.append("a by-date")
    if not steps:
        missing.append("a step")
    elif nxt is None:
        missing.append("a next step")
    elif nxt.by is None:
        missing.append("a by-date on the next step")
    behind = nxt is not None and nxt.by is not None and today > nxt.by
    return g.GoalView(
        id=goal.id,
        title=goal.title,
        kind="steps",
        state=g.GoalState.behind if behind else g.GoalState.on_track,
        missing=missing,
        by=goal.by,
        done_when=goal.done_when,
        steps=steps,
        next=nxt,
    )


def _decision(goal: DecisionGoal, saved: Mapping[str, str]) -> g.GoalView:
    choice = saved.get("choice") or None
    if choice not in goal.options:
        choice = None  # an option since reworded out of the file
    missing = []
    if goal.decide_by is None:
        missing.append("a decide-by date")
    if len(goal.options) < 2:
        missing.append("two options" if not goal.options else "a second option")
    if not goal.criteria:
        missing.append("a criterion")
    return g.GoalView(
        id=goal.id,
        title=goal.title,
        kind="decision",
        state=g.GoalState.on_track,
        missing=missing,
        by=goal.decide_by,
        question=goal.question,
        options=goal.options,
        criteria=goal.criteria,
        choice=choice,
    )


def status(
    goal: NumberGoal | StepsGoal | DecisionGoal,
    saved: Mapping[str, str],
    season: Season,
    readings: Readings,
    today: dt.date,
) -> g.GoalView:
    """One goal, joined to its progress, with its state settled.

    The order is the order of `GoalState`: done beats everything (a decision
    is done the moment an option is chosen), then unclear, then overdue, and
    only then the kind's own behind-or-on-track."""
    if isinstance(goal, NumberGoal):
        view = _number(goal, saved, season, readings, today)
    elif isinstance(goal, StepsGoal):
        view = _steps(goal, saved, today)
    else:
        view = _decision(goal, saved)
    view.marked_done = saved.get("done") == "1"
    if view.marked_done or view.choice is not None:
        view.state = g.GoalState.done
    elif view.missing:
        view.state = g.GoalState.unclear
    elif view.by is not None and today > view.by:
        view.state = g.GoalState.overdue
    return view


def current_season(file: GoalsFile, today: dt.date) -> Season | None:
    """The first season containing today. Overlap is allowed and the file's
    order breaks it, so a break nested in a term is listed first."""
    return next((s for s in file.season if s.starts <= today <= s.ends), None)


def panel(cfg: Settings, repo: Repository, today: dt.date) -> g.GoalsPanel:
    """The board. Never raises over goals.toml: a bad file is the board's
    `error`, an absent one or a gap between seasons its `note`."""
    path = cfg.path("goals")
    try:
        file = goals_file(path)
    except ValueError as error:
        return g.GoalsPanel(file=path.name, error=_line(error))
    if file is None:
        return g.GoalsPanel(
            file=path.name, note=f"no {path.name} — copy goals.example.toml and fill it in"
        )
    season = current_season(file, today)
    if season is None:
        return g.GoalsPanel(file=path.name, note=f"no current season — add one to {path.name}")
    saved = repo.goal_progress(season.key)
    readings = Readings(repo, season, today)
    return g.GoalsPanel(
        file=path.name,
        season=g.SeasonView(**season.model_dump()),
        goals=[
            status(goal, saved.get(goal.id, {}), season, readings, today)
            for goal in file.goal
            if goal.season == season.key
        ],
    )


# --- the writes ------------------------------------------------------------------------


def _find(cfg: Settings, goal_id: str) -> NumberGoal | StepsGoal | DecisionGoal:
    path = cfg.path("goals")
    try:
        file = goals_file(path)
    except ValueError as error:
        raise ValueError(f"{path.name} does not load: {_line(error)}") from error
    if file is None:
        raise LookupError(f"no {path.name}")
    goal = next((goal for goal in file.goal if goal.id == goal_id), None)
    if goal is None:
        raise LookupError(f"no goal {goal_id!r} in {path.name}")
    return goal


def _write(repo: Repository, goal: _Goal, field: str, value: str) -> None:
    repo.add_goal_progress(goal.season, goal.id, field, value, dt.datetime.now())


def tick(cfg: Settings, repo: Repository, body: g.GoalStepRequest) -> g.GoalsPanel:
    goal = _find(cfg, body.goal_id)
    if not isinstance(goal, StepsGoal):
        raise ValueError(f"goal {goal.id!r} is a {goal.kind} goal and has no steps")
    if body.step not in {s.text for s in goal.step}:
        raise LookupError(f"goal {goal.id!r} has no step {body.step!r}")
    _write(repo, goal, f"step:{body.step}", "1" if body.done else "0")
    return panel(cfg, repo, body.date)


def set_value(cfg: Settings, repo: Repository, body: g.GoalValueRequest) -> g.GoalsPanel:
    goal = _find(cfg, body.goal_id)
    if not isinstance(goal, NumberGoal):
        raise ValueError(f"goal {goal.id!r} is a {goal.kind} goal and has no number")
    if goal.source != "manual":
        raise ValueError(f"goal {goal.id!r} reads its number from {goal.source}, not by hand")
    _write(repo, goal, "value", repr(body.value))
    return panel(cfg, repo, body.date)


def choose(cfg: Settings, repo: Repository, body: g.GoalChoiceRequest) -> g.GoalsPanel:
    goal = _find(cfg, body.goal_id)
    if not isinstance(goal, DecisionGoal):
        raise ValueError(f"goal {goal.id!r} is a {goal.kind} goal and has no options")
    if body.option and body.option not in goal.options:
        raise LookupError(f"goal {goal.id!r} has no option {body.option!r}")
    _write(repo, goal, "choice", body.option)
    return panel(cfg, repo, body.date)


def mark_done(cfg: Settings, repo: Repository, body: g.GoalDoneRequest) -> g.GoalsPanel:
    goal = _find(cfg, body.goal_id)
    _write(repo, goal, "done", "1" if body.done else "0")
    return panel(cfg, repo, body.date)
