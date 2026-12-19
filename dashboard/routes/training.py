"""Training and the body: the athlete profile, test day, the health panel,
readiness, sessions and what hangs off them (practice notes, spar film,
round cards), the camp's pause, and the Garmin sync.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from .. import (
    activities,
    ask,
    athlete,
    dining,
    garmin,
    logs,
    plates,
    practice,
    quotas,
    state,
    testday,
    trainplan,
)
from ..deps import Beat, Cfg, Repo, Today
from ..models import api
from ..models.boxing import SparFilmRequest
from ..models.profile import AthleteProfile
from ..models.testday import TestDayRequest, TestPanel

log = logs.get(__name__)


router = APIRouter()

# -- health / log / completion -----------------------------------------

# Each of these returns the whole panel rather than the row it wrote. The
# derived block is a function of the entire history, so a session logged at
# 6pm moves this week's load, the ratio and the monotony at once -- handing
# back one row would leave the browser to recompute three numbers it has
# deliberately never been taught to compute.


@router.get("/api/athlete")
def athlete_profile(cfg: Cfg, repo: Repo, date: Today) -> AthleteProfile:
    """The athlete profile: athlete.toml joined to the scale, the watch and
    the logs. Its own route rather than more of `/api/health`, because it
    is read when the view opens and not on every pulse -- nothing on it
    changes by the minute."""
    return athlete.profile(cfg, repo, date)


@router.get("/api/testday")
def testday_panel(cfg: Cfg, repo: Repo, date: Today) -> TestPanel:
    """Test day for the phone: the battery, the regions to re-rate, every
    past test day, and the watch's sleep for last night. Read on the way
    into the phone's test tab and cached there, so the day runs with the
    laptop off."""
    return testday.panel(cfg, repo, date)


@router.post("/api/testday")
def testday_write(cfg: Cfg, repo: Repo, body: TestDayRequest) -> TestPanel:
    """One write to a test day -- the conditions, a test or two, or the
    re-rate -- answered with the panel. Safe to resend: a result is one row
    per (date, test, side), and the same write lands on the same row."""
    return testday.write(cfg, repo, body)


@router.get("/api/health")
def health_panel(
    cfg: Cfg, repo: Repo, date: Today, request: Request, beat: Beat = None
) -> api.HealthPanel:
    """The health tab's payload, on its own.

    Every write below already returns this, so the browser has never needed
    to *ask* for it -- the dashboard gets it in the boot payload and keeps
    it fresh from its own responses. The phone log at `/m` is the client
    that does need to ask: it opens on one of the five logs, and the whole
    of `/api/state` is a page of maths problems, feeds and ratings to
    redraw a list of what you have eaten today.

    The dashboard asks too, on a beat, and that is the second thing this
    route does. The panel has two sources -- rows the phone posted, which
    are in the table by the time anyone could ask for them, and rows the
    watch has not been fetched for yet -- and polling only ever covered the
    first. So the readings the phone hands to Garmin arrived on a trigger
    the dashboard no longer had: a page load. Kicking the sync from here
    gives them the same treatment as a meal, one beat late instead of one
    reload late, and costs nothing on the request -- `sync_in_background`
    is a thread, and the floor in `_claim` is what stops a poll every
    thirty seconds becoming a trip to Garmin every thirty seconds.
    """
    if beat is not None:
        garmin.sync_in_background(
            cfg,
            request.app.state.db,
            date,
            floor_minutes=(
                cfg.garmin.focus_interval_minutes
                if beat == "focus"
                else cfg.garmin.min_interval_minutes
            ),
        )
        # The dining hall's menu on the same beat, for the same reason: a
        # thread, and a no-op while today's file is fresh.
        dining.refresh_in_background(cfg, cfg.path("dining"), date)
    # Plate numbers waiting in `batches/` -- from the Doc, or from the photo
    # batch -- are taken in here, the read both clients poll. A glob when
    # there is nothing, which is nearly always.
    plates.absorb(cfg.path("batches"), repo, date)
    # And a meal's questions nobody will close: a run lost to a restart,
    # or questions left unanswered all day. See `dashboard/ask.py`.
    ask.tidy(cfg, repo)
    return state.health_panel(cfg, repo, date)


@router.post("/api/health")
def health_log(cfg: Cfg, repo: Repo, body: api.HealthLogRequest) -> api.HealthPanel:
    repo.log_health(body.metric, body.date, body.value, body.source)
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/readiness")
def readiness(cfg: Cfg, repo: Repo, body: api.ReadinessRequest) -> api.HealthPanel:
    repo.log_readiness(
        body.date,
        body.sleep_quality,
        body.fatigue,
        body.soreness,
        body.stress,
        body.motivation,
        bed=body.bed,
        woke=body.woke,
    )
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/session")
def session_add(cfg: Cfg, repo: Repo, body: api.SessionRequest) -> api.HealthPanel:
    logged = repo.add_session(
        body.date,
        body.kind,
        body.rpe,
        body.minutes,
        body.note,
        plan_key=body.plan_key,
        focus=body.focus,
        quality=body.quality,
        started=body.started,
        lifts=[(e.lift, e.sets, e.reps, e.seconds, e.weight) for e in body.lifts],
        fix=body.fix,
    )
    # The boxing children, in the same transaction -- see `models/boxing.py`.
    repo.add_rounds(logged.id, body.rounds)
    repo.add_spars(logged.id, body.spars)
    # The watch may already have this one; join them now rather than at
    # the next sync. See `activities.link`.
    activities.link(repo, body.date, body.date)
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/session/claim")
def session_claim(cfg: Cfg, repo: Repo, body: api.ClaimRequest) -> api.HealthPanel:
    """A session from an activity the watch recorded -- the phone's
    "recorded, not logged" row. Its minutes, start and (where the watch
    asked) RPE are the watch's, and the row says so. A second claim of
    the same activity is a 409, not a second session."""
    activity = repo.activity(body.activity_id)
    if activity is None:
        raise LookupError(f"no activity {body.activity_id}")
    repo.claim_activity(
        activity,
        body.kind,
        focus=body.focus,
        rpe=body.rpe,
        quality=body.quality,
        note=body.note,
    )
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/watch/distance")
def watch_distance(cfg: Cfg, repo: Repo, body: api.RunDistanceRequest) -> api.QuotaWeek:
    """A run's distance typed over the watch's -- the treadmill's console
    beats the FR165's wrist guess. Stored as metres in its own column, which
    the sync never writes; `miles` null gives the watch's figure back.

    Returns the week's quotas, because the miles card is where it is typed
    and the strip is what it moves. A run only: a typed distance on a lift
    would count for nothing and mean nothing, so it is a 409."""
    activity = repo.activity(body.activity_id)
    if activity is None:
        raise LookupError(f"no activity {body.activity_id}")
    if not quotas.is_run(activity):
        raise ValueError(f"activity {body.activity_id} is a {activity.type}, not a run")
    metres = round(body.miles * quotas.METRES_PER_MILE, 1) if body.miles is not None else None
    repo.set_distance_override(activity.id, metres)
    return quotas.week(cfg, repo, body.date)


@router.post("/api/practice")
def practice_write(cfg: Cfg, repo: Repo, body: api.PracticeRequest) -> api.HealthPanel:
    """The post-practice page: the HIIT it logs and the notes. Saving the
    same day again replaces the page -- see `dashboard/practice.py`."""
    practice.write(repo, body)
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/spar/film")
def spar_film(cfg: Cfg, repo: Repo, body: SparFilmRequest) -> api.HealthPanel:
    """A spar's film link, added once whoever filmed it sends it on."""
    if not repo.set_spar_film(body.spar_id, body.film):
        raise LookupError(f"no spar {body.spar_id}")
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/session/card")
def session_card(cfg: Cfg, repo: Repo, body: api.SessionCardRequest) -> api.HealthPanel:
    """One prescribed outing, however many rows it splits into.

    The unique index on `plan_key` is what makes a double-submitted card an
    error rather than a doubled day, and the request's own transaction is
    what stops a rejected second half leaving the first half logged.
    """
    repo.add_sessions(
        body.date,
        [(p.kind, p.rpe, p.minutes, p.note, p.plan_key) for p in body.parts],
    )
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/session/delete")
def session_delete(cfg: Cfg, repo: Repo, body: api.SessionDeleteRequest) -> api.HealthPanel:
    # POST rather than DELETE, and the id in the body rather than the path,
    # because the response needs `date` to rebuild the panel -- and "today"
    # is the browser's to name, never this process's. A DELETE with the id
    # in the path would have had the server reach for its own clock.
    if not repo.delete_session(body.session_id):
        raise LookupError(f"no session {body.session_id}")
    return state.health_panel(cfg, repo, body.date)


# -- the camp stopping and starting --------------------------------------
#
# The two writes the health tab is allowed to make, and they are worth a
# word because that tab took no input at all between 2026-09-01 and this.
# The rule that emptied it holds: *logging what happened* belongs to the
# phone, because it is something you say standing in a doorway having just
# finished. Editing the plan is the other thing -- a decision made at a
# desk, off the same panel that shows the camp -- and there is nowhere
# better for it than beside the weeks it moves.


@router.post("/api/camp/pause")
def camp_pause(cfg: Cfg, repo: Repo, body: api.CampPauseRequest) -> api.HealthPanel:
    """Stop the camp from `date`. Refused if it is already stopped.

    Two refusals, and they are not the same one. The index refuses a second
    *open* break -- see `Repository.pause_camp`. This refuses a second break
    while an earlier one is closed but has not reached its Sunday, which the
    index cannot see and which would leave two breaks covering the same
    days: `paused_on` would answer with whichever came back first and
    `shift` would count them both. The panel never offers it, because a
    committed pause shows no pause button; an API client could.
    """
    if trainplan.paused_on(repo.camp_breaks(), body.date):
        raise ValueError("the camp is already paused")
    repo.pause_camp(body.date, body.reason)
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/camp/resume")
def camp_resume(cfg: Cfg, repo: Repo, body: api.CampResumeRequest) -> api.HealthPanel:
    """Set the Sunday the camp comes back on, or take one back.

    The date is derived here, from the browser's `today`, rather than taken
    from the body: `next_sunday` has one answer and a field that can hold
    only one value is a field a client can only get wrong.
    """
    if body.cancel:
        if repo.cancel_resume(body.date) is None:
            raise LookupError("there is no pending resume to cancel")
    elif repo.resume_camp(trainplan.next_sunday(body.date)) is None:
        raise LookupError("the camp is not paused")
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/garmin/sync")
def garmin_sync(cfg: Cfg, repo: Repo, body: api.GarminSyncRequest) -> api.HealthPanel:
    """A sync you asked for, run **on the request** rather than behind it.

    The opposite of the automatic one, on purpose. The automatic sync is
    allowed to be invisible because nobody is waiting for it; a sync you
    pressed a button for has somebody watching, and handing them a panel
    that has not changed yet -- with the numbers landing a few seconds
    later in a payload they have to reload to see -- is the button
    appearing not to work.

    Failure is a sentence, not a traceback: `GarminError` already carries
    one, and the error handler renders it into the panel.
    """
    if not cfg.garmin.enabled:
        raise ValueError("the garmin sync is off -- set [garmin].enabled in config.toml")
    wrote = garmin.sync(cfg, repo, body.date, body.days)
    garmin.record_manual(wrote)
    log.info("garmin sync (manual) wrote %d row(s) through %s", wrote, body.date)
    return state.health_panel(cfg, repo, body.date)
