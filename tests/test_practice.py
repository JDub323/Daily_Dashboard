"""The session logger as a notebook (2026-11-27): the post-practice page, the
pushes that ask about cardio and the practice HIIT, the extra Garmin numbers,
the round cards' week, and a session with no start time."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from dashboard import activities, garmin, rounds
from dashboard.db import Database, Repository
from dashboard.models import domain as d
from dashboard.models.common import SessionKind, ValueSource

DAY = dt.date(2026, 11, 27)
HIIT_ID = 777_001
RUN_ID = 777_002


def activity(
    activity_id: int, type_: str, *, minutes: int = 25, rpe: int | None = None, date: dt.date = DAY
) -> d.WatchActivity:
    return d.WatchActivity(
        id=activity_id,
        date=date,
        started="17:05",
        type=type_,
        seconds=minutes * 60,
        avg_hr=150,
        max_hr=182,
        rpe=rpe,
    )


@pytest.fixture
def app_repo(settings):
    """The database the client's app reads, for seeding activities."""
    db = Database(settings.path("db"))
    yield Repository(db.conn)
    db.close()


def post(client, path, body):
    response = client.post(path, json=body)
    return response


# --- the post-practice page --------------------------------------------------------


def test_the_page_claims_the_watch_hiit_with_his_type_and_rpe(client, app_repo):
    app_repo.upsert_activity(activity(HIIT_ID, "hiit"))
    app_repo.conn.commit()
    panel = post(
        client,
        "/api/practice",
        {
            "date": DAY.isoformat(),
            "activity_id": HIIT_ID,
            "hiit": "upper",
            "rpe": 8,
            "learned": "keep the chin down on the cross",
            "work_on": "slip to the outside",
            "sparred": True,
        },
    ).json()
    [made] = panel["sessions_today"]
    assert (made["kind"], made["focus"], made["rpe"], made["minutes"]) == (
        "conditioning",
        "cardio.hiit.upper",
        8,
        25,
    )
    assert made["garmin_activity_id"] == HIIT_ID
    assert made["rpe_source"] == "typed"
    note = panel["practice_today"]
    assert note["session_id"] == made["id"]
    assert (note["work_on"], note["sparred"]) == ("slip to the outside", True)


def test_saving_again_replaces_the_page_and_reanswers_the_same_session(client, app_repo):
    app_repo.upsert_activity(activity(HIIT_ID, "hiit"))
    app_repo.conn.commit()
    body = {"date": DAY.isoformat(), "activity_id": HIIT_ID, "hiit": "upper", "rpe": 8}
    post(client, "/api/practice", body)
    panel = post(client, "/api/practice", {**body, "hiit": "core", "rpe": 6, "learned": "x"}).json()
    [made] = panel["sessions_today"]
    assert (made["focus"], made["rpe"]) == ("cardio.hiit.core", 6)
    assert panel["practice_today"]["learned"] == "x"


def test_a_hiit_the_sync_already_claimed_is_reanswered_not_doubled(client, app_repo):
    hiit = activity(HIIT_ID, "hiit", rpe=7)
    app_repo.upsert_activity(hiit)
    app_repo.claim_activity(hiit, SessionKind.conditioning)
    app_repo.conn.commit()
    panel = post(
        client,
        "/api/practice",
        {
            "date": DAY.isoformat(),
            "activity_id": HIIT_ID,
            "hiit": "full",
            "rpe": 9,
        },
    ).json()
    [made] = panel["sessions_today"]
    assert (made["focus"], made["rpe"], made["rpe_source"]) == ("cardio.hiit.full", 9, "typed")


def test_without_the_watch_the_minutes_are_typed(client):
    refused = post(client, "/api/practice", {"date": DAY.isoformat(), "hiit": "cardio", "rpe": 7})
    assert 400 <= refused.status_code < 500
    panel = post(
        client,
        "/api/practice",
        {
            "date": DAY.isoformat(),
            "hiit": "cardio",
            "rpe": 7,
            "minutes": 20,
        },
    ).json()
    [made] = panel["sessions_today"]
    assert (made["focus"], made["minutes"], made["garmin_activity_id"]) == (
        "cardio.hiit.cardio",
        20,
        None,
    )


def test_the_watch_hiit_replaces_one_typed_by_hand_earlier(client, app_repo):
    post(
        client,
        "/api/practice",
        {
            "date": DAY.isoformat(),
            "hiit": "lower",
            "rpe": 7,
            "minutes": 20,
        },
    )
    app_repo.upsert_activity(activity(HIIT_ID, "hiit"))
    app_repo.conn.commit()
    panel = post(
        client,
        "/api/practice",
        {
            "date": DAY.isoformat(),
            "activity_id": HIIT_ID,
            "hiit": "lower",
            "rpe": 7,
        },
    ).json()
    [made] = panel["sessions_today"]
    assert made["garmin_activity_id"] == HIIT_ID


def test_notes_alone_are_a_page(client):
    panel = post(
        client,
        "/api/practice",
        {
            "date": DAY.isoformat(),
            "learned": "pivot after the hook",
        },
    ).json()
    assert panel["sessions_today"] == []
    assert panel["practice_today"]["learned"] == "pivot after the hook"
    assert panel["practice_today"]["session_id"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"hiit": "upper"},  # no rpe
        {"activity_id": HIIT_ID, "rpe": 7},  # no type
        {"hiit": "legs", "rpe": 7, "minutes": 20},  # not one of the five
    ],
)
def test_a_half_answered_hiit_is_refused(client, body):
    response = post(client, "/api/practice", {"date": DAY.isoformat(), **body})
    assert response.status_code == 422


# --- a session with no start time, and the fix-it line ------------------------------


def test_a_session_needs_no_start_and_carries_what_was_fixed(client):
    panel = post(
        client,
        "/api/session",
        {
            "date": DAY.isoformat(),
            "kind": "boxing",
            "focus": "boxing.bag",
            "rpe": 6,
            "minutes": 14,
            "fix": "dropping the right hand after the jab",
        },
    ).json()
    [made] = panel["sessions_today"]
    assert made["started"] is None
    assert made["fix"] == "dropping the right hand after the jab"


# --- asking on a push ---------------------------------------------------------------


def test_cardio_and_the_practice_hiit_are_pushed_and_a_lift_is_not():
    assert activities.ping(activity(HIIT_ID, "hiit"))["url"] == f"./?go=practice&activity={HIIT_ID}"
    assert activities.ping(activity(RUN_ID, "running"))["url"] == f"./?go=cardio&activity={RUN_ID}"
    assert activities.ping(activity(3, "indoor_cardio"))["title"] == "cardio recorded"
    assert activities.ping(activity(4, "strength_training")) is None
    # A start pressed by mistake is not worth a buzz.
    assert activities.ping(activity(5, "hiit", minutes=1)) is None


class OneActivity:
    def __init__(self, summary, splits=None):
        self.summary, self.splits, self.split_calls = summary, splits, 0

    def get_activities_by_date(self, start, end=None):
        return [self.summary]

    def get_activity(self, activity_id):
        return {"summaryDTO": {}}

    def get_activity_splits(self, activity_id):
        self.split_calls += 1
        return self.splits


def summary(activity_id=RUN_ID, type_="running", date=DAY, laps=1, **extra):
    return {
        "activityId": activity_id,
        "startTimeLocal": f"{date.isoformat()} 06:45:00",
        "duration": 1278.7,
        "activityType": {"typeKey": type_},
        "lapCount": laps,
        **extra,
    }


def test_a_new_activity_today_is_pushed_once(repo):
    sent = []
    client = OneActivity(summary())
    garmin.sync_activities(client, repo, DAY - dt.timedelta(days=2), DAY, notify=sent.append)
    garmin.sync_activities(client, repo, DAY - dt.timedelta(days=2), DAY, notify=sent.append)
    assert [body["title"] for body in sent] == ["run recorded"]


def test_an_activity_from_another_day_is_not_pushed(repo):
    sent = []
    old = OneActivity(summary(date=DAY - dt.timedelta(days=1)))
    garmin.sync_activities(old, repo, DAY - dt.timedelta(days=2), DAY, notify=sent.append)
    assert sent == []


# --- what Garmin's list carries beyond the clock ------------------------------------


def test_distance_speed_benefit_and_zones_come_off_the_list():
    record = garmin.activity_record(
        summary(
            distance=5044.9,
            averageSpeed=3.945,
            trainingEffectLabel="VO2MAX",
            hrTimeInZone_1=19.0,
            hrTimeInZone_2=63.0,
            hrTimeInZone_3=420.0,
            hrTimeInZone_4=183.9,
            hrTimeInZone_5=592.7,
        )
    )
    assert (record.distance_m, record.speed, record.benefit) == (5044.9, 3.945, "VO2MAX")
    assert record.zones == [19.0, 63.0, 420.0, 183.9, 592.7]


def test_a_hiit_has_no_distance_and_unknown_is_no_benefit():
    record = garmin.activity_record(
        summary(
            type_="hiit",
            distance=0.0,
            averageSpeed=0.0,
            trainingEffectLabel="UNKNOWN",
        )
    )
    assert (record.distance_m, record.speed, record.benefit, record.zones) == (
        None,
        None,
        None,
        None,
    )


SPLITS = {
    "lapDTOs": [
        {
            "duration": 417.5,
            "distance": 1609.3,
            "averageHR": 151.0,
            "maxHR": 166.0,
            "averageSpeed": 3.855,
            "intensityType": "ACTIVE",
            "startLatitude": 42.1,
        },
        {"duration": 90.0, "distance": 0.0, "averageHR": 140.0, "intensityType": "REST"},
    ]
}


def test_laps_are_fetched_once_and_stored_without_position(repo):
    client = OneActivity(summary(laps=2), splits=SPLITS)
    garmin.sync_activities(client, repo, DAY, DAY)
    garmin.sync_activities(client, repo, DAY, DAY)
    assert client.split_calls == 1
    stored = repo.activity(RUN_ID)
    assert [lap.seconds for lap in stored.laps] == [417.5, 90.0]
    assert stored.laps[0].avg_hr == 151 and stored.laps[1].meters is None
    assert "Latitude" not in str(stored.laps[0].model_dump())


def test_a_one_lap_activity_never_asks_for_splits(repo):
    client = OneActivity(summary(laps=1), splits=SPLITS)
    garmin.sync_activities(client, repo, DAY, DAY)
    assert client.split_calls == 0
    assert repo.activity(RUN_ID).laps is None


# --- the round cards' week ----------------------------------------------------------


def test_the_real_rounds_toml_loads_with_its_week():
    file = rounds.load_cards(Path(__file__).resolve().parent.parent / "rounds.toml")
    assert file is not None
    assert rounds.week_of(file).get("thu") == "choose"
    assert any(card.fix for card in file.card)


def test_a_week_naming_a_missing_card_is_refused(tmp_path):
    path = tmp_path / "rounds.toml"
    path.write_text('[week]\nmon = "nope"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="nope"):
        rounds.load_cards(path)


def test_a_blank_week_day_is_left_out(tmp_path):
    path = tmp_path / "rounds.toml"
    path.write_text('[week]\nmon = ""\nthu = "choose"\n', encoding="utf-8")
    assert rounds.week_of(rounds.load_cards(path)) == {"thu": "choose"}


def test_an_activity_round_trips_through_the_table(repo):
    record = activity(RUN_ID, "running").model_copy(
        update={
            "distance_m": 5000.0,
            "speed": 3.9,
            "benefit": "TEMPO",
            "zones": [1.0, 2.0, 3.0, 4.0, 5.0],
            "laps": [d.WatchLap(seconds=60), d.WatchLap(seconds=30, intensity="REST")],
            "source": ValueSource.watch,
        }
    )
    repo.upsert_activity(record)
    assert repo.activity(RUN_ID) == record
