"""The phone's quick logs -- bathroom, meals and plates, drinks, feel -- the
watch's two, and the web-push subscription behind the feel pings.

A log write answers the whole health panel, which is what the phone redraws
from. The watch's routes answer the row instead: see `watch_bathroom_add`.
"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Request

from .. import ask, feel, health, photos, recall, state
from ..deps import Cfg, Repo, Today
from ..models import api
from ..models import domain as dom

router = APIRouter()


@router.post("/api/bathroom")
def bathroom_add(cfg: Cfg, repo: Repo, body: api.BathroomRequest) -> api.HealthPanel:
    """One visit. The kind/field pairing is already validated by the
    request model, so anything arriving here is a row the table will take.
    """
    repo.add_bathroom(
        body.date,
        body.hour,
        body.kind,
        body.volume,
        solidity=body.solidity,
        color=body.color,
        minute=body.minute,
    )
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/watch/bathroom")
def watch_bathroom_add(repo: Repo, body: api.BathroomRequest) -> api.BathroomLog:
    """One visit from the watch, answered with the row it became.

    The same write as `/api/bathroom`; only the answer differs. The phone's
    answer is the whole health panel -- 26 KB on 2026-11-18, all history,
    a little larger every day -- and the watch's copy has to come back over
    Garmin Connect's Bluetooth relay, where a body that size is seconds of
    transfer, can fail as -402 (too large), and cannot fit in the 64 KB a
    background retry runs in at all. The watch proves delivery by reading
    its own fields back off this row plus an `id`, which a captive portal
    cannot produce, so the row is all it needs.
    """
    return repo.add_bathroom(
        body.date,
        body.hour,
        body.kind,
        body.volume,
        solidity=body.solidity,
        color=body.color,
        minute=body.minute,
    )


@router.post("/api/bathroom/delete")
def bathroom_delete(cfg: Cfg, repo: Repo, body: api.LogDeleteRequest) -> api.HealthPanel:
    if not repo.delete_bathroom(body.entry_id):
        raise LookupError(f"no bathroom entry {body.entry_id}")
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/watch/nap")
def watch_nap_add(repo: Repo, body: api.NapRequest) -> dom.NapLog:
    """One nap from the watch's nap app, answered with the row it became.

    The row and not the health panel, for the reason
    `/api/watch/bathroom` gives: the panel is too large for Garmin
    Connect's relay and a background retry. Safe to resend -- the same
    start minute answers the same row.
    """
    return repo.add_nap(
        body.date,
        body.hour,
        body.minute,
        body.minutes,
        body.sleep,
        body.after,
        planned=body.planned,
    )


@router.post("/api/meal")
def meal_add(cfg: Cfg, repo: Repo, body: api.MealRequest) -> api.HealthPanel:
    repo.add_meal(
        body.date,
        body.hour,
        body.size,
        body.quality,
        body.note,
        preset=body.preset,
        flags=body.flags,
        minute=body.minute,
        label=body.label,
        mods=body.mods,
    )
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/meal/recall")
def meal_recall(cfg: Cfg, repo: Repo, body: api.MealRecallRequest) -> api.HealthPanel:
    """One of yesterday's empty slots, answered on the check-in. An `ate`
    is logged at the slot's usual hour with the plate's learned fills --
    see `recall.meal_for`. Answers the panel for today, which is what the
    phone is showing: the slot's row goes from it."""
    names = [nudge.name for nudge in cfg.feel.meals]
    if body.slot not in names:
        raise LookupError(f"no meal slot {body.slot!r}")
    meal = None
    today = body.date + dt.timedelta(days=1)
    if body.preset is not None:
        # The window the panel's row was drawn from (`state.health_panel`),
        # so the meal lands at the hour the row said it usually is.
        history = [
            entry
            for entry in repo.meal_history(health.CHRONIC_DAYS, before=today)
            if entry.date <= body.date
        ]
        meal = {
            **recall.meal_for(body.preset, repo.named_meals(body.date)),
            "hour": recall.usual_hour(history, cfg.feel.meals, names.index(body.slot), body.date),
        }
    repo.answer_gap(body.date, body.slot, body.answer, meal)
    return state.health_panel(cfg, repo, today)


@router.post("/api/meal/photo")
def meal_photo(
    cfg: Cfg, repo: Repo, body: api.PhotoMealRequest, request: Request
) -> api.HealthPanel:
    """A meal from the camera button, from words, or both: logged now,
    then Claude Code on this laptop looks at it and may ask the phone a
    question or two (`dashboard/ask.py`); without it, the photo batch
    gives the numbers later. Never refused over the picture -- see
    `photos.save`."""
    file = photos.save(cfg.path("photos"), body.photo, body.date) if body.photo else None
    meal = repo.add_photo_meal(body.date, body.hour, body.minute, file, body.note, rough=body.rough)
    ask.start(cfg, request.app.state.db, meal.id)
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/meal/ask")
def meal_ask(cfg: Cfg, repo: Repo, body: api.AskAnswerRequest, request: Request) -> api.HealthPanel:
    """His answers to a meal's questions. A resend, or an answer to
    questions already settled, is a no-op rather than an error: it comes
    out of the phone's queue, where a 4xx is a dropped entry."""
    ask.answer(cfg, request.app.state.db, repo, body)
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/plate/item")
def plate_item_write(cfg: Cfg, repo: Repo, body: api.PlateItemRequest) -> api.HealthPanel:
    """One item on a plate, as he typed or corrected it. Every meal of
    that plate changes with it -- his choice, see `dashboard/plates.py`."""
    repo.write_plate_item(body)
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/plate/item/delete")
def plate_item_delete(cfg: Cfg, repo: Repo, body: api.PlateItemDeleteRequest) -> api.HealthPanel:
    if not repo.delete_plate_item(body.plate, body.name):
        raise LookupError(f"no item {body.name!r} on {body.plate}")
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/meal/delete")
def meal_delete(cfg: Cfg, repo: Repo, body: api.LogDeleteRequest) -> api.HealthPanel:
    if not repo.delete_meal(body.entry_id):
        raise LookupError(f"no meal {body.entry_id}")
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/drink")
def drink_add(cfg: Cfg, repo: Repo, body: api.DrinkRequest) -> api.HealthPanel:
    """One drink. `amount` is in drinks; the bounds are the request
    model's and the table's, which agree."""
    repo.add_drink(body.date, body.hour, body.tags, body.amount, name=body.name, minute=body.minute)
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/drink/delete")
def drink_delete(cfg: Cfg, repo: Repo, body: api.LogDeleteRequest) -> api.HealthPanel:
    if not repo.delete_drink(body.entry_id):
        raise LookupError(f"no drink {body.entry_id}")
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/feel")
def feel_add(cfg: Cfg, repo: Repo, body: api.FeelRequest) -> api.HealthPanel:
    """How you feel. The kinds are already held to their scales by the
    request model; see `FeelRequest`."""
    repo.add_feel(
        body.date,
        body.hour,
        body.energy,
        body.mood,
        minute=body.minute,
        tired=body.tired,
        low=body.low,
        symptoms=body.symptoms,
        note=body.note,
        prompted=body.prompted,
    )
    return state.health_panel(cfg, repo, body.date)


@router.post("/api/feel/delete")
def feel_delete(cfg: Cfg, repo: Repo, body: api.LogDeleteRequest) -> api.HealthPanel:
    if not repo.delete_feel(body.entry_id):
        raise LookupError(f"no feel {body.entry_id}")
    return state.health_panel(cfg, repo, body.date)


@router.get("/api/push/key")
def push_key(cfg: Cfg, repo: Repo) -> api.PushStatus:
    """What a phone subscribes against, or why it cannot. Makes the
    signing key on first ask."""
    return feel.status(cfg, repo)


@router.post("/api/push/subscribe")
def push_subscribe(
    cfg: Cfg, repo: Repo, body: api.PushSubscribeRequest, request: Request, date: Today
) -> api.PushStatus:
    """A phone saying yes to pings. Direct rather than queued on the phone:
    it is set up once, at the laptop's elbow, and it has to say at the time
    whether it worked.

    The page's own origin is kept as the contact claim the push service asks
    for -- see `feel.send_all`."""
    repo.add_push_subscription(
        body.endpoint, body.keys.p256dh, body.keys.auth, request.headers.get("origin"), date
    )
    return feel.status(cfg, repo)


@router.post("/api/push/test")
def push_test(cfg: Cfg, repo: Repo, body: api.PushTestRequest) -> api.PushStatus:
    """A ping now, to see that one arrives."""
    reached = feel.send_all(
        cfg,
        repo,
        {
            "title": "pings are on",
            "body": "this is what one looks like — tap it to open the feel log",
            "tag": "feel-test",
            "url": "./?ping=test",
        },
    )
    # Unreachable is still nobody reached, as far as the button is told.
    return feel.status(cfg, repo).model_copy(update={"sent": max(reached, 0)})


@router.post("/api/push/tick")
def push_tick(cfg: Cfg, repo: Repo) -> api.PushStatus:
    """One look at the clock now, rather than at the scheduler's next.

    What `install-wake-task.ps1`'s task calls after it wakes the laptop:
    a laptop woken from standby goes back to sleep in well under the
    scheduler's minute, so the wake has to bring its own tick. Sends only
    what is due -- the same `feel.tick` -- so a poke at any other time is
    harmless."""
    if not cfg.feel.pings:
        return feel.status(cfg, repo)
    sent = feel.tick(cfg, repo, dt.datetime.now())
    return feel.status(cfg, repo).model_copy(update={"sent": sent})
