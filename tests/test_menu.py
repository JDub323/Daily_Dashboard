"""The meal menu's rules (`dashboard/menu.py`): earn, fade, learn, hold still."""

from __future__ import annotations

import datetime as dt
import itertools

from dashboard import menu
from dashboard.models import domain as d

TODAY = dt.date(2026, 10, 14)  # a Wednesday
_ids = itertools.count(1)


def meal(slug, days_ago=0, hour=12, size="large", quality=5, flags=()):
    return d.MealLog(
        id=next(_ids),
        date=TODAY - dt.timedelta(days=days_ago),
        hour=hour,
        size=size,
        quality=quality,
        preset=slug,
        flags=list(flags),
    )


def menu_of(meals, names=(), today=TODAY, kept=None, drinks=()):
    ordered = sorted(meals, key=lambda m: (m.date, m.hour, m.id))
    return {
        n.slug: n for n in menu.meal_menu(names, ordered, today, kept=kept, drinks=list(drinks))
    }


# --- earning a place ----------------------------------------------------------


def test_two_meals_inside_three_weeks_earn_a_place():
    got = menu_of([meal("sushi", 20), meal("sushi", 0)])
    assert got["sushi"].live


def test_two_meals_spread_wider_than_three_weeks_do_not():
    got = menu_of([meal("sushi", 42), meal("sushi", 21), meal("sushi", 0)])
    assert not got["sushi"].live


def test_a_one_off_exists_but_is_not_drawn():
    got = menu_of([meal("sushi")])
    assert got["sushi"].count == 1 and not got["sushi"].live


# --- losing it ------------------------------------------------------------------


def test_thirty_days_uneaten_hides_an_earned_name():
    three = [meal("sushi", 40), meal("sushi", 39), meal("sushi", 38)]
    assert not menu_of(three)["sushi"].live
    assert menu_of(three, today=TODAY - dt.timedelta(days=9))["sushi"].live


def test_one_meal_brings_an_earned_name_straight_back():
    """Earned is for good; only *recent* is lost."""
    got = menu_of([meal("sushi", 90), meal("sushi", 89), meal("sushi", 88), meal("sushi", 0)])
    assert got["sushi"].live


def test_a_given_name_gets_thirty_days_and_then_the_same_terms():
    given = [("apple", "apple", TODAY - dt.timedelta(days=29))]
    assert menu_of([], given)["apple"].live
    given = [("apple", "apple", TODAY - dt.timedelta(days=30))]
    assert not menu_of([], given)["apple"].live
    assert menu_of([meal("apple", 0)], given)["apple"].live


def test_a_meal_after_today_does_not_count():
    """The browser's today is the only today: a row filed tomorrow (the clock
    was wrong) must not keep a name alive or teach it anything."""
    got = menu_of([meal("sushi", -1)], [("sushi", "sushi", None)])
    assert got["sushi"].count == 0


# --- what a name fills in ----------------------------------------------------------


def test_fills_are_the_answers_given_most_often():
    got = menu_of(
        [
            meal("eggs", 3, size="medium", quality=4),
            meal("eggs", 2, size="medium", quality=3),
            meal("eggs", 1, size="large", quality=4),
        ]
    )
    fills = got["eggs"].fills
    assert (fills.size, fills.quality) == ("medium", 4)


def test_a_tie_goes_to_the_plate_as_it_is_now():
    got = menu_of([meal("eggs", 2, quality=3), meal("eggs", 1, quality=4)])
    assert got["eggs"].fills.quality == 4


def test_a_flag_is_filled_when_it_was_on_more_than_half_the_time():
    got = menu_of(
        [
            meal("shake", 3, flags=["protein", "snack"]),
            meal("shake", 2, flags=["protein"]),
            meal("shake", 1, flags=["protein", "snack"]),
        ]
    )
    assert got["shake"].fills.flags == ["protein", "snack"]
    got = menu_of(
        [
            meal("shake", 3, flags=["protein"]),
            meal("shake", 2, flags=["protein"]),
            meal("shake", 1, flags=["protein", "snack"]),
        ]
    )
    assert got["shake"].fills.flags == ["protein"]


def test_only_the_last_ten_meals_teach():
    old = [meal("eggs", 30 - i, quality=2) for i in range(10)]
    new = [meal("eggs", 10 - i, quality=5) for i in range(10)]
    assert menu_of(old + new)["eggs"].fills.quality == 5


def test_a_variation_with_no_meals_borrows_its_parents_fills():
    got = menu_of(
        [meal("chicken_rice", 1, size="large", quality=5, flags=["protein"])],
        [("chicken_rice.salsa", "salsa", None)],
    )
    assert got["chicken_rice.salsa"].fills == got["chicken_rice"].fills
    assert got["chicken_rice.salsa"].parent == "chicken_rice"


def test_a_name_never_eaten_fills_nothing():
    assert menu_of([], [("apple", "apple", TODAY)])["apple"].fills is None


# --- order ------------------------------------------------------------------------


def test_rank_is_by_how_often_then_by_name():
    got = menu_of(
        [meal("eggs", 5), meal("eggs", 6), meal("shake", 5)],
        [("apple", "apple", TODAY), ("banana", "banana", TODAY)],
    )
    assert [s for s, _ in sorted(((s, n.rank) for s, n in got.items()), key=lambda p: p[1])] == [
        "eggs",
        "shake",
        "apple",
        "banana",
    ]


def test_a_base_meal_counts_its_variations():
    got = menu_of(
        [
            meal("chicken_rice.salsa", 5),
            meal("chicken_rice.salsa", 6),
            meal("eggs", 5),
        ]
    )
    assert got["chicken_rice"].rank < got["eggs"].rank


def test_the_order_holds_still_until_sunday():
    """Wednesday's meals do not move Wednesday's menu -- the anchor is the
    Sunday before, so a thumb that learned the order on Monday keeps it."""
    assert menu.rank_anchor(TODAY) == dt.date(2026, 10, 11)
    assert menu.rank_anchor(dt.date(2026, 10, 11)) == dt.date(2026, 10, 11)
    got = menu_of([meal("eggs", 10), meal("shake", 0), meal("shake", 1)])
    assert got["eggs"].rank < got["shake"].rank


def test_variations_are_ranked_among_their_siblings_only():
    got = menu_of([meal("eggs", 5), meal("chicken_rice.salsa", 5)])
    assert got["chicken_rice.salsa"].rank == 0


# --- when it is eaten ---------------------------------------------------------------


def test_hours_count_the_last_thirty_days():
    got = menu_of([meal("eggs", 1, hour=9), meal("eggs", 2, hour=9), meal("eggs", 40, hour=9)])
    assert got["eggs"].hours[9] == 2
    assert sum(got["eggs"].hours) == 2


# --- days the log was kept ------------------------------------------------------------


def days_ago(*ago):
    return [TODAY - dt.timedelta(days=n) for n in ago]


def test_a_month_off_the_log_does_not_fade_the_menu():
    """2026-10-26: a month with no meals logged had hidden every name by the
    first morning back. Only days the log was kept count."""
    eaten = [meal("sushi", 40), meal("sushi", 38)]
    every_day = [*range(41)]
    assert not menu_of(eaten, kept=days_ago(*every_day))["sushi"].live
    assert menu_of(eaten, kept=days_ago(40, 39, 38))["sushi"].live


def test_thirty_kept_days_still_fade_it():
    eaten = [meal("sushi", 70), meal("sushi", 69)]
    # Today is always a kept day, so 29 before it make thirty.
    assert not menu_of(eaten, kept=days_ago(70, 69, *range(29, 0, -1)))["sushi"].live
    assert menu_of(eaten, kept=days_ago(70, 69, *range(28, 0, -1)))["sushi"].live


def test_earning_counts_kept_days_too():
    eaten = [meal("sushi", 60), meal("sushi", 0)]
    assert menu_of(eaten, kept=days_ago(60, 30, 0))["sushi"].live
    assert not menu_of(eaten, kept=days_ago(60, *range(21, -1, -1)))["sushi"].live


def test_hours_count_the_last_thirty_kept_days():
    got = menu_of([meal("eggs", 40, hour=9)], kept=days_ago(40))
    assert got["eggs"].hours[9] == 1


def test_a_base_meal_earns_with_its_variations():
    got = menu_of([meal("chicken_rice", 5), meal("chicken_rice.salsa", 0)])
    assert got["chicken_rice"].live
    assert not got["chicken_rice.salsa"].live


# --- what it is drunk with -------------------------------------------------------------


def drink(days_ago=0, hour=12, minute=None, name=None, tags=(), amount=1.0):
    return d.DrinkLog(
        id=next(_ids),
        date=TODAY - dt.timedelta(days=days_ago),
        hour=hour,
        minute=minute,
        name=name,
        tags=list(tags),
        amount=amount,
    )


MILK = dict(name="whole_milk", tags=["milk"], amount=1.0)


def test_a_drink_had_with_most_of_its_meals_is_usual():
    meals = [meal("tso", 3, hour=19), meal("tso", 2, hour=19), meal("tso", 1, hour=19)]
    drinks = [drink(3, hour=19, **MILK), drink(1, hour=19, minute=30, **MILK), drink(2, hour=8)]
    got = menu_of(meals, drinks=drinks)["tso"].drinks
    assert [(one.name, one.tags, one.amount) for one in got] == [("whole_milk", ["milk"], 1.0)]


def test_a_drink_more_than_an_hour_off_is_not_with_the_meal():
    got = menu_of([meal("tso", 1, hour=19)], drinks=[drink(1, hour=20, minute=1, **MILK)])
    assert got["tso"].drinks == []


def test_at_most_two_usual_drinks_the_commonest_first():
    meals = [meal("tso", 2, hour=19), meal("tso", 1, hour=19)]
    drinks = [
        drink(2, hour=19, **MILK),
        drink(1, hour=19, **MILK),
        drink(1, hour=19, amount=1.5),
        drink(1, hour=18, name="gatorade", tags=["sugar", "electrolyte"], amount=3.0),
    ]
    got = menu_of(meals, drinks=drinks)["tso"].drinks
    assert [(one.name, one.amount) for one in got] == [("whole_milk", 1.0), (None, 1.5)]


def test_a_variation_never_eaten_borrows_its_parents_drinks():
    got = menu_of(
        [meal("tso", 1, hour=19)],
        [("tso.garden_herb", "garden herb", None)],
        drinks=[drink(1, hour=19, **MILK)],
    )
    assert got["tso.garden_herb"].drinks == got["tso"].drinks != []
