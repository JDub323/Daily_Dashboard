"""The goals board: its read, and the four things the dash can do to a goal.

Every write answers with the whole board, like the health writes: a tick can
move a goal from unclear to on track, and the browser is never taught to work
that out for itself.
"""

from __future__ import annotations

from fastapi import APIRouter

from .. import goals
from ..deps import Cfg, Repo, Today
from ..models import goals as g

router = APIRouter()


@router.get("/api/goals")
def goals_panel(cfg: Cfg, repo: Repo, date: Today) -> g.GoalsPanel:
    """The board on its own. The laptop has it in `/api/state`."""
    return goals.panel(cfg, repo, date)


@router.post("/api/goals/step")
def goals_step(cfg: Cfg, repo: Repo, body: g.GoalStepRequest) -> g.GoalsPanel:
    """Tick or untick one step, named by its words."""
    return goals.tick(cfg, repo, body)


@router.post("/api/goals/value")
def goals_value(cfg: Cfg, repo: Repo, body: g.GoalValueRequest) -> g.GoalsPanel:
    """The current number of a `manual` goal."""
    return goals.set_value(cfg, repo, body)


@router.post("/api/goals/choice")
def goals_choice(cfg: Cfg, repo: Repo, body: g.GoalChoiceRequest) -> g.GoalsPanel:
    """Choose a decision's option; '' takes the choice back."""
    return goals.choose(cfg, repo, body)


@router.post("/api/goals/done")
def goals_done(cfg: Cfg, repo: Repo, body: g.GoalDoneRequest) -> g.GoalsPanel:
    """Mark a whole goal done, or not done."""
    return goals.mark_done(cfg, repo, body)
