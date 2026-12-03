"""The math tab's problem: drawing one, hints, carrying it to tomorrow,
marking it, and the archive.
"""

from __future__ import annotations

from fastapi import APIRouter

from .. import content, state
from ..deps import Cfg, Repo, Today
from ..models import api
from ..models.common import DayMode

router = APIRouter()

# -- math --------------------------------------------------------------


@router.post("/api/math/new")
def math_new(cfg: Cfg, repo: Repo, body: api.MathNewRequest) -> api.MathPanel:
    """Serve today's problem from the batch, or the pool, or fail.

    This was an ndjson stream: the generation behind it was a multi-minute
    agentic run with web search, and the status lines were what kept the
    panel from looking hung. Nothing here is paid or slow any more -- both
    remaining sources are a local file read -- so it is an ordinary POST
    that hands back the panel, and the browser gets the problem in the
    same shape every other daily arrives in.
    """
    # A reading day draws no problem; what it "draws" is the plan, out of
    # the same overnight directory. One endpoint rather than two because
    # the panel's gesture is the same either way -- this is the button that
    # puts the day on the record.
    if cfg.math.mode_for(body.date) is DayMode.reading:
        content.import_study_plan(cfg, repo, body.date)
    else:
        content.next_problem(cfg, repo, body.date)
    return state.math_panel(cfg, repo, body.date)


@router.post("/api/math/hint")
def math_hint(cfg: Cfg, repo: Repo, body: api.MathHintRequest) -> api.MathPanel:
    """Reveal one more hint, up to what the *day* allows.

    The cap is computed here rather than in the repository, which may not
    read config, and it is the whole of the two-day barrier: on day one it
    is zero, so this call is a no-op and the hints stay out of the payload
    `math_panel` builds. A client cannot ask its way past it.
    """
    attempt = repo.math_attempt(body.date)
    problem = repo.problem(attempt.problem_id) if attempt else None
    if problem is None:
        raise LookupError(f"no problem drawn on {body.date}")
    repo.reveal_hint(body.date, content.hints_available(cfg, body.date, problem))
    return state.math_panel(cfg, repo, body.date)


@router.post("/api/math/carry")
def math_carry(cfg: Cfg, repo: Repo, body: api.MathCarryRequest) -> api.MathPanel:
    """End day one of the two-day problem with it still unsolved.

    Writes no rating event -- the result lands once, tomorrow. A 409 for a
    day that is not day one of a two-day problem, because carrying a
    Wednesday would be a day that never gets rated at all.
    """
    if not cfg.math.carries_over(body.date):
        raise ValueError(f"{body.date} is not day one of a two-day problem")
    repo.carry_math(body.date)
    return state.math_panel(cfg, repo, body.date)


@router.post("/api/math/finish")
def math_finish(cfg: Cfg, repo: Repo, body: api.MathFinishRequest) -> api.MathPanel:
    # Scoring and the elo update happen in one transaction inside the
    # repository. The browser no longer does the arithmetic -- including
    # the speed bonus, which is why the minutes cross the wire raw and the
    # multiplier is never sent by the client.
    #
    # `early_solve` is the one thing the repository cannot work out for
    # itself: whether today is day one of a two-day problem is a question
    # about [math.week]. It is asserted here and *checked* there against the
    # row -- the bonus needs a genuine day-one, unhinted solve.
    repo.finish_math(
        body.date,
        body.outcome,
        body.minutes,
        cfg.math.par_minutes,
        rubric_hit=body.rubric_hit,
        early_solve=cfg.math.carries_over(body.date),
    )
    return state.math_panel(cfg, repo, body.date)


@router.post("/api/math/own")
def math_own(cfg: Cfg, repo: Repo, body: api.MathOwnRequest) -> api.MathPanel:
    """Work a problem you brought, on one of the two days that allow it.

    The showcase day, and a day two that a day-one solve turned into a day
    off. Refused elsewhere with a 409: every other day has a problem of its
    own, and letting this replace it would make the ladder optional.

    This is the only paid call the math problem makes. It is a few hundred
    tokens on the cheap model and it fires only when you paste something --
    never on a page load, which is the property that made the old $0.15-0.80
    generation worth deleting.
    """
    mode = cfg.math.mode_for(body.date)
    free = cfg.math.is_second_day(body.date) and repo.carried_math_attempt(body.date) is None
    if mode is not DayMode.proof_showcase and not free:
        raise ValueError(
            f"{body.date} has a problem of its own; bring your own on the showcase day, "
            f"or on a day two you earned off by solving day one"
        )
    content.own_problem(cfg, repo, body.date, body.statement, body.source)
    return state.math_panel(cfg, repo, body.date)


@router.post("/api/math/segment")
def math_segment(cfg: Cfg, repo: Repo, body: api.StudySegmentRequest) -> api.MathPanel:
    """Tick or skip one segment of Sunday's reading plan.

    Unrated, like the whole day. What it writes that matters is the skip
    reason, which is the only thing that stops the next generation opening
    with the introduction you skipped last month.
    """
    repo.mark_segment(body.date, body.index, done=body.done, reason=body.reason)
    return state.math_panel(cfg, repo, body.date)


@router.get("/api/math/archive")
def math_archive(cfg: Cfg, repo: Repo, date: Today) -> api.MathArchiveResponse:
    """Past problems, and which of them can still be submitted.

    Dated for the eligibility window, which is counted in days from today
    -- and only the browser knows which day that is.
    """
    return state.math_archive(cfg, repo, date)


@router.post("/api/math/late")
def math_late(cfg: Cfg, repo: Repo, body: api.MathLateRequest) -> api.MathLateResponse:
    """Submit a lapsed day. Cancels the lapse and rates the result.

    A 409 for a day that is not a lapse, out of the window, or already
    submitted -- all three are `ValueError` from the repository, which is
    the conflict the client should be told about rather than a fault.
    """
    repo.finish_math_late(body.date, body.target, body.outcome, body.minutes, cfg.math.par_minutes)
    return api.MathLateResponse(
        panel=state.math_panel(cfg, repo, body.date),
        archive=state.math_archive(cfg, repo, body.date),
    )
