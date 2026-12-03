"""The dining hall's menu (`dashboard/dining.py`): parsed, cached, matched to a
plate, named in a meal nudge, handed to the photo batch. No test reaches the
network: the feed is a stub and `[dining]` is off unless a test turns it on."""

from __future__ import annotations

import datetime as dt
import json

from dashboard import dining, feel, photos
from dashboard.config import MealPing
from dashboard.models import domain as d

DAY = dt.date(2026, 11, 25)


def row(name, kcal, protein=None, station=None, amount="4", unit="z"):
    if station:
        return {"is_station_header": True, "is_section_title": True, "text": station}
    return {
        "food": {
            "name": name,
            "rounded_nutrition_info": {
                "calories": kcal,
                "g_protein": protein,
                "g_carbs": 1.0,
                "g_fat": 2.0,
            },
            "serving_size_info": {"serving_size_amount": amount, "serving_size_unit": unit},
        }
    }


def week(*items, date=DAY):
    return {
        "days": [
            {"date": date.isoformat(), "menu_items": list(items)},
            {"date": (date + dt.timedelta(days=1)).isoformat(), "menu_items": []},
        ]
    }


LUNCH = week(
    row(None, None, station="Global Compass"),
    row("General Tso's Chicken", 470.0, 25.0),
    row("Steamed Basmati Rice", 180.0, 3.0),
    row(None, None, station="Crust & Co"),
    row("Cheese Pizza", 2473.0, 116.0, amount="1", unit="pizza"),
    {"food": None},
)


def plate(*items):
    return [
        d.PlateItem(name=name, kcal=kcal, protein=protein, source="estimate", confidence=0.5)
        for name, kcal, protein in items
    ]


TSO = plate(("General Tso's chicken", 470.0, 25.0), ("white rice", 260.0, 5.0))
SALAD = plate(("spinach", 20.0, 2.0), ("chicken breast", 690.0, 130.0))


# --- the feed -----------------------------------------------------------------------


def test_a_week_parses_by_station_and_drops_trays_and_empty_rows():
    got = dining.parse_week(LUNCH)
    assert list(got) == [DAY]
    assert [(i.station, i.name) for i in got[DAY]] == [
        ("Global Compass", "General Tso's Chicken"),
        ("Global Compass", "Steamed Basmati Rice"),
    ]
    assert got[DAY][0].serving == "4 oz" and got[DAY][0].protein == 25.0


def test_refresh_writes_a_day_per_file_and_a_failed_period_is_only_missing(settings, tmp_path):
    def get(url):
        if "/lunch/" in url:
            return json.dumps(LUNCH)
        raise OSError("feed down")

    wrote = dining.refresh(settings, tmp_path, DAY, get=get)
    assert wrote == 1
    day = dining.load(tmp_path, DAY)
    assert list(day.periods) == ["lunch"] and day.hall == settings.dining.hall
    assert dining.fresh(tmp_path, DAY, 1) and not dining.fresh(tmp_path, DAY + dt.timedelta(1), 1)


def test_nothing_starts_while_dining_is_off(settings, tmp_path):
    assert not dining.refresh_in_background(settings, tmp_path, DAY)


# --- a plate on the menu ---------------------------------------------------------------


def cached(slot_items):
    return dining.Day(
        date=DAY, hall="north-dining-hall", fetched=dt.datetime(2026, 11, 25, 9), periods=slot_items
    )


def test_the_main_item_is_the_protein_and_its_words_must_all_be_on_the_menu():
    assert dining.main_item(SALAD).name == "chicken breast"
    day = cached({"lunch": dining.parse_week(LUNCH)[DAY]})
    assert dining.plate_on(day, "lunch", [("salad", SALAD), ("tso", TSO)])[0] == "tso"
    assert dining.plate_on(day, "dinner", [("tso", TSO)]) is None
    assert dining.plate_on(None, "lunch", [("tso", TSO)]) is None


def test_a_one_word_name_or_a_different_dish_does_not_match():
    offered = [
        ("lunch", dining.Item(station="Global Compass", name="Drunken Noodles with Chicken")),
        ("lunch", dining.Item(station="Domer Diner", name="Garden Herb Grilled Chicken")),
    ]
    assert dining.on_menu("chicken", offered) is None
    assert dining.on_menu("garden herb chicken", offered).station == "Domer Diner"
    assert dining.on_menu("grilled chicken", offered) is None  # two words over


def test_brunch_answers_breakfast_and_lunch():
    day = cached({"brunch": dining.parse_week(LUNCH)[DAY]})
    assert dining.plate_on(day, "lunch", [("tso", TSO)]) is not None
    assert dining.plate_on(day, "dinner", [("tso", TSO)]) is None


# --- the nudge ------------------------------------------------------------------------


def test_a_named_nudge_says_where_and_opens_on_the_plate():
    item = dining.parse_week(LUNCH)[DAY][0]
    nudge = MealPing(name="lunch", since="11:00", at="14:30")
    plain = feel.meal_message(nudge, DAY, 1)
    named = feel.meal_message(nudge, DAY, 1, ("tso", "tso’s chicken", item))
    assert plain["url"] == "./?eat=lunch"
    assert named["body"] == "General Tso's Chicken at Global Compass today — your tso’s chicken?"
    assert named["url"] == "./?eat=lunch&plate=tso" and named["tag"] == plain["tag"]


def test_the_nudge_finds_his_usual_plate_when_it_is_on(settings, repo, tmp_path):
    on = settings.model_copy(
        update={
            "dining": settings.dining.model_copy(update={"enabled": True}),
        }
    )
    folder = on.path("dining")
    folder.mkdir(parents=True)
    dining.path_for(folder, DAY).write_text(
        cached({"lunch": dining.parse_week(LUNCH)[DAY]}).model_dump_json(), encoding="utf-8"
    )
    repo.set_plate("tso", "tso’s chicken", TSO)
    repo.set_plate("salad", "chicken salad", SALAD)
    for days in (1, 2, 8):
        repo.add_meal(DAY - dt.timedelta(days=days), 13, "large", 5, preset="salad")
    repo.add_meal(DAY - dt.timedelta(days=7), 13, "medium", 3, preset="tso")
    slot = [n.name for n in on.feel.meals].index("lunch")
    slug, label, item = feel.dining_plate(on, repo, DAY, slot)
    # The salad is likelier, but its chicken is not on the menu by that name.
    assert (slug, label, item.station) == ("tso", "tso’s chicken", "Global Compass")
    assert feel.dining_plate(settings, repo, DAY, slot) is None  # off


# --- the photo batch -------------------------------------------------------------------


def test_a_waiting_photo_carries_its_meals_menu(settings, repo):
    on = settings.model_copy(
        update={
            "dining": settings.dining.model_copy(update={"enabled": True}),
        }
    )
    folder = on.path("dining")
    folder.mkdir(parents=True)
    dining.path_for(folder, DAY).write_text(
        cached({"lunch": dining.parse_week(LUNCH)[DAY], "dinner": []}).model_dump_json(),
        encoding="utf-8",
    )
    repo.add_photo_meal(DAY, 13, 5, "2026-11-25-abcd1234.jpg", None)
    got = photos.context(on, repo, DAY)
    menu = got["waiting"][0]["menu"]
    assert list(menu["periods"]) == ["lunch"]
    first = menu["periods"]["lunch"]["Global Compass"][0]
    assert first.startswith("General Tso's Chicken (4 oz): 470 kcal")
    assert photos.context(settings, repo, DAY)["waiting"][0]["menu"] is None
