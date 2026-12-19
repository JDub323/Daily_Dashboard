"""The goals board as the browser sees it, and the four writes it can make.

The file's own models -- what a season and a goal *are* -- are in
`dashboard/goals.py`, beside the loader, like athlete.toml's. These are the
projection: the file joined to what has been ticked, typed and chosen, with
the state worked out server-side so the panel only formats it.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Literal

from pydantic import Field

from .common import Base


class GoalState(StrEnum):
    """One per goal, in the order they win: a goal marked done is done
    however vague it was, and a vague one is not "on track" to anything."""

    done = "done"
    unclear = "unclear"
    overdue = "overdue"
    """Past its by-date (a decision: its decide-by) and not done."""
    behind = "behind"
    """Not yet overdue, but a step's by-date has passed or the number is off
    the straight line from its start to its target."""
    on_track = "on_track"


Source = Literal["weight7d", "best5k", "miles_week", "manual"]


class StepView(Base):
    text: str
    by: dt.date | None = None
    done: bool = False


class GoalView(Base):
    id: str
    title: str
    kind: Literal["number", "steps", "decision"]
    state: GoalState
    missing: list[str] = Field(default_factory=list)
    """What the forcing rule wants before this goal counts as specific --
    "a target", "a by-date". Empty when it is. Drawn as "unclear: needs …"."""
    by: dt.date | None = None
    """The by-date, or a decision's decide-by."""
    marked_done: bool = False

    # number
    source: Source | None = None
    start: float | None = None
    target: float | None = None
    current: float | None = None
    """The latest reading: the scale's trend, the best 5k, this week's
    miles, or the number last typed. None when there is none yet."""
    expected: float | None = None
    """Where the straight line from start to target is today, when there
    is a start to draw it from. What `behind` is measured against."""
    unit: str = ""
    lower_is_better: bool | None = None
    time: bool = False
    """Seconds, to be shown as m:ss."""

    # steps
    done_when: str = ""
    steps: list[StepView] = Field(default_factory=list)
    next: StepView | None = None

    # decision
    question: str = ""
    options: list[str] = Field(default_factory=list)
    criteria: list[str] = Field(default_factory=list)
    choice: str | None = None


class SeasonView(Base):
    key: str
    name: str
    starts: dt.date
    ends: dt.date


class GoalsPanel(Base):
    """The board for the season containing `today`.

    `error` is a goals.toml that does not load, said in one line; `season` is
    None with no error when the file is absent or no season contains today,
    and `note` then says which."""

    file: str = "goals.toml"
    season: SeasonView | None = None
    goals: list[GoalView] = Field(default_factory=list)
    error: str | None = None
    note: str | None = None


class _GoalWrite(Base):
    date: dt.date
    goal_id: str = Field(min_length=1, max_length=64)


class GoalStepRequest(_GoalWrite):
    step: str = Field(min_length=1, max_length=200)
    done: bool


class GoalValueRequest(_GoalWrite):
    value: float = Field(ge=-1e9, le=1e9)


class GoalChoiceRequest(_GoalWrite):
    option: str = Field(default="", max_length=200)
    """'' takes a choice back."""


class GoalDoneRequest(_GoalWrite):
    done: bool
