"""The week's quotas: what is done so far, Sunday to today.

Over winter break the schedule is too loose to hang fixed days on, so the asks
are weekly -- three lifts, two hours of math, some miles -- and the strip over
the home tab's week grid shows each one against its target. This module is the
*done* half. The *placed* half (how many matching events are on the calendar)
is counted in the browser off the week the grid already fetched, because that
is where the events are; see `web/app/quotas.js`.

Read-only over `activities.py`: its type table is what says which Garmin types
are a lift and which are a run, and a second copy here would drift from it.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

from . import activities, health
from .config import Settings
from .db.repository import Repository
from .models import api
from .models import domain as d
from .models.common import MathStatus, SessionKind

METRES_PER_MILE = 1609.344

INDOOR_RUNS = {"treadmill_running", "indoor_running"}
"""Runs with no GPS under them -- the ones whose distance is the wrist's guess."""

WORKED = {MathStatus.solved, MathStatus.failed, MathStatus.partial, MathStatus.carried}
"""Attempts that were sat down to. `open` is drawn and untouched, `lapsed` is
drawn and never marked -- neither is time spent."""


def is_strength(activity: d.WatchActivity) -> bool:
    return SessionKind.strength in activities.kinds_for(activity.type)


def is_run(activity: d.WatchActivity) -> bool:
    """Every running type the claim table knows, plus any `*running` Garmin
    adds later that nobody has mapped yet."""
    return activity.type.endswith("running") or activities.kind_of(activity.type).label == "run"


def run_distance_m(activity: d.WatchActivity) -> float:
    """The one place a run's distance is read.

    `distance_m` is the watch's figure, and the watch is wrong on a treadmill
    (2.74 km for 23:31 on 2026-12-05). `distance_override_m` is the
    treadmill's figure, typed on the strip (migration 52), and wins whenever
    it is there -- including a typed zero."""
    if activity.distance_override_m is not None:
        return activity.distance_override_m
    return activity.distance_m or 0.0


def miles_of(metres: float | None) -> float | None:
    return round(metres / METRES_PER_MILE, 2) if metres is not None else None


def run_rows(acts: Sequence[d.WatchActivity]) -> list[api.QuotaRun]:
    """The week's runs as the miles card lists them, so a wrong treadmill
    figure can be typed over where it shows up as too few miles."""
    return [
        api.QuotaRun(
            id=a.id,
            date=a.date,
            started=a.started,
            treadmill=a.type in INDOOR_RUNS,
            seconds=a.seconds,
            watch_mi=miles_of(a.distance_m),
            override_mi=miles_of(a.distance_override_m),
        )
        for a in acts
        if is_run(a)
    ]


def lifts(sessions: Sequence[d.TrainingSession], acts: Sequence[d.WatchActivity]) -> int:
    """Strength sessions, plus watch strength activities no session claims.

    A claimed activity *is* its session, so counting both would count one lift
    twice. An unclaimed one is still a lift he did -- the common case, since he
    rarely taps the claim -- so it counts on its own."""
    claimed = {s.garmin_activity_id for s in sessions if s.garmin_activity_id is not None}
    logged = sum(1 for s in sessions if s.kind is SessionKind.strength)
    recorded = sum(1 for a in acts if is_strength(a) and a.id not in claimed)
    return logged + recorded


def miles(acts: Sequence[d.WatchActivity]) -> float:
    return round(sum(run_distance_m(a) for a in acts if is_run(a)) / METRES_PER_MILE, 1)


def math_minutes(
    attempts: Sequence[d.MathAttempt], plans: Sequence[d.StudyPlan]
) -> tuple[int, int]:
    """`(minutes, untimed)` for the week's math.

    Minutes are what the attempts report (self-reported, compute days only --
    a proof day has no timer), plus each done Sunday reading segment at its
    planned length. `untimed` is the worked attempts with no minutes, which the
    total cannot include and the strip says out loud instead."""
    worked = [a for a in attempts if a.status in WORKED]
    minutes = sum(a.minutes for a in worked if a.minutes)
    minutes += sum(p.segments[i].minutes for p in plans for i in p.done if i < len(p.segments))
    return minutes, sum(1 for a in worked if not a.minutes)


def week(cfg: Settings, repo: Repository, today: dt.date) -> api.QuotaWeek:
    q = cfg.quotas
    start = health.week_of(today)
    sessions = repo.sessions_between(start, today)
    acts = repo.activities_between(start, today)
    plans = [
        plan
        for offset in range((today - start).days + 1)
        if (plan := repo.study_plan(start + dt.timedelta(days=offset))) is not None
    ]
    minutes, untimed = math_minutes(repo.math_attempts_between(start, today), plans)
    return api.QuotaWeek(
        start=start,
        quotas=[
            api.Quota(
                key="lift",
                done=lifts(sessions, acts),
                target=q.lift,
                keywords=q.lift_keywords,
            ),
            api.Quota(
                key="math",
                done=minutes,
                target=q.math_minutes,
                unit="min",
                keywords=q.math_keywords,
                placed_counts="minutes",
                untimed=untimed,
            ),
            api.Quota(
                key="miles",
                done=miles(acts),
                target=q.miles,
                unit="mi",
                keywords=q.miles_keywords,
                placed_counts="never",
            ),
        ],
        runs=run_rows(acts),
    )


def break_rules(cfg: Settings) -> api.BreakRules | None:
    b = cfg.break_
    if b is None:
        return None
    return api.BreakRules(
        starts=b.starts, ends=b.ends, bed_by=b.bed_by, up_by=b.up_by, bed_exempt=b.bed_exempt
    )
