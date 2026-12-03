"""Investigations: the queue, the draw, the write-up in the editor, and the
ballot that closes one out.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from fastapi import APIRouter, WebSocket

from .. import content, investigate, logs, state
from ..config import Settings
from ..db import Repository
from ..deps import Cfg, Repo, Today
from ..models import api
from .editor import serve_editor

log = logs.get(__name__)


router = APIRouter()

# -- investigations ----------------------------------------------------


@router.get("/api/investigate")
def investigate_today(cfg: Cfg, repo: Repo, date: Today) -> api.InvestigatePanel:
    return _investigate_panel(cfg, repo, date)


@router.post("/api/investigate/add")
def investigate_add(
    cfg: Cfg, repo: Repo, body: api.InvestigateAddRequest
) -> api.InvestigateAddResponse:
    """Read the whole box and add whatever is new in it.

    Never raises on a bad line. The box is the day's handout and a paste of
    six where one is a stray page number should add the five -- so every
    line comes back with its own verdict and the request itself succeeds.
    A line already in the pool is reported the same way, because pasting
    the same list twice is the ordinary way this endpoint is reached.
    """
    parsed = investigate.parse_topics(body.text)
    written = repo.add_investigations(
        [item.topic for item in parsed if item.topic is not None], body.date
    )

    lines: list[api.InvestigateLine] = []
    results = iter(written)
    for item in parsed:
        if item.topic is None:
            lines.append(api.InvestigateLine(raw=item.raw, error=item.error))
        elif next(results) is None:
            lines.append(api.InvestigateLine(raw=item.raw, error="already in the pool"))
        else:
            lines.append(api.InvestigateLine(raw=item.raw, topic=item.topic))

    return api.InvestigateAddResponse(panel=_investigate_panel(cfg, repo, body.date), lines=lines)


@router.post("/api/investigate/draw")
def investigate_draw(
    cfg: Cfg, repo: Repo, body: api.InvestigateDrawRequest
) -> api.InvestigatePanel:
    """Claim the day for one topic.

    A POST and a button, never a GET on render: drawing spends a topic, and
    a panel that drew on mount would spend one every morning the politics
    tab was painted. Idempotent all the same -- a second press returns the
    topic the first one drew, which is what makes it safe to press when you
    cannot remember whether you did.

    An empty pool is not an error. It comes back as a panel with nothing
    drawn, and the panel says so and offers the box.
    """
    repo.draw_investigation(body.date)
    return _investigate_panel(cfg, repo, body.date)


@router.post("/api/investigate/clear")
def investigate_clear(
    cfg: Cfg, repo: Repo, body: api.InvestigateClearRequest
) -> api.InvestigatePanel:
    """Strike a topic off without spending a day on it."""
    repo.clear_investigation(body.investigation_id, body.date)
    return _investigate_panel(cfg, repo, body.date)


def _investigate_panel(cfg: Settings, repo: Repository, date: dt.date) -> api.InvestigatePanel:
    """The panel, with the four config values it needs. Written once here
    rather than spelled out at each of the six endpoints that return it."""
    return state.investigate_panel(
        repo,
        date,
        cfg.path("investigations"),
        cfg.editor.scrollback,
        cfg.investigate.folders,
    )


def _investigation_file(cfg: Settings, repo: Repository, date: dt.date) -> Path:
    """Today's write-up file, created if it is not there yet.

    The single place a path is derived, and it is derived from the day's
    draw rather than from anything a client sent -- both the editor and the
    read-back go through here so there is one answer to "which file", not
    two that could disagree.
    """
    day = repo.investigation_day(date)
    if day is None:
        raise LookupError(f"nothing was drawn on {date}")
    topic = repo.investigation(day.investigation_id)
    if topic is None:
        raise LookupError(f"investigation {day.investigation_id} is missing")

    root = cfg.path("investigations")
    path = investigate.file_for(root, topic.topic, topic.path)
    investigate.ensure_file(path, topic.topic, day.date)
    if topic.path is None:
        # Stored relative, so moving the whole directory -- or filing the
        # file under a topic folder later -- is a config edit and a row
        # update rather than a rewrite of every absolute path on record.
        repo.set_investigation_path(topic.id, path.relative_to(root).as_posix())
    return path


@router.post("/api/investigate/open")
def investigate_open(
    cfg: Cfg, repo: Repo, body: api.InvestigateOpenRequest
) -> api.InvestigatePanel:
    """Make sure today's file exists, before the terminal attaches to it.

    Separate from the websocket so the file is on disk -- and its path is
    on the row -- even when the editor cannot start. A missing `nvim` then
    costs you the panel's terminal and nothing else: the file is there, and
    `$EDITOR` in a real terminal still works.
    """
    _investigation_file(cfg, repo, body.date)
    return _investigate_panel(cfg, repo, body.date)


@router.post("/api/investigate/read")
def investigate_read(
    cfg: Cfg, repo: Repo, body: api.InvestigateReadRequest
) -> api.InvestigatePanel:
    """Take the file in as today's submission.

    Explicit rather than automatic on every save. What is submitted has to
    be something you decided to hand in -- the editor writes on `:w` as a
    matter of course, and an autosaved half-sentence becoming "the day's
    work" would make the snapshot meaningless.
    """
    path = _investigation_file(cfg, repo, body.date)
    text = investigate.read_file(path)
    if not investigate.body(text):
        raise ValueError("the file is still empty — write something first")
    repo.record_write_up(body.date, text)
    return _investigate_panel(cfg, repo, body.date)


@router.post("/api/investigate/ballot")
def investigate_ballot(
    cfg: Cfg, repo: Repo, body: api.InvestigateBallotRequest
) -> api.InvestigatePanel:
    """Grade the day on a pasted ballot, spend the topic, file the file.

    The order is deliberate and the filing is last. Parsing can fail, the
    classification is a network call that can fail, and the elo write is
    the one thing that must not happen twice -- so the ballot is read
    first, the folder decided second, and only then does one transaction
    close the day. A failed classification costs you the paste, not a
    double-rated afternoon.

    Filing moves the file into its folder. That is a move the server does
    make -- unlike a write, it cannot lose text, and it is the whole point
    of the folder. Nothing else in the directory is touched.
    """
    ballot = investigate.parse_ballot(body.text)
    score = investigate.score_ballot(ballot)

    day = repo.investigation_day(body.date)
    if day is None:
        raise LookupError(f"nothing was drawn on {body.date}")
    topic = repo.investigation(day.investigation_id)
    if topic is None:
        raise LookupError(f"investigation {day.investigation_id} is missing")

    root = cfg.path("investigations")
    folder, _ = content.file_investigation(
        cfg, body.date, topic.topic, investigate.known_folders(root, cfg.investigate.folders)
    )
    # Past the threshold the folder grows sub-folders rather than a
    # sixtieth flat file. Only this write-up is placed; nothing already in
    # there is moved -- see `investigate.needs_splitting`.
    sub = None
    if investigate.needs_splitting(root, folder, cfg.investigate.split_at):
        sub, _ = content.file_investigation(
            cfg,
            body.date,
            f"{topic.topic} (within {folder})",
            investigate.subfolders_of(root, folder),
        )

    _, event = repo.score_investigation(body.date, ballot, score, cfg.investigate.anchor, folder)

    if topic.path:
        moved = investigate.move_write_up(
            root / topic.path, investigate.filed_path(root, folder, sub, root / topic.path)
        )
        repo.relocate_investigation(topic.id, moved.relative_to(root).as_posix())

    log.info(
        "investigation %s scored %d/%d, filed under %s: %s -> %s",
        body.date,
        round(score * investigate.MAX_SCORE),
        investigate.MAX_SCORE,
        f"{folder}/{sub}" if sub else folder,
        event.rating_before,
        event.rating_after,
    )
    return _investigate_panel(cfg, repo, body.date)


@router.websocket("/api/investigate/term")
async def investigate_term(ws: WebSocket) -> None:
    """A real editor, on a real pty, in the panel.

    Which file it opens is the only thing this route decides; everything
    else about an editor socket is in `serve_editor` below, shared with
    the theorem recall boxes. Nothing the client sends is ever interpreted
    as a path, an argument or a command -- the date in the query string
    chooses a row, and the row chooses the file.
    """

    def open_file(cfg: Settings, repo: Repository, params: Any) -> tuple[Path, Path]:
        date = dt.date.fromisoformat(params.get("date", ""))
        return _investigation_file(cfg, repo, date), cfg.path("investigations")

    await serve_editor(ws, open_file)
