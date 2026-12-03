"""A photo of a usual plate refines its portions, and the 2026-11-25 audit's
bugs: a "no X" variation borrowing X, a photo estimated twice across a laptop
sleep, and a push lost to a network that was not up yet."""

from __future__ import annotations

import datetime as dt
import json

from dashboard import feel, photos, plates
from dashboard.config import MealPing
from dashboard.models import domain as d

DAY = dt.date(2026, 11, 25)


def item(name, kcal, protein, source="estimate", confidence=0.5):
    return d.PlateItem(
        name=name,
        kcal=kcal,
        protein=protein,
        source=source,
        confidence=confidence if source == "estimate" else None,
    )


def names(repo, slug):
    return {i.name: i for i in repo.plate_items()[slug]}


# --- refine ---------------------------------------------------------------------------


def test_a_photo_refines_estimates_and_never_what_he_typed(repo):
    repo.set_plate(
        "salad",
        "chicken salad",
        [
            item("chicken breast", 690, 130, confidence=0.5),
            item("ranch", 130, 0, source="typed"),
            item("spinach", 20, 2, confidence=0.7),
        ],
    )
    file = plates.PlateFile(
        plates=[
            plates.PlateEntry(
                slug="salad",
                refine=True,
                items=[
                    item("chicken breast", 448, 84, confidence=0.7),  # 4 tenders, menu numbers
                    item("ranch", 260, 0, confidence=0.8),  # typed: left alone
                    item("spinach", 10, 1, confidence=0.4),  # less sure than what is there
                    item("feta", 71, 4, confidence=0.6),  # new
                ],
            )
        ]
    )
    assert plates.apply(repo, file, DAY) == 1
    got = names(repo, "salad")
    assert got["chicken breast"].kcal == 448 and got["chicken breast"].confidence == 0.7
    assert got["ranch"].kcal == 130 and got["ranch"].source == "typed"
    assert got["spinach"].kcal == 20
    assert got["feta"].kcal == 71


def test_refining_a_borrowing_variation_leaves_the_parent(repo):
    repo.set_plate("tso", "tso’s chicken", [item("tso chicken", 470, 25), item("rice", 260, 5)])
    repo.set_plate("tso.big", "big", [])
    file = plates.PlateFile(
        plates=[
            plates.PlateEntry(
                slug="tso.big", refine=True, items=[item("rice", 390, 8, confidence=0.6)]
            )
        ]
    )
    plates.apply(repo, file, DAY)
    assert names(repo, "tso")["rice"].kcal == 260
    assert names(repo, "tso.big")["rice"].kcal == 390 and "tso chicken" in names(repo, "tso.big")


def test_without_refine_the_batch_still_never_writes_over_a_plate(repo):
    repo.set_plate("salad", "chicken salad", [item("chicken breast", 690, 130)])
    file = plates.PlateFile(
        plates=[
            plates.PlateEntry(slug="salad", items=[item("chicken breast", 1, 1, confidence=0.9)])
        ]
    )
    assert plates.apply(repo, file, DAY) == 0
    assert names(repo, "salad")["chicken breast"].kcal == 690


# --- the photo context ------------------------------------------------------------------


def test_a_borrowing_variation_is_listed_for_the_batch(settings, repo):
    repo.set_plate("tso", "tso’s chicken", [item("tso chicken", 470, 25), item("sp", 135, 3)])
    repo.add_meal(DAY, 19, "medium", 3, preset="tso.no_sp", label="no sp")
    got = photos.context(settings, repo, DAY)
    assert [(b["slug"], len(b["parent_items"])) for b in got["borrowed"]] == [("tso.no_sp", 2)]
    assert not got["nothing_to_do"]


def test_a_photo_estimated_in_an_unread_file_is_not_waiting(settings, repo):
    repo.add_photo_meal(DAY, 13, 5, "2026-11-25-abcd1234.jpg", None)
    meal_id = repo.waiting_photos()[0][0]
    assert [w["meal_id"] for w in photos.context(settings, repo, DAY)["waiting"]] == [meal_id]

    folder = settings.path("batches")
    folder.mkdir(parents=True)
    first = folder / "plates-photo-1.json"
    first.write_text(
        json.dumps(
            {"photos": [{"meal_id": meal_id, "plate": "salad", "size": "medium", "quality": 4}]}
        )
    )
    assert photos.context(settings, repo, DAY)["waiting"] == []

    second = folder / "plates-photo-2.json"
    second.write_text(first.read_text())
    said = photos.check(second, repo)
    assert any("already estimated" in line for line in said)
    second.unlink()
    assert not any("already estimated" in line for line in photos.check(first, repo))


def test_refine_on_a_plate_he_does_not_have_is_a_problem(repo, tmp_path):
    path = tmp_path / "plates-photo-x.json"
    path.write_text(
        json.dumps(
            {
                "plates": [
                    {
                        "slug": "brand_new",
                        "refine": True,
                        "items": [
                            {"name": "x", "kcal": 1, "source": "estimate", "confidence": 0.5}
                        ],
                    }
                ]
            }
        )
    )
    assert any("refine is for a plate" in line for line in photos.check(path, repo))


# --- a push lost to the network ------------------------------------------------------------


def test_an_unreachable_nudge_is_left_to_retry(settings, repo):
    on = settings.model_copy(
        update={
            "feel": settings.feel.model_copy(
                update={"meals": [MealPing(name="lunch", since="11:00", at="14:30")]}
            )
        }
    )
    at = dt.datetime(2026, 11, 25, 14, 35)

    assert feel.meal_tick(on, repo, at, send=lambda *_: feel.UNREACHABLE) == 0
    assert repo.meal_pings_sent(DAY) == set()
    assert feel.meal_tick(on, repo, at, send=lambda *_: 1) == 1
    assert repo.meal_pings_sent(DAY) == {0}


def test_nobody_subscribed_is_still_sent(settings, repo):
    on = settings.model_copy(
        update={
            "feel": settings.feel.model_copy(
                update={"meals": [MealPing(name="lunch", since="11:00", at="14:30")]}
            )
        }
    )
    feel.meal_tick(on, repo, dt.datetime(2026, 11, 25, 14, 35), send=lambda *_: 0)
    assert repo.meal_pings_sent(DAY) == {0}
