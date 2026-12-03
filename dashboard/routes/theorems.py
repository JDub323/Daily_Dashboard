"""Theorem and argument-pattern recall: today's card, adding one, the scratch
file in the editor, and grading a recall.
"""

from __future__ import annotations

import datetime as dt
import random
from pathlib import Path
from typing import Any

from fastapi import APIRouter, WebSocket

from .. import content, logs, scoring, scratch, state
from ..config import Settings
from ..db import Repository
from ..db.repository import ARGUMENT_AREA
from ..deps import Cfg, Repo, Today
from ..models import api
from ..models.common import Deck
from .editor import serve_editor

log = logs.get(__name__)


def _draw_card(
    cfg: Settings,
    repo: Repository,
    date: dt.date,
    deck: Deck = Deck.math,
    rng: random.Random | None = None,
) -> None:
    """Pick the day's card from one deck, unless that deck already drew today.

    Two rules sit in front of the weighted sample:

    * A day that already drew keeps its card. This is the first check because
      it is the one that makes reloading safe.
    * A card that has never appeared goes first, oldest addition first. You
      added it because you just met it and want it in rotation, so making it
      wait on a coin flip is the wrong answer -- and "days since last
      appeared" has no value for a card that never has, so the alternative is
      inventing one. New cards drain in the order you added them, one a day.

    Everything after that is `scoring.draw_weight` over the active deck.

    `deck` is a parameter rather than two copies of this function: the argument
    deck wants the identical scheduler, and the recency curve is the one piece
    of this feature that has already been tuned once.
    """
    if repo.draw(date, deck) is not None:
        return
    cards = repo.cards(deck)
    if not cards:
        return
    last = repo.last_drawn(deck)

    unseen = [c for c in cards if c.id not in last]
    if unseen:
        repo.record_draw(date, unseen[0].id, deck)
        return

    weights = [
        scoring.draw_weight(
            (date - last[c.id]).days,
            cooldown=cfg.theorems.cooldown_days,
            exponent=cfg.theorems.recency_exponent,
        )
        for c in cards
    ]
    repo.record_draw(date, cards[scoring.weighted_draw(weights, rng)].id, deck)


router = APIRouter()

# -- theorems ----------------------------------------------------------


@router.get("/api/theorem/today")
def theorem_today(cfg: Cfg, repo: Repo, date: Today) -> api.TheoremsPanel:
    """Today's theorem, drawn on first ask and fixed from then on.

    A GET that writes, like `/api/papers/today` and for the same reason:
    the draw is the act of surfacing, and surfacing has to be idempotent
    per day or a reload rerolls it.

    It is also why the draw does not happen at boot. A day you never
    opened the dashboard is a day no theorem appeared -- so it does not
    age the deck, and the card that would have come up is still waiting.
    The lapse rule in `scoring` makes the same call about math problems.
    """
    _draw_card(cfg, repo, date, Deck.math)
    return state.theorems_panel(repo, date)


@router.post("/api/theorem/add")
def theorem_add(cfg: Cfg, repo: Repo, body: api.TheoremAddRequest) -> api.TheoremsPanel:
    repo.add_card(content.theorem_from_prompt(cfg, body.date, body.prompt))
    return state.theorems_panel(repo, body.date)


@router.post("/api/theorem/new")
def theorem_new(cfg: Cfg, repo: Repo, body: api.TheoremNewRequest) -> api.TheoremsPanel:
    repo.add_card(content.theorem_card(cfg, body.date))
    return state.theorems_panel(repo, body.date)


# The two recall boxes, written in nvim instead of in the textareas.
#
# Three calls, and the middle one is the websocket. `open` puts whatever is
# in the boxes on disk, the socket forks the editor onto that file, and
# `scratch` reads it back when the editor exits. Nothing here grades
# anything and nothing here is submitted: the file is a form of the two
# boxes, not a document, and `/api/theorem/recall` below is still the only
# way an answer is handed in. That is the difference from the investigation
# write-up, where the file *is* the work.


def _theorem_scratch_file(cfg: Settings, repo: Repository, date: dt.date) -> tuple[Path, Any]:
    """Today's card, and the file its answer is being typed into.

    Raises if nothing was drawn. Opening an editor on a day with no
    question would give you a buffer with nowhere to submit it, which is a
    worse way to find out than a line of red text in the panel.
    """
    drawn = repo.draw(date)
    if drawn is None:
        raise LookupError(f"no theorem drawn on {date}")
    card = repo.card(drawn.card_id)
    if card is None:
        raise LookupError(f"theorem card {drawn.card_id} is missing")
    return scratch.file_for(cfg.path("scratch"), "theorem", date), card


@router.post("/api/theorem/open")
def theorem_open(cfg: Cfg, repo: Repo, body: api.TheoremOpenRequest) -> api.TheoremScratch:
    """Seed the file from the boxes, before the terminal attaches to it.

    Separate from the websocket for the same reason the investigation's
    open is: the file is on disk whether or not an editor can start, so a
    machine without `nvim` loses the panel's terminal and nothing else --
    the path comes back either way and a real terminal still works.
    """
    path, card = _theorem_scratch_file(cfg, repo, body.date)
    scratch.ensure_file(
        path,
        scratch.header_for(card.name, card.topic, body.date),
        body.explanation,
        body.application,
    )
    explanation, application = scratch.read_file(path)
    return api.TheoremScratch(
        path=str(path),
        scrollback=cfg.editor.scrollback,
        explanation=explanation,
        application=application,
    )


@router.get("/api/theorem/scratch")
def theorem_scratch(cfg: Cfg, repo: Repo, date: Today) -> api.TheoremScratch:
    """The file, split back into the two boxes. What `:wq` hands over.

    A read, and only a read -- the panel puts what comes back in the
    textareas and the submit button is still a submit button. Writing in
    the editor is therefore never the same act as handing in, which is the
    rule the investigation's "read it back" exists to keep too.
    """
    path, _ = _theorem_scratch_file(cfg, repo, date)
    explanation, application = scratch.read_file(path)
    return api.TheoremScratch(
        path=str(path),
        scrollback=cfg.editor.scrollback,
        explanation=explanation,
        application=application,
    )


@router.websocket("/api/theorem/term")
async def theorem_term(ws: WebSocket) -> None:
    """nvim on today's recall buffer. See `serve_editor`."""

    def open_file(cfg: Settings, repo: Repository, params: Any) -> tuple[Path, Path]:
        date = dt.date.fromisoformat(params.get("date", ""))
        path, card = _theorem_scratch_file(cfg, repo, date)
        # Belt and braces: the panel POSTs to `open` first and this is
        # then a no-op, but a socket that arrived on its own would
        # otherwise chdir into a directory that does not exist yet and the
        # editor would die at exec with nothing to show for it.
        scratch.ensure_file(path, scratch.header_for(card.name, card.topic, date))
        return path, cfg.path("scratch")

    await serve_editor(ws, open_file)


@router.post("/api/theorem/recall")
def theorem_recall(cfg: Cfg, repo: Repo, body: api.TheoremRecallRequest) -> api.TheoremsPanel:
    """Grade a written recall, and let it move the area rating.

    The grading happens before the transaction rather than inside it: it is
    a network call of a few seconds, and holding SQLite's write lock across
    one would block every other write in the app for its duration. The
    double-submit guard is in the UPDATE's WHERE clause, so the worst a
    concurrent second post can do is pay for a grading whose result is then
    rejected -- which costs a fraction of a cent and cannot corrupt
    anything.
    """
    drawn = repo.draw(body.date)
    if drawn is None:
        raise LookupError(f"no theorem drawn on {body.date}")
    if drawn.explained is not None:
        raise ValueError(f"the theorem drawn on {body.date} was already graded")

    card = repo.card(drawn.card_id)
    if card is None:
        raise LookupError(f"theorem card {drawn.card_id} is missing")

    grade = content.grade_theorem(cfg, body.date, card, body.explanation, body.application)

    # The grader is asked which area the theorem belongs to, but its answer
    # is checked rather than trusted -- it is a string from a model, and an
    # invented area would open a rating bucket nothing else ever writes to.
    # Falling back to matching the card's own topic, then to pooled.
    area = grade.area if grade.area in cfg.math.area_names else None
    if area is None:
        area = cfg.math.area_for_topic(card.topic)

    repo.record_recall(
        body.date,
        explanation=body.explanation,
        application=body.application,
        grade=grade,
        area=area,
    )
    return state.theorems_panel(repo, body.date)


@router.post("/api/theorem/archive")
def theorem_archive(repo: Repo, body: api.TheoremArchiveRequest) -> api.TheoremsPanel:
    repo.set_archived(body.card_id, body.archived)
    return state.theorems_panel(repo, body.date)


# -- argument patterns -------------------------------------------------
#
# The theorem deck's machinery pointed at a second deck. The routes are
# separate rather than a `deck` parameter on the theorem ones because they
# return different payloads and because a client that could pass the deck
# in could pass the wrong one -- and the wrong one here means a pattern
# recall moving a math area rating.


@router.get("/api/pattern/today")
def pattern_today(cfg: Cfg, repo: Repo, date: Today) -> api.PatternsPanel:
    """Today's pattern, drawn on first ask and fixed from then on.

    A GET that writes, exactly as `/api/theorem/today` is, and for the
    identical reason: the draw is the act of surfacing, and surfacing has
    to be idempotent per day or a reload rerolls it.
    """
    _draw_card(cfg, repo, date, Deck.argument)
    return state.patterns_panel(repo, date)


@router.post("/api/pattern/add")
def pattern_add(cfg: Cfg, repo: Repo, body: api.PatternAddRequest) -> api.PatternsPanel:
    """Add a card by name, generating its statement.

    A name already in the deck is a no-op rather than a second card and a
    second generation: the usual way this is reached is pressing a button
    beside a pattern the ballot named, and the same pattern gets named on
    plenty of nights.
    """
    existing = repo.card_named(body.prompt, Deck.argument)
    if existing is None:
        card = content.pattern_from_prompt(cfg, body.date, body.prompt)
        if repo.card_named(card.name, Deck.argument) is None:
            repo.add_card(card)
        else:
            # The generation resolved a phrase to a card already held --
            # "the commons thing" to "Tragedy of the commons". Paid for,
            # and worth it: the alternative is a duplicate in the rotation.
            log.info("%r resolved to %r, already in the deck", body.prompt, card.name)
    return state.patterns_panel(repo, body.date)


@router.post("/api/pattern/recall")
def pattern_recall(cfg: Cfg, repo: Repo, body: api.PatternRecallRequest) -> api.PatternsPanel:
    """Grade a written recall, and let it move the pattern rating.

    The grading happens before the transaction, as `/api/theorem/recall`
    does: it is a network call of a few seconds, and holding SQLite's write
    lock across one would block every other write in the app for its
    duration. The double-submit guard is in the UPDATE's WHERE clause.
    """
    drawn = repo.draw(body.date, Deck.argument)
    if drawn is None:
        raise LookupError(f"no pattern drawn on {body.date}")
    if drawn.explained is not None:
        raise ValueError(f"the pattern drawn on {body.date} was already graded")

    card = repo.card(drawn.card_id)
    if card is None:
        raise LookupError(f"pattern card {drawn.card_id} is missing")

    grade = content.grade_pattern(cfg, body.date, card, body.explanation, body.application)
    repo.record_recall(
        body.date,
        explanation=body.explanation,
        application=body.application,
        grade=grade,
        # Fixed, not chosen: a pattern applies everywhere, so there is no
        # issue it belongs to and nothing for the grader to pick.
        area=ARGUMENT_AREA,
        deck=Deck.argument,
    )
    return state.patterns_panel(repo, body.date)


@router.post("/api/pattern/archive")
def pattern_archive(repo: Repo, body: api.PatternArchiveRequest) -> api.PatternsPanel:
    repo.set_archived(body.card_id, body.archived)
    return state.patterns_panel(repo, body.date)
