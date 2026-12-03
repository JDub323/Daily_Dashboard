"""Photo meals (`dashboard/photos.py`): logged at once, estimated later by the
photo batch, which writes a plates file the server takes in."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from dashboard import batch, photos, plates

from .conftest import TODAY

DATE = TODAY.isoformat()
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def test_a_jpeg_or_png_is_kept_and_anything_else_is_not(tmp_path):
    name = photos.save(tmp_path, b64(JPEG), TODAY)
    assert name.startswith(DATE) and name.endswith(".jpg")
    assert (tmp_path / name).read_bytes() == JPEG
    assert photos.save(tmp_path, "data:image/png;base64," + b64(PNG), TODAY).endswith(".png")
    assert photos.save(tmp_path, b64(b"GIF89a" + b"\x00" * 10), TODAY) is None
    assert photos.save(tmp_path, "not base64 at all!", TODAY) is None
    assert photos.save(tmp_path, b64(JPEG + b"\x00" * photos.MAX_BYTES), TODAY) is None


def test_a_windows_task_opens_the_picture_by_its_windows_path():
    assert photos.windows_path(Path("/mnt/c/Users/j/Daily Dashboard/photos/a.jpg")) == (
        "C:\\Users\\j\\Daily Dashboard\\photos\\a.jpg"
    )
    assert photos.windows_path(Path("/tmp/a.jpg")) == "/tmp/a.jpg"


def test_a_photo_meal_logs_now_and_waits(client, settings):
    panel = client.post(
        "/api/meal/photo",
        json={
            "date": DATE,
            "hour": 13,
            "minute": 20,
            "photo": b64(JPEG),
        },
    ).json()
    meal = panel["meals_today"][0]
    assert (meal["photo"], meal["size"], meal["quality"], meal["preset"]) == (
        "waiting",
        "medium",
        3,
        None,
    )
    assert len(list(settings.path("photos").iterdir())) == 1


def test_a_picture_that_never_decoded_still_logs_the_meal(client, settings):
    """A 4xx from a phone's queue is a lost meal; a bad picture is not worth one."""
    response = client.post("/api/meal/photo", json={"date": DATE, "hour": 13, "photo": "%%%"})
    assert response.status_code == 200
    assert response.json()["meals_today"][0]["photo"] == "failed"


def test_the_context_names_what_is_owed(settings, repo):
    meal = repo.add_photo_meal(
        TODAY, 13, 20, photos.save(settings.path("photos"), b64(JPEG), TODAY)
    )
    repo.add_meal(TODAY, 9, "small", 5, preset="uncrustable")
    repo.set_plate("banana", "banana", [plates.d.PlateItem(name="banana", kcal=105)])
    got = photos.context(settings, repo, TODAY)
    assert [w["meal_id"] for w in got["waiting"]] == [meal.id]
    assert got["waiting"][0]["at"] == "13:20"
    assert [u["slug"] for u in got["unfilled"]] == ["uncrustable"]
    assert [p["slug"] for p in got["plates"]] == ["banana"]
    assert "/plates-photo-" in got["output_path"] and got["output_path"].endswith(".json")
    assert got["validate"].endswith(got["output_path"])
    assert not got["nothing_to_do"]


def _estimate_file(meal_id, **photo):
    return {
        "plates": [
            {
                "slug": "stir_fry_rice",
                "label": "stir fry + rice",
                "items": [
                    {
                        "name": "white rice",
                        "grams": 200,
                        "kcal": 260,
                        "protein": 5,
                        "carbs": 57,
                        "fat": 1,
                        "source": "estimate",
                        "confidence": 0.5,
                    },
                    {
                        "name": "stir fry",
                        "grams": 250,
                        "kcal": 400,
                        "protein": 30,
                        "carbs": 20,
                        "fat": 20,
                        "source": "estimate",
                        "confidence": 0.4,
                    },
                ],
            }
        ],
        "photos": [
            {
                "meal_id": meal_id,
                "plate": "stir_fry_rice",
                "size": "medium",
                "quality": 3,
                "flags": ["protein"],
                **photo,
            }
        ],
    }


def test_the_batch_turns_a_photo_into_a_plate(client, settings):
    panel = client.post(
        "/api/meal/photo", json={"date": DATE, "hour": 13, "photo": b64(JPEG)}
    ).json()
    meal_id = panel["meals_today"][0]["id"]
    folder = settings.path("batches")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plates-photo-1.json").write_text(json.dumps(_estimate_file(meal_id, quality=2)))
    meal = client.get("/api/health", params={"date": DATE}).json()["meals_today"][0]
    assert (meal["photo"], meal["preset"], meal["quality"], meal["flags"]) == (
        "estimated",
        "stir_fry_rice",
        2,
        ["protein"],
    )
    assert meal["macros"]["kcal"] == 660 and meal["macros"]["source"] == "estimate"
    # Running it back is one tap: it is a plate on the menu now.
    menu = {
        n["slug"]: n for n in client.get("/api/health", params={"date": DATE}).json()["meal_menu"]
    }
    assert menu["stir_fry_rice"]["label"] == "stir fry + rice"
    assert menu["stir_fry_rice"]["live"], "on the menu after one meal: one tap, not a search"


def test_a_second_estimate_for_the_same_photo_is_passed_over(settings, repo):
    meal = repo.add_photo_meal(TODAY, 13, None, "x.jpg")
    first = plates.PlateFile.model_validate(_estimate_file(meal.id))
    plates.apply(repo, first, TODAY)
    again = plates.PlateFile.model_validate(_estimate_file(meal.id, plate="banana"))
    plates.apply(repo, again, TODAY)
    assert repo.meals_on(TODAY)[0].preset == "stir_fry_rice"


def test_the_check_catches_what_the_schema_cannot(settings, repo, tmp_path):
    meal = repo.add_photo_meal(TODAY, 13, None, "x.jpg")
    path = tmp_path / "plates-photo.json"
    path.write_text(json.dumps(_estimate_file(meal.id)))
    assert photos.check(path, repo) == []
    path.write_text(json.dumps(_estimate_file(meal.id + 1, plate="ghost")))
    assert photos.check(path, repo) == [
        f"photo {meal.id + 1} is not waiting",
        f"photo {meal.id + 1} names 'ghost', which has no plate entry",
    ]
    doc = {"plates": [{"slug": "chicken_salad", "replace": True, "items": []}]}
    path.write_text(json.dumps(doc))
    assert photos.check(path, repo) == [
        "chicken_salad: replace is for his own edits, not the batch"
    ]
    assert photos.check(path, repo, batch=False) == []


def test_the_cli_prints_the_context_and_checks_a_file(settings, db, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(batch, "load_settings", lambda: settings)
    assert batch.main(["--photo-context"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["nothing_to_do"] is True and "brief" in printed and "schema" in printed
    bad = tmp_path / "plates-x.json"
    bad.write_text('{"plates": [{"slug": "Bad"}]}')
    assert batch.main(["--validate-plates", str(bad)]) == 1
    good = tmp_path / "plates-y.json"
    good.write_text('{"plates": []}')
    assert batch.main(["--validate-plates", str(good)]) == 0
