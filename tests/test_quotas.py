"""The week's quotas: the done half the strip over the week grid shows.

What is worth pinning down:

1. **A watch lift a session claims is one lift**, and an unclaimed one still
   counts -- he rarely taps the claim.
2. **The week is Sunday to today**, and nothing outside it leaks in.
3. **Math minutes are what the attempts say**, and an attempt with no minutes
   is reported as untimed rather than silently worth nothing.
"""

from __future__ import annotations

import datetime as dt
import sqlite3

import pytest

from dashboard import quotas, state
from dashboard.config import load_settings
from dashboard.db import Repository
from dashboard.models import api
from dashboard.models import domain as d
from dashboard.models.common import MathOutcome, SessionKind

from .conftest import ROOT

SUNDAY = dt.date(2026, 12, 20)
WEDNESDAY = dt.date(2026, 12, 23)


def activity(id: int, date: dt.date, type: str, *, km: float | None = None, started="07:00"):
    return d.WatchActivity(
        id=id,
        date=date,
        started=started,
        type=type,
        seconds=45 * 60,
        distance_m=km * 1000 if km is not None else None,
    )


def problem(repo, n: int) -> d.MathProblem:
    return repo.add_problem(
        d.MathProblem(
            source=f"Quota test {n}",
            tier="putnam-early",
            anchor=1750,
            statement="Evaluate it.",
            answer="42",
            hints=["a", "b", "c"],
            model="test",
            generated_at=dt.datetime(2026, 12, 1, 9, 0),
        )
    )


def quota(week, key):
    return next(q for q in week.quotas if q.key == key)


# --- the pure counts --------------------------------------------------------


def test_a_claimed_watch_lift_counts_once_and_an_unclaimed_one_counts():
    acts = [
        activity(1, SUNDAY, "strength_training"),
        activity(2, WEDNESDAY, "strength_training"),
        activity(3, WEDNESDAY, "running", km=5),  # not a lift
    ]
    sessions = [
        # Claimed activity 1: the same lift as the activity.
        d.TrainingSession(
            id=10, date=SUNDAY, kind=SessionKind.strength, rpe=7, minutes=45, garmin_activity_id=1
        ),
        # Logged by hand, no watch.
        d.TrainingSession(id=11, date=WEDNESDAY, kind=SessionKind.strength, rpe=7, minutes=40),
        d.TrainingSession(id=12, date=WEDNESDAY, kind=SessionKind.boxing, rpe=7, minutes=60),
    ]
    assert quotas.lifts(sessions, acts) == 3  # session 10 (=activity 1), session 11, activity 2


def test_miles_sum_runs_only_to_a_tenth():
    acts = [
        activity(1, SUNDAY, "running", km=5),
        activity(2, SUNDAY, "treadmill_running", km=3.2),
        activity(3, SUNDAY, "cycling", km=20),
        activity(4, SUNDAY, "running"),  # no distance: counts nothing, breaks nothing
    ]
    assert quotas.miles(acts) == round(8200 / quotas.METRES_PER_MILE, 1) == 5.1


def test_math_minutes_report_the_untimed_attempts():
    attempts = [
        d.MathAttempt(date=SUNDAY, problem_id=1, status="solved", minutes=40),
        d.MathAttempt(date=WEDNESDAY, problem_id=2, status="partial"),  # proof day, no timer
        d.MathAttempt(date=WEDNESDAY, problem_id=3, status="open", minutes=None),
        d.MathAttempt(date=WEDNESDAY, problem_id=4, status="lapsed", minutes=None),
    ]
    plan = d.StudyPlan(
        date=SUNDAY,
        topic="t",
        book="b",
        segments=[d.StudySegment(title="s", reading="r", minutes=30) for _ in range(3)],
        done=[0, 2],
        model="test",
        generated_at=dt.datetime(2026, 12, 20, 3, 0),
    )
    assert quotas.math_minutes(attempts, [plan]) == (40 + 60, 1)


# --- through the repository -------------------------------------------------


def test_the_week_off_the_tables(settings, repo):
    lift = activity(100, SUNDAY, "strength_training", started="09:00")
    repo.upsert_activity(lift)
    repo.add_session(SUNDAY, SessionKind.strength, 7, 45, garmin_activity_id=100)
    repo.upsert_activity(activity(101, WEDNESDAY, "strength_training", started="18:00"))
    repo.upsert_activity(activity(102, WEDNESDAY, "running", km=8.0))
    # Last Saturday: the week before, so none of it counts.
    repo.upsert_activity(activity(103, SUNDAY - dt.timedelta(days=1), "running", km=10))
    repo.upsert_activity(activity(104, SUNDAY - dt.timedelta(days=1), "strength_training"))

    repo.open_math_attempt(SUNDAY, problem(repo, 1).id)
    repo.finish_math(SUNDAY, MathOutcome.solved, minutes=35)
    repo.open_math_attempt(WEDNESDAY, problem(repo, 2).id)
    repo.finish_math(WEDNESDAY, MathOutcome.failed)

    week = quotas.week(settings, repo, WEDNESDAY)
    assert week.start == SUNDAY
    assert quota(week, "lift").done == 2
    assert quota(week, "lift").target == 3
    assert quota(week, "miles").done == 5.0
    assert quota(week, "miles").placed_counts == "never"
    assert quota(week, "math").done == 35
    assert quota(week, "math").untimed == 1
    assert quota(week, "math").target == 120


def test_the_boot_payload_carries_both(settings, repo):
    s = state.dashboard_state(settings, repo, WEDNESDAY)
    assert [q.key for q in s.quotas.quotas] == ["lift", "math", "miles"]
    assert s.break_rules.bed_by == "23:00"
    assert s.break_rules.bed_exempt == [dt.date(2026, 12, 31)]


def test_config_has_the_sections_and_no_break_is_none(settings):
    cfg = load_settings(ROOT / "config.toml")
    assert cfg.quotas.lift == 3 and cfg.quotas.math_minutes == 120 and cfg.quotas.miles == 15
    assert cfg.break_.starts == dt.date(2026, 12, 21)
    assert quotas.break_rules(settings.model_copy(update={"break_": None})) is None


# --- the typed distance (migration 52) --------------------------------------
#
# The FR165 guesses treadmill distance from the wrist and guesses short --
# 2.74 km for 23:31 on 2026-12-05 -- so he types the treadmill's figure over
# it. The watch's figure stays in `distance_m`, which every sync rewrites; the
# override has to survive that, and every miles reading has to prefer it.


def test_the_override_wins_over_the_watch_including_a_typed_zero():
    run = activity(1, SUNDAY, "treadmill_running", km=2.74)
    assert quotas.run_distance_m(run) == 2740
    typed = run.model_copy(update={"distance_override_m": 4023.4})
    assert quotas.run_distance_m(typed) == 4023.4
    assert quotas.run_distance_m(run.model_copy(update={"distance_override_m": 0.0})) == 0.0
    assert quotas.miles([typed]) == 2.5


def test_the_migration_adds_a_checked_column(repo):
    columns = {r["name"] for r in repo.conn.execute("PRAGMA table_info(watch_activity)")}
    assert "distance_override_m" in columns
    repo.upsert_activity(activity(1, SUNDAY, "running", km=5))
    with pytest.raises(sqlite3.IntegrityError):
        repo.conn.execute("UPDATE watch_activity SET distance_override_m = -1 WHERE id = 1")


def test_a_resync_keeps_the_typed_distance(repo):
    repo.upsert_activity(activity(1, SUNDAY, "treadmill_running", km=2.74))
    assert repo.set_distance_override(1, 4023.4)
    # The next pull answers with the same activity, revised or not.
    repo.upsert_activity(activity(1, SUNDAY, "treadmill_running", km=2.80))
    again = repo.activity(1)
    assert again.distance_m == 2800
    assert again.distance_override_m == 4023.4
    assert not repo.set_distance_override(999, 1000.0)


def test_the_week_lists_its_runs_with_both_figures(settings, repo):
    repo.upsert_activity(activity(1, SUNDAY, "treadmill_running", km=2.74))
    repo.upsert_activity(activity(2, WEDNESDAY, "running", km=8.0))
    repo.upsert_activity(activity(3, WEDNESDAY, "strength_training"))
    repo.set_distance_override(1, 2.5 * quotas.METRES_PER_MILE)
    week = quotas.week(settings, repo, WEDNESDAY)
    first, second = week.runs
    assert (first.id, first.treadmill, first.watch_mi, first.override_mi) == (1, True, 1.7, 2.5)
    assert (second.id, second.treadmill, second.override_mi) == (2, False, None)
    assert quota(week, "miles").done == round(2.5 + 8000 / quotas.METRES_PER_MILE, 1)


def test_the_route_sets_and_clears_the_override(client):
    repo = Repository(client.app.state.db.conn)
    repo.upsert_activity(activity(1, SUNDAY, "treadmill_running", km=2.74))
    repo.upsert_activity(activity(2, SUNDAY, "strength_training"))
    body = {"date": WEDNESDAY.isoformat(), "activity_id": 1}

    got = client.post("/api/watch/distance", json=body | {"miles": 2.5})
    assert got.status_code == 200, got.text
    assert got.json()["runs"][0]["override_mi"] == 2.5
    assert quota(api.QuotaWeek(**got.json()), "miles").done == 2.5
    assert repo.activity(1).distance_override_m == round(2.5 * quotas.METRES_PER_MILE, 1)

    cleared = client.post("/api/watch/distance", json=body | {"miles": None}).json()
    assert cleared["runs"][0]["override_mi"] is None
    assert repo.activity(1).distance_override_m is None
    assert repo.activity(1).distance_m == 2740

    missing = client.post("/api/watch/distance", json=body | {"activity_id": 999, "miles": 1})
    assert missing.status_code == 404
    lift = client.post("/api/watch/distance", json=body | {"activity_id": 2, "miles": 1})
    assert lift.status_code == 409
    assert client.post("/api/watch/distance", json=body | {"miles": -1}).status_code == 422
