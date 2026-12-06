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
    # No meals at all: protein is the rail's own absence, and carbs have no
    # target because there is no maintenance to take one from.
    assert body["fuel"]["axes"][1]["absent"] == "not logged"
    assert body["fuel"]["axes"][2]["absent"] == "no target this week"
    assert body["fuel_plan"]["week_of"] == "2026-11-15"
    assert body["fuel_plan"]["target_kcal"] is None
    assert body["fuel_plan"]["absent"].startswith("needs 10 logged days")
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


# --- the fuel target ------------------------------------------------------------


SUNDAY = dt.date(2026, 11, 15)  # TODAY's week


def plated(days: range, kcal: float, protein: float, carbs: float) -> list[d.MealLog]:
    """Three plated meals a day, `days` back from TODAY, each a third of the
    day's numbers."""
    return [
        d.MealLog(
            id=n * 10 + i,
            date=TODAY - dt.timedelta(days=n),
            hour=8 + 5 * i,
            size="medium",
            quality=3,
            macros=d.Macros(kcal=kcal / 3, protein=protein / 3, carbs=carbs / 3, fat=10.0),
        )
        for n in days
        for i in range(3)
    ]


def scale(lb_per_week: float) -> list[tuple[dt.date, float]]:
    """A weigh-in every other day for six weeks up to SUNDAY, on a straight line."""
    return [(SUNDAY - dt.timedelta(days=n), 183.0 + lb_per_week * -n / 7) for n in range(0, 42, 2)]


def test_the_plan_paces_maintenance_down_to_the_walk_around(tmp_path: Path) -> None:
    """Class 175 is a 178 walk-around a week before bout 1 (Jan 1, so Dec 25),
    from a flat 183 on the Sunday: 5 lb over 40 days, 0.875 lb a week, 438 kcal
    a day under the 3000 he logged holding steady."""
    file = athlete.load_athlete(example_with(tmp_path, "class_lb = 0", "class_lb = 175"))
    meals = plated(range(3, 35), 3000.0, 180.0, 300.0)
    plan = athlete.fuel_plan(file, meals, scale(0.0), [(SUNDAY, 2800.0)], TODAY)
    assert plan.week_of == SUNDAY
    assert (plan.window_start, plan.window_end) == (dt.date(2026, 10, 18), dt.date(2026, 11, 14))
    assert (plan.maintenance_kcal, plan.intake_kcal, plan.weight_lb_week) == (3000, 3000, 0.0)
    assert plan.watch_kcal is None  # the watch's Sunday is outside the window
    assert (plan.walk_around_lb, plan.walk_around_by) == (178.0, dt.date(2026, 12, 25))
    assert plan.pace_lb_week == 0.88
    assert (plan.deficit_kcal, plan.target_kcal, plan.capped) == (438, 2562, False)
    assert (plan.protein_g, plan.carbs_g, plan.fat_g) == (180, 332, 57)


def test_the_plan_is_held_all_week(tmp_path: Path) -> None:
    """Set on the Sunday: a weigh-in or a dinner after it moves nothing."""
    file = athlete.load_athlete(example_with(tmp_path, "class_lb = 0", "class_lb = 175"))
    meals = plated(range(3, 35), 3000.0, 180.0, 300.0)
    before = athlete.fuel_plan(file, meals, scale(0.0), [], TODAY)
    after = athlete.fuel_plan(
        file,
        meals + plated(range(0, 3), 5000.0, 100.0, 600.0),
        [*scale(0.0), (TODAY, 190.0)],
        [],
        TODAY,
    )
    assert after == before


def test_a_walk_around_out_of_reach_is_capped_and_one_reached_is_maintenance(
    tmp_path: Path,
) -> None:
    far = athlete.load_athlete(example_with(tmp_path, "class_lb = 0", "class_lb = 160"))
    meals = plated(range(3, 35), 3000.0, 180.0, 300.0)
    plan = athlete.fuel_plan(far, meals, scale(0.0), [], TODAY)
    assert (plan.deficit_kcal, plan.capped, plan.target_kcal) == (750, True, 2250)

    under = athlete.load_athlete(example_with(tmp_path, "class_lb = 0", "class_lb = 185"))
    plan = athlete.fuel_plan(under, meals, scale(0.0), [], TODAY)
    assert (plan.deficit_kcal, plan.target_kcal) == (0, 3000)

    none = athlete.load_athlete(EXAMPLE)  # class 0: no walk-around at all
    plan = athlete.fuel_plan(none, meals, scale(0.0), [], TODAY)
    assert (plan.pace_lb_week, plan.deficit_kcal, plan.target_kcal) == (None, 0, 3000)


def test_protein_and_carbs_spokes_read_the_grams(tmp_path: Path) -> None:
    """Protein is the health rail's own input, so the two cannot disagree;
    carbs are the same whole-day mean against the week's target."""
    from dashboard import health

    file = athlete.load_athlete(example_with(tmp_path, "class_lb = 0", "class_lb = 175"))
    meals = plated(range(0, 35), 3000.0, 150.0, 250.0)
    plan = athlete.fuel_plan(file, meals, scale(0.0), [], TODAY)
    hexed = athlete.fuel(meals, [], [], [], [], TODAY, plan=plan)
    axes = {a.id: a for a in hexed.axes}
    rail = {i.key: i for i in health.fuel_score(meals, None, TODAY).inputs}
    assert axes["protein"].value == rail["protein"].value
    assert axes["protein"].reading == rail["protein"].reading
    assert axes["protein"].reading == "150 g a day of 180, over 6 whole days"
    assert axes["carbs"].value == round(health.carbs_score(250.0, plan.carbs_g), 1)
    assert axes["carbs"].reading == f"250 g a day of {plan.carbs_g}, over 6 whole days"
    assert {a.id: a.absent for a in athlete.fuel(meals, [], [], [], [], TODAY).axes}["carbs"] == (
        "no target this week"
    )


def test_a_skipped_slot_counts_on_the_fuel_hex_as_on_the_rail() -> None:
    """The morning-after answers reach the hex: one meal a day plus two
    skipped slots is a log kept, not a log missed."""
    from dashboard.models.common import GapAnswer

    meals = [
        d.MealLog(id=n, date=TODAY - dt.timedelta(days=n), hour=12, size="medium", quality=3)
        for n in range(7)
    ]
    gaps = {
        TODAY - dt.timedelta(days=n): {"breakfast": GapAnswer.skipped, "dinner": GapAnswer.skipped}
        for n in range(7)
    }
    assert athlete.fuel(meals, [], [], [], [], TODAY).note.endswith("7 of 21 this week")
    assert athlete.fuel(meals, [], [], [], [], TODAY, gaps).note.endswith("21 of 21 this week")
