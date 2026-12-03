"""Plates: a meal's numbers through its plate and modifiers (`dashboard/plates.py`),
the modifier chips a plate offers (`menu.offered_mods`), and the import file."""

from __future__ import annotations

import datetime as dt
import itertools
import json

import pytest
from pydantic import ValidationError

from dashboard import health, menu, plates, state
from dashboard.models import api
from dashboard.models import domain as d
from dashboard.models.common import ItemSource, ModKind

from .conftest import TODAY

DATE = TODAY.isoformat()
_ids = itertools.count(1)


def item(
    name, kcal=100.0, protein=10.0, carbs=10.0, fat=5.0, source="estimate", conf=0.6, grams=100.0
):
    return d.PlateItem(
        name=name,
        grams=grams,
        kcal=kcal,
        protein=protein,
        carbs=carbs,
        fat=fat,
        source=source,
        confidence=conf if source == "estimate" else None,
    )


SALAD = [
    item("spinach", 20, 2, 3, 0),
    item("chicken breast", 600, 110, 0, 14),
    item("ranch", 140, 0, 2, 15),
]
ITEMS = {
    "chicken_salad": SALAD,
    "sweet_potato": [item("sweet potato", 180, 4, 41, 0, grams=200)],
}


def mod(kind, target):
    return d.MealMod(kind=kind, target=target)


def meal(slug, days_ago=0, mods=(), hour=12):
    return d.MealLog(
        id=next(_ids),
        date=TODAY - dt.timedelta(days=days_ago),
        hour=hour,
        size="large",
        quality=4,
        preset=slug,
        mods=list(mods),
    )


# --- arithmetic ---------------------------------------------------------------


def test_a_plate_adds_up_its_items():
    got = plates.total(SALAD)
    assert (got.kcal, got.protein, got.carbs, got.fat) == (760, 112, 5, 29)
    assert not got.partial


def test_a_missing_number_makes_the_total_a_floor():
    got = plates.total([item("a"), item("b", fat=None)])
    assert got.fat == 5 and got.partial
    assert got.kcal == 200


def test_the_total_is_as_trusted_as_its_least_trusted_item():
    got = plates.total([item("a", source="typed"), item("b", source="label"), item("c", conf=0.4)])
    assert got.source is ItemSource.estimate
    assert got.confidence == 0.4
    assert (
        plates.total([item("a", source="typed"), item("b", source="label")]).source
        is ItemSource.label
    )


def test_a_variation_with_no_items_borrows_its_parents():
    got, borrowed = plates.items_for("chicken_salad.extra_chicken", ITEMS)
    assert borrowed and [i.name for i in got] == ["spinach", "chicken breast", "ranch"]
    assert plates.items_for("chicken_salad", ITEMS) == (SALAD, False)
    assert plates.items_for("burger", ITEMS) == ([], False)


def test_a_meal_is_its_plate_less_what_it_dropped_plus_what_it_added():
    got = plates.meal_macros(
        "chicken_salad",
        [mod(ModKind.drop, "ranch"), mod(ModKind.add, "sweet_potato")],
        ITEMS,
    )
    assert (got.kcal, got.carbs, got.fat) == (800, 44, 14)
    assert not got.partial


def test_an_add_on_nobody_has_numbers_for_makes_the_meal_partial():
    got = plates.meal_macros("chicken_salad", [mod(ModKind.add, "doughnut")], ITEMS)
    assert got.kcal == 760 and got.partial


def test_a_plate_with_no_items_is_partial_under_a_known_add_on_and_none_alone():
    assert plates.meal_macros("burger", [mod(ModKind.add, "sweet_potato")], ITEMS).partial
    assert plates.meal_macros("burger", [], ITEMS) is None
    assert plates.meal_macros(None, [], ITEMS) is None


def test_the_week_counts_only_meals_with_whole_numbers():
    known = meal("chicken_salad").model_copy(update={"macros": plates.total(SALAD)})
    floor = meal("chicken_salad").model_copy(
        update={"macros": plates.meal_macros("chicken_salad", [mod(ModKind.add, "x")], ITEMS)}
    )
    unknown = meal("burger")
    week = plates.intake_days([known, floor, unknown], TODAY)
    assert len(week) == 7 and week[-1].date == TODAY
    assert (week[-1].meals, week[-1].counted, week[-1].kcal) == (3, 1, 760)


def test_the_energy_balance_takes_a_known_plate_over_its_size_bucket():
    known = meal("chicken_salad").model_copy(update={"macros": plates.total(SALAD)})
    floor = meal("chicken_salad").model_copy(
        update={"macros": plates.meal_macros("chicken_salad", [mod(ModKind.add, "x")], ITEMS)}
    )
    day = health.daily_intake([known, floor], TODAY)
    assert day[TODAY] == 760 + health.MEAL_KCAL["large"]


# --- the chips a plate offers -----------------------------------------------------


def offered(meals, given=(), slug="chicken_salad", kept=None):
    names = [
        ("chicken_salad", "chicken salad", None),
        ("sweet_potato", "sweet potato", None),
        ("doughnut", "doughnut", None),
    ]
    got = menu.meal_menu(names, meals, TODAY, kept=kept, items=ITEMS, given_mods=given)
    return {n.slug: n for n in got}[slug].mods


def test_a_modifier_used_lately_is_a_chip_and_the_commonest_leads():
    meals = [
        meal("chicken_salad", 3, [mod(ModKind.drop, "ranch")]),
        meal("chicken_salad", 2, [mod(ModKind.drop, "ranch"), mod(ModKind.add, "sweet_potato")]),
        meal("chicken_salad", 1, [mod(ModKind.drop, "ranch")]),
    ]
    got = offered(meals)
    assert [(m.label, m.uses) for m in got] == [("no ranch", 3), ("+ sweet potato", 1)]


def test_thirty_kept_days_unused_and_the_chip_goes():
    meals = [meal("chicken_salad", 31, [mod(ModKind.add, "doughnut")]), meal("chicken_salad", 0)]
    assert offered(meals) == []
    # A month off the log is not a month of not using it.
    kept = [TODAY - dt.timedelta(days=31), TODAY]
    assert [m.label for m in offered(meals, kept=kept)] == ["+ doughnut"]


def test_a_listed_modifier_is_a_chip_before_it_is_ever_used():
    given = [("chicken_salad", ModKind.add, "doughnut", TODAY - dt.timedelta(days=5))]
    assert [(m.label, m.uses) for m in offered([meal("chicken_salad")], given)] == [
        ("+ doughnut", 0)
    ]
    stale = [("chicken_salad", ModKind.add, "doughnut", TODAY - dt.timedelta(days=40))]
    assert offered([meal("chicken_salad")], stale) == []


def test_a_variation_offers_what_its_family_uses():
    meals = [
        meal("chicken_salad", 1, [mod(ModKind.drop, "ranch")]),
        meal("chicken_salad.extra_chicken"),
    ]
    assert [m.label for m in offered(meals, slug="chicken_salad.extra_chicken")] == ["no ranch"]


def test_dropping_an_item_the_plate_no_longer_has_is_not_offered():
    meals = [meal("chicken_salad", 1, [mod(ModKind.drop, "croutons")])]
    assert offered(meals) == []


def test_the_menu_carries_the_plate_and_its_numbers():
    got = {
        n.slug: n
        for n in menu.meal_menu(
            [("chicken_salad", "chicken salad", None)],
            [meal("chicken_salad.extra_chicken")],
            TODAY,
            items=ITEMS,
        )
    }
    assert got["chicken_salad"].macros.kcal == 760
    assert got["chicken_salad.extra_chicken"].borrowed
    assert len(got["chicken_salad.extra_chicken"].items) == 3


# --- the request ------------------------------------------------------------------


def test_an_add_on_is_held_to_the_slug_pattern_and_a_drop_to_an_item_name():
    api.MealModRequest(kind="drop", target="queso fresco")
    api.MealModRequest(kind="add", target="sweet_potato", label="sweet potato")
    with pytest.raises(ValidationError):
        api.MealModRequest(kind="add", target="Sweet Potato")


def test_a_repeated_modifier_collapses():
    body = api.MealRequest(
        date=TODAY,
        hour=12,
        size="large",
        quality=4,
        preset="chicken_salad",
        mods=[{"kind": "drop", "target": "ranch"}, {"kind": "drop", "target": "ranch"}],
    )
    assert len(body.mods) == 1


# --- the repository and the routes ---------------------------------------------------


def test_correcting_a_plate_corrects_every_meal_of_it(repo):
    """His choice: history follows the plate."""
    repo.set_plate("chicken_salad", "chicken salad", SALAD)
    old = repo.add_meal(TODAY - dt.timedelta(days=9), 12, "large", 4, preset="chicken_salad")
    assert old.macros.kcal == 760
    repo.write_plate_item(
        api.PlateItemRequest(
            date=TODAY,
            plate="chicken_salad",
            name="chicken breast",
            grams=510,
            kcal=840,
            protein=158,
            carbs=0,
            fat=18,
        )
    )
    again = repo.meals_on(TODAY - dt.timedelta(days=9))[0]
    assert again.macros.kcal == 1000 and again.macros.protein == 160


def test_renaming_an_item_keeps_a_meal_that_dropped_it_dropping_it(repo):
    repo.set_plate("chicken_salad", "chicken salad", SALAD)
    repo.add_meal(
        TODAY,
        12,
        "large",
        4,
        preset="chicken_salad",
        mods=[api.MealModRequest(kind="drop", target="ranch")],
    )
    repo.write_plate_item(
        api.PlateItemRequest(
            date=TODAY,
            plate="chicken_salad",
            name="ranch dressing",
            was="ranch",
            kcal=140,
        )
    )
    got = repo.meals_on(TODAY)[0]
    assert got.mods == [d.MealMod(kind="drop", target="ranch dressing")]
    assert got.macros.kcal == 620
    names = [i.name for i in repo.plate_items()["chicken_salad"]]
    assert names == ["spinach", "chicken breast", "ranch dressing"], "keeps its place"


def test_an_estimate_never_writes_over_items_he_has(repo):
    repo.set_plate("chicken_salad", "chicken salad", SALAD)
    assert not repo.set_plate("chicken_salad", None, [item("lettuce")])
    assert repo.set_plate("chicken_salad", None, [item("lettuce")], replace=True)
    assert [i.name for i in repo.plate_items()["chicken_salad"]] == ["lettuce"]


def test_a_meal_with_modifiers_through_the_route(client):
    panel = client.post(
        "/api/meal",
        json={
            "date": DATE,
            "hour": 12,
            "size": "large",
            "quality": 4,
            "preset": "chicken_salad",
            "label": "chicken salad",
            "mods": [
                {"kind": "add", "target": "doughnut", "label": "a doughnut"},
                {"kind": "drop", "target": "ranch"},
            ],
        },
    ).json()
    row = panel["meals_today"][0]
    assert {(m["kind"], m["target"]) for m in row["mods"]} == {
        ("add", "doughnut"),
        ("drop", "ranch"),
    }
    assert row["macros"] is None, "no plate has numbers yet"
    by = {n["slug"]: n for n in panel["meal_menu"]}
    assert by["doughnut"]["label"] == "a doughnut", "the add-on joined the menu with its words"
    assert len(panel["intake_week"]) == 7


def test_typing_an_item_from_the_phone(client):
    client.post(
        "/api/meal",
        json={
            "date": DATE,
            "hour": 12,
            "size": "large",
            "quality": 4,
            "preset": "uncrustable",
        },
    )
    panel = client.post(
        "/api/plate/item",
        json={
            "date": DATE,
            "plate": "uncrustable",
            "name": "uncrustable",
            "grams": 59,
            "kcal": 210,
            "protein": 6,
            "carbs": 26,
            "fat": 9,
        },
    ).json()
    row = panel["meals_today"][0]
    assert row["macros"]["kcal"] == 210 and row["macros"]["source"] == "typed"
    panel = client.post(
        "/api/plate/item/delete",
        json={
            "date": DATE,
            "plate": "uncrustable",
            "name": "uncrustable",
        },
    ).json()
    assert panel["meals_today"][0]["macros"] is None
    assert (
        client.post(
            "/api/plate/item/delete",
            json={
                "date": DATE,
                "plate": "uncrustable",
                "name": "uncrustable",
            },
        ).status_code
        == 404
    )


# --- the import file ----------------------------------------------------------------


def _file(**plate):
    return {
        "plates": [
            {
                "slug": "chicken_salad",
                "label": "chicken salad",
                "items": [i.model_dump() for i in SALAD],
                **plate,
            }
        ]
    }


def test_a_waiting_file_is_taken_in_on_the_next_read(client, settings):
    folder = settings.path("batches")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plates-doc.json").write_text(
        json.dumps(
            _file(
                mods=[{"kind": "add", "target": "sweet_potato", "label": "sweet potato"}],
            )
        )
    )
    panel = client.get("/api/health", params={"date": DATE}).json()
    salad = {n["slug"]: n for n in panel["meal_menu"]}["chicken_salad"]
    assert salad["macros"]["kcal"] == 760
    assert [m["label"] for m in salad["mods"]] == ["+ sweet potato"]
    assert (folder / "plates-doc.json.done").exists()
    assert not plates.waiting(folder)


def test_a_file_that_does_not_parse_is_set_aside_not_retried(settings, repo):
    folder = settings.path("batches")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plates-bad.json").write_text('{"plates": [{"slug": "Bad Slug"}]}')
    assert plates.absorb(folder, repo, TODAY) == ["plates-bad.json: refused"]
    assert (folder / "plates-bad.json.bad").exists()
    assert plates.absorb(folder, repo, TODAY) == []


def test_the_checks_a_model_can_fail_without_the_schema_noticing():
    file = plates.PlateFile.model_validate(_file(mods=[{"kind": "drop", "target": "croutons"}]))
    assert plates.problems(file) == [
        "chicken_salad: drops 'croutons', which is not one of its items"
    ]
    with pytest.raises(ValidationError):
        plates.PlateFile.model_validate(
            _file(items=[item("a").model_dump(), item("a").model_dump()])
        )


def test_the_panel_of_a_day_with_plates(settings, repo):
    repo.set_plate("chicken_salad", "chicken salad", SALAD)
    repo.add_meal(TODAY, 12, "large", 4, preset="chicken_salad")
    week = state.health_panel(settings, repo, TODAY).intake_week
    assert (week[-1].counted, week[-1].kcal) == (1, 760)


def test_correcting_a_borrowed_item_makes_the_variation_its_own(repo):
    repo.set_plate("chicken_salad", "chicken salad", SALAD)
    repo.write_plate_item(
        api.PlateItemRequest(
            date=TODAY,
            plate="chicken_salad.extra_chicken",
            name="chicken breast",
            grams=800,
            kcal=1300,
            protein=240,
            carbs=0,
            fat=28,
        )
    )
    items = repo.plate_items()
    assert [i.kcal for i in items["chicken_salad"]] == [20, 600, 140], "the parent is untouched"
    assert [i.kcal for i in items["chicken_salad.extra_chicken"]] == [20, 1300, 140]
    repo.delete_plate_item("chicken_salad.no_dressing", "ranch")
    assert [i.name for i in repo.plate_items()["chicken_salad.no_dressing"]] == [
        "spinach",
        "chicken breast",
    ]
