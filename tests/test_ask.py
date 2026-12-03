"""A meal's questions (`dashboard/ask.py`): Claude Code looks at a photo or a
described meal, asks what the photo cannot show, and his answers decide the
estimate. Claude is a fake here -- a function handed the prompt."""

from __future__ import annotations

import datetime as dt
import json

import pytest
from pydantic import ValidationError

from dashboard import ask, photos
from dashboard.models import api
from dashboard.models import domain as d
from dashboard.models.common import AskState

from .conftest import TODAY


@pytest.fixture
def on(settings):
    return settings.model_copy(update={"ask": settings.ask.model_copy(update={"enabled": True})})


@pytest.fixture(autouse=True)
def no_threads(monkeypatch):
    """Round two runs where the test can see it, not on a thread."""
    monkeypatch.setattr(ask, "_spawn", lambda meal_id, job: job())


def item(name, kcal, protein, confidence=0.5, **more):
    return {
        "name": name,
        "kcal": kcal,
        "protein": protein,
        "source": "estimate",
        "confidence": confidence,
        **more,
    }


def estimate(meal_id, slug="caesar_salad", label="caesar salad", items=None):
    return {
        "plates": [
            {
                "slug": slug,
                "label": label,
                "items": items or [item("chicken", 300, 50), item("dressing", 200, 1)],
            }
        ],
        "photos": [
            {
                "meal_id": meal_id,
                "plate": slug,
                "size": "medium",
                "quality": 4,
                "flags": ["protein"],
            }
        ],
    }


class Claude:
    """Answers each run with the next reply, and keeps every prompt."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, cfg, prompt, cwd):
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)


def photo_meal(repo, note=None, rough=False, file="2026-11-27-abcd1234.jpg"):
    return repo.add_photo_meal(TODAY, 13, 5, file, note, rough=rough).id


def salad(repo):
    repo.set_plate(
        "chicken_salad",
        "chicken salad",
        [
            d.PlateItem(
                name="chicken breast", kcal=690, protein=130, source="estimate", confidence=0.5
            ),
            d.PlateItem(name="ranch", kcal=130, protein=0, source="typed"),
        ],
    )
    repo.add_meal(TODAY - dt.timedelta(days=3), 13, "large", 4, preset="chicken_salad")


def asked_reply(meal_id, same=True):
    return {
        "same_as": {
            "plate": "chicken_salad",
            "when": "Tuesday",
            "items": [item("chicken breast", 448, 84, 0.7)],
        }
        if same
        else None,
        "questions": [
            {
                "id": "dressing",
                "text": "What dressing?",
                "choices": ["ranch", "oil + vinegar", "none"],
            }
        ],
        "estimate": estimate(meal_id),
    }


def start(on, db, repo, meal_id, claude):
    assert ask.start(on, db, meal_id, run=claude)
    return repo.ask_row(meal_id)["state"]


def test_round_one_asks_same_as_last_time_first(on, db, repo):
    salad(repo)
    meal_id = photo_meal(repo)
    claude = Claude(asked_reply(meal_id))
    assert start(on, db, repo, meal_id, claude) == "asked"
    assert "2026-11-27-abcd1234.jpg" in claude.prompts[0]
    [shown] = ask.panel(repo, TODAY)
    assert shown.same_as.label == "chicken salad" and shown.same_as.when == "Tuesday"
    assert [q.id for q in shown.questions] == ["dressing"]
    # the batch leaves a meal with open questions alone
    assert photos.context(on, repo, TODAY)["waiting"] == []


def test_same_logs_the_plate_with_its_portions_and_asks_nothing_more(on, db, repo):
    salad(repo)
    meal_id = photo_meal(repo)
    claude = Claude(asked_reply(meal_id))
    start(on, db, repo, meal_id, claude)
    body = api.AskAnswerRequest(date=TODAY, meal_id=meal_id, same=True)
    assert ask.answer(on, db, repo, body, run=claude) is AskState.done
    assert len(claude.prompts) == 1
    meal = next(m for m in repo.meals_on(TODAY) if m.id == meal_id)
    assert meal.preset == "chicken_salad" and meal.photo == "estimated"
    items = {i.name: i for i in repo.plate_items()["chicken_salad"]}
    assert items["chicken breast"].kcal == 448 and items["ranch"].source == "typed"
    assert ask.panel(repo, TODAY) == []
    # a resend out of the phone's queue changes nothing
    assert ask.answer(on, db, repo, body, run=claude) is None


def test_answers_go_to_round_two_which_makes_a_variation(on, db, repo):
    salad(repo)
    meal_id = photo_meal(repo)
    final = estimate(
        meal_id,
        slug="chicken_salad.oil_vinegar",
        label="oil + vinegar",
        items=[item("chicken breast", 448, 84), item("olive oil", 240, 0)],
    )
    claude = Claude(asked_reply(meal_id), final)
    start(on, db, repo, meal_id, claude)
    body = api.AskAnswerRequest(
        date=TODAY,
        meal_id=meal_id,
        same=False,
        answers={"dressing": "oil + vinegar", "made_up": "x"},
    )
    assert ask.answer(on, db, repo, body, run=claude) is AskState.done
    assert '"answer": "oil + vinegar"' in claude.prompts[1]
    assert "made_up" not in claude.prompts[1]
    meal = next(m for m in repo.meals_on(TODAY) if m.id == meal_id)
    assert meal.preset == "chicken_salad.oil_vinegar" and meal.macros.kcal == 688


def test_no_answers_applies_the_first_estimate(on, db, repo):
    meal_id = photo_meal(repo)
    claude = Claude(asked_reply(meal_id, same=False))
    start(on, db, repo, meal_id, claude)
    body = api.AskAnswerRequest(date=TODAY, meal_id=meal_id)
    assert ask.answer(on, db, repo, body, run=claude) is AskState.done
    meal = next(m for m in repo.meals_on(TODAY) if m.id == meal_id)
    assert meal.preset == "caesar_salad" and meal.macros.kcal == 500


def test_nothing_to_ask_is_applied_at_once(on, db, repo):
    meal_id = photo_meal(repo)
    claude = Claude({"same_as": None, "questions": [], "estimate": estimate(meal_id)})
    assert start(on, db, repo, meal_id, claude) == "done"


def test_a_big_shared_meal_is_never_asked(on, db, repo):
    meal_id = photo_meal(repo, note="thanksgiving · ate seconds", rough=True)
    claude = Claude(asked_reply(meal_id, same=False))
    assert start(on, db, repo, meal_id, claude) == "done"
    assert "BIG SHARED MEAL" in claude.prompts[0]
    assert next(m for m in repo.meals_on(TODAY) if m.id == meal_id).rough


def test_claude_missing_leaves_the_meal_to_the_batch(on, db, repo):
    meal_id = photo_meal(repo)
    claude = Claude(ask.AskError("Claude Code is not installed in WSL"))
    assert start(on, db, repo, meal_id, claude) == "failed"
    [shown] = ask.panel(repo, TODAY)
    assert shown.said == "Claude Code is not installed in WSL"
    assert [w["meal_id"] for w in photos.context(on, repo, TODAY)["waiting"]] == [meal_id]


def test_a_wrong_answer_gets_one_second_try(on, db, repo):
    meal_id = photo_meal(repo)
    bad = {"same_as": None, "questions": [], "estimate": estimate(meal_id, slug="Caesar Salad")}
    claude = Claude(
        "sure! here it is", bad, {"same_as": None, "questions": [], "estimate": estimate(meal_id)}
    )
    # the first reply has no JSON, the second a bad slug: two tries, then failed
    assert start(on, db, repo, meal_id, claude) == "failed"
    assert "had these problems" in claude.prompts[1]

    meal_id = photo_meal(repo, file="2026-11-27-bbbb1234.jpg")
    claude = Claude(bad, {"same_as": None, "questions": [], "estimate": estimate(meal_id)})
    assert start(on, db, repo, meal_id, claude) == "done"


def test_a_failed_round_two_still_counts_the_meal(on, db, repo):
    meal_id = photo_meal(repo)
    claude = Claude(asked_reply(meal_id, same=False), ask.AskError("Claude Code took too long"))
    start(on, db, repo, meal_id, claude)
    body = api.AskAnswerRequest(date=TODAY, meal_id=meal_id, answers={"dressing": "ranch"})
    assert ask.answer(on, db, repo, body, run=claude) is AskState.done
    assert repo.ask_row(meal_id)["said"].startswith("used the first guess")
    assert next(m for m in repo.meals_on(TODAY) if m.id == meal_id).preset == "caesar_salad"


def test_questions_left_all_day_are_settled(on, db, repo):
    meal_id = photo_meal(repo)
    start(on, db, repo, meal_id, Claude(asked_reply(meal_id, same=False)))
    ask.tidy(on, repo, dt.datetime.now() + dt.timedelta(hours=on.ask.answer_hours + 1))
    assert repo.ask_row(meal_id)["state"] == "done"


def test_words_alone_are_a_meal(client, settings, repo):
    panel = client.post(
        "/api/meal/photo",
        json={
            "date": TODAY.isoformat(),
            "hour": 12,
            "note": "chipotle bowl, double chicken, no beans",
        },
    ).json()
    meal = panel["meals_today"][0]
    assert meal["photo"] == "waiting" and meal["note"].startswith("chipotle")
    [waiting] = photos.context(settings, repo, TODAY)["waiting"]
    assert waiting["windows_path"] is None
    with pytest.raises(ValidationError):
        api.PhotoMealRequest(date=TODAY, hour=12, note="  ")


def test_words_alone_tell_claude_there_is_no_photo(on, db, repo):
    meal_id = repo.add_photo_meal(TODAY, 12, None, None, "two protein bars").id
    claude = Claude({"same_as": None, "questions": [], "estimate": estimate(meal_id)})
    start(on, db, repo, meal_id, claude)
    assert "There is no photo" in claude.prompts[0] and "two protein bars" in claude.prompts[0]
