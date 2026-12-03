"""athlete.toml, stats.toml and the profile built from them.

Every test reads the committed `athlete.example.toml` or a file written into
tmp_path -- never the real athlete.toml, which is gitignored and personal.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from dashboard import athlete
from dashboard.config import project_root
from dashboard.models import domain as d
from dashboard.models.common import EntrySource, HealthMetric, SessionKind

ROOT = project_root()
EXAMPLE = ROOT / "athlete.example.toml"
TODAY = dt.date(2026, 11, 18)


def write(tmp_path: Path, text: str, name: str = "athlete.toml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def example_with(tmp_path: Path, old: str, new: str) -> Path:
    text = EXAMPLE.read_text(encoding="utf-8")
    assert old in text, old
    return write(tmp_path, text.replace(old, new, 1))


# --- the file -----------------------------------------------------------------


def test_the_committed_example_loads() -> None:
    """The example is the shape the real file is filled in from, so it has to
    stay loadable whenever the schema moves."""
    found = athlete.load_athlete(EXAMPLE)
    assert found is not None
    assert found.tournament.bout[0].n == 1
    assert athlete.bout_one(EXAMPLE) == dt.date(2027, 1, 1)


def test_a_missing_file_is_a_normal_state(tmp_path: Path) -> None:
    path = tmp_path / "athlete.toml"
    assert athlete.load_athlete(path) is None
    assert athlete.bout_one(path) is None


def test_a_misspelt_key_refuses_to_load(tmp_path: Path) -> None:
    """Strict like training.toml: `helth` would otherwise load as a region with
    no score, and the body map would quietly lose a number."""
    path = example_with(tmp_path, "health = 10", "helth = 10")
    with pytest.raises(ValueError, match="helth"):
        athlete.load_athlete(path)


def test_a_bad_file_falls_back_for_the_fight_rather_than_failing(tmp_path: Path) -> None:
    path = example_with(tmp_path, "health = 10", "helth = 10")
    assert athlete.bout_one(path) is None


def test_a_constraint_must_name_a_region_the_body_has(tmp_path: Path) -> None:
    path = example_with(tmp_path, 'region = "example_region"', 'region = "elbow"')
    with pytest.raises(ValueError, match="elbow"):
        athlete.load_athlete(path)


def test_a_gate_cannot_be_passed_past_the_last_one(tmp_path: Path) -> None:
    path = example_with(tmp_path, "gate_passed = 0", "gate_passed = 2")
    with pytest.raises(ValueError, match="gate 2 of 1"):
        athlete.load_athlete(path)


BOUTS = """
[[tournament.bout]]
n = 2
date = 2027-01-08
rounds = 3
round_s = 90
rest_s = 60
"""


def test_bouts_run_in_order(tmp_path: Path) -> None:
    """Bout 1 is found as the first table, so the order is load-bearing: a
    second bout dated before the first would move the fight."""
    text = EXAMPLE.read_text(encoding="utf-8")
    good = write(tmp_path, text.replace("[weight]", BOUTS + "\n[weight]", 1), "good.toml")
    assert [b.n for b in athlete.load_athlete(good).tournament.bout] == [1, 2]

    early = BOUTS.replace("2027-01-08", "2026-12-25")
    bad = write(tmp_path, text.replace("[weight]", early + "\n[weight]", 1), "bad.toml")
    with pytest.raises(ValueError, match="not after bout 1"):
        athlete.load_athlete(bad)


def test_lift_numbers_are_open_ended_but_must_read_as_a_lift(tmp_path: Path) -> None:
    path = example_with(
        tmp_path,
        "[training.numbers]\nas_of = 2026-01-01",
        "[training.numbers]\nas_of = 2026-01-01\nohp_5 = 115\nsquat_best = 405",
    )
    assert athlete.load_athlete(path).training.numbers.lifts == {"ohp_5": 115, "squat_best": 405}

    typo = example_with(
        tmp_path,
        "[training.numbers]\nas_of = 2026-01-01",
        "[training.numbers]\nas_of = 2026-01-01\nsquat5 = 1",
    )
    with pytest.raises(ValueError, match="squat5"):
        athlete.load_athlete(typo)


# --- stats.toml ---------------------------------------------------------------


def test_the_shipped_stats_file_loads_and_feeds_every_kind() -> None:
    stats = athlete.load_stats(ROOT / "stats.toml")
    assert [s.id for s in stats.stat] == ["engine", "power", "speed", "craft", "armor", "recovery"]
    for kind in SessionKind:
        assert stats.split(kind, None), kind


STATS = """
[[stat]]
id = "engine"
name = "Engine"

[[stat]]
id = "craft"
name = "Craft"

[[stat]]
id = "recovery"
name = "Recovery"
unfed = "paid in sleep"

[feeds]
boxing = "craft"
sparring = "craft"
roadwork = "engine"
conditioning = "engine"
strength = "engine"
sport = "engine"
other = "engine"
"""


def test_a_kind_left_out_of_the_feeds_refuses_to_load(tmp_path: Path) -> None:
    """Its minutes would otherwise leave the Investment hex unannounced."""
    path = write(tmp_path, STATS.replace('other = "engine"\n', ""), "stats.toml")
    with pytest.raises(ValueError, match="other"):
        athlete.load_stats(path)


def test_a_feed_names_a_declared_stat_and_a_split_sums_to_one(tmp_path: Path) -> None:
    unknown = write(tmp_path, STATS + '"boxing.bag" = "power"\n', "a.toml")
    with pytest.raises(ValueError, match="power"):
        athlete.load_stats(unknown)

    lopsided = write(tmp_path, STATS + '"boxing.bag" = { craft = 0.5, engine = 0.4 }\n', "b.toml")
    with pytest.raises(ValueError, match="splits"):
        athlete.load_stats(lopsided)

    leafless = write(tmp_path, STATS + '"boxing.nope" = "craft"\n', "c.toml")
    with pytest.raises(ValueError, match=r"boxing\.nope"):
        athlete.load_stats(leafless)


# --- the hexes ----------------------------------------------------------------


def session(
    date: dt.date, kind: SessionKind, minutes: int, focus: str | None = None
) -> d.TrainingSession:
    return d.TrainingSession(id=1, date=date, kind=kind, rpe=5, minutes=minutes, focus=focus)


def stats_for(tmp_path: Path, extra: str = "") -> athlete.StatsFile:
    return athlete.load_stats(write(tmp_path, STATS + extra, "stats.toml"))


def test_investment_is_the_share_of_minutes_and_a_leaf_beats_its_kind(tmp_path: Path) -> None:
    stats = stats_for(tmp_path, '"boxing.shadowboxing" = { craft = 0.5, engine = 0.5 }\n')
    hexed = athlete.investment(
        [
            session(TODAY, SessionKind.boxing, 60),
            session(TODAY, SessionKind.boxing, 40, "boxing.shadowboxing"),
            session(TODAY - dt.timedelta(days=3), SessionKind.roadwork, 100),
        ],
        stats,
        TODAY,
    )
    axes = {a.id: a for a in hexed.axes}
    assert axes["craft"].value == 40.0  # 60 + 20 of 200
    assert axes["engine"].value == 60.0  # 100 + 20
    assert axes["craft"].reading.startswith("80 min")


def test_an_unfed_stat_is_absent_and_a_fed_one_with_no_minutes_is_zero(tmp_path: Path) -> None:
    """Opposite facts: nothing feeds recovery, while craft was simply not
    trained this month."""
    hexed = athlete.investment(
        [session(TODAY, SessionKind.roadwork, 30)], stats_for(tmp_path), TODAY
    )
    axes = {a.id: a for a in hexed.axes}
    assert axes["recovery"].value is None and axes["recovery"].absent == "paid in sleep"
    assert axes["craft"].value == 0.0


def test_a_month_with_no_sessions_slides_back_to_the_last_one_and_says_so(tmp_path: Path) -> None:
    last = dt.date(2026, 9, 25)
    hexed = athlete.investment(
        [session(last, SessionKind.strength, 45)], stats_for(tmp_path), TODAY
    )
    assert hexed.end == last
    assert hexed.start == last - dt.timedelta(days=27)
    assert "Nothing logged since 25 Sep" in hexed.note
    assert {a.id: a.value for a in hexed.axes}["engine"] == 100.0


def test_no_session_ever_is_an_empty_hex_not_zeros(tmp_path: Path) -> None:
    hexed = athlete.investment([], stats_for(tmp_path), TODAY)
    assert all(a.value is None for a in hexed.axes)
    assert hexed.note == "no session logged yet"


# --- the weight ---------------------------------------------------------------


def weigh(days_ago: int, lb: float) -> d.HealthEntry:
    return d.HealthEntry(
        metric=HealthMetric.weight,
        date=TODAY - dt.timedelta(days=days_ago),
        value=lb,
        source=EntrySource.manual,
    )


def test_the_walk_around_defaults_to_the_class_plus_a_cut_a_week_before_bout_one(
    tmp_path: Path,
) -> None:
    path = example_with(tmp_path, "class_lb = 0", "class_lb = 175")
    file = athlete.load_athlete(path)
    entries = [weigh(n, 183.0) for n in range(14)]
    view = athlete._weight(file, entries, TODAY)

    assert view.walk_around_lb == 178.0
    assert view.walk_around_source == "estimate"
    assert view.walk_around_by == dt.date(2026, 12, 25)
    assert view.now_lb == 183.0
    # Five pounds over the 37 days to Christmas.
    assert view.needs_lb_week == round(5.0 / (37 / 7), 2)


def test_a_named_walk_around_wins_and_a_future_weighing_is_not_drawn(tmp_path: Path) -> None:
    path = example_with(
        tmp_path,
        "class_lb = 0",
        "class_lb = 175\nwalk_around_lb = 179\nwalk_around_by = 2027-01-20",
    )
    view = athlete._weight(
        athlete.load_athlete(path), [weigh(n, 183.0) for n in range(-2, 14)], TODAY
    )
    assert (view.walk_around_lb, view.walk_around_source) == (179.0, "file")
    assert view.walk_around_by == dt.date(2027, 1, 20)
    assert max(point.date for point in view.points) == TODAY


# --- across the wire ----------------------------------------------------------


def test_the_profile_reaches_the_browser(client) -> None:
    body = client.get("/api/athlete", params={"date": "2026-11-18"}).json()
    assert body["state"] == "ok"
    assert body["file"] == "athlete.example.toml"
    assert body["card"][0]["days_out"] == 44
    # The example's class is a placeholder 0, which is no class at all: there
    # is nothing to glide to, rather than a walk-around of 3 lb.
    assert body["weight"]["walk_around_lb"] is None
    assert body["weight"]["walk_around_by"] is None
    assert [a["id"] for a in body["fuel"]["axes"]] == [
        "energy",
        "protein",
        "carbs",
        "hydration",
        "quality",
        "gut",
    ]
    assert body["fuel"]["axes"][1]["absent"] == "no grams on a meal yet"
    # Test day is tests/test_testday.py; with no rows it is every spoke's
    # absence, and the untested stats say why in their own words.
    assert body["capacity"]["note"].startswith("no test day yet")
    assert body["regions"][0]["id"] == "example_region"
    assert len(body["stats"]) == 6


def test_the_profile_names_a_missing_file(settings, tmp_path) -> None:
    from fastapi.testclient import TestClient

    from dashboard.server import create_app

    cfg = settings.model_copy(
        update={"paths": settings.paths.model_copy(update={"athlete": str(tmp_path / "none.toml")})}
    )
    with TestClient(create_app(cfg)) as c:
        body = c.get("/api/athlete", params={"date": "2026-11-18"}).json()
        assert body["state"] == "missing"
        assert body["file"] == "none.toml"
        # And the countdown falls back to training.toml's own date.
        plan = c.get("/api/state", params={"date": "2026-08-31"}).json()["health"]["plan"]
        assert plan["fight"] == "2027-02-17"
        assert plan["days_out"] == 170


def test_the_profile_names_a_bad_file_and_the_rest_still_loads(settings, tmp_path) -> None:
    from fastapi.testclient import TestClient

    from dashboard.server import create_app

    bad = example_with(tmp_path, "health = 10", "helth = 10")
    cfg = settings.model_copy(
        update={"paths": settings.paths.model_copy(update={"athlete": str(bad)})}
    )
    with TestClient(create_app(cfg)) as c:
        body = c.get("/api/athlete", params={"date": "2026-11-18"}).json()
        assert body["state"] == "invalid"
        assert "helth" in body["error"]
        plan = c.get("/api/state", params={"date": "2026-08-31"}).json()["health"]["plan"]
        assert plan["fight"] == "2027-02-17"
