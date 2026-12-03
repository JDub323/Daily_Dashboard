"""A meal's questions: Claude Code on the laptop looks at a photo or a
described meal as soon as it lands, and asks on the phone what the photo
cannot show.

Asked for 2026-11-27, after the eat-tab mock. A photo was already the easiest
way in, and describing a plate ("chipotle bowl, double chicken, no beans")
beat searching for it, but the scheduled photo batch could only guess at what
a picture hides -- whether the salad had oil on it, whether those were protein
pancakes -- and it answered hours later. He picked Claude Code on the laptop
over an hourly batch and over a paid call per photo: free under his plan, and
an answer in about a minute.

Two rounds, each one `claude -p` run off the request path:

1. **Round one** reads the photo (or the words), his plates and when he last
   ate each, and the dining hall's menu for that meal. It answers with "same
   as your <plate> on <day>?" when the photo looks like one of his plates, up
   to four tap questions about what changes the numbers, and a first estimate
   assuming the likeliest answer to each. Nothing to ask, or a big shared
   meal (`rough`), and that estimate is applied at once.
2. **His answers.** "Same" logs the meal as that plate with its portions read
   off the photo (`refine`) and asks nothing else -- no second run. No answers
   ("just estimate") applies the first estimate. Otherwise **round two** runs
   with the questions and answers and writes the final estimate; an answer
   that changes one of his plates becomes a variation of it, so the next one
   is a tap and asks nothing.

Every estimate is a `plates.PlateFile` -- the photo batch's own shape, checked
by the same `photos.check_file` and applied by `plates.apply` -- so a meal
from here and a meal from the batch end up the same: a plate, with numbers.

Nothing here may lose a meal. Claude Code not installed, not signed in, slow,
or answering nonsense: the ask is `failed`, says why on the phone, and the
meal waits for the scheduled batch exactly as it did before this existed. A
round two that fails applies round one's estimate. Questions he never answers
are settled with round one's estimate after `[ask].answer_hours`.
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import dining, llm, logs, photos, plates, recall
from .config import Settings
from .db.connection import transaction
from .db.repository import Repository
from .models import api
from .models import domain as d
from .models.common import AskState, MealSlug, PhotoState

log = logs.get(__name__)


class AskError(Exception):
    """Claude Code could not answer. The message is shown on the phone."""


Runner = Callable[[Settings, str, Path], str]
"""Runs one prompt in a folder and returns Claude's final text. `claude` below
is the real one; the tests pass their own."""


# --- what Claude Code answers ----------------------------------------------------


class _Loose(BaseModel):
    """The envelope Claude writes around the plate file: unknown keys are let
    go, because a stray `"notes"` should not cost him his questions. What is
    inside it -- the plate file and the questions -- stays strict."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class SameAs(_Loose):
    plate: MealSlug
    when: str | None = Field(default=None, max_length=24)
    items: list[d.PlateItem] = Field(default_factory=list, max_length=40)
    """That plate's items with the portions seen in the photo, under the
    plate's own item names -- what a "same" writes back as `refine`."""


class RoundOne(_Loose):
    same_as: SameAs | None = None
    questions: list[api.AskQuestion] = Field(default_factory=list, max_length=4)
    estimate: plates.PlateFile


class Asked(_Loose):
    """What the `questions` column holds: what the phone shows."""

    same_as: api.AskSame | None = None
    questions: list[api.AskQuestion] = Field(default_factory=list)
    same_items: list[d.PlateItem] = Field(default_factory=list)


# --- running Claude Code ----------------------------------------------------------


def claude(cfg: Settings, prompt: str, cwd: Path) -> str:
    """One headless Claude Code run: the prompt on stdin, the Read tool only
    (it is how a picture is looked at), and the final text back. Runs without
    `ANTHROPIC_API_KEY` (see `llm.claude_env`) so it is on the plan's usage."""
    found = llm.claude_binary(cfg.ask.command)
    if found is None:
        raise AskError("Claude Code is not installed in WSL")
    cmd = [found, "-p", "--output-format", "json", "--allowedTools", "Read", "--max-turns", "6"]
    if cfg.ask.model:
        cmd += ["--model", cfg.ask.model]
    try:
        done = subprocess.run(
            cmd,
            input=prompt,
            cwd=cwd,
            env=llm.claude_env(),
            capture_output=True,
            text=True,
            timeout=cfg.ask.timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise AskError("Claude Code took too long") from e
    except OSError as e:
        raise AskError(f"Claude Code would not start: {e}") from e
    try:
        out = json.loads(done.stdout)
    except ValueError as e:
        said = (done.stderr or done.stdout).strip().splitlines()
        raise AskError((said[-1] if said else f"claude exited {done.returncode}")[:150]) from e
    if out.get("is_error") or out.get("subtype") != "success":
        raise AskError(str(out.get("result") or out.get("subtype") or "Claude Code failed")[:150])
    return str(out.get("result") or "")


def _json(text: str) -> Any:
    """The one JSON object in a reply, fences and a sentence around it or not."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the answer")
    return json.loads(text[start : end + 1])


# --- the prompts ------------------------------------------------------------------


ROUND_ONE = """\
A meal was just logged on his phone for his food log. Look at it and answer
with ONE JSON object and nothing else -- no prose, no code fence.

{look}

The JSON has three keys:

- `same_as`: when this is very likely one of his `plates` as listed (the same
  food -- portions can differ), `{{"plate": slug, "when": when he last had it,
  e.g. "Tuesday" or "Nov 20", from `recent`, "items": [...]}}`, where items are
  that plate's items with the portions as you see them, under the plate's own
  item names. Otherwise null. It is asked first, and a yes skips every other
  question, so only when you are fairly sure.
- `questions`: at most 4, ONLY things that change the numbers by about 50 kcal
  or 10 g of protein or more and that the photo and words cannot show: how it
  was cooked (grilled / breaded / fried), hidden fat (oil, butter, dressing and
  how much), what something is ("protein pancakes or plain?"), a count the
  photo hides, the sauce. Each `{{"id": short_snake_case, "text": under 80
  chars, "choices": 2-4 short answers, likeliest first}}`. Never ask what the
  words already say, never about size or hunger. An empty list when the photo
  makes it plain -- asking costs him a tap, so ask only what is worth it.
- `estimate`: your best answer assuming the FIRST choice of every question, as
  a plate file in the `schema` with exactly one `photos` entry, for meal_id
  {meal_id}. Follow the `brief` (steps 1-5) and the `rules`.

{rough}
The context:
{context}
"""

ROUND_TWO = """\
A meal was logged on his phone, you asked him about it, and he answered. Write
the final estimate: ONE JSON object and nothing else -- a plate file in the
`schema`, with exactly one `photos` entry, for meal_id {meal_id}. Follow the
`brief` (steps 1-5) and the `rules`.

{look}

Your questions and his answers:
{answers}

Your first estimate, which assumed the first choice of each:
{draft}

Where an answer makes this one of his plates with a real difference ("oil and
vinegar" on his chicken salad), make it a variation -- slug
"<parent>.<what_differs>", label the answer in a few words, its own full item
list -- so the next one is a tap and nothing is asked.

The context:
{context}
"""

ROUGH = """\
This is a BIG SHARED MEAL (`rough`): a holiday dinner or a buffet, too much to
itemise. His words say what there was and how much of it he ate. Set
`same_as` null and `questions` empty, and estimate one plate of the likely
dishes scaled by how much he ate, every confidence 0.4 or under, as a new
plate with a label naming the occasion.
"""


def _look(meal: dict[str, Any]) -> str:
    words = f'His words: "{meal["note"]}"' if meal["note"] else "He wrote no words."
    if meal["file"]:
        return f"The photo is the file `{meal['file']}` in this folder -- Read it. {words}"
    return f"There is no photo; it was described in words alone. {words}"


def context(cfg: Settings, repo: Repository, meal: dict[str, Any]) -> dict[str, Any]:
    """What either round needs to know: the meal, his plates, when he last had
    each around this time of day, and the dining hall's menu for the meal."""
    date: dt.date = meal["date"]
    slots = recall.spans(cfg.feel.meals)
    slot = photos._slot(slots, meal["hour"], meal["minute"])
    menus = photos._menus(cfg, {date})
    labels = {slug: label for slug, label, _ in repo.meal_names()}
    recent = [
        {
            "plate": m.preset,
            "label": labels.get(m.preset, m.preset),
            "date": m.date.isoformat(),
            "weekday": m.date.strftime("%A"),
            "hour": m.hour,
        }
        for m in reversed(repo.named_meals(date + dt.timedelta(days=1)))
        if m.date >= date - dt.timedelta(days=28) and abs(m.hour - meal["hour"]) <= 3
    ][:15]
    return {
        "meal": {
            "meal_id": meal["meal_id"],
            "date": date.isoformat(),
            "weekday": date.strftime("%A"),
            "at": f"{meal['hour']:02d}:{meal['minute'] or 0:02d}",
            "slot": slot,
            "words": meal["note"],
            "rough": meal["rough"],
        },
        "recent": recent,
        "plates": photos.plate_list(repo),
        "menu": dining.context(menus.get(date), slot),
        "brief": photos.BRIEF,
        "rules": photos.RULES,
        "schema": photos.SCHEMA,
    }


# --- the two rounds ---------------------------------------------------------------


_running: set[int] = set()
_lock = threading.Lock()


def start(cfg: Settings, db: Any, meal_id: int, run: Runner | None = None) -> bool:
    """Round one for a meal that just landed, on a thread. True if it started."""
    if not cfg.ask.enabled:
        return False
    repo = Repository(db.conn)
    meal = repo.photo_meal(meal_id)
    if meal is None or meal["state"] is not PhotoState.waiting or repo.ask_row(meal_id):
        return False
    repo.set_ask(meal_id, AskState.thinking, round=1)
    _spawn(meal_id, lambda: round_one(cfg, Repository(db.conn), meal_id, run or claude))
    return True


def _spawn(meal_id: int, job: Callable[[], None]) -> None:
    with _lock:
        _running.add(meal_id)

    def go() -> None:
        try:
            job()
        except Exception:  # a background run must never die loud
            log.exception("ask: meal %d", meal_id)
        finally:
            with _lock:
                _running.discard(meal_id)

    threading.Thread(target=go, name=f"ask-{meal_id}", daemon=True).start()


def round_one(cfg: Settings, repo: Repository, meal_id: int, run: Runner) -> AskState:
    meal = repo.photo_meal(meal_id)
    if meal is None:
        return AskState.failed
    prompt = ROUND_ONE.format(
        look=_look(meal),
        meal_id=meal_id,
        rough=ROUGH if meal["rough"] else "",
        context=json.dumps(context(cfg, repo, meal), indent=1, default=str),
    )
    try:
        got = _answer(cfg, repo, meal_id, prompt, run, RoundOne)
    except AskError as e:
        log.warning("ask: meal %d round one: %s", meal_id, e)
        repo.set_ask(meal_id, AskState.failed, said=str(e)[:200])
        return AskState.failed
    names = {slug: label for slug, label, _ in repo.meal_names()}
    same = got.same_as if got.same_as and got.same_as.plate in names else None
    if meal["rough"] or (same is None and not got.questions):
        return _settle(repo, meal_id, got.estimate, meal["date"])
    asked = Asked(
        same_as=api.AskSame(plate=same.plate, label=names[same.plate][:50], when=same.when)
        if same
        else None,
        questions=got.questions,
        same_items=same.items if same else [],
    )
    repo.set_ask(
        meal_id,
        AskState.asked,
        questions=asked.model_dump_json(),
        draft=got.estimate.model_dump_json(),
    )
    return AskState.asked


def answer(
    cfg: Settings, db: Any, repo: Repository, body: api.AskAnswerRequest, run: Runner | None = None
) -> AskState | None:
    """His answers to one meal's questions. A resend out of the phone's queue,
    or an answer to questions already settled, changes nothing (None)."""
    row = repo.ask_row(body.meal_id)
    if row is None or row["state"] != AskState.asked.value:
        return None
    asked = Asked.model_validate_json(row["questions"])
    draft = plates.PlateFile.model_validate_json(row["draft"])
    meal = repo.photo_meal(body.meal_id)
    if meal is None:
        return None
    if body.same and asked.same_as is not None:
        repo.set_ask(body.meal_id, AskState.thinking, answers=json.dumps({"same": True}))
        return _settle(repo, body.meal_id, same_file(asked, draft, body.meal_id), meal["date"])
    choices = {q.id: set(q.choices) for q in asked.questions}
    answers = {k: v for k, v in body.answers.items() if v in choices.get(k, ())}
    if not answers:
        return _settle(repo, body.meal_id, draft, meal["date"])
    repo.set_ask(body.meal_id, AskState.thinking, round=2, answers=json.dumps(answers))
    _spawn(body.meal_id, lambda: round_two(cfg, Repository(db.conn), body.meal_id, run or claude))
    row = repo.ask_row(body.meal_id)
    return AskState(row["state"]) if row else None


def same_file(asked: Asked, draft: plates.PlateFile, meal_id: int) -> plates.PlateFile:
    """ "Yes, the same": the meal becomes that plate, with the first estimate's
    size, quality and flags, and the plate's portions as the photo showed
    them -- a refine, which never touches an item he typed."""
    assert asked.same_as is not None
    slug = asked.same_as.plate
    seen = next((p for p in draft.photos if p.meal_id == meal_id), None)
    photo = plates.PhotoEstimate(
        meal_id=meal_id,
        plate=slug,
        size=seen.size if seen else "medium",
        quality=seen.quality if seen else 3,
        flags=seen.flags if seen else [],
    )
    entries = (
        [plates.PlateEntry(slug=slug, refine=True, items=asked.same_items)]
        if asked.same_items
        else []
    )
    return plates.PlateFile(plates=entries, photos=[photo])


def round_two(cfg: Settings, repo: Repository, meal_id: int, run: Runner) -> AskState:
    row = repo.ask_row(meal_id)
    meal = repo.photo_meal(meal_id)
    if row is None or meal is None:
        return AskState.failed
    asked = Asked.model_validate_json(row["questions"])
    answers = json.loads(row["answers"] or "{}")
    said = [
        {"question": q.text, "answer": answers[q.id]} for q in asked.questions if q.id in answers
    ]
    if asked.same_as is not None:
        said.insert(0, {"question": f"Same as your {asked.same_as.label}?", "answer": "no"})
    prompt = ROUND_TWO.format(
        look=_look(meal),
        meal_id=meal_id,
        answers=json.dumps(said, indent=1),
        draft=row["draft"],
        context=json.dumps(context(cfg, repo, meal), indent=1, default=str),
    )
    draft = plates.PlateFile.model_validate_json(row["draft"])
    try:
        file = _answer(cfg, repo, meal_id, prompt, run, plates.PlateFile)
    except AskError as e:
        # His answers are lost to this meal, its numbers are not: the first
        # estimate is still a fair one.
        log.warning("ask: meal %d round two: %s -- the first estimate stands", meal_id, e)
        return _settle(repo, meal_id, draft, meal["date"], said=f"used the first guess: {e}")
    return _settle(repo, meal_id, file, meal["date"])


def _answer(
    cfg: Settings, repo: Repository, meal_id: int, prompt: str, run: Runner, shape: type[Any]
) -> Any:
    """Run a prompt, read the answer as `shape`, and check its plate file --
    with one second try that is told what was wrong, because a slug with a
    capital letter should not cost him his questions."""
    cwd = cfg.path("photos")
    cwd.mkdir(parents=True, exist_ok=True)
    asking = prompt
    for attempt in (1, 2):
        text = run(cfg, asking, cwd)
        try:
            got = shape.model_validate(_json(text))
            file = got.estimate if isinstance(got, RoundOne) else got
            assert isinstance(file, plates.PlateFile)
            problems = _problems(repo, file, meal_id)
        except (ValueError, ValidationError) as e:
            problems = [str(e)[:600]]
        if not problems:
            return got
        log.info("ask: meal %d answer %d had problems: %s", meal_id, attempt, problems)
        asking = (
            f"{prompt}\n\nYour last answer was:\n{text[:6000]}\n\nIt had these problems:\n"
            + "\n".join(f"- {p}" for p in problems)
            + "\n\nAnswer again, corrected: the JSON object only."
        )
    raise AskError("Claude's answer did not check out")


def _problems(repo: Repository, file: plates.PlateFile, meal_id: int) -> list[str]:
    out = photos.check_file(file, repo)
    if [p.meal_id for p in file.photos] != [meal_id]:
        out.append(f"`photos` must have exactly one entry, for meal_id {meal_id}")
    return out


def _settle(
    repo: Repository, meal_id: int, file: plates.PlateFile, date: dt.date, said: str | None = None
) -> AskState:
    """Apply an estimate and close the ask. A meal deleted meanwhile is let go."""
    if repo.photo_meal(meal_id) is None:
        return AskState.failed
    with transaction(repo.conn):
        plates.apply(repo, file, date)
    repo.set_ask(meal_id, AskState.done, said=said)
    return AskState.done


# --- on every panel read ----------------------------------------------------------


def tidy(cfg: Settings, repo: Repository, now: dt.datetime | None = None) -> None:
    """Close what nobody will: a run the server lost to a restart (thinking
    long past its timeout, with no thread) and questions left unanswered for
    `answer_hours`. Both fall back to an estimate that exists -- round one's --
    or, with none, to the photo batch."""
    now = now or dt.datetime.now()
    lost = dt.timedelta(seconds=cfg.ask.timeout_seconds * 2 + 60)
    patience = dt.timedelta(hours=cfg.ask.answer_hours)
    for row in repo.asks_since(dt.date.min, open_only=True):
        age = now - dt.datetime.fromisoformat(row["updated"])
        with _lock:
            running = row["meal_id"] in _running
        if row["state"] == AskState.thinking.value and not running and age > lost:
            if row["draft"]:
                draft = plates.PlateFile.model_validate_json(row["draft"])
                _settle(repo, row["meal_id"], draft, row["date"], said="the laptop lost the run")
            else:
                repo.set_ask(row["meal_id"], AskState.failed, said="the laptop lost the run")
        elif row["state"] == AskState.asked.value and age > patience:
            draft = plates.PlateFile.model_validate_json(row["draft"])
            _settle(repo, row["meal_id"], draft, row["date"], said="not answered")


def panel(repo: Repository, today: dt.date) -> list[api.MealAsk]:
    """What the phone shows: today's asks that are thinking, asked or failed,
    and yesterday's still asked."""
    out = []
    for row in repo.asks_since(today - dt.timedelta(days=1)):
        state = AskState(row["state"])
        if state is AskState.done or (row["date"] < today and state is not AskState.asked):
            continue
        # A failed one stays up only until the batch has done the meal.
        if state is AskState.failed and row["photo"] != PhotoState.waiting.value:
            continue
        asked = Asked.model_validate_json(row["questions"]) if row["questions"] else Asked()
        out.append(
            api.MealAsk(
                meal_id=row["meal_id"],
                state=state,
                same_as=asked.same_as if state is AskState.asked else None,
                questions=asked.questions if state is AskState.asked else [],
                said=row["said"],
            )
        )
    return out
