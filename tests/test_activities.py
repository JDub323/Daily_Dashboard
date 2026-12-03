"""Watch activities: read off a recorded payload, stored, and joined to sessions.

Nothing here touches the network. `tests/fixtures/garmin_activities.json` is a
real Forerunner 165 payload, recorded 2026-11-18 and trimmed (fake ids, no
names or locations). Its one running activity answered the Self Evaluation
prompt and the rest did not, which is the mix the sync will actually see
until the prompt is switched on for every profile.

What is worth pinning down, in order:

1. **The self-evaluation answers land on this codebase's scales**, and an
   answer once stored is never erased by a payload without one.
2. **A session is only ever joined to the activity it plainly was.** A wrong
   link puts heart rate on the wrong session, which is worse than none.
3. **A claim's numbers say they are the watch's**, follow the watch on a
   re-sync, and a typed number is never touched.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from dashboard import activities, garmin
from dashboard.db import Database, Repository
from dashboard.models import domain as d
from dashboard.models.common import SessionKind, ValueSource

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "garmin_activities.json").read_text())
LISTED = FIXTURE["list"]
DETAIL = FIXTURE["detail"]

RUN = 9_000_000_007  # 2026-11-10 07:45, running, answered: rpe 30, feel 25
HIIT = 9_000_000_006  # 2026-11-10 17:16, hiit, unanswered
LIFT = 9_000_000_003  # 2026-11-16 19:13, strength_training
CARDIO_PM = 9_000_000_001  # 2026-11-17 18:48, indoor_cardio
CARDIO_AM = 9_000_000_002  # 2026-11-17 06:45, indoor_cardio
LATE_LIFT = 9_000_000_005  # 2026-11-15 23:58, strength_training

NOV10 = dt.date(2026, 11, 10)
NOV16 = dt.date(2026, 11, 16)
NOV17 = dt.date(2026, 11, 17)


def entry(activity_id: int) -> dict:
    return next(a for a in LISTED if a["activityId"] == activity_id)


class FakeConnect:
    """The two activity endpoints, answering from the recording.

    `get_activities_by_date` filters by the local start date, which is what
    Garmin's search does. `broken` names ids whose summary raises, and
    `detail` can be overridden to replay a revised answer.
    """

    def __init__(self, broken: set[int] | None = None, detail: dict | None = None):
        self.broken = broken or set()
        self.detail = {**DETAIL, **(detail or {})}
        self.summaries: list[str] = []
        self.windows: list[tuple[str, str]] = []

    def get_activities_by_date(self, start, end=None, activitytype=None, sortorder=None):
        self.windows.append((start, end))
        return [a for a in LISTED if start <= a["startTimeLocal"][:10] <= (end or start)]

    def get_activity(self, activity_id):
        self.summaries.append(activity_id)
        if int(activity_id) in self.broken:
            raise RuntimeError("summary is 500ing today")
        return self.detail[activity_id]


# --- reading the payload -------------------------------------------------------


def test_an_activity_reads_its_clock_its_heart_and_its_effect():
    record = garmin.activity_record(entry(RUN))
    assert record is not None
    assert (record.id, record.date, record.started, record.type) == (RUN, NOV10, "07:45", "running")
    assert record.seconds == 694
    assert record.minutes == 12  # 11m34s rounds to the nearest minute
    assert (record.avg_hr, record.max_hr, record.calories) == (139, 171, 143)
    assert record.aerobic_te == 2.1
    # Zero is a measurement here, not an absence: a steady run with no
    # anaerobic effect at all. `_num` would have dropped it.
    assert record.anaerobic_te == 0.0
    assert record.source is ValueSource.watch
    # The list never carries the Self Evaluation; that is the summary's job.
    assert (record.rpe, record.feel) == (None, None)


def test_an_activity_is_dated_by_the_watch_clock_not_by_greenwich():
    """23:58 local is 04:58 the next day in GMT. The day he lived is the
    local one."""
    record = garmin.activity_record(entry(LATE_LIFT))
    assert record is not None
    assert (record.date, record.started) == (dt.date(2026, 11, 15), "23:58")


def test_the_self_evaluation_comes_back_on_the_session_logs_scales():
    """Garmin's 10-100 effort is the watch's 1-10 times ten; its 0-100 feel
    is five steps of 25. Recorded: 30 and 25, which is rpe 3 and "weak"."""
    assert garmin.self_evaluation(DETAIL[str(RUN)]) == (3, 2)


def test_an_unanswered_prompt_is_none_not_zero():
    assert garmin.self_evaluation(DETAIL[str(LIFT)]) == (None, None)


@pytest.mark.parametrize(
    ("rpe", "feel", "expected"),
    [
        (100, 100, (10, 5)),
        (10, 0, (1, 1)),  # feel 0 is "very weak", an answer
        (70, 50, (7, 3)),
        (None, None, (None, None)),
        ("70", True, (None, None)),
    ],
)
def test_every_step_of_both_scales(rpe, feel, expected):
    pairs = (("directWorkoutRpe", rpe), ("directWorkoutFeel", feel))
    dto = {k: v for k, v in pairs if v is not None}
    assert garmin.self_evaluation({"summaryDTO": dto}) == expected


@pytest.mark.parametrize(
    "patch",
    [
        {"activityId": None},
        {"activityId": 0},
        {"duration": 0},
        {"duration": None},
        {"startTimeLocal": None},
        {"startTimeLocal": "yesterday"},
    ],
)
def test_an_entry_that_is_not_an_activity_is_nothing(patch):
    assert garmin.activity_record({**entry(RUN), **patch}) is None


def test_a_reading_outside_any_human_range_is_dropped_not_stored():
    record = garmin.activity_record({**entry(RUN), "averageHR": 0, "maxHR": 900, "calories": -3})
    assert record is not None
    assert (record.avg_hr, record.max_hr, record.calories) == (None, None, None)


def test_an_activity_typed_into_connect_says_it_was_typed():
    record = garmin.activity_record({**entry(RUN), "manualActivity": True})
    assert record is not None
    assert record.source is ValueSource.typed


# --- syncing ------------------------------------------------------------------


def test_a_sync_stores_the_window_and_reads_each_summary_once(repo):
    client = FakeConnect()
    wrote = garmin.sync_activities(client, repo, NOV10, NOV10)
    assert wrote == 2
    assert client.windows == [("2026-11-10", "2026-11-10")]
    stored = {a.id: a for a in repo.activities_between(NOV10, NOV10)}
    assert set(stored) == {RUN, HIIT}
    assert (stored[RUN].rpe, stored[RUN].feel) == (3, 2)
    assert stored[HIIT].rpe is None

    # Again: the answered run costs nothing; the unanswered HIIT is asked
    # again, because he may have answered it in the Connect app since.
    client.summaries.clear()
    garmin.sync_activities(client, repo, NOV10, NOV10)
    assert client.summaries == [str(HIIT)]
    assert len(repo.activities_between(NOV10, NOV10)) == 2


def test_an_answer_given_later_in_connect_is_picked_up(repo):
    garmin.sync_activities(FakeConnect(), repo, NOV10, NOV10)
    answered = {"activityId": HIIT, "summaryDTO": {"directWorkoutRpe": 80, "directWorkoutFeel": 75}}
    garmin.sync_activities(FakeConnect(detail={str(HIIT): answered}), repo, NOV10, NOV10)
    hiit = repo.activity(HIIT)
    assert hiit is not None
    assert (hiit.rpe, hiit.feel) == (8, 4)


def test_a_stored_answer_survives_a_summary_that_comes_back_without_one(repo):
    garmin.sync_activities(FakeConnect(), repo, NOV10, NOV10)
    # The effort has gone missing from the summary; the feel is new.
    half = {"activityId": RUN, "summaryDTO": {"directWorkoutFeel": 50}}
    # Force the run to be asked again by dropping its stored feel.
    repo.conn.execute("UPDATE watch_activity SET feel = NULL WHERE id = ?", (RUN,))
    garmin.sync_activities(FakeConnect(detail={str(RUN): half}), repo, NOV10, NOV10)
    run = repo.activity(RUN)
    assert run is not None
    assert (run.rpe, run.feel) == (3, 3)


def test_a_dead_summary_costs_its_answers_and_nothing_else(repo):
    wrote = garmin.sync_activities(FakeConnect(broken={RUN}), repo, NOV10, NOV10)
    assert wrote == 2
    run = repo.activity(RUN)
    assert run is not None
    assert run.avg_hr == 139
    assert run.rpe is None


def test_a_dead_activity_list_is_silence(repo):
    class Dead(FakeConnect):
        def get_activities_by_date(self, *args, **kwargs):
            raise RuntimeError("401")

    assert garmin.sync_activities(Dead(), repo, NOV10, NOV10) == 0


def test_a_client_without_activities_is_a_skip(repo):
    assert garmin.sync_activities(object(), repo, NOV10, NOV10) == 0


def test_the_daily_sync_pulls_activities_over_the_same_window(settings, repo):
    """`sync` is what the server runs. A client with no daily endpoints still
    has its activities read -- one breakage never costs the other."""
    wrote = garmin.sync(settings, repo, NOV17, days=3, client=FakeConnect())
    assert wrote == 5
    assert {a.date for a in repo.activities_between(dt.date(2026, 11, 1), NOV17)} == {
        dt.date(2026, 11, 15),
        NOV16,
        NOV17,
    }


def test_a_resync_is_an_upsert(repo):
    garmin.sync_activities(FakeConnect(), repo, NOV10, NOV17)
    garmin.sync_activities(FakeConnect(), repo, NOV10, NOV17)
    assert len(repo.activities_between(NOV10, NOV17)) == 7


# --- matching --------------------------------------------------------------------


def watch(activity_id: int, **update) -> d.WatchActivity:
    record = garmin.activity_record(entry(activity_id))
    assert record is not None
    return record.model_copy(update=update)


def session(
    sid: int,
    date: dt.date,
    kind: SessionKind,
    started: str | None,
    minutes: int = 30,
    linked: int | None = None,
) -> d.TrainingSession:
    return d.TrainingSession(
        id=sid,
        date=date,
        kind=kind,
        rpe=6,
        minutes=minutes,
        started=started,
        garmin_activity_id=linked,
    )


def test_a_session_overlapping_its_activity_is_that_activity():
    # The lift started at 19:13; he logged the session from after the warm-up.
    pairs = activities.pairs([watch(LIFT)], [session(1, NOV16, SessionKind.strength, "19:20", 20)])
    assert pairs == [(LIFT, 1)]


def test_the_wrong_kind_is_never_matched():
    pairs = activities.pairs([watch(LIFT)], [session(1, NOV16, SessionKind.roadwork, "19:20", 20)])
    assert pairs == []


def test_the_morning_session_does_not_claim_the_evening_activity():
    pairs = activities.pairs([watch(LIFT)], [session(1, NOV16, SessionKind.strength, "07:00", 60)])
    assert pairs == []


def test_two_activities_of_a_type_on_one_day_go_to_their_own_sessions():
    pairs = activities.pairs(
        [watch(CARDIO_AM), watch(CARDIO_PM)],
        [
            session(1, NOV17, SessionKind.conditioning, "18:50", 15),
            session(2, NOV17, SessionKind.roadwork, "06:50", 12),
        ],
    )
    assert sorted(pairs) == [(CARDIO_PM, 1), (CARDIO_AM, 2)]


def test_a_session_with_no_clock_is_matched_only_when_nothing_else_could_be():
    """Everything logged before migration 37 has no start time. One lift on a
    day with one strength activity is plainly that activity; one cardio
    session on a day with two cardio activities is a coin toss, and a coin
    toss is not a link."""
    assert activities.pairs([watch(LIFT)], [session(1, NOV16, SessionKind.strength, None)]) == [
        (LIFT, 1)
    ]
    assert (
        activities.pairs(
            [watch(CARDIO_AM), watch(CARDIO_PM)],
            [session(1, NOV17, SessionKind.conditioning, None)],
        )
        == []
    )


def test_a_link_is_never_stolen():
    pairs = activities.pairs(
        [watch(LIFT)],
        [
            session(1, NOV16, SessionKind.strength, "19:20", 20, linked=LIFT),
            session(2, NOV16, SessionKind.strength, "19:15", 20),
        ],
    )
    assert pairs == []


def test_a_type_nobody_mapped_is_still_claimable_as_other():
    kind = activities.kind_of("pickleball")
    assert kind.label == "pickleball"
    assert [o.kind for o in kind.options] == [SessionKind.other]


# --- the API -----------------------------------------------------------------------


@pytest.fixture
def recorded(settings):
    """The recording, synced into the database the client's app reads."""
    db = Database(settings.path("db"))
    repo = Repository(db.conn)
    garmin.sync_activities(FakeConnect(), repo, NOV10, NOV17)
    yield repo
    db.close()


def test_the_panel_lists_todays_activities_with_their_claims(client, recorded):
    panel = client.get("/api/health", params={"date": "2026-11-17"}).json()
    rows = panel["activities_today"]
    assert [r["id"] for r in rows] == [CARDIO_AM, CARDIO_PM]
    assert rows[0]["label"] == "cardio"
    assert [c["kind"] for c in rows[0]["claim"]] == ["conditioning", "roadwork"]
    assert rows[0]["ask"] == "cardio"
    assert rows[0]["session_id"] is None
    assert rows[0]["minutes"] == 14


def test_a_claim_is_one_tap_when_the_watch_asked(client, recorded):
    panel = client.post(
        "/api/session/claim",
        json={
            "date": "2026-11-10",
            "activity_id": RUN,
            "kind": "roadwork",
            "focus": "cardio.steady.run",
        },
    ).json()
    [made] = panel["sessions_today"]
    assert (made["minutes"], made["rpe"], made["started"]) == (12, 3, "07:45")
    assert (made["minutes_source"], made["rpe_source"]) == ("watch", "watch")
    assert made["garmin_activity_id"] == RUN
    assert made["focus"] == "cardio.steady.run"
    run = next(r for r in panel["activities_today"] if r["id"] == RUN)
    assert run["session_id"] == made["id"]
    assert panel["derived"]["week_load"] == 36


def test_a_claim_without_a_watch_rpe_needs_one(client, recorded):
    refused = client.post(
        "/api/session/claim",
        json={"date": "2026-11-10", "activity_id": HIIT, "kind": "conditioning"},
    )
    assert refused.status_code == 409
    panel = client.post(
        "/api/session/claim",
        json={"date": "2026-11-10", "activity_id": HIIT, "kind": "conditioning", "rpe": 8},
    ).json()
    [made] = panel["sessions_today"]
    assert (made["rpe"], made["rpe_source"]) == (8, "typed")
    assert (made["minutes"], made["minutes_source"]) == (25, "watch")


def test_claiming_twice_is_a_conflict_not_a_second_session(client, recorded):
    body = {"date": "2026-11-10", "activity_id": RUN, "kind": "roadwork"}
    assert client.post("/api/session/claim", json=body).status_code == 200
    assert client.post("/api/session/claim", json=body).status_code == 409
    panel = client.get("/api/health", params={"date": "2026-11-10"}).json()
    assert len(panel["sessions_today"]) == 1


def test_claiming_an_activity_that_is_not_there_is_a_404(client, recorded):
    response = client.post(
        "/api/session/claim", json={"date": "2026-11-10", "activity_id": 1, "kind": "other"}
    )
    assert response.status_code == 404


def test_a_claim_focus_that_contradicts_its_kind_is_a_422(client, recorded):
    response = client.post(
        "/api/session/claim",
        json={
            "date": "2026-11-10",
            "activity_id": RUN,
            "kind": "boxing",
            "focus": "cardio.steady.run",
        },
    )
    assert response.status_code == 422


def test_a_hand_logged_session_joins_the_activity_it_was(client, recorded):
    """Logging by hand is also how a watch number is overridden: his typed
    minutes and RPE stand, and the link brings the heart rate."""
    panel = client.post(
        "/api/session",
        json={
            "date": "2026-11-10",
            "kind": "conditioning",
            "rpe": 7,
            "minutes": 22,
            "started": "17:20",
        },
    ).json()
    [made] = panel["sessions_today"]
    assert made["garmin_activity_id"] == HIIT
    assert (made["minutes"], made["minutes_source"]) == (22, "typed")
    hiit = next(r for r in panel["activities_today"] if r["id"] == HIIT)
    assert hiit["session_id"] == made["id"]


def test_deleting_a_claimed_session_puts_the_activity_back(client, recorded):
    panel = client.post(
        "/api/session/claim",
        json={"date": "2026-11-10", "activity_id": RUN, "kind": "roadwork"},
    ).json()
    sid = panel["sessions_today"][0]["id"]
    panel = client.post(
        "/api/session/delete", json={"date": "2026-11-10", "session_id": sid}
    ).json()
    run = next(r for r in panel["activities_today"] if r["id"] == RUN)
    assert run["session_id"] is None


# --- following the watch ---------------------------------------------------------------


def test_a_watch_number_follows_a_revised_activity_and_a_typed_one_does_not(repo):
    garmin.sync_activities(FakeConnect(), repo, NOV10, NOV10)
    run, hiit = repo.activity(RUN), repo.activity(HIIT)
    assert run is not None and hiit is not None
    by_watch = repo.claim_activity(run, SessionKind.roadwork)
    by_hand = repo.claim_activity(hiit, SessionKind.conditioning, rpe=8)

    # He answers the HIIT's prompt in the Connect app afterwards, and
    # changes his mind about the run. Both arrive on the next sync.
    revised = {
        str(RUN): {
            "activityId": RUN,
            "summaryDTO": {"directWorkoutRpe": 50, "directWorkoutFeel": 50},
        },
        str(HIIT): {"activityId": HIIT, "summaryDTO": {"directWorkoutRpe": 60}},
    }
    repo.conn.execute("UPDATE watch_activity SET feel = NULL WHERE id = ?", (RUN,))
    garmin.sync_activities(FakeConnect(detail=revised), repo, NOV10, NOV10)

    sessions = {s.id: s for s in repo.sessions_on(NOV10)}
    assert sessions[by_watch.id].rpe == 5
    assert sessions[by_hand.id].rpe == 8


def test_a_session_from_the_watch_is_capped_at_the_tables_ten_hours(repo):
    long = watch(RUN, seconds=11 * 3600, rpe=5)
    repo.upsert_activity(long)
    made = repo.claim_activity(long, SessionKind.roadwork)
    assert made.minutes == 600


def test_the_table_refuses_an_rpe_the_scale_does_not_have(repo):
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        repo.conn.execute(
            "INSERT INTO watch_activity (id, date, started, type, seconds, rpe, source)"
            " VALUES (1, '2026-11-10', '07:45', 'running', 60, 30, 'watch')"
        )


# --- claiming unasked --------------------------------------------------------------


LIFT_ANSWERED = {str(LIFT): {"activityId": LIFT, "summaryDTO": {"directWorkoutRpe": 70}}}


def lift_sessions(repo):
    return [s for s in repo.sessions_between(NOV16, NOV16) if s.garmin_activity_id == LIFT]


def test_a_sync_claims_an_answered_lift_without_the_tap(repo):
    garmin.sync_activities(FakeConnect(detail=LIFT_ANSWERED), repo, NOV16, NOV16, auto_claim=True)
    [made] = lift_sessions(repo)
    assert (made.kind, made.rpe) == (SessionKind.strength, 7)
    assert (made.minutes_source, made.rpe_source) == (ValueSource.watch, ValueSource.watch)


def test_a_sync_leaves_cardio_and_hiit_for_the_phone(repo):
    """Since 2026-11-27 an answered run or HIIT is still asked about: what
    kind of cardio, or which HIIT on the post-practice page."""
    answered = {str(HIIT): {"activityId": HIIT, "summaryDTO": {"directWorkoutRpe": 80}}}
    garmin.sync_activities(FakeConnect(detail=answered), repo, NOV10, NOV10, auto_claim=True)
    assert repo.sessions_between(NOV10, NOV10) == []


def test_without_the_switch_nothing_is_claimed(repo):
    garmin.sync_activities(FakeConnect(), repo, NOV10, NOV10)
    assert repo.sessions_between(NOV10, NOV10) == []


def test_an_unanswered_activity_waits_until_its_answer_arrives(repo):
    garmin.sync_activities(FakeConnect(), repo, NOV16, NOV16, auto_claim=True)
    assert lift_sessions(repo) == []
    garmin.sync_activities(FakeConnect(detail=LIFT_ANSWERED), repo, NOV16, NOV16, auto_claim=True)
    [made] = lift_sessions(repo)
    assert made.rpe == 7


def test_a_deleted_claim_is_never_made_again(repo):
    garmin.sync_activities(FakeConnect(detail=LIFT_ANSWERED), repo, NOV16, NOV16, auto_claim=True)
    [made] = lift_sessions(repo)
    assert repo.delete_session(made.id)
    garmin.sync_activities(FakeConnect(detail=LIFT_ANSWERED), repo, NOV16, NOV16, auto_claim=True)
    assert lift_sessions(repo) == []


def test_a_session_logged_by_hand_first_keeps_the_activity(repo):
    repo.add_session(NOV10, SessionKind.roadwork, 7, 15, started="07:40")
    garmin.sync_activities(FakeConnect(), repo, NOV10, NOV10, auto_claim=True)
    [only] = repo.sessions_between(NOV10, NOV10)
    assert (only.rpe, only.minutes, only.garmin_activity_id) == (7, 15, RUN)


def test_a_short_or_ambiguous_activity_is_left_for_the_tap():
    assert activities.auto_option(watch(LIFT, rpe=5)) is not None
    assert activities.auto_option(watch(LIFT, rpe=None)) is None
    assert activities.auto_option(watch(LIFT, rpe=5, seconds=4 * 60 + 20)) is None
    assert activities.auto_option(watch(CARDIO_AM, rpe=5)) is None
    assert activities.auto_option(watch(RUN, rpe=5)) is None
    assert activities.auto_option(watch(HIIT, rpe=5)) is None
