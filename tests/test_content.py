"""Every paid generation writes a line to metrics.jsonl.

The math problem always did. The word, the grader, the theorem card and the
topic links did not: they called `llm.json_call` straight through and were
invisible to the log while billing to the same API key. These tests are the
guard against that regressing, which it will, because adding a new prompt is
easy and remembering the log is not.

No test here makes a network call — `llm.call` is stubbed and the assertions
are about what got written, not what the model said.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import pytest

from dashboard import content, llm
from dashboard.models import domain as d

from .conftest import TODAY

COMPUTE_DAY = TODAY + dt.timedelta(days=1)
"""A Monday. `TODAY` is a Sunday, which `[math.week]` now spends reading, so
the tests that serve a problem cannot use it."""


@pytest.fixture
def paid(monkeypatch):
    """Stub `llm.call` with a fixed reply and a fixed bill.

    Fills the caller's `metrics` rather than only returning one — that is
    exactly the contract the cost log depends on, so a stub that skipped it
    would let the real regression through.

    `paid["reply"]` answers every call. `paid["replies"]` is a queue for the
    generations that can happen more than once — the word resamples when it
    lands on one you have already had — and falls back to `reply` when it runs
    dry. Every prompt sent is kept in `paid["prompts"]` and every system in
    `paid["systems"]`, which is how the do-not-repeat list and what the grader
    was told are asserted on without reaching into the module under test for
    the string.
    """
    payloads: dict[str, Any] = {"prompts": [], "systems": []}

    def fake_call(settings, system, user, *, metrics=None, **kw):
        m = metrics if metrics is not None else llm.Metrics()
        m.input_tokens += 1_000
        m.output_tokens += 500
        m.web_searches += 1
        payloads["prompts"].append(user)
        payloads["systems"].append(system)
        queue = payloads.get("replies")
        return json.dumps(queue.pop(0) if queue else payloads["reply"]), m

    monkeypatch.setattr(llm, "call", fake_call)
    return payloads


def on_the_api(settings):
    """The paid backend, for the tests that price a call: on Claude Code a
    generation is logged at $0 by design."""
    return settings.model_copy(update={"llm": settings.llm.model_copy(update={"backend": "api"})})


def a_word(date, word: str) -> d.WordOfDay:
    """A stored word of the day. Only the date and the word matter here."""
    return d.WordOfDay(date=date, word=word, pos="noun", definition="d")


def lines(settings) -> list[dict]:
    path = settings.path("metrics")
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_the_word_of_the_day_is_logged(settings, repo, paid):
    settings = on_the_api(settings)
    paid["reply"] = {"word": "eldritch", "pos": "adj.", "definition": "weird, otherworldly"}
    content.word_of_day(settings, repo, TODAY)

    (entry,) = lines(settings)
    assert entry["kind"] == "word"
    assert entry["ok"] is True
    assert entry["date"] == TODAY.isoformat()
    assert entry["metrics"]["input_tokens"] == 1_000
    assert entry["est_cost_usd"] > 0


def test_sentence_grading_is_logged(settings, paid):
    paid["reply"] = {
        "distinct": True,
        "per_sentence": [{"ok": True, "note": "fine"}] * 5,
        "verdict": "good",
    }
    content.grade_sentences(settings, TODAY, "eldritch", ["a", "b", "c", "d", "e"])

    (entry,) = lines(settings)
    assert entry["kind"] == "word-grade"
    assert entry["ok"] is True


def test_the_theorem_card_is_logged_with_its_topic(settings, paid):
    paid["reply"] = {"name": "Cauchy-Schwarz", "statement": "$|<x,y>|^2 \\le ...$", "topic": None}
    content.theorem_card(settings, TODAY)

    (entry,) = lines(settings)
    assert entry["kind"] == "theorem"
    assert entry["topic"] == settings.math.topic_for(TODAY)


# --- which rating difficulty is pitched at ---------------------------------


def _rate(repo, area, day_offset, score):
    """One finished result in `area`, so it has a rating of its own.

    `day_offset` is passed rather than derived: one attempt per date is a
    primary key, so two results landing on the same day silently overwrite
    each other and the test measures fewer events than it set up.
    """
    import datetime as dt

    from dashboard.models import domain as d
    from dashboard.models.common import MathOutcome

    p = repo.add_problem(
        d.MathProblem(
            source=f"seeded problem {day_offset}",
            tier="aime-late",
            anchor=1500,
            statement="s",
            answer="a",
            hints=["1", "2", "3"],
            model="test",
            generated_at=dt.datetime(2026, 7, 26, 9, 0),
            topic="t",
            area=area,
        )
    )
    day = TODAY - dt.timedelta(days=day_offset + 1)
    repo.open_math_attempt(day, p.id)
    repo.finish_math(day, MathOutcome.solved if score else MathOutcome.failed)


def test_the_target_rating_is_the_area_not_the_pool(settings, repo):
    """The whole point: strong overall and weak at this week's area should
    produce a problem aimed at the weak number."""
    area = settings.math.area_for(TODAY)
    assert area is not None
    other = "geometry" if area != "geometry" else "algebra"

    for i in range(3):  # three failures in this week's area
        _rate(repo, area, i, score=0)
    for i in range(3, 8):  # five solves elsewhere, lifting the pool back up
        _rate(repo, other, i, score=1)

    pooled = repo.current_rating("math")
    target = content.target_rating(settings, repo, TODAY)
    assert target == repo.current_rating("math", area)
    assert target < pooled


def test_an_untouched_area_pitches_exactly_where_the_pool_does(settings, repo):
    """Week one of a new area must not suddenly serve 1500 problems to a
    1700 player -- the fallback is the pooled rating, not the seed."""
    assert content.target_rating(settings, repo, TODAY) == repo.current_rating("math")


def test_the_target_falls_back_to_the_pool_with_no_area_map(settings, repo):
    bare = settings.model_copy(update={"math": settings.math.model_copy(update={"areas": {}})})
    assert content.target_rating(bare, repo, TODAY) == repo.current_rating("math")


def test_a_generated_problem_records_its_topic_and_area(settings, repo, paid):
    paid["reply"] = {
        "source": "AIME 2011 Problem 7",
        "tier": "aime-late",
        "statement": "s",
        "answer": "1",
        "hint1": "a",
        "hint2": "b",
        "hint3": "c",
    }
    problem = content.to_problem(paid["reply"], settings, "test", TODAY)
    assert problem.topic == settings.math.topic_for(TODAY)
    assert problem.area == settings.math.area_for(TODAY)


def test_a_problem_built_without_a_date_carries_no_area(settings):
    """The batch CLI validates problems it is not serving; guessing a topic
    for them would put results in a bucket they were never drawn for."""
    raw = {
        "source": "x 1",
        "tier": "aime-late",
        "statement": "s",
        "answer": "1",
        "hint1": "a",
        "hint2": "b",
        "hint3": "c",
    }
    problem = content.to_problem(raw, settings, "test")
    assert problem.topic is None and problem.area is None


# --- undelimited LaTeX -----------------------------------------------------

VANDERMONDE_AS_STORED = (
    "\\sum_{k=0}^{r} \\binom{m}{k}\\binom{n}{r-k} = \\binom{m+n}{r}, "
    "\\quad \\text{for non-negative integers } m, n, r."
)
"""The real thing, copied out of the deck. The model returned the formula
with no `$` anywhere, so KaTeX left it as literal backslashes on the card."""


def test_a_bare_formula_is_wrapped_so_it_can_render(settings, paid):
    paid["reply"] = {
        "name": "Vandermonde's Identity",
        "statement": VANDERMONDE_AS_STORED,
        "topic": "combinatorics",
    }
    card = content.theorem_from_prompt(settings, TODAY, "vandermonde's")
    assert card.statement.startswith("$$") and card.statement.endswith("$$")
    assert VANDERMONDE_AS_STORED.strip() in card.statement


def test_a_statement_the_model_delimited_is_left_alone(settings, paid):
    """One `$` means the model made a decision; do not second-guess where the
    display breaks should go."""
    delimited = "For $n \\ge 0$: $$\\binom{m+n}{r}=\\sum_k\\binom{m}{k}\\binom{n}{r-k}.$$"
    paid["reply"] = {"name": "Vandermonde", "statement": delimited, "topic": "combinatorics"}
    assert content.theorem_from_prompt(settings, TODAY, "x").statement == delimited


def test_prose_without_maths_is_not_wrapped(settings, paid):
    plain = "Every finite integral domain is a field."
    paid["reply"] = {"name": "Wedderburn", "statement": plain, "topic": "algebra"}
    assert content.theorem_from_prompt(settings, TODAY, "x").statement == plain


def test_the_system_prompt_names_both_delimiters(settings):
    """The prompt is the actual fix; the wrapper is only the net. If this ever
    reverts to a bare "LaTeX ok", undelimited statements come back."""
    assert "$$" in content._THEOREM_SYSTEM
    assert "bare formula" in content._THEOREM_SYSTEM.lower()


# --- a recall written in LaTeX ---------------------------------------------

CAUCHY_SCHWARZ = r"$|\langle x,y\rangle| \le \|x\|\,\|y\|$ for any inner product"


def test_a_latex_recall_reaches_the_grader_as_source(settings, paid):
    """The boxes render LaTeX, so an answer can be notation now. What is sent
    is the source, not what the preview drew — and it must arrive intact, since
    every `\\` and `$` in it is load-bearing for the grader reading it."""
    paid["reply"] = {"explained": True, "applied": True, "area": "algebra", "note": "yes"}
    card = d.TheoremCard(
        name="Cauchy-Schwarz", statement="$|<x,y>|^2 \\le ...$", topic="algebra", added=TODAY
    )
    content.grade_theorem(settings, TODAY, card, CAUCHY_SCHWARZ, "an olympiad inequality")

    (prompt,) = paid["prompts"]
    assert CAUCHY_SCHWARZ in prompt


def test_the_grader_is_told_latex_is_an_acceptable_answer(settings, paid):
    """It used to be told the opposite -- "LaTeX is not wanted" -- which was
    right when the box could not render it and is a mark-down waiting to happen
    now that it can."""
    paid["reply"] = {"explained": True, "applied": True, "area": "algebra", "note": "yes"}
    card = d.TheoremCard(name="C-S", statement="s", topic="algebra", added=TODAY)
    content.grade_theorem(settings, TODAY, card, "x", "y")

    (system,) = paid["systems"]
    assert "LaTeX is not wanted" not in system
    assert "LaTeX" in system
    assert "never marked down for its markup" in system


def test_topic_links_are_logged_once_and_then_served_from_cache(settings, repo, paid):
    """`topic_info` is keyed by topic, not date, so the second call is free —
    and a free call must not write a line claiming a cost."""
    paid["reply"] = {
        "textbook": {"title": "generatingfunctionology", "url": "https://example.com/gfology"},
        "theorems": [{"title": f"t{i}", "url": f"https://example.com/{i}"} for i in range(6)],
    }
    settings = settings.model_copy(update={"topic_library": {}})  # force the generated path

    content.topic_info(settings, repo, TODAY)
    content.topic_info(settings, repo, TODAY)

    (entry,) = lines(settings)
    assert entry["kind"] == "topic"


def test_a_failed_generation_is_logged_with_the_tokens_it_burned(settings, repo, monkeypatch):
    """The expensive case. A call that spends 40k tokens and then dies is a
    real charge on the invoice; logging nothing is how the log and the console
    drift apart."""

    def dies(settings_, system, user, *, metrics=None, **kw):
        metrics.input_tokens += 40_000
        metrics.web_searches += 4
        raise llm.LlmError("the model kept pausing")

    monkeypatch.setattr(llm, "call", dies)
    settings = on_the_api(settings)

    with pytest.raises(llm.LlmError):
        content.word_of_day(settings, repo, TODAY)

    (entry,) = lines(settings)
    assert entry["ok"] is False
    assert entry["error"] == "the model kept pausing"
    assert entry["metrics"]["input_tokens"] == 40_000
    assert entry["est_cost_usd"] > 0


def test_the_hand_curated_pool_costs_nothing_and_says_so(settings, repo, monkeypatch):
    """A problem served from problems.json makes no API call, so it writes no
    metrics line at all — an empty log is the correct record of $0.00."""
    settings.path("problems").write_text(
        json.dumps(
            [
                {
                    "source": "AMC 2019 P5",
                    "tier": "amc",
                    "statement": "What is $1+1$?",
                    "answer": "2",
                    "hint1": "a",
                    "hint2": "b",
                    "hint3": "c",
                }
            ]
        ),
        encoding="utf-8",
    )

    def never(*a, **kw):
        raise AssertionError("the pool must be served before anything is paid for")

    monkeypatch.setattr(llm, "call", never)

    problem = content.next_problem(settings, repo, COMPUTE_DAY)
    assert problem.model == content.HAND_CURATED
    assert lines(settings) == []


# --- the Saturday showcase -------------------------------------------------

SATURDAY = dt.date(2026, 8, 8)
MONDAY = dt.date(2026, 8, 3)


def test_saturday_is_the_showcase_day_and_nothing_else_is(settings):
    """Asked of [math.week] now rather than of , which is the
    only thing that changed: moving the showcase is a config edit."""
    assert content.is_showcase(settings, SATURDAY)
    assert not any(
        content.is_showcase(settings, SATURDAY + dt.timedelta(days=n)) for n in range(1, 7)
    )


# What the showcase day *asks for* is asserted in `test_batch.py` now. The
# prompts that used to live here — one per weekday, built by
# `content._problem_prompt` — went with the paid generation; `batch.SHOWCASE_BRIEF`
# is the only place left that says what Saturday wants, and `is_showcase` above
# is still what decides which day that is.


def test_nothing_in_content_can_ask_for_a_math_problem(settings, repo, monkeypatch):
    """The removal, stated as a test.

    Not "the pool is preferred" -- that was already true and was never the
    guarantee. With no batch and no pool there is no fallback at all: an empty
    day raises, and `llm.call` is booby-trapped so that reaching for the API
    fails the test rather than costing $0.80.
    """

    def never(*a, **kw):
        raise AssertionError("the math problem must never reach the API")

    monkeypatch.setattr(llm, "call", never)

    with pytest.raises(content.ContentError, match="batch"):
        content.next_problem(settings, repo, COMPUTE_DAY)
    assert lines(settings) == []


def test_the_paid_generation_is_gone_not_merely_unreachable(settings):
    """A prompt left in the module is a paid path one caller away from being
    live again. The point is that there is nothing to call."""
    assert not hasattr(content, "PROBLEM_SYSTEM")
    assert not hasattr(content, "_problem_prompt")
    assert not hasattr(content, "_generate_problem")


def _batch_file(settings, date, rungs):
    path = settings.path("batches")
    path.mkdir(parents=True, exist_ok=True)
    (path / f"{date.isoformat()}.json").write_text(
        json.dumps(
            {
                "date": date.isoformat(),
                "problems": [
                    {
                        "source": f"Source {tier}",
                        "tier": tier,
                        "statement": "s",
                        "answer": "a",
                        "hints": ["1", "2", "3"],
                        "verified_url": "https://artofproblemsolving.com/x",
                    }
                    for tier in rungs
                ],
            }
        ),
        encoding="utf-8",
    )


def test_the_showcase_serves_the_hardest_rung_not_the_nearest(settings):
    """Saturday's ladder is a choice of classics rather than a difficulty
    spread, so picking the rung nearest the rating would take the tamest of
    them -- exactly the selection the day exists to stop making."""
    rungs = ["aime-late", "olympiad-easy", "putnam-late"]
    _batch_file(settings, SATURDAY, rungs)
    picked = content._from_batch(settings, SATURDAY, set(), 1500)
    assert picked.tier == "putnam-late"


def test_a_calibrated_day_still_serves_the_rung_nearest_the_rating(settings):
    """Monday and Tuesday keep the thermostat. It is the right mechanism for a
    day whose job is to be calibrated -- it was only ever wrong as the rule for
    all seven."""
    rungs = ["aime-late", "olympiad-easy", "putnam-late"]
    _batch_file(settings, MONDAY, rungs)
    picked = content._from_batch(settings, MONDAY, set(), 1500)
    assert picked.tier == "aime-late"


def test_a_proof_day_will_not_serve_a_rung_outside_its_band(settings):
    """Wednesday tops out below where Thursday starts, so a file carrying a
    Thursday-grade rung is a rung Wednesday skips."""
    _batch_file(settings, dt.date(2026, 8, 5), ["olympiad-easy", "putnam-late"])
    picked = content._from_batch(settings, dt.date(2026, 8, 5), set(), 2000)
    assert picked.tier == "olympiad-easy"


# --- word pronunciation ----------------------------------------------------


def test_the_word_prompt_asks_for_both_spellings_of_the_sound(settings, repo, paid):
    paid["reply"] = {
        "word": "susurrus",
        "pos": "noun",
        "definition": "a whispering sound",
        "pronunciation": "/səˈsʌrəs/",
        "respelling": "suh-SUR-us",
    }
    word = content.word_of_day(settings, repo, TODAY)
    assert word.pronunciation == "/səˈsʌrəs/"
    assert word.respelling == "suh-SUR-us"


def test_a_word_generation_without_a_pronunciation_still_succeeds(settings, repo, paid):
    """A word with no pronunciation is a slightly poorer card. A word with no
    definition is not a card at all, and only the second is worth failing on."""
    paid["reply"] = {"word": "x", "pos": "n", "definition": "d"}
    word = content.word_of_day(settings, repo, TODAY)
    assert word.pronunciation is None and word.respelling is None


def test_an_empty_pronunciation_string_is_stored_as_absent(settings, repo, paid):
    """`""` and None mean the same thing here, and the renderer only checks
    one of them."""
    paid["reply"] = {
        "word": "x",
        "pos": "n",
        "definition": "d",
        "pronunciation": "",
        "respelling": "",
    }
    word = content.word_of_day(settings, repo, TODAY)
    assert word.pronunciation is None and word.respelling is None


# --- no repeats within the year --------------------------------------------


def test_the_last_year_of_words_goes_into_the_prompt(settings, repo, paid):
    for i, word in enumerate(["susurrus", "eldritch"]):
        repo.upsert_word(a_word(TODAY - dt.timedelta(days=i + 1), word))
    paid["reply"] = {"word": "petrichor", "pos": "n", "definition": "d"}

    assert content.word_of_day(settings, repo, TODAY).word == "petrichor"
    (prompt,) = paid["prompts"]
    assert "susurrus" in prompt and "eldritch" in prompt


def test_a_word_older_than_the_window_is_available_again(settings, repo, paid):
    """The rule is a year, not forever. A word from thirteen months ago is one
    you have plausibly forgotten, which is the point of meeting it again."""
    repo.upsert_word(a_word(TODAY - dt.timedelta(days=content.WORD_MEMORY_DAYS + 1), "susurrus"))
    paid["reply"] = {"word": "susurrus", "pos": "n", "definition": "d"}

    assert content.word_of_day(settings, repo, TODAY).word == "susurrus"
    assert "susurrus" not in paid["prompts"][0]


def test_a_repeat_is_resampled_rather_than_served(settings, repo, paid):
    """The list is in the prompt and the model can still ignore it, so the
    check is made here as well. Case-insensitively: `Susurrus` is the same
    word you had in March."""
    repo.upsert_word(a_word(TODAY - dt.timedelta(days=30), "Susurrus"))
    paid["replies"] = [
        {"word": "susurrus", "pos": "n", "definition": "d"},
        {"word": "petrichor", "pos": "n", "definition": "d"},
    ]

    assert content.word_of_day(settings, repo, TODAY).word == "petrichor"
    assert len(paid["prompts"]) == 2
    # Both calls are on the invoice, so both are in the log.
    assert [entry["kind"] for entry in lines(settings)] == ["word", "word"]


def test_a_model_that_will_not_stop_repeating_fails_instead_of_looping(settings, repo, paid):
    """Retrying forever spends real money on the model's mistake. Failing
    hands the decision back: the panel's button is the retry."""
    repo.upsert_word(a_word(TODAY - dt.timedelta(days=30), "susurrus"))
    paid["reply"] = {"word": "susurrus", "pos": "n", "definition": "d"}

    with pytest.raises(content.ContentError, match="already had"):
        content.word_of_day(settings, repo, TODAY)
    assert len(paid["prompts"]) == content.WORD_ATTEMPTS
