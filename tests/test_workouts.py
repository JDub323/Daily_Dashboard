"""The workouts: the day tables behind a prescribed block, and the lifts logged
against them.

Two halves, like the feature. `workouts.py` is pure and tested on models built
here and on the real file; the lifts are a table, tested through the repository
and the route that writes them.
"""

from __future__ import annotations

import datetime as dt

import pytest
from pydantic import ValidationError

from dashboard import state, trainplan, workouts
from dashboard.config import project_root
from dashboard.models.domain import PrescribedBlock

MONDAY = dt.date(2026, 11, 2)


def book(*specs: dict, howto: dict | None = None) -> workouts.Workouts:
    return workouts.Workouts(rest="rest", howto=howto or {}, workout=list(specs))


def block(token: str, date: dt.date = MONDAY) -> PrescribedBlock:
    return PrescribedBlock(key=f"{date}:{token}", token=token, name=token, label=token)


SQUAT = {
    "tag": "1",
    "name": "Back squat",
    "sets": 3,
    "reps": "5",
    "load": "180 (65%)",
    "lift": "back_squat",
}


# --- the file --------------------------------------------------------------


def test_the_real_file_loads_and_every_workout_is_one_the_plan_prescribes() -> None:
    """The two files meet on (week, day, token) and nothing else, so a table
    keyed by a week or a day the schedule does not put that token on is a
    table that can never be shown -- and nothing would say so."""
    book_ = workouts.load_workouts(project_root() / "workouts.toml")
    plan = trainplan.load_program(project_root() / "training.toml")
    assert book_ is not None and plan is not None
    stray = []
    for spec in book_.workout:
        for week in spec.week_numbers():
            covering = next((b for b in plan.block if week in b.week_numbers()), None)
            text = getattr(covering, spec.day, None) if covering else None
            tokens = {
                ask.token
                for slot in trainplan._parse_day(text or "", plan.library, "")
                for ask in slot
            }
            if spec.token not in tokens:
                stray.append((week, spec.day, spec.token))
    assert stray == []


def test_the_real_file_carries_the_pdf_loads_by_week() -> None:
    """Spot checks against the PDF: week 3 and week 4 Thursday are one table
    with two loads, and week 4 drops the single-leg RDL."""
    book_ = workouts.load_workouts(project_root() / "workouts.toml")
    assert book_ is not None
    spec = next(s for s in book_.workout if s.token == "STR" and s.weeks == "12-13")
    wk3, wk4 = workouts.workout(book_, spec, 12), workouts.workout(book_, spec, 13)
    squat3 = next(r for r in wk3.rows if r.lift == "back_squat")
    squat4 = next(r for r in wk4.rows if r.lift == "back_squat")
    assert (squat3.load, squat4.load) == ("205 (75%)", "220 (80%)")
    assert squat4.target is not None and squat4.target.weight == 220
    assert "sl_rdl" in {r.lift for r in wk3.rows}
    assert "sl_rdl" not in {r.lift for r in wk4.rows}


# --- compiling a week ------------------------------------------------------


def test_a_value_can_vary_by_week_and_a_row_can_drop_out_of_one() -> None:
    b = book(
        {
            "weeks": "1-2",
            "day": "mon",
            "token": "POW",
            "rows": [
                {**SQUAT, "load": {1: "180 (65%)", 2: "195 (70%)"}},
                {"name": "Slider leg curl", "sets": 2, "reps": "8", "only": [1]},
            ],
        }
    )
    one, two = (workouts.workout(b, b.workout[0], week) for week in (1, 2))
    assert [r.load for r in one.rows] == ["180 (65%)", None]
    assert [r.load for r in two.rows] == ["195 (70%)"]


def test_as_written_fills_only_what_is_exact() -> None:
    """A range or an RPE is a target a person reads. Turning "8-10 s" into a
    number would be the plan deciding what you did."""
    b = book(
        {
            "weeks": "1",
            "day": "mon",
            "token": "POW",
            "rows": [
                SQUAT,
                {"name": "Pull-up", "sets": 3, "reps": "5", "load": "RPE 7", "lift": "pullup"},
                {
                    "name": "Front lever",
                    "sets": 4,
                    "reps": "8–10 s",
                    "lift": "lever",
                    "measure": "hold",
                },
                {"name": "L-sit", "sets": 3, "reps": "15 s", "lift": "l_sit", "measure": "hold"},
                {"name": "Nordic", "sets": 2, "reps": "4", "lift": "nordic", "measure": "reps"},
            ],
        }
    )
    rows = workouts.workout(b, b.workout[0], 1).rows
    targets = {r.lift: r.target.model_dump(exclude_none=True) for r in rows}
    assert targets == {
        "back_squat": {"sets": 3, "reps": 5, "weight": 180},
        "pullup": {"sets": 3, "reps": 5},
        "lever": {"sets": 4},
        "l_sit": {"sets": 3, "seconds": 15},
        "nordic": {"sets": 2, "reps": 4},
    }


def test_the_rest_rule_rides_on_a_table_and_not_on_a_summary() -> None:
    b = book(
        {"weeks": "1", "day": "tue", "token": "IB", "summary": "Bike 6 × 1:00."},
        {"weeks": "1", "day": "mon", "token": "POW", "rows": [SQUAT]},
    )
    assert workouts.workout(b, b.workout[0], 1).rest is None
    assert workouts.workout(b, b.workout[1], 1).rest == "rest"


def test_for_blocks_keys_by_plan_key_and_skips_what_it_does_not_describe() -> None:
    b = book({"weeks": "1", "day": "mon", "token": "POW", "rows": [SQUAT]})
    found = workouts.for_blocks(b, 1, MONDAY, [block("POW"), block("N")])
    assert list(found) == [f"{MONDAY}:POW"]
    assert workouts.lifts_in(found) == ["back_squat"]
    # Outside the camp, and with no file at all, there is nothing to show.
    assert workouts.for_blocks(b, None, MONDAY, [block("POW")]) == {}
    assert workouts.for_blocks(None, 1, MONDAY, [block("POW")]) == {}
    # The day is part of the key: the same token on a Tuesday is other work.
    tuesday = MONDAY + dt.timedelta(days=1)
    assert workouts.for_blocks(b, 1, tuesday, [block("POW", tuesday)]) == {}


# --- what the file refuses --------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "howto"),
    [
        # A per-week value for a week the workout does not cover.
        ({"weeks": "1", "day": "mon", "token": "POW", "rows": [{**SQUAT, "load": {2: "195"}}]}, {}),
        # A note that does not exist.
        ({"weeks": "1", "day": "mon", "token": "POW", "rows": [{**SQUAT, "how": "nope"}]}, {}),
        # A measure with nothing to measure.
        (
            {
                "weeks": "1",
                "day": "mon",
                "token": "POW",
                "rows": [{"name": "x", "measure": "hold"}],
            },
            {},
        ),
        # Not a day.
        ({"weeks": "1", "day": "monday", "token": "POW", "rows": [SQUAT]}, {}),
        # Nothing in it.
        ({"weeks": "1", "day": "mon", "token": "POW"}, {}),
    ],
)
def test_a_malformed_workout_refuses_to_load(spec: dict, howto: dict) -> None:
    with pytest.raises(ValidationError):
        book(spec, howto=howto)


def test_one_lift_id_cannot_be_two_measures() -> None:
    """ "Last time" is looked up by the id alone, so a hold and a weight under
    one id would print seconds as the last weight lifted."""
    with pytest.raises(ValidationError):
        book(
            {"weeks": "1", "day": "mon", "token": "POW", "rows": [SQUAT]},
            {"weeks": "1", "day": "thu", "token": "STR", "rows": [{**SQUAT, "measure": "hold"}]},
        )


def test_the_same_workout_twice_is_refused() -> None:
    with pytest.raises(ValidationError):
        book(
            {"weeks": "1-2", "day": "mon", "token": "POW", "rows": [SQUAT]},
            {"weeks": "2", "day": "mon", "token": "POW", "rows": [SQUAT]},
        )


# --- the lifts --------------------------------------------------------------


def test_lifts_are_written_with_their_session_and_go_when_it_does(repo) -> None:
    session = repo.add_session(
        MONDAY,
        "strength",
        7,
        60,
        plan_key=f"{MONDAY}:POW",
        lifts=[("back_squat", 3, 5, None, 180.0), ("front_lever", 4, None, 8, None)],
    )
    logged = repo.lifts_of(session.id)
    assert [(e.lift, e.sets, e.reps, e.seconds, e.weight) for e in logged] == [
        ("back_squat", 3, 5, None, 180.0),
        ("front_lever", 4, None, 8, None),
    ]
    assert repo.delete_session(session.id)
    assert repo.lifts_of(session.id) == []


def test_last_time_is_the_latest_day_strictly_before_today(repo) -> None:
    week_ago, yesterday = MONDAY - dt.timedelta(days=7), MONDAY - dt.timedelta(days=1)
    repo.add_session(week_ago, "strength", 7, 60, lifts=[("back_squat", 3, 5, None, 165.0)])
    repo.add_session(yesterday, "strength", 7, 60, lifts=[("back_squat", 3, 5, None, 180.0)])
    repo.add_session(MONDAY, "strength", 7, 60, lifts=[("back_squat", 3, 5, None, 195.0)])
    last = repo.last_lifts(["back_squat", "bench_press"], before=MONDAY)
    assert list(last) == ["back_squat"]
    assert (last["back_squat"].date, last["back_squat"].weight) == (yesterday, 180.0)
    assert repo.last_lifts([], before=MONDAY) == {}


def test_the_session_route_takes_lifts(client, repo) -> None:
    body = {
        "date": MONDAY.isoformat(),
        "kind": "strength",
        "rpe": 7,
        "minutes": 55,
        "lifts": [
            {"lift": "back_squat", "sets": 3, "reps": 5, "weight": 180},
            {"lift": "pullup", "sets": 3, "reps": 5},
            {"lift": "l_sit", "sets": 3, "seconds": 12},
        ],
    }
    panel = client.post("/api/session", json=body).json()
    session_id = panel["sessions_today"][0]["id"]
    assert [(e.lift, e.weight) for e in repo.lifts_of(session_id)] == [
        ("back_squat", 180.0),
        ("pullup", None),
        ("l_sit", None),
    ]


@pytest.mark.parametrize(
    "lifts",
    [
        [{"lift": "back_squat", "sets": 3}],  # neither reps nor seconds
        [{"lift": "l_sit", "sets": 3, "reps": 5, "seconds": 10}],  # both
        [{"lift": "l_sit", "sets": 3, "seconds": 10, "weight": 10}],  # a weighted hold
        [{"lift": "Back Squat", "sets": 3, "reps": 5}],  # not an id
        [{"lift": "ohp", "sets": 2, "reps": 5}, {"lift": "ohp", "sets": 2, "reps": 5}],
    ],
)
def test_a_lift_that_cannot_be_read_back_is_a_422(client, lifts) -> None:
    body = {"date": MONDAY.isoformat(), "kind": "strength", "rpe": 7, "minutes": 55, "lifts": lifts}
    assert client.post("/api/session", json=body).status_code == 422


def test_the_plan_carries_todays_tables_and_last_time(settings, repo, tmp_path) -> None:
    """End to end through `state`, on a two-file camp written here: the table
    arrives keyed by the block, and "last time" is last Monday's squat."""
    (tmp_path / "training.toml").write_text(
        '[program]\nname = "t"\nstart = 2026-10-25\nweeks = 4\n\n'
        '[library.POW]\nname = "power"\nlabel = "power lift"\nkind = "strength"\n'
        'focus = "strength.general.full"\n\n'
        '[[block]]\nweeks = "0-1"\nmon = "POW"\n',
        encoding="utf-8",
    )
    (tmp_path / "workouts.toml").write_text(
        '[[workout]]\nweeks = "1"\nday = "mon"\ntoken = "POW"\n'
        'rows = [ { tag = "1", name = "Back squat", sets = 3, reps = "5", '
        'load = "180 (65%)", lift = "back_squat" } ]\n',
        encoding="utf-8",
    )
    cfg = settings.model_copy(
        update={
            "paths": settings.paths.model_copy(
                update={
                    "training": str(tmp_path / "training.toml"),
                    "workouts": str(tmp_path / "workouts.toml"),
                }
            )
        }
    )
    repo.add_session(
        MONDAY - dt.timedelta(days=7),
        "strength",
        7,
        60,
        lifts=[("back_squat", 3, 5, None, 165.0)],
    )
    plan = state.health_panel(cfg, repo, MONDAY).plan
    assert plan is not None
    table = plan.workouts[f"{MONDAY}:POW"]
    assert [r.lift for r in table.rows] == ["back_squat"]
    assert plan.lifts_last["back_squat"].weight == 165.0
