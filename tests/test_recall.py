"""Yesterday's empty meal slots, answered on the check-in (`dashboard/recall.py`,
migration 47, POST /api/meal/recall)."""

from __future__ import annotations

import datetime as dt
import itertools

from dashboard import health, recall
from dashboard.config import MealPing
from dashboard.models import domain as d
from dashboard.models.common import GapAnswer

DAY = dt.date(2026, 11, 24)  # a Tuesday: the day being asked about
NUDGES = [
    MealPing(name="breakfast", since="05:00", at="10:30"),
    MealPing(name="lunch", since="11:00", at="14:30"),
    MealPing(name="dinner", since="16:30", at="20:30"),
]
_ids = itertools.count(1)


def meal(slug, date=DAY, hour=12, minute=None, flags=(), recalled=False, size="medium", quality=4):
    return d.MealLog(
        id=next(_ids),
        date=date,
        hour=hour,
        minute=minute,
        size=size,
        quality=quality,
        preset=slug,
        flags=list(flags),
        recalled=recalled,
    )


def ago(days):
    return DAY - dt.timedelta(days=days)


# --- which slots are open -------------------------------------------------------


def test_every_empty_slot_is_open_in_order():
    gaps = recall.open_gaps(DAY, [meal("eggs", hour=9)], NUDGES, {}, {})
    assert [gap.slot for gap in gaps] == ["lunch", "dinner"]


def test_a_snack_fills_nothing_and_an_answer_closes_a_slot():
    history = [meal("candy", hour=13, flags=["snack"])]
    gaps = recall.open_gaps(DAY, history, NUDGES, {"dinner": GapAnswer.skipped}, {})
    assert [gap.slot for gap in gaps] == ["breakfast", "lunch"]


def test_a_remembered_hour_is_read_at_its_half():
    # 16:30 is dinner's: the 4pm meal remembered as an hour is dinner, not lunch.
    gaps = recall.open_gaps(DAY, [meal("xx", hour=16)], NUDGES, {}, {})
    assert [gap.slot for gap in gaps] == ["breakfast", "lunch"]


# --- what is offered ------------------------------------------------------------


def test_choices_lean_to_the_weekday_and_break_ties_on_the_latest():
    history = [
        meal("salad", ago(7), hour=13),  # a Tuesday: counts twice
        meal("tso", ago(2), hour=13),
        meal("tso", ago(3), hour=13),
        meal("chicken_sp", ago(1), hour=13),
        meal("eggs", ago(1), hour=9),  # breakfast's, not lunch's
    ]
    slots = recall.spans(NUDGES)
    got = recall.choices(history, slots, "lunch", DAY, {"tso": "tso’s chicken"})
    assert [c.slug for c in got] == ["tso", "salad", "chicken_sp"]
    assert got[0].label == "tso’s chicken"


def test_a_variation_is_named_with_its_parent():
    slots = recall.spans(NUDGES)
    got = recall.choices(
        [meal("tso.no_sp", ago(1), hour=19)],
        slots,
        "dinner",
        DAY,
        {"tso": "tso’s chicken", "tso.no_sp": "no sp"},
    )
    assert got[0].label == "tso’s chicken · no sp"


def test_at_most_three_choices_and_none_from_the_day_itself():
    history = [meal(f"p{i}", ago(i + 1), hour=13) for i in range(5)] + [meal("today", DAY, hour=13)]
    got = recall.choices(history, recall.spans(NUDGES), "lunch", DAY, {})
    assert len(got) == 3 and "today" not in {c.slug for c in got}


def test_the_usual_hour_ignores_recalled_meals():
    history = [meal("eggs", ago(7 * k), hour=8, minute=0) for k in range(1, 3)]
    assert recall.usual_hour(history, NUDGES, 0, DAY) == 8
    # A pile of recalled breakfasts at 10 must not drag the guess to them.
    history += [meal("eggs", ago(7 * k), hour=10, recalled=True) for k in range(3, 9)]
    assert recall.usual_hour(history, NUDGES, 0, DAY) == 8


def test_an_ate_takes_the_plates_learned_fills_or_a_plain_plate():
    named = [meal("salad", ago(i), size="large", quality=5, flags=["protein"]) for i in (1, 2)]
    assert recall.meal_for("salad", named) == {
        "preset": "salad",
        "size": "large",
        "quality": 5,
        "flags": ["protein"],
    }
    assert recall.meal_for("salad.extra", named)["size"] == "large"  # borrows its parent's
    assert recall.meal_for("new", named) == {
        "preset": "new",
        "size": "medium",
        "quality": 3,
        "flags": [],
    }


# --- the energy balance -----------------------------------------------------------


def test_unknown_takes_a_day_out_and_skipped_counts_as_answered():
    meals = [meal("eggs", DAY, hour=9)]
    assert health.daily_intake(meals, DAY, days=1) == {}
    skipped = {DAY: {"lunch": GapAnswer.skipped}}
    assert DAY in health.daily_intake(meals, DAY, days=1, gaps=skipped)
    two = [*meals, meal("salad", DAY, hour=13)]
    unknown = {DAY: {"dinner": GapAnswer.unknown}}
    assert health.daily_intake(two, DAY, days=1, gaps=unknown) == {}


def test_a_skipped_slot_counts_toward_meals_logged():
    meals = [meal("eggs", DAY, hour=9)]
    plain = health.fuel_score(meals, None, DAY)
    answered = health.fuel_score(meals, None, DAY, {DAY: {"lunch": GapAnswer.skipped}})

    def said(zone):
        return {i.key: i.reading for i in zone.inputs}["meals"]

    assert said(plain).startswith("1 of") and said(answered).startswith("2 of")


# --- the store and the route -------------------------------------------------------


def test_answering_again_replaces_and_a_resend_changes_nothing(repo):
    ate = {"preset": "salad", "hour": 13, "size": "large", "quality": 5, "flags": []}
    repo.answer_gap(DAY, "lunch", GapAnswer.ate, ate)
    repo.answer_gap(DAY, "lunch", GapAnswer.ate, ate)
    meals = repo.meals_on(DAY)
    assert len(meals) == 1 and meals[0].recalled
    repo.answer_gap(DAY, "lunch", GapAnswer.skipped)
    assert repo.meals_on(DAY) == []
    assert repo.meal_gaps(DAY, DAY) == {DAY: {"lunch": GapAnswer.skipped}}


def test_deleting_the_meal_reopens_the_slot(repo):
    repo.answer_gap(
        DAY,
        "dinner",
        GapAnswer.ate,
        {"preset": "tso", "hour": 19, "size": "medium", "quality": 3, "flags": []},
    )
    repo.delete_meal(repo.meals_on(DAY)[0].id)
    assert repo.meal_gaps(DAY, DAY) == {}


def test_the_route_logs_yesterdays_plate_and_drops_its_row(client):
    today = DAY + dt.timedelta(days=1)
    client.post(
        "/api/meal",
        json={"date": DAY.isoformat(), "hour": 9, "size": "small", "quality": 5, "preset": "eggs"},
    )
    before = client.get("/api/health", params={"date": today.isoformat()}).json()
    assert [gap["slot"] for gap in before["yesterday"]] == ["lunch", "dinner"]

    panel = client.post(
        "/api/meal/recall",
        json={
            "date": DAY.isoformat(),
            "slot": "lunch",
            "answer": "ate",
            "preset": "eggs",
        },
    ).json()
    assert [gap["slot"] for gap in panel["yesterday"]] == ["dinner"]
    # Logged at the hour the row said it usually is.
    said = next(gap["hour"] for gap in before["yesterday"] if gap["slot"] == "lunch")
    logged = client.get("/api/health", params={"date": DAY.isoformat()}).json()["meals_today"]
    assert [m["hour"] for m in logged if m["recalled"]] == [said]
    panel = client.post(
        "/api/meal/recall",
        json={
            "date": DAY.isoformat(),
            "slot": "dinner",
            "answer": "unknown",
        },
    ).json()
    assert panel["yesterday"] == []


def test_the_route_refuses_an_ate_without_a_plate_and_a_slot_it_does_not_know(client):
    body = {"date": DAY.isoformat(), "slot": "lunch", "answer": "ate"}
    assert client.post("/api/meal/recall", json=body).status_code == 422
    body = {"date": DAY.isoformat(), "slot": "brunch", "answer": "skipped"}
    assert client.post("/api/meal/recall", json=body).status_code == 404
