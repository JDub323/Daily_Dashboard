"""Test day: testday.toml, the rows, the Capacity hex and the profile's flags.

Reads the tracked testday.toml and stats.toml, and the committed
`athlete.example.toml` (one region, `example_region`, health 10, as of
2026-01-01) -- never the real athlete.toml.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from dashboard import athlete, testday
from dashboard.config import project_root
from dashboard.models import testday as t
from dashboard.models.common import HealthMetric

ROOT = project_root()
SUN = dt.date(2026, 11, 29)
NEXT = SUN + dt.timedelta(days=7)


def feeds() -> athlete.StatsFile:
    return athlete.load_stats(ROOT / "stats.toml")


def battery() -> testday.TestdayFile:
    return testday.load(ROOT / "testday.toml").against(feeds())


def day(date: dt.date, *results: tuple[str, str, float, str]) -> t.TestDay:
    return t.TestDay(
        date=date,
        results=[t.TestResult(test=a, part=b, value=c, unit=u) for a, b, c, u in results],
    )


def axes(hexed) -> dict:
    return {a.id: a for a in hexed.axes}


# --- the file -----------------------------------------------------------------------


def test_the_tracked_battery_loads_and_covers_every_stat() -> None:
    found = battery()
    ids = [spec.id for spec in found.test]
    assert ids[0] == "heart"  # run first, while fresh
    assert {"jump", "throw", "burst", "reaction", "bridge", "neck"} <= set(ids)
    assert found.spec("jump").metric == HealthMetric.vert_jump
    assert found.spec("bridge").asymmetry == 15
    assert found.spec("bridge_pain").stat is None  # recorded, never scored
    assert set(found.untested) == {"craft", "recovery"}
    assert found.day.weekday == "monday"  # his test day since 2026-11-30


def test_a_weekday_that_is_not_one_refuses_to_load(tmp_path: Path) -> None:
    text = (
        (ROOT / "testday.toml")
        .read_text(encoding="utf-8")
        .replace('weekday = "monday"', 'weekday = "mon"')
    )
    path = tmp_path / "testday.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="weekday"):
        testday.load(path)


def test_a_stat_with_no_test_and_no_untested_line_refuses_to_load(tmp_path: Path) -> None:
    line = 'recovery = "sleep, HRV"\n'
    text = (ROOT / "testday.toml").read_text(encoding="utf-8")
    assert line in text
    text = text.replace(line, "")
    path = tmp_path / "testday.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="recovery"):
        testday.load(path).against(feeds())


def test_a_misspelt_key_refuses_to_load(tmp_path: Path) -> None:
    text = (ROOT / "testday.toml").read_text(encoding="utf-8").replace("better =", "beter =", 1)
    path = tmp_path / "testday.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="beter"):
        testday.load(path)


# --- the hex ---------------------------------------------------------------------------


def test_no_test_day_is_absences_never_zeros() -> None:
    hexed = testday.capacity(battery(), feeds(), [])
    found = axes(hexed)
    assert all(a.value is None for a in hexed.axes)
    assert found["power"].absent == "no test yet"
    assert found["craft"].absent == "scored in sparring"
    assert hexed.note.startswith("no test day yet")


def test_the_first_test_day_is_fifty_on_every_tested_spoke() -> None:
    hexed = testday.capacity(
        battery(),
        feeds(),
        [
            day(
                SUN,
                ("jump", "", 24.0, "in"),
                ("heart", "", 150.0, "bpm"),
                ("body", "example_region", 9.0, "0-10"),
            ),
        ],
    )
    found = axes(hexed)
    assert found["power"].value == 50.0
    assert found["engine"].value == 50.0
    assert found["armor"].value == 50.0
    assert found["speed"].value is None and found["speed"].absent == "no test yet"
    assert hexed.note.startswith("baseline 29 Nov")


def test_each_spoke_is_against_his_own_first_result_and_lower_can_be_better() -> None:
    hexed = testday.capacity(
        battery(),
        feeds(),
        [
            day(SUN, ("jump", "", 24.0, "in"), ("heart", "", 150.0, "bpm")),
            # Jump +4% of an 8% step: 75. Heart 141 is 6% lower, a full step: 100.
            day(NEXT, ("jump", "", 24.96, "in"), ("heart", "", 141.0, "bpm")),
        ],
    )
    found = axes(hexed)
    assert found["power"].value == 75.0
    assert found["engine"].value == 100.0
    assert "jump 25 in (+4%)" in found["power"].reading
    assert hexed.start == SUN and hexed.end == NEXT


def test_a_stat_is_the_plain_mean_of_its_inputs_and_sides_are_two() -> None:
    hexed = testday.capacity(
        battery(),
        feeds(),
        [
            day(SUN, ("throw", "left", 30.0, "ft"), ("throw", "right", 30.0, "ft")),
            # Left up a full 10% step (100), right unchanged (50).
            day(NEXT, ("throw", "left", 33.0, "ft"), ("throw", "right", 30.0, "ft")),
        ],
    )
    assert axes(hexed)["power"].value == 75.0


def test_a_changed_unit_starts_a_new_baseline_rather_than_comparing_across_it() -> None:
    hexed = testday.capacity(
        battery(),
        feeds(),
        [
            day(SUN, ("jump", "", 60.0, "cm")),
            day(NEXT, ("jump", "", 24.0, "in")),
        ],
    )
    assert axes(hexed)["power"].value == 50.0


def test_the_body_map_is_its_mean_against_the_first_rerate_in_points() -> None:
    hexed = testday.capacity(
        battery(),
        feeds(),
        [
            day(SUN, ("body", "example_region", 8.0, "0-10")),
            day(NEXT, ("body", "example_region", 7.0, "0-10")),
        ],
    )
    # Down one point on a one-point step: 0.
    assert axes(hexed)["armor"].value == 0.0


# --- the flags and the regions --------------------------------------------------------


def example() -> athlete.AthleteFile:
    return athlete.load_athlete(ROOT / "athlete.example.toml")


def test_a_rerate_two_under_the_files_rating_is_flagged() -> None:
    flags = testday.flags(battery(), example(), [day(SUN, ("body", "example_region", 8.0, "0-10"))])
    assert [(f.kind, f.key, f.text) for f in flags] == [
        ("region", "example_region", "example region 10 → 8")
    ]
    # And the next re-rate compares with this one, not with the file.
    calm = testday.flags(
        battery(),
        example(),
        [
            day(SUN, ("body", "example_region", 8.0, "0-10")),
            day(NEXT, ("body", "example_region", 7.0, "0-10")),
        ],
    )
    assert calm == []


def test_bridge_sides_more_than_fifteen_percent_apart_are_flagged() -> None:
    near = day(SUN, ("bridge", "left", 17.0, "reps"), ("bridge", "right", 20.0, "reps"))
    assert testday.flags(battery(), example(), [near]) == []  # 15% exactly is not past it
    far = day(NEXT, ("bridge", "left", 12.0, "reps"), ("bridge", "right", 16.0, "reps"))
    (flag,) = testday.flags(battery(), example(), [near, far])
    assert flag.kind == "asymmetry" and flag.date == NEXT
    assert flag.text == "single-leg bridge L 12 · R 16 reps, 25% apart"


def test_a_rerate_is_the_rating_now_until_the_file_is_edited_after_it() -> None:
    file = example()
    (region,) = testday.regions(file, [day(SUN, ("body", "example_region", 7.5, "0-10"))])
    assert (region.health, region.source, region.rated) == (7.5, "typed", SUN)
    older = file.model_copy(update={"as_of": NEXT})
    (region,) = testday.regions(older, [day(SUN, ("body", "example_region", 7.5, "0-10"))])
    assert (region.health, region.source) == (10.0, "file")


# --- the rows and the wire ---------------------------------------------------------------


def test_a_write_names_only_what_it_changes_and_a_resend_is_the_same_row(repo) -> None:
    repo.write_test_day(SUN, {"sleep_h": 7.5, "fed_h": 2.0}, [])
    repo.write_test_day(SUN, {}, [("jump", "", 24.0, "in")])
    repo.write_test_day(SUN, {}, [("jump", "", 24.5, "in")])
    (found,) = repo.test_days()
    assert (found.sleep_h, found.fed_h) == (7.5, 2.0)
    assert [(r.test, r.value) for r in found.results] == [("jump", 24.5)]
    repo.write_test_day(SUN, {}, [("jump", "", None, "in")])
    assert repo.test_days()[0].results == []


def test_the_phone_enters_a_test_day_and_the_profile_draws_it(client) -> None:
    panel = client.get("/api/testday", params={"date": "2026-11-29"}).json()
    assert panel["error"] is None
    assert panel["protocol"][0]["id"] == "heart"
    assert panel["regions"] == [
        {
            "id": "example_region",
            "health": 10.0,
            "file_health": 10.0,
            "source": "file",
            "rated": None,
        }
    ]
    assert panel["rerate_drop"] == 2.0
    assert panel["weekday"] == "monday"  # what puts the tab on the phone's bar
    assert panel["days"] == []

    def post(body):
        return client.post("/api/testday", json={"date": "2026-11-29", **body})

    assert post({"sleep_h": 7.0, "fed_h": 2.5}).status_code == 200
    assert post({"results": [{"test": "jump", "value": 24}]}).status_code == 200
    assert (
        post(
            {
                "results": [
                    {"test": "bridge", "part": "left", "value": 12},
                    {"test": "bridge", "part": "right", "value": 16},
                ]
            }
        ).status_code
        == 200
    )
    body = post({"results": [{"test": "body", "part": "example_region", "value": 7}]}).json()
    (only,) = body["days"]
    assert (only["sleep_h"], only["fed_h"]) == (7.0, 2.5)
    assert len(only["results"]) == 4

    # The jump is the load zone's vertical jump too.
    health = client.get("/api/health", params={"date": "2026-11-29"}).json()
    assert health["derived"]["vert_jump_last"] == 24.0

    profile = client.get("/api/athlete", params={"date": "2026-11-29"}).json()
    found = {a["id"]: a for a in profile["capacity"]["axes"]}
    assert found["power"]["value"] == 50.0 and found["armor"]["value"] == 50.0
    assert profile["capacity"]["note"].startswith("baseline 29 Nov")
    assert {f["kind"] for f in profile["flags"]} == {"region", "asymmetry"}
    assert profile["regions"][0]["health"] == 7.0 and profile["regions"][0]["source"] == "typed"

    # Taking the jump back takes the vertical jump with it.
    post({"results": [{"test": "jump", "value": None}]})
    health = client.get("/api/health", params={"date": "2026-11-29"}).json()
    assert health["derived"]["vert_jump_last"] is None


def test_a_test_or_side_the_battery_does_not_have_is_refused(client) -> None:
    def post(result):
        return client.post("/api/testday", json={"date": "2026-11-29", "results": [result]})

    assert post({"test": "plank", "value": 60}).status_code == 409
    assert post({"test": "jump", "part": "left", "value": 24}).status_code == 409
    assert post({"test": "throw", "value": 30}).status_code == 409
    assert post({"test": "body", "part": "elbow", "value": 5}).status_code == 409
    assert post({"test": "body", "part": "example_region", "value": 11}).status_code == 409
    assert client.get("/api/testday", params={"date": "2026-11-29"}).json()["days"] == []
