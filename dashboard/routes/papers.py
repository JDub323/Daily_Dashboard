"""Today's papers and the reading queue."""

from __future__ import annotations

from fastapi import APIRouter

from .. import feeds, interests, logs, state
from ..deps import Cfg, Fetch, Repo, Today
from ..models import api
from ..models.common import PaperStatus

log = logs.get(__name__)


router = APIRouter()

# -- papers ------------------------------------------------------------


@router.get("/api/papers/today")
def papers_today(cfg: Cfg, repo: Repo, fetch: Fetch, date: Today) -> api.PapersPanel:
    """Surface the day's arXiv candidate, once per day and never twice.

    Two changes from taking `candidates[0]`. Papers already in the table
    are skipped, which is what stops a quiet day on arXiv re-serving
    yesterday's top entry -- it was surfaced twice and marked read twice
    before this. And the remainder is ranked by `interests.md`, so the
    pick is the most wanted unseen candidate rather than merely the
    newest one.
    """
    if repo.surfaced_paper(date) is None:
        seen = repo.paper_links()
        # `.value`: the reading panel shows a stored row, so it has no use
        # for the fetch's freshness — the candidate list is upstream of
        # what is on screen, not the thing on screen.
        candidates = fetch.papers(date).value
        unseen = [p for p in candidates if p.link not in seen]
        if not unseen:
            # Every candidate already triaged. Surfacing nothing is the
            # honest answer and the one that was asked for -- re-showing a
            # paper you have read is the whole complaint. The panel says
            # so; the usual cause is an over-narrow [arxiv].query.
            log.warning(
                "all %d arXiv candidates have been surfaced before; nothing new today",
                len(candidates),
            )
            return state.papers_panel(repo, date)

        profile = interests.load(cfg.path("interests"))
        entry = interests.rank(unseen, profile, text_of=lambda p: (p.title, p.summary or ""))[0]
        if not profile.empty:
            log.info("arXiv pick %r scored %.1f", entry.title[:60], profile.score(entry.title))

        repo.add_paper(
            api.Paper(
                title=entry.title,
                link=entry.link,
                summary=entry.summary,
                published=entry.published,
                status=PaperStatus.surfaced,
                surfaced_on=date,
                added=date,
            )
        )
    return state.papers_panel(repo, date)


@router.post("/api/paper/triage")
def paper_triage(repo: Repo, body: api.PaperTriageRequest) -> api.PapersPanel:
    paper = repo.surfaced_paper(body.date)
    if paper is None or paper.id is None:
        raise LookupError(f"no paper surfaced on {body.date}")
    status = PaperStatus(body.mark)
    pos = repo.next_queue_pos() if status is PaperStatus.queued else None
    repo.set_paper_status(paper.id, status, pos)
    return state.papers_panel(repo, body.date)


@router.post("/api/paper/queue")
def paper_queue(repo: Repo, body: api.PaperQueueRequest) -> api.PapersPanel:
    # Normalised on the way in so the paste box and the arXiv feed agree
    # on what "the same paper" means, and checked before the insert so a
    # re-paste is a 409 naming the paper rather than a 500 from the new
    # UNIQUE index.
    url = feeds.normalize_link(str(body.url))
    existing = repo.paper_by_link(url)
    if existing is not None:
        raise ValueError(f"already in the list as {existing.status.value}: {existing.title}")
    repo.add_paper(
        api.Paper(
            title=body.title or url.removeprefix("https://").removeprefix("http://"),
            link=url,
            status=PaperStatus.queued,
            added=body.date,
            queue_pos=repo.next_queue_pos(),
        )
    )
    return state.papers_panel(repo, body.date)


@router.post("/api/paper/queue/action")
def paper_queue_action(repo: Repo, body: api.PaperQueueActionRequest) -> api.PapersPanel:
    if body.action == "up":
        repo.promote_in_queue(body.paper_id)
    elif body.action == "read":
        repo.set_paper_status(body.paper_id, PaperStatus.cleared)
    else:
        repo.set_paper_status(body.paper_id, PaperStatus.skipped)
    return state.papers_panel(repo, body.date)
