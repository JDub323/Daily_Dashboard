"""Fixtures.

Everything here is in-memory or in tmp_path. No test touches `dashboard.db`,
`state.json`, the network, or the Anthropic API.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from dashboard.config import Settings, load_settings
from dashboard.db import Database, Repository
from dashboard.models import domain as d

ROOT = Path(__file__).resolve().parent.parent

TODAY = dt.date(2026, 7, 26)


@pytest.fixture(autouse=True)
def no_api_key(monkeypatch):
    """No test may make a real LLM call. Removing the key turns any attempt
    into a loud LlmError rather than a bill."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def no_claude_code(monkeypatch):
    """The same for the Claude Code backend: with no binary to find, any
    attempt is a loud LlmError rather than a run on the plan's usage."""
    from dashboard import llm

    monkeypatch.setattr(llm, "claude_binary", lambda _command: None)


@pytest.fixture
def settings(tmp_path) -> Settings:
    """The real config.toml, redirected at a temp database."""
    cfg = load_settings(ROOT / "config.toml")
    return cfg.model_copy(
        update={
            "paths": cfg.paths.model_copy(
                update={
                    "db": str(tmp_path / "test.db"),
                    "metrics": str(tmp_path / "metrics.jsonl"),
                    "problems": str(tmp_path / "problems.json"),
                    "batches": str(tmp_path / "batches"),
                    # The committed shape, never the real file: athlete.toml
                    # is gitignored and holds weight and injury history, and a
                    # suite that read it would pass in one checkout and fail in
                    # the next.
                    "athlete": str(ROOT / "athlete.example.toml"),
                    # Same for the goals board: personal, gitignored, and the
                    # example is the shape the suite can rely on.
                    "goals": str(ROOT / "goals.example.toml"),
                    # Written by every test that posts a tally.
                    "usage": str(tmp_path / "usage.json"),
                    # Made on first use by anything that asks for the push key,
                    # and a credential: never the real one.
                    "push_key": str(tmp_path / "push_key.pem"),
                    # Photos the camera button posts: pictures of meals, and
                    # the real folder is his.
                    "photos": str(tmp_path / "photos"),
                    # The menu cache: a test that wants one writes it here.
                    "dining": str(tmp_path / "dining"),
                    "calendar_cache": str(tmp_path / "calendar_cache.json"),
                    # His family's plans; a test that wants some writes one.
                    "family_calendar": str(tmp_path / "family_calendar.toml"),
                }
            ),
            "server": cfg.server.model_copy(update={"log_file": None, "open_browser": False}),
            # Otherwise every app the suite builds starts the ping thread, which
            # reads the real clock and would push to real phones. The tests that
            # want pings switch them on and drive `feel.tick` by hand.
            "feel": cfg.feel.model_copy(update={"pings": False}),
            # And no suite run fetches the dining hall's menu.
            "dining": cfg.dining.model_copy(update={"enabled": False}),
            # Nor runs Claude Code.
            "ask": cfg.ask.model_copy(update={"enabled": False}),
            # The real file's switch is a fact about this week, not about the
            # code. A suite run while the dashboard is paused must test the
            # dashboard, not the pause.
            "paused": False,
            # Same for the theorem recall: paused in the real file, and the
            # tests of the feature must still test the feature. The test of
            # the pause sets the switch itself.
            "theorems": cfg.theorems.model_copy(update={"recall": True}),
        }
    )


@pytest.fixture
def db(settings) -> Database:
    database = Database(settings.path("db"))
    yield database
    database.close()


@pytest.fixture
def repo(db) -> Repository:
    return Repository(db.conn)


@pytest.fixture
def problem(repo) -> d.MathProblem:
    return repo.add_problem(
        d.MathProblem(
            source="Putnam 1998 B3",
            tier="putnam-early",
            anchor=1750,
            statement=r"Evaluate $\int_0^1 x^x\,dx$.",
            answer="42",
            hints=["think about it", "think harder", "the answer is 42"],
            model="test",
            generated_at=dt.datetime(2026, 7, 26, 9, 0),
        )
    )


@pytest.fixture
def puzzle(repo) -> d.ChessPuzzle:
    return repo.upsert_puzzle(
        d.ChessPuzzle(
            id="abcd1", rating=1500, themes=["fork"], url="https://lichess.org/training/abcd1"
        )
    )


@pytest.fixture
def client(settings):
    """A TestClient over the real app, wired to the temp database.

    `raise_server_exceptions=False` so the 500 handler's response is what the
    test sees. Starlette's ServerErrorMiddleware calls the handler *and* then
    re-raises, which is right in production — uvicorn logs it — but under the
    default TestClient the re-raise wins and the response is never observed.
    """
    from fastapi.testclient import TestClient

    from dashboard.server import create_app

    with TestClient(create_app(settings), raise_server_exceptions=False) as c:
        yield c
