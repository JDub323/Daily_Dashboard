"""The routes about the dashboard itself: which process is answering, the
restart control, the boot payload, and the small dated writes (usage, the day
log, the piano, completion) that belong to no one panel.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .. import content, feeds, garmin, logs, spend, state, trainplan, usage, webauthn
from ..config import Settings
from ..db import Repository
from ..deps import Cfg, Fetch, Repo, Today
from ..models import api
from ..models import domain as dom
from ..models.common import Deck

log = logs.get(__name__)


def _seed_patterns(cfg: Settings, repo: Repository, date: dt.date) -> None:
    """Put the hand-written argument cards in the deck, once.

    Matched on name, so this is idempotent across restarts and does not rewrite
    a card you have already been graded on -- see `Repository.seed_cards`. A
    card you archive stays archived, because the row still exists.

    `date` is the browser's, not the server's, and that is why this is called
    from `/api/state` rather than from `lifespan` where it started: [Invariant
    1] says the server never asks its own clock what day it is, and `added` is
    a date on a row. There is no browser at startup, so there is no honest
    answer to "what day is it" there.

    Failure is logged and swallowed. A starter deck is a convenience, and a
    convenience that can take the boot payload down is not one.
    """
    if not cfg.investigate.patterns:
        return
    cards = [
        dom.TheoremCard(
            name=pattern.name,
            statement=pattern.statement,
            topic=pattern.topic,
            added=date,
            deck=Deck.argument,
        )
        for pattern in cfg.investigate.patterns
    ]
    try:
        added = repo.seed_cards(cards)
    except Exception:
        log.exception("could not seed the argument deck; continuing without it")
        return
    if added:
        log.info("seeded %d argument pattern(s) into the deck", added)


#: New in every process, so it changes across a re-exec. See `/api/boot`.
BOOT_ID = uuid.uuid4().hex


#: Headers a reverse proxy adds. `tailscale serve` connects to this server
#: *from 127.0.0.1*, so the phone's requests pass a client-address check on
#: their own -- these are what tell them apart from the laptop's browser.
PROXY_HEADERS = (
    "forwarded",
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "tailscale-user-login",
)


def restart_refusal(request: Request) -> str | None:
    """Why this request may not restart the server, or None if it may.

    Four checks, each closing a different door, because the server has no auth
    and binds every interface:

      - the client address is loopback (a tailnet or LAN device is not);
      - no proxy headers (the phone through `tailscale serve` is loopback too);
      - the Host is a loopback name (a DNS-rebound page names its own host);
      - the Origin is this same host (any other site open in the laptop's
        browser can send a bodyless POST to localhost, and the browser sends
        it without asking).
    """
    client = request.client.host if request.client else None
    if client not in webauthn.LOOPBACK and client != "testclient":
        return "restart is laptop-only"
    if any(name in request.headers for name in PROXY_HEADERS):
        return "restart is laptop-only (this request came through a proxy)"
    host = request.headers.get("host", "")
    if urlsplit(f"//{host}").hostname not in webauthn.LOOPBACK:
        return "restart is laptop-only (open the dashboard at localhost)"
    origin = request.headers.get("origin")
    if origin is None or urlsplit(origin).netloc != host:
        return "restart must come from the dashboard page itself"
    return None


router = APIRouter()

# -- restart -------------------------------------------------------------


@router.get("/api/boot")
def boot_id() -> dict[str, str]:
    """Which process is answering. The restart control polls this until the
    id changes: "the server answered" is not enough, because the old one
    answers too for the moment before it lets go of the port."""
    return {"boot": BOOT_ID}


@router.post("/api/restart", status_code=202)
async def restart_server(request: Request) -> JSONResponse:
    """Stop and re-exec this process, so Python edits and migrations land.

    Laptop-only -- see `restart_refusal`. Replies before it stops: the flag
    is set on a short timer, and uvicorn's graceful shutdown lets this
    response finish on its way out.
    """
    refusal = restart_refusal(request)
    if refusal:
        log.warning("restart refused: %s", refusal)
        return JSONResponse({"error": refusal}, status_code=403)
    server = getattr(request.app.state, "server", None)
    if server is None:
        return JSONResponse(
            {
                "error": "this server was not started by `python -m dashboard`, "
                "so it has no way to start itself again"
            },
            status_code=409,
        )
    request.app.state.restart = True
    log.info("restart requested from the dashboard")
    asyncio.get_running_loop().call_later(0.1, setattr, server, "should_exit", True)
    return JSONResponse({"boot": BOOT_ID}, status_code=202)


# -- config / boot state -----------------------------------------------


@router.get("/api/config")
def config(cfg: Cfg, date: Today) -> api.ConfigResponse:
    # Dated because the topic rotates weekly and the browser owns the
    # calendar: the topic must turn over at the user's midnight, not at
    # whatever midnight the server's timezone believes in.
    # The phase comes off the same cached read of training.toml the plan
    # panel uses, so editing that file and refreshing moves both. A clone
    # with no camp configured gets "", and the header drops the segment.
    program = trainplan.program(cfg.path("training"))
    return api.ConfigResponse(
        topic=cfg.math.topic_for(date),
        phase=program.phase if program else "",
        tickers=cfg.markets.tickers,
        paused=cfg.paused,
    )


@router.get("/api/state")
def dashboard_state(request: Request, cfg: Cfg, repo: Repo, date: Today) -> api.DashboardState:
    # A GET with a side effect, deliberately. Closing out yesterday's
    # unmarked problem needs to know what "yesterday" is, and [Invariant 1]
    # says only the browser knows that -- so the reconciliation happens on
    # the first dated request after the day turns over, not on a server
    # clock. It is idempotent and a no-op on all but the first load of the
    # day, and doing it here means the rating in the payload already
    # accounts for it rather than being a figure the next reload contradicts.
    _seed_patterns(cfg, repo, date)
    # The watch, pulled in behind this response rather than inside it.
    #
    # This is the whole of the "it syncs itself" promise, and it lives here
    # for the same reason the reconciliation above does: the sync needs to
    # know what day it is and [Invariant 1] says only the browser does.
    # There is no scheduled job because the machine this runs on is asleep
    # at 4am; the first boot of the morning is the trigger that is actually
    # present when the numbers are wanted.
    #
    # Off the request path deliberately. Garmin is a stranger on the
    # internet, and a boot payload that waited for one would make the whole
    # dashboard as slow as the slowest thing it talks to. The numbers land
    # a few seconds later and are on screen at the next redraw -- which,
    # for a set of readings that change once a night, is soon enough.
    garmin.sync_in_background(
        cfg,
        request.app.state.db,
        date,
        # The short floor, because a page load is a person. The hour-long
        # one used to apply here and it was the wrong answer to the only
        # reload that matters -- the one you do *because* this morning's
        # numbers are not on the panel yet.
        floor_minutes=cfg.garmin.focus_interval_minutes,
    )
    # `carries_over` spares day one of the two-day problem: an unmarked
    # Thursday rolls into Friday instead of being charged a zero. Forgetting
    # to press "keep going tomorrow" is not abandoning a problem you were
    # meant to still be holding, and the lapse rule cannot tell those apart
    # without being handed the week's shape.
    lapses = repo.reconcile_math_lapses(date, cfg.math.carries_over)
    for event in lapses:
        log.info(
            "lapsed %s %s (%s): unmarked, %s -> %s",
            event.track.value,
            event.date,
            event.ref,
            event.rating_before,
            event.rating_after,
        )
    return state.dashboard_state(cfg, repo, date)


@router.get("/api/topic")
def topic(cfg: Cfg, repo: Repo, date: Today) -> api.TopicResponse:
    return content.topic_info(cfg, repo, date)


@router.get("/api/spend")
def spend_summary(cfg: Cfg, repo: Repo, date: Today) -> api.SpendResponse:
    """Estimated LLM spend over today / 7 / 30 days, by call kind.

    Dated because the windows are counted back from today and, as
    everywhere else, only the browser knows which day that is -- a server
    in WSL's timezone would roll "today" over at the wrong hour and the
    strip would disagree with the chips beside it.

    Reads the log rather than the database, and counts problems from the
    database rather than the log. That split is the point: a problem served
    from the batch or the pool appears in one and not the other, so the two
    numbers together say what the batch saved.
    """
    entries, bad = spend.load(cfg.path("metrics"))
    window = max(days for days, _ in spend.WINDOWS)
    served = repo.math_attempt_count(date - dt.timedelta(days=window - 1), date)
    return spend.summarise(entries, bad, date, served)


@router.get("/api/history")
def history(cfg: Cfg, repo: Repo) -> api.HistoryResponse:
    """Per-area elo trajectories and the day-log archive.

    The one GET in this app with no `date` parameter. Nothing it returns is
    relative to today, so asking the browser for a day it would not use
    would be cargo-culting the invariant rather than honouring it.
    """
    return state.history(cfg, repo)


# -- the day, for the phone --------------------------------------------


@router.get("/api/day")
def day(cfg: Cfg, fetch: Fetch, repo: Repo, date: Today) -> api.DayPanel:
    """What today asks for, what is on the list, and what is on the calendar.

    The phone's second screen, in one round trip. See `api.DayPanel` for why
    the whole boot payload goes rather than a summary of it.

    Side-effect free, which is the difference between this and `/api/state`
    and the reason it is a second route rather than a query parameter on the
    first. That one reconciles lapsed math attempts, seeds the pattern deck
    and kicks off a Garmin sync, all of it justified by "a page load is a
    person who wants this morning's numbers". A phone opening a screen to
    read its todo list is not that person, and a watch sync fired from a
    pocket is a surprise nobody asked for.

    The calendar is allowed to fail and the rest is not. gcalcli is a
    subprocess talking to Google and it is the slowest thing in here by an
    order of magnitude -- a cold read is three seconds against this route's
    three hundred milliseconds -- so a route that raised on it would make
    the todo list unreadable whenever the network was poor, which on this
    client is most of the time. `calendar_reached` is what carries the
    difference between "nothing on today" and "nobody could tell".
    """
    got_events: list[api.CalendarEvent] = []
    reached = False
    try:
        # Today and tomorrow. Its own cache key, separate from the week the
        # desktop grid asks for -- two entries rather than one slicing of a
        # wider window, because the grid's week starts on a Monday and this
        # one has to start today.
        got_events = list(fetch.calendar(date, 2).value.events)
        reached = True
    except feeds.FeedError as e:
        log.warning("day panel: the calendar could not be read: %s", e)

    return api.DayPanel(
        date=date,
        state=state.dashboard_state(cfg, repo, date),
        todo=state.todo_panel(cfg, repo, date),
        events=got_events,
        calendar_reached=reached,
        paused=cfg.paused,
    )


@router.post("/api/usage")
def usage_add(cfg: Cfg, body: api.UsageRequest) -> api.UsageReply:
    """The phone's screen-open counts. See `dashboard/usage.py`."""
    return api.UsageReply(usage_days=usage.merge(cfg.path("usage"), body.days))


@router.post("/api/daylog")
def daylog(repo: Repo, body: api.DayLogRequest) -> dict[str, bool]:
    repo.set_daylog(body.date, body.text)
    return {"ok": True}


@router.post("/api/piano")
def piano(repo: Repo, body: api.PianoPracticeRequest) -> dict[str, bool]:
    repo.set_piano_practice(body.date, body.practiced)
    return {"practiced": body.practiced}


@router.post("/api/completion")
def completion(repo: Repo, body: api.CompletionRequest) -> api.DayCompletion:
    return repo.set_completion(body.date, body.done, body.total, body.bonus)
