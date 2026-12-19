"""goals.toml, the forcing rule, the three computed sources, and the routes.

Every test reads the committed `goals.example.toml` or a file written into
tmp_path -- never the real goals.toml, which is gitignored and personal.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from dashboard import goals
from dashboard.config import project_root
from dashboard.models import domain as d
from dashboard.models.common import EntrySource, HealthMetric
from dashboard.models.goals import GoalState

ROOT = project_root()
EXAMPLE = ROOT / "goals.example.toml"
TODAY = dt.date(2026, 12, 23)  # a Wednesday, three days into the season

SEASON = """
[[season]]
key = "winter"
name = "winter break"
starts = 2026-12-21
ends = 2027-01-10
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "goals.toml"
    path.write_text(SEASON + text, encoding="utf-8")
    return path


def use(settings, path: Path):
    return settings.model_copy(
        update={"paths": settings.paths.model_copy(update={"goals": str(path)})}
    )


def board(settings, repo, tmp_path: Path, text: str, today: dt.date = TODAY):
    return goals.panel(use(settings, write(tmp_path, text)), repo, today)


def one(settings, repo, tmp_path: Path, text: str, today: dt.date = TODAY):
    found = board(settings, repo, tmp_path, text, today)
    assert found.error is None, found.error
    (goal,) = found.goals
    return goal


def run(day: dt.date, metres: float, seconds: int, n: int = 1, type: str = "running"):
    return d.WatchActivity(
        id=n, date=day, started="07:00", type=type, seconds=seconds, distance_m=metres
    )


# --- the file -----------------------------------------------------------------


def test_the_committed_example_loads_with_every_kind() -> None:
    found = goals.load_goals(EXAMPLE)
    assert found is not None
    assert {goal.kind for goal in found.goal} == {"number", "steps", "decision"}


def test_a_missing_file_is_a_note_not_an_error(settings, repo, tmp_path) -> None:
    found = goals.panel(use(settings, tmp_path / "goals.toml"), repo, TODAY)
    assert found.error is None
    assert "goals.example.toml" in found.note


def test_a_misspelt_key_is_the_boards_error_naming_the_goal(settings, repo, tmp_path) -> None:
    found = board(
        settings,
        repo,
        tmp_path,
        """
        [[goal]]
        id = "weight"
        season = "winter"
        title = "lose it"
        kind = "number"
        tagret = 181
        """,
    )
    assert found.goals == []
    assert "goal 'weight'" in found.error and "tagret" in found.error


def test_broken_toml_is_an_error_and_state_still_loads(settings, client, tmp_path) -> None:
    path = tmp_path / "goals.toml"
    path.write_text("[[goal]\nid = ", encoding="utf-8")
    client.app.state.settings = use(settings, path)
    body = client.get("/api/state", params={"date": TODAY.isoformat()})
    assert body.status_code == 200
    assert body.json()["goals"]["error"]
    assert body.json()["math"] is not None


def test_a_goal_in_an_unknown_season_refuses_to_load(tmp_path) -> None:
    path = write(tmp_path, '[[goal]]\nid = "x"\nseason = "spring"\ntitle = "x"\nkind = "steps"\n')
    with pytest.raises(ValueError, match="spring"):
        goals.load_goals(path)


def test_repeated_ids_refuse_to_load(tmp_path) -> None:
    goal = '[[goal]]\nid = "x"\nseason = "winter"\ntitle = "x"\nkind = "steps"\n'
    with pytest.raises(ValueError, match="repeat"):
        goals.load_goals(write(tmp_path, goal + goal))


def test_no_season_containing_today_says_so(settings, repo, tmp_path) -> None:
    found = board(settings, repo, tmp_path, "", today=dt.date(2027, 3, 1))
    assert found.season is None
    assert found.note.startswith("no current season")


def test_only_the_current_seasons_goals_show(settings, repo, tmp_path) -> None:
    found = board(
        settings,
        repo,
        tmp_path,
        """
        [[season]]
        key = "spring"
        name = "spring"
        starts = 2027-01-11
        ends = 2027-05-10

        [[goal]]
        id = "now"
        season = "winter"
        title = "now"
        kind = "steps"

        [[goal]]
        id = "later"
        season = "spring"
        title = "later"
        kind = "steps"
        """,
    )
    assert found.season.key == "winter"
    assert [goal.id for goal in found.goals] == ["now"]


# --- the forcing rule -----------------------------------------------------------


def test_a_bare_number_needs_a_target_a_date_and_a_start(settings, repo, tmp_path) -> None:
    goal = one(
        settings,
        repo,
        tmp_path,
        '[[goal]]\nid = "n"\nseason = "winter"\ntitle = "n"\nkind = "number"\nsource = "best5k"\n',
    )
    assert goal.state == GoalState.unclear
    assert goal.missing == ["a target", "a by-date", "a start"]


def test_a_manual_number_needs_a_current_value_until_one_is_typed(settings, repo, tmp_path) -> None:
    text = """
    [[goal]]
    id = "squat"
    season = "winter"
    title = "Squat 365"
    kind = "number"
    target = 365
    by = 2027-01-10
    """
    assert one(settings, repo, tmp_path, text).missing == ["a current value"]
    repo.add_goal_progress("winter", "squat", "value", "315.0", dt.datetime(2026, 12, 22))
    goal = one(settings, repo, tmp_path, text)
    assert goal.missing == [] and goal.current == 315.0
    assert goal.lower_is_better is False
    assert goal.state == GoalState.on_track


def test_a_manual_number_with_a_start_is_specific(settings, repo, tmp_path) -> None:
    goal = one(
        settings,
        repo,
        tmp_path,
        """
        [[goal]]
        id = "lean"
        season = "winter"
        title = "Lean"
        kind = "number"
        start = 0
        target = 9
        by = 2027-01-10
        """,
    )
    assert goal.missing == []


def test_steps_need_done_when_a_date_a_step_and_a_dated_next_step(settings, repo, tmp_path) -> None:
    bare = one(
        settings,
        repo,
        tmp_path,
        '[[goal]]\nid = "s"\nseason = "winter"\ntitle = "s"\nkind = "steps"\n',
    )
    assert bare.missing == ["a done-when", "a by-date", "a step"]

    undated = one(
        settings,
        repo,
        tmp_path,
        """
        [[goal]]
        id = "s"
        season = "winter"
        title = "s"
        kind = "steps"
        done_when = "sent"
        by = 2027-01-01
        [[goal.step]]
        text = "send it"
        """,
    )
    assert undated.missing == ["a by-date on the next step"]
    assert undated.state == GoalState.unclear


STEPS = """
[[goal]]
id = "s"
season = "winter"
title = "s"
kind = "steps"
done_when = "done"
by = 2027-01-05
[[goal.step]]
text = "one"
by = 2026-12-22
[[goal.step]]
text = "two"
by = 2026-12-30
"""


def test_a_passed_step_date_is_behind_and_ticking_it_catches_up(settings, repo, tmp_path) -> None:
    goal = one(settings, repo, tmp_path, STEPS)
    assert goal.state == GoalState.behind and goal.next.text == "one"
    repo.add_goal_progress("winter", "s", "step:one", "1", dt.datetime(2026, 12, 23))
    goal = one(settings, repo, tmp_path, STEPS)
    assert goal.state == GoalState.on_track and goal.next.text == "two"


def test_every_step_ticked_asks_for_the_next_one(settings, repo, tmp_path) -> None:
    for step in ("one", "two"):
        repo.add_goal_progress("winter", "s", f"step:{step}", "1", dt.datetime(2026, 12, 23))
    goal = one(settings, repo, tmp_path, STEPS)
    assert goal.missing == ["a next step"]


def test_past_the_by_date_is_overdue(settings, repo, tmp_path) -> None:
    for step in ("one",):
        repo.add_goal_progress("winter", "s", f"step:{step}", "1", dt.datetime(2026, 12, 23))
    goal = one(settings, repo, tmp_path, STEPS, today=dt.date(2027, 1, 6))
    assert goal.state == GoalState.overdue


def test_marked_done_beats_everything(settings, repo, tmp_path) -> None:
    repo.add_goal_progress("winter", "s", "done", "1", dt.datetime(2026, 12, 23))
    assert one(settings, repo, tmp_path, STEPS, today=dt.date(2027, 1, 6)).state == GoalState.done


DECISION = """
[[goal]]
id = "ace"
season = "winter"
title = "Decide on ACE"
kind = "decision"
question = "Accept?"
decide_by = 2026-12-27
options = ["accept", "decline"]
criteria = []
"""


def test_a_decision_needs_a_criterion_and_two_options(settings, repo, tmp_path) -> None:
    assert one(settings, repo, tmp_path, DECISION).missing == ["a criterion"]
    lone = DECISION.replace('["accept", "decline"]', '["accept"]').replace("decide_by", "# ")
    assert one(settings, repo, tmp_path, lone).missing == [
        "a decide-by date",
        "a second option",
        "a criterion",
    ]


def test_a_decision_is_done_when_chosen_and_overdue_when_not(settings, repo, tmp_path) -> None:
    text = DECISION.replace("criteria = []", 'criteria = ["money"]')
    assert one(settings, repo, tmp_path, text, dt.date(2026, 12, 28)).state == GoalState.overdue
    repo.add_goal_progress("winter", "ace", "choice", "decline", dt.datetime(2026, 12, 26))
    goal = one(settings, repo, tmp_path, text, dt.date(2026, 12, 28))
    assert goal.state == GoalState.done and goal.choice == "decline"


# --- the sources ----------------------------------------------------------------


def test_best_5k_scales_runs_of_at_least_4_9_km_to_5000_m() -> None:
    start, end = dt.date(2026, 12, 21), dt.date(2027, 1, 10)
    runs = [
        run(dt.date(2026, 12, 22), 6000, 24 * 60, 1),  # 20:00 equivalent
        run(dt.date(2026, 12, 23), 4950, 19 * 60 + 48, 2),  # 20:00 too
        run(dt.date(2026, 12, 24), 4800, 17 * 60, 3),  # too short
        run(dt.date(2026, 12, 20), 5000, 18 * 60, 4),  # before the season
        run(dt.date(2026, 12, 25), 8000, 20 * 60, 5, type="cycling"),  # not a run
        run(dt.date(2026, 12, 26), 5000, 21 * 60, 6, type="treadmill_running"),
    ]
    assert goals.best_5k(runs, start, end) == 1200.0
    assert goals.best_5k(runs[2:4], start, end) is None


def test_run_miles_sums_the_runs_since_sunday() -> None:
    sunday = dt.date(2026, 12, 20)
    runs = [
        run(sunday, 8046.72, 2400, 1),
        run(dt.date(2026, 12, 22), 3218.688, 1000, 2),
        run(dt.date(2026, 12, 19), 10000, 3000, 3),  # last week
        run(dt.date(2026, 12, 22), 20000, 3000, 4, type="cycling"),
    ]
    assert goals.run_miles(runs, sunday, TODAY) == 7.0
    assert goals.run_miles([], sunday, TODAY) == 0.0


def test_a_typed_treadmill_distance_moves_the_5k_and_the_miles() -> None:
    """The watch read 2.74 km for a treadmill run; the console said more. The
    typed figure is the one both goals count -- see `quotas.run_distance_m`."""
    sunday = dt.date(2026, 12, 20)
    short = run(dt.date(2026, 12, 22), 2740, 20 * 60, 1, type="treadmill_running")
    assert goals.best_5k([short], sunday, TODAY) is None
    assert goals.run_miles([short], sunday, TODAY) == 1.7
    typed = short.model_copy(update={"distance_override_m": 5000.0})
    assert goals.best_5k([typed], sunday, TODAY) == 1200.0
    assert goals.run_miles([typed], sunday, TODAY) == 3.1
    # And down: an outdoor run typed short no longer makes the cut.
    trimmed = run(sunday, 5000, 20 * 60, 2).model_copy(update={"distance_override_m": 4000.0})
    assert goals.best_5k([trimmed], sunday, TODAY) is None


def test_weight_7d_is_the_rails_trend_and_needs_ten_weigh_ins() -> None:
    def entry(i: int, lb: float) -> d.HealthEntry:
        return d.HealthEntry(
            metric=HealthMetric.weight,
            date=TODAY - dt.timedelta(days=i),
            value=lb,
            source=EntrySource.manual,
        )

    assert goals.weight_7d([entry(i, 182.0) for i in range(9)], TODAY) is None
    assert goals.weight_7d([entry(i, 182.0) for i in range(12)], TODAY) == 182.0


def test_sources_reach_the_board_from_the_database(settings, repo, tmp_path) -> None:
    for i in range(12):
        repo.log_health(HealthMetric.weight, TODAY - dt.timedelta(days=i), 183.0 - i * 0.1)
    repo.upsert_activity(run(dt.date(2026, 12, 22), 5000, 21 * 60, 77))
    found = board(
        settings,
        repo,
        tmp_path,
        """
        [[goal]]
        id = "weight"
        season = "winter"
        title = "181.0"
        kind = "number"
        source = "weight7d"
        start = 182.9
        target = 181.0
        by = 2027-01-10

        [[goal]]
        id = "5k"
        season = "winter"
        title = "sub-20"
        kind = "number"
        source = "best5k"
        target = 1200
        by = 2027-01-10

        [[goal]]
        id = "miles"
        season = "winter"
        title = "15 mi"
        kind = "number"
        source = "miles_week"
        target = 15
        by = 2027-01-10
        """,
    )
    weight, fivek, miles = found.goals
    assert weight.current is not None and weight.lower_is_better is True
    assert weight.expected is not None
    assert fivek.current == 1260.0 and fivek.time and fivek.missing == []
    assert fivek.lower_is_better is True
    assert miles.current == 3.1 and miles.missing == []


def test_a_number_off_its_line_is_behind(settings, repo, tmp_path) -> None:
    text = """
    [[goal]]
    id = "lean"
    season = "winter"
    title = "Lean"
    kind = "number"
    start = 0
    target = 10
    by = 2026-12-31
    """
    repo.add_goal_progress("winter", "lean", "value", "0", dt.datetime(2026, 12, 25))
    goal = one(settings, repo, tmp_path, text, dt.date(2026, 12, 26))  # half way
    assert goal.expected == 5.0 and goal.state == GoalState.behind
    repo.add_goal_progress("winter", "lean", "value", "6", dt.datetime(2026, 12, 26))
    assert one(settings, repo, tmp_path, text, dt.date(2026, 12, 26)).state == GoalState.on_track


# --- the routes -----------------------------------------------------------------
#
# Over the committed example, whose one season is 2026 -- so any 2026 date
# shows its goals.

DATE = "2026-07-26"


def test_state_carries_the_goals_slice(client) -> None:
    body = client.get("/api/state", params={"date": DATE}).json()
    assert body["goals"]["season"]["key"] == "example"
    assert [g["id"] for g in body["goals"]["goals"]] == ["weight", "5k", "garage", "laptop"]


def test_tick_and_untick_a_step(client) -> None:
    body = {"date": DATE, "goal_id": "garage", "step": "book the skip", "done": True}
    panel = client.post("/api/goals/step", json=body).json()
    garage = next(g for g in panel["goals"] if g["id"] == "garage")
    assert garage["steps"][0]["done"] is True and garage["next"]["text"] == "sort the shelves"
    panel = client.post("/api/goals/step", json={**body, "done": False}).json()
    garage = next(g for g in panel["goals"] if g["id"] == "garage")
    assert garage["steps"][0]["done"] is False


def test_an_unknown_step_or_goal_is_a_404(client) -> None:
    body = {"date": DATE, "goal_id": "garage", "step": "nope", "done": True}
    assert client.post("/api/goals/step", json=body).status_code == 404
    body = {"date": DATE, "goal_id": "nope", "done": True}
    assert client.post("/api/goals/done", json=body).status_code == 404


def test_a_computed_number_cannot_be_typed(client) -> None:
    body = {"date": DATE, "goal_id": "weight", "value": 170}
    response = client.post("/api/goals/value", json=body)
    assert response.status_code == 409
    assert "weight7d" in response.json()["error"]


def test_choose_and_unchoose_an_option(client) -> None:
    body = {"date": DATE, "goal_id": "laptop", "option": "buy a new one"}
    panel = client.post("/api/goals/choice", json=body).json()
    laptop = next(g for g in panel["goals"] if g["id"] == "laptop")
    assert laptop["choice"] == "buy a new one" and laptop["state"] == "done"
    assert client.post("/api/goals/choice", json={**body, "option": "a third"}).status_code == 404
    panel = client.post("/api/goals/choice", json={**body, "option": ""}).json()
    laptop = next(g for g in panel["goals"] if g["id"] == "laptop")
    assert laptop["choice"] is None and laptop["state"] != "done"


def test_mark_a_goal_done(client) -> None:
    panel = client.post("/api/goals/done", json={"date": DATE, "goal_id": "5k", "done": True})
    fivek = next(g for g in panel.json()["goals"] if g["id"] == "5k")
    assert fivek["state"] == "done" and fivek["marked_done"] is True


def test_set_a_manual_value(settings, client, tmp_path) -> None:
    path = write(
        tmp_path,
        '[[goal]]\nid = "bench"\nseason = "winter"\ntitle = "b"\nkind = "number"\n'
        "target = 205\nby = 2027-01-10\n",
    )
    client.app.state.settings = use(settings, path)
    body = {"date": TODAY.isoformat(), "goal_id": "bench", "value": 185}
    (bench,) = client.post("/api/goals/value", json=body).json()["goals"]
    assert bench["current"] == 185 and bench["missing"] == []
    (bench,) = client.get("/api/goals", params={"date": TODAY.isoformat()}).json()["goals"]
    assert bench["current"] == 185
