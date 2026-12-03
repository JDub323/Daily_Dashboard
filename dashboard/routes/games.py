"""The daily small games: chess, the word of the day, spelling, the trick of
the day, and the Wordle and PokeDoku results typed in from elsewhere.
"""

from __future__ import annotations

from fastapi import APIRouter

from .. import content, logs, spelling, state, tricks
from ..deps import Cfg, Fetch, Repo, Today
from ..models import api
from ..models.common import Track
from ..models.domain import PokedokuResult, WordleResult

log = logs.get(__name__)


def _domain_wordle(body: api.WordleLogRequest) -> WordleResult:
    return WordleResult(**body.model_dump())


def _domain_pokedoku(body: api.PokedokuLogRequest) -> PokedokuResult:
    return PokedokuResult(**body.model_dump())


router = APIRouter()

# -- chess -------------------------------------------------------------


@router.post("/api/chess/new")
def chess_new(repo: Repo, fetch: Fetch, body: api.ChessNewRequest) -> api.ChessPanel:
    puzzle = fetch.chess_puzzle(repo.current_rating(Track.chess))
    repo.upsert_puzzle(puzzle)
    repo.open_chess_attempt(body.date, puzzle.id)
    return state.chess_panel(repo, body.date)


@router.post("/api/chess/finish")
def chess_finish(repo: Repo, body: api.ChessFinishRequest) -> api.ChessPanel:
    repo.finish_chess(body.date, body.outcome)
    return state.chess_panel(repo, body.date)


# -- word --------------------------------------------------------------


@router.post("/api/word/today")
def word_today(cfg: Cfg, repo: Repo, body: api.WordTodayRequest) -> api.WordOfDay:
    existing = repo.word(body.date)
    if existing:  # already paid for today
        return existing
    return repo.upsert_word(content.word_of_day(cfg, repo, body.date))


@router.post("/api/word/sentences")
def word_sentences(repo: Repo, body: api.WordSentencesRequest) -> api.WordOfDay:
    repo.set_sentences(body.date, body.sentences)
    word = repo.word(body.date)
    if word is None:
        raise LookupError(f"no word of the day on {body.date}")
    return word


@router.post("/api/word/check")
def word_check(cfg: Cfg, repo: Repo, body: api.WordCheckRequest) -> api.WordCheckResponse:
    grade = content.grade_sentences(cfg, body.date, body.word, body.sentences)
    repo.set_sentences(body.date, body.sentences)
    repo.set_grade(body.date, grade)
    return api.WordCheckResponse(grade=grade)


# -- spelling ----------------------------------------------------------
#
# Free, like the investigation: five words come off a curated pool, and the only
# work here is choosing them and comparing strings.


@router.post("/api/spelling/new")
def spelling_new(cfg: Cfg, repo: Repo, body: api.SpellingNewRequest) -> api.SpellingPanel:
    """Draw today's words, or hand back the ones already drawn.

    A POST rather than a GET-that-writes, unlike the theorem draw. Hearing
    a word *is* the test here, so a round that could be re-requested is one
    you could reroll until you got five you knew — and `open_spelling_round`
    makes that impossible, but the verb should say so too.
    """
    if not cfg.spelling.enabled:
        raise LookupError("the spelling bee is not configured")
    existing = repo.spelling_round(body.date)
    if existing is not None:
        return state.spelling_panel(cfg, repo, body.date)

    pool = spelling.load_pool(cfg.path("spelling"))
    if not pool:
        raise LookupError(f"no words in the spelling pool at {cfg.path('spelling')}")
    seen = {
        word: spelling.Seen(last_seen=last, missed=missed)
        for word, (last, missed) in repo.spelling_seen().items()
    }
    words = spelling.draw(pool, seen, cfg.spelling, body.date)
    if not words:
        raise LookupError("the spelling pool has no usable words for today's ladder")
    repo.open_spelling_round(body.date, words)
    return state.spelling_panel(cfg, repo, body.date)


@router.post("/api/spelling/submit")
def spelling_submit(cfg: Cfg, repo: Repo, body: api.SpellingSubmitRequest) -> api.SpellingPanel:
    """Mark the round and rate every word.

    Marking is server-side: the client posts what was typed and nothing
    else. The words are in its payload — they have to be, for the browser
    to say them out loud — but the *score* is not its to decide, which is
    the same split `/api/math/finish` uses.
    """
    round_ = repo.spelling_round(body.date)
    if round_ is None:
        raise LookupError(f"no spelling round on {body.date}")
    marks = spelling.mark(round_.words, body.answers)
    _, events = repo.finish_spelling(body.date, body.answers, marks)
    log.info(
        "spelling %s: %d/%d, %s -> %s",
        body.date,
        sum(marks),
        len(marks),
        events[0].rating_before if events else "-",
        events[-1].rating_after if events else "-",
    )
    return state.spelling_panel(cfg, repo, body.date)


# -- the trick of the day ----------------------------------------------
#
# One generation buys the whole cell, and the marking is a string compare
# rather than eight gradings -- see `dashboard/tricks.py`. That generation
# is the 3am task's, so nothing on this route can spend: the only paid call
# left in the feature is the challenge grader, and only when the challenge
# is actually attempted.


@router.post("/api/trick/new")
def trick_new(cfg: Cfg, repo: Repo, body: api.TrickNewRequest) -> api.TricksPanel:
    """Draw today's trick from the overnight batch, which is its only source.

    Still a POST rather than a GET-that-writes, though the old reason is
    gone -- it used to be able to reach a paid generation, and a GET that
    spends money is one a reload can spend twice. What is left is that this
    writes: it opens the day's round. `next_trick` is idempotent per day, so
    the boot gather calling it on every page load is a no-op after the first.

    A morning with no file is a `ContentError`, which is the same 502 and
    the same shape of message the math problem gives on a night the task
    missed: what did not happen, and what to run to fix it by hand.
    """
    if not cfg.tricks.enabled:
        raise LookupError("the trick of the day is not configured — see [tricks] in config.toml")
    content.next_trick(cfg, repo, body.date)
    return state.tricks_panel(cfg, repo, body.date)


@router.post("/api/trick/submit")
def trick_submit(cfg: Cfg, repo: Repo, body: api.TrickSubmitRequest) -> api.TricksPanel:
    """Mark the set and rate it.

    Marking is server-side and the answers were never sent: the panel posts
    what was typed, and until this call returns it has not seen a single
    canonical answer. That is the difference from the spelling bee, whose
    words have to be in the payload for the browser to say them out loud --
    here there is no such bargain to strike.
    """
    round_ = repo.trick_round(body.date)
    if round_ is None:
        raise LookupError(f"no trick round on {body.date}")
    marks = tricks.mark(round_.problems, body.answers)
    anchor = cfg.tricks.set_anchor([p.band for p in tricks.marked_problems(round_.problems)])
    closed, event = repo.finish_trick(body.date, body.answers, marks, anchor)
    log.info(
        "trick %s (%s): %d/%d, %s -> %s",
        body.date,
        event.ref,
        closed.correct,
        len(marks),
        event.rating_before,
        event.rating_after,
    )
    return state.tricks_panel(cfg, repo, body.date)


@router.post("/api/trick/challenge")
def trick_challenge(cfg: Cfg, repo: Repo, body: api.TrickChallengeRequest) -> api.TricksPanel:
    """Grade the optional problem, and let it move the trick rating.

    The grading happens before the transaction, as `/api/theorem/recall`
    does: it is a network call of a few seconds, and holding SQLite's write
    lock across one would block every other write in the app for its
    duration. The double-submit guard is in the UPDATE's WHERE clause, so
    the worst a concurrent second post can do is pay for a grading whose
    result is then rejected.
    """
    round_ = repo.trick_round(body.date)
    if round_ is None:
        raise LookupError(f"no trick round on {body.date}")
    if round_.challenge_ok is not None:
        raise ValueError(f"the challenge on {body.date} was already graded")
    problem = tricks.challenge_of(round_.problems)
    if problem is None:
        raise LookupError(f"the set on {body.date} has no challenge problem")
    trick = repo.trick(round_.trick_id)
    if trick is None:
        raise LookupError(f"trick {round_.trick_id} is missing")

    grade = content.grade_challenge(cfg, body.date, trick, problem, body.answer)
    repo.record_challenge(body.date, body.answer, grade, cfg.tricks.anchor_for(tricks.CHALLENGE))
    return state.tricks_panel(cfg, repo, body.date)


@router.get("/api/trick/archive")
def trick_archive(repo: Repo, date: Today) -> api.TrickArchiveResponse:
    """Past sets, with their answers and worked solutions.

    Dated for one reason: a challenge is answerable on the day it is set,
    so its answer is withheld on today's row and shown on every other. Only
    the browser knows which row is today's.
    """
    return state.trick_archive(repo, date)


# -- games -------------------------------------------------------------


@router.post("/api/games/wordle")
def games_wordle(repo: Repo, body: api.WordleLogRequest) -> api.GamesPanel:
    repo.upsert_wordle(_domain_wordle(body))
    return state.games_panel(repo, body.date)


@router.post("/api/games/pokedoku")
def games_pokedoku(repo: Repo, body: api.PokedokuLogRequest) -> api.GamesPanel:
    repo.upsert_pokedoku(_domain_pokedoku(body))
    return state.games_panel(repo, body.date)
