"""Feeds: the cache's exception policy, the Yahoo parsing, and gcalcli's argv.

No network. Every fetch is monkeypatched.
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess
from pathlib import Path

import pytest

from dashboard import feeds
from dashboard.feeds import FeedError, Feeds

from .conftest import TODAY


@pytest.fixture
def fetcher(settings) -> Feeds:
    return Feeds(settings)


# --- the cache -------------------------------------------------------------


def test_a_fresh_value_is_cached(fetcher):
    calls = []

    def fn():
        calls.append(1)
        return "value"

    assert fetcher.cached("x", 60, fn).value == "value"
    assert fetcher.cached("x", 60, fn).value == "value"
    assert len(calls) == 1


def test_a_cached_hit_is_not_stale(fetcher):
    """Inside the TTL a cached value is *current*, not stale.

    The distinction is the whole point of the flag: serving from cache is what
    the cache is for, while serving past the TTL means the refetch was tried
    and the source did not answer.
    """
    first = fetcher.cached("x", 60, lambda: "value")
    second = fetcher.cached("x", 60, lambda: "value")
    assert (first.stale, second.stale) == (False, False)
    # And the timestamp is the fetch's, not the moment it was handed out again.
    assert second.fetched_at == first.fetched_at


def test_an_expired_entry_is_refetched(fetcher):
    fetcher.cached("x", 60, lambda: "old")
    fetcher._cache["x"] = feeds.Cached("old", 0, 60)
    assert fetcher.cached("x", 60, lambda: "new").value == "new"


@pytest.mark.parametrize(
    "error",
    [OSError("connection reset"), TimeoutError("timed out"), FeedError("all feeds failed")],
)
def test_a_transport_failure_serves_stale(fetcher, error):
    fetcher.cached("x", 60, lambda: "stale")
    fetcher._cache["x"] = feeds.Cached("stale", 0, 60)

    def boom():
        raise error

    got = fetcher.cached("x", 60, boom)
    assert got.value == "stale"
    # Flagged, so the panel can say so rather than showing it as live.
    assert got.stale is True
    # The fetch time is the original one: being served again did not make the
    # value any newer, and that is what the "as of" line has to report.
    assert got.fetched_at == 0


def test_a_stale_entry_keeps_being_retried(fetcher):
    """The fallback must not settle in for a full TTL.

    Leaving `fetched_at` at the original fetch keeps the entry expired, so the
    next request attempts the source again. Bumping it to "now" on failure
    would mean one outage bought the dead feed a quiet TTL.
    """
    fetcher._cache["x"] = feeds.Cached("stale", 0, 60)

    def boom():
        raise OSError("connection reset")

    assert fetcher.cached("x", 60, boom).stale is True
    assert fetcher.cached("x", 60, lambda: "back").value == "back"
    assert fetcher.cached("x", 60, boom).stale is False  # fresh again, cached


def test_our_own_parser_bug_propagates(fetcher):
    """The whole reason `cached` was narrowed.

    The old one caught everything, so a KeyError from our Yahoo parser was
    indistinguishable from Yahoo being down — and the panel then served
    week-old prices forever with no error anywhere.
    """
    fetcher.cached("x", 60, lambda: "stale")
    fetcher._cache["x"] = feeds.Cached("stale", 0, 60)

    def bug():
        raise KeyError("regularMarketPrice")

    with pytest.raises(KeyError):
        fetcher.cached("x", 60, bug)


def test_a_transport_failure_with_nothing_cached_still_raises(fetcher):
    def boom():
        raise OSError("connection reset")

    with pytest.raises(OSError):
        fetcher.cached("x", 60, boom)


def test_invalidate_clears_a_prefixed_family(fetcher):
    fetcher.cached("calendar:2026-07-26", 60, lambda: "a")
    fetcher.cached("calendar:2026-07-27", 60, lambda: "b")
    fetcher.cached("markets", 60, lambda: "c")
    fetcher.invalidate("calendar")
    assert set(fetcher._cache) == {"markets"}


# --- markets ---------------------------------------------------------------


def yahoo(closes, meta):
    return json.dumps(
        {"chart": {"result": [{"indicators": {"quote": [{"close": closes}]}, "meta": meta}]}}
    )


def test_a_normal_quote_computes_the_change(fetcher, monkeypatch):
    monkeypatch.setattr(
        feeds,
        "http_get",
        lambda *a, **k: yahoo(
            [100.0, 110.0], {"regularMarketPrice": 110.0, "regularMarketPreviousClose": 100.0}
        ),
    )
    row = fetcher._yahoo_row("AAPL", "AAPL", "query1")
    assert row.price == 110.0
    assert row.change_pct == 10.0


def test_a_single_close_no_longer_raises_indexerror(fetcher, monkeypatch):
    """The old code read closes[-2] unguarded; a newly-listed ticker with one
    close crashed the whole panel."""
    monkeypatch.setattr(feeds, "http_get", lambda *a, **k: yahoo([101.0], {}))
    row = fetcher._yahoo_row("NEW", "NEW", "query1")
    assert row.price == 101.0
    assert row.change_pct is None
    assert row.error is None


def test_no_price_at_all_is_a_feed_error(fetcher, monkeypatch):
    monkeypatch.setattr(feeds, "http_get", lambda *a, **k: yahoo([], {}))
    with pytest.raises(FeedError, match="no price"):
        fetcher._yahoo_row("DEAD", "DEAD", "query1")


def test_nulls_in_the_close_series_are_dropped(fetcher, monkeypatch):
    monkeypatch.setattr(feeds, "http_get", lambda *a, **k: yahoo([100.0, None, 120.0], {}))
    row = fetcher._yahoo_row("X", "X", "query1")
    assert row.spark == [100.0, 120.0]
    assert row.change_pct == 20.0


def test_both_hosts_errors_are_reported_not_shadowed(fetcher, monkeypatch):
    """The old code kept only the last attempt's error, so the reported
    failure was frequently not the one that mattered."""
    seen = []

    def failing(url, *a, **k):
        host = url.split("://")[1].split(".")[0]
        seen.append(host)
        raise OSError(f"{host} refused")

    monkeypatch.setattr(feeds, "http_get", failing)
    monkeypatch.setattr(fetcher.settings.markets, "tickers", ["AAPL"])
    with pytest.raises(FeedError):
        fetcher._fetch_markets(["AAPL"])
    assert seen == ["query1", "query2"]


def test_one_dead_ticker_does_not_kill_the_panel(fetcher, monkeypatch):
    def half(url, *a, **k):
        if "AAPL" in url:
            raise OSError("nope")
        return yahoo([100.0, 110.0], {})

    monkeypatch.setattr(feeds, "http_get", half)
    monkeypatch.setattr(fetcher.settings.markets, "tickers", ["AAPL", "MSFT"])
    rows = fetcher._fetch_markets(["AAPL", "MSFT"])
    assert rows[0].error and "query1" in rows[0].error and "query2" in rows[0].error
    assert rows[1].price == 110.0


# --- gcalcli ---------------------------------------------------------------


def test_gcalcli_receives_an_argv_list_not_a_shell_string(fetcher, monkeypatch):
    """Was a hand-quoted string through `bash -lc`, so every argument had to
    survive POSIX quoting by hand and every call re-sourced the login profile."""
    captured = {}

    def spy(argv, **kw):
        captured["argv"] = argv
        captured["kw"] = kw
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", spy)
    fetcher.gcalcli("quick", "Dinner with O'Brien; rm -rf /")

    assert isinstance(captured["argv"], list)
    assert "bash" not in captured["argv"]
    assert "-lc" not in captured["argv"]
    # The apostrophe and the semicolon reach gcalcli untouched, because
    # nothing between here and it is a shell.
    assert captured["argv"][-1] == "Dinner with O'Brien; rm -rf /"


def test_a_nonzero_exit_becomes_a_feed_error(fetcher, monkeypatch):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "auth failed"),
    )
    with pytest.raises(FeedError, match="auth failed"):
        fetcher.gcalcli("agenda")


def test_a_missing_binary_is_a_feed_error_not_a_traceback(fetcher, monkeypatch):
    def missing(*a, **k):
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(FeedError, match="not found on PATH"):
        fetcher.gcalcli("agenda")


def test_a_timeout_is_a_feed_error(fetcher, monkeypatch):
    def slow(*a, **k):
        raise subprocess.TimeoutExpired("gcalcli", 60)

    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(FeedError, match="timed out"):
        fetcher.gcalcli("agenda")


# --- agenda parsing --------------------------------------------------------

TSV = (
    "start_date\tstart_time\tend_date\tend_time\ttitle\n"
    "2026-07-26\t10:00\t2026-07-26\t11:00\tStandup\n"
    "2026-07-27\t14:30\t2026-07-27\t15:00\tDentist\n"
)


def test_the_header_row_is_skipped():
    events = feeds._parse_agenda(TSV)
    assert [e.title for e in events] == ["Standup", "Dentist"]
    assert events[0].date == TODAY
    assert events[0].start == "10:00"


def test_a_malformed_row_is_skipped_not_fatal():
    events = feeds._parse_agenda(TSV + "garbage\n" + "notadate\ta\tb\tc\td\n")
    assert len(events) == 2


def test_an_empty_agenda_is_an_empty_list():
    assert feeds._parse_agenda("") == []


# --- lichess ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("rating", "difficulty"),
    [(900, "easiest"), (1200, "easier"), (1500, "normal"), (1800, "harder"), (2100, "hardest")],
)
def test_difficulty_tracks_rating(rating, difficulty):
    assert feeds._difficulty(rating) == difficulty


def test_the_puzzle_keeps_only_what_survived_deleting_the_board(fetcher, monkeypatch):
    payload = json.dumps(
        {
            "puzzle": {
                "id": "abcd1",
                "rating": 1520,
                "themes": ["fork"],
                "solution": ["e2e4"],
                "initialPly": 12,
            },
            "game": {"pgn": "1. e4 e5"},
        }
    )
    monkeypatch.setattr(feeds, "http_get", lambda *a, **k: payload)
    puzzle = fetcher.chess_puzzle(1500)
    assert puzzle.id == "abcd1"
    assert puzzle.rating == 1520
    assert not hasattr(puzzle, "pgn")
    assert not hasattr(puzzle, "solution")


# --- gcalcli's stale calendar cache ----------------------------------------
#
# The failure this covers took the whole calendar panel down. gcalcli caches
# the account's calendar list in a file it writes once and never expires; this
# account's was three months old. A calendar deleted in Google stayed in that
# cache, `agenda` with no `--calendar` queried it, Google answered 404 notFound,
# and gcalcli exited 1 — so one deleted calendar meant no week at all, and the
# only cure was knowing to run `gcalcli --refresh` by hand.

STALE_CACHE_ERROR = """Traceback (most recent call last):
  File "/usr/bin/gcalcli", line 8, in <module>
    sys.exit(main())
  File "/usr/lib/python3/dist-packages/gcalcli/cli.py", line 252, in main
    gcal.AgendaQuery(start=parsed_args.start, end=parsed_args.end)
googleapiclient.errors.HttpError: <HttpError 404 when requesting \
https://www.googleapis.com/calendar/v3/calendars/c_29339%40group.calendar.google.com/events\
?timeMin=2026-08-17T00%3A00%3A00-04%3A00 returned "Not Found". Details: \
"[{'domain': 'global', 'reason': 'notFound', 'message': 'Not Found'}]">"""


def test_a_deleted_calendar_in_the_cache_is_recognised():
    assert feeds._is_stale_cache(STALE_CACHE_ERROR)


def test_an_unrelated_failure_is_not_treated_as_a_stale_cache():
    """A blanket retry would double every genuine error and hide that it
    happened twice."""
    assert not feeds._is_stale_cache("gcalcli: error: unrecognized arguments: --tsv")
    assert not feeds._is_stale_cache("No available calendar to use")
    # A 404 naming an *event* is an ordinary race with something being deleted
    # mid-agenda, and refreshing the calendar list would not help it.
    assert not feeds._is_stale_cache(
        '<HttpError 404 when requesting .../events/abc123 returned "Not Found". '
        "Details: \"[{'reason': 'notFound'}]\">"
    )


def test_the_panel_is_shown_the_exception_not_the_top_of_the_traceback():
    """The old code sliced the first 200 characters, which is `sys.exit(main())`
    and two frames of gcalcli's argument parsing — identical for every possible
    error, and what the panel actually displayed."""
    message = feeds._short_gcalcli_error(STALE_CACHE_ERROR)
    assert "Traceback" not in message
    assert "sys.exit" not in message
    assert message.startswith("<HttpError 404")  # module path dropped
    assert len(message) <= 200


def test_a_one_line_gcalcli_error_survives_intact():
    assert feeds._short_gcalcli_error("No available calendar to use") == (
        "No available calendar to use"
    )
    assert feeds._short_gcalcli_error("   ") == "gcalcli failed"


def test_a_stale_cache_is_refreshed_once_and_the_call_retried(fetcher, monkeypatch):
    calls: list[tuple[str, ...]] = []

    def fake(args, *, timeout=None):
        calls.append(tuple(args))
        failed = len([c for c in calls if c and c[0] == "agenda"]) == 1
        return subprocess.CompletedProcess(
            args=list(args),
            returncode=1 if failed else 0,
            stdout="" if failed else "start_date\tstart_time\n",
            stderr=STALE_CACHE_ERROR if failed else "",
        )

    monkeypatch.setattr(feeds.Feeds, "_run_gcalcli", lambda self, args, *, timeout=None: fake(args))
    out = fetcher.gcalcli("agenda", "2026-08-17", "2026-08-24")

    assert out.startswith("start_date")
    assert calls == [
        ("agenda", "2026-08-17", "2026-08-24"),
        ("--refresh", "list"),
        ("agenda", "2026-08-17", "2026-08-24"),
    ]


def test_a_second_failure_after_refreshing_is_reported(fetcher, monkeypatch):
    """Recovery is attempted once. Failing again is a real error, and pretending
    otherwise would loop."""
    monkeypatch.setattr(
        feeds.Feeds,
        "_run_gcalcli",
        lambda self, args, *, timeout=None: subprocess.CompletedProcess(
            args=list(args), returncode=1, stdout="", stderr=STALE_CACHE_ERROR
        ),
    )
    with pytest.raises(feeds.FeedError) as caught:
        fetcher.gcalcli("agenda", "2026-08-17", "2026-08-24")
    assert "404" in str(caught.value)


# --- search parsing --------------------------------------------------------
#
# The half of the calendar code that had no tests at all, which is why it was
# broken in production for as long as it was: every API-level test stubs
# `delete_calendar_event` wholesale, so nothing ever fed it gcalcli's real
# output.

# What `search --tsv --details id` actually prints. `id` is the first column --
# not `start_date`, which is what `--details calendar` leads with. The parser
# used to require the latter and therefore threw every row away.
SEARCH_TSV = (
    "id\tstart_date\tstart_time\tend_date\tend_time\ttitle\n"
    "rl0lrl4pdf14idhvmt7h60e3os\t2027-08-25\t\t2027-08-26\t\tOperating Systems Reading 01\n"
)


def test_search_rows_are_read_when_id_leads_the_header():
    """The regression. Zero rows here reads to `delete_calendar_event` as "the
    id we recorded is not among the matches", which it reports as *already
    gone* -- so every tick marked its event deleted and left it standing."""
    rows = feeds._parse_search(SEARCH_TSV)
    assert [r.id for r in rows] == ["rl0lrl4pdf14idhvmt7h60e3os"]
    assert [r.title for r in rows] == ["Operating Systems Reading 01"]


def test_search_rows_are_read_whatever_the_column_order():
    """Header-driven means header-driven. The point of reading the names is
    that a gcalcli release may reorder the columns and this still works."""
    rows = feeds._parse_search("title\tid\tstart_date\nChapter 3\tabc123\t2026-08-25\n")
    assert [(r.id, r.title) for r in rows] == [("abc123", "Chapter 3")]


def test_search_output_with_no_header_is_refused():
    """The guard that was wanted. A line of event data does not contain the
    literal words `id` and `title` in tab-separated fields."""
    assert feeds._parse_search("2026-08-25\t\tSomething\n") == []


def test_empty_search_output_is_no_rows_rather_than_an_error():
    assert feeds._parse_search("") == []
    assert feeds._parse_search("id\tstart_date\ttitle\n") == []


def test_a_delete_is_refused_when_the_search_matches_more_than_its_event(fetcher, monkeypatch):
    """`gcalcli delete` removes every row of its fuzzy search, not just the
    exact title -- so a neighbour sharing the words must stop the delete."""
    calls: list[tuple[str, ...]] = []

    def run(self, args, *, timeout=None):
        calls.append(tuple(args))
        out = SEARCH_TSV + ("zz9\t2027-08-25\t\t2027-08-26\t\tReading 01 — Operating Systems\n")
        return subprocess.CompletedProcess(args=list(args), returncode=0, stdout=out, stderr="")

    monkeypatch.setattr(feeds.Feeds, "_run_gcalcli", run)
    with pytest.raises(feeds.FeedError, match="would delete all of them"):
        fetcher.delete_calendar_event(
            calendar="Homework",
            title="Operating Systems Reading 01",
            date=dt.date(2027, 8, 25),
            event_id="rl0lrl4pdf14idhvmt7h60e3os",
        )
    assert not any("delete" in call for call in calls)


# --- the calendar's covering and on-disk fallbacks -------------------------

_WEEK_TSV = (
    "start_date\tstart_time\tend_date\tend_time\ttitle\tcalendar\n"
    "2026-12-14\t09:00\t2026-12-14\t10:00\tlift\tTraining\n"
    "2026-12-16\t13:00\t2026-12-16\t14:00\tmath\tBreak\n"
    "2026-12-18\t\t2026-12-19\t\tholiday\tHolidays\n"
)


def _gcalcli_answers(monkeypatch, reachable: list[bool]):
    """gcalcli that is up or down per call, as `reachable[0]` says right now."""

    def run(self, args, *, timeout=None):
        if args and args[0] == "list":
            return subprocess.CompletedProcess(list(args), 0, " owner  Training\n", "")
        if not reachable[0]:
            return subprocess.CompletedProcess(
                list(args), 1, "", "Unable to find the server at oauth2.googleapis.com"
            )
        return subprocess.CompletedProcess(list(args), 0, _WEEK_TSV, "")

    monkeypatch.setattr(feeds.Feeds, "_run_gcalcli", run)


def test_a_narrower_window_borrows_a_held_week(fetcher, monkeypatch):
    """The phone's two-day window failed on Dec 18 while the grid's week, which
    contains it, was in memory."""
    reachable = [True]
    _gcalcli_answers(monkeypatch, reachable)
    week = fetcher.calendar(dt.date(2026, 12, 13), 7)
    assert not week.stale

    reachable[0] = False
    two = fetcher.calendar(dt.date(2026, 12, 16), 2)
    assert two.stale
    assert two.value.start == dt.date(2026, 12, 16)
    assert [e.title for e in two.value.events] == ["math"]
    assert two.fetched_at == week.fetched_at


def test_an_all_day_event_still_running_is_kept_in_the_slice(fetcher, monkeypatch):
    reachable = [True]
    _gcalcli_answers(monkeypatch, reachable)
    fetcher.calendar(dt.date(2026, 12, 13), 7)
    reachable[0] = False
    sliced = fetcher.calendar(dt.date(2026, 12, 18), 1)
    assert [e.title for e in sliced.value.events] == ["holiday"]


def test_a_restarted_server_draws_the_copy_on_disk(settings, monkeypatch):
    reachable = [True]
    _gcalcli_answers(monkeypatch, reachable)
    first = Feeds(settings)
    fetched = first.calendar(dt.date(2026, 12, 13), 7)

    reachable[0] = False
    restarted = Feeds(settings)  # nothing in memory
    got = restarted.calendar(dt.date(2026, 12, 13), 7)
    assert got.stale
    assert len(got.value.events) == 3
    assert got.fetched_at == pytest.approx(fetched.fetched_at)


def test_no_covering_copy_still_raises(fetcher, monkeypatch):
    reachable = [False]
    _gcalcli_answers(monkeypatch, reachable)
    with pytest.raises(FeedError):
        fetcher.calendar(dt.date(2026, 12, 13), 7)


def test_a_wider_window_is_not_faked_from_a_narrow_one(fetcher, monkeypatch):
    reachable = [True]
    _gcalcli_answers(monkeypatch, reachable)
    fetcher.calendar(dt.date(2026, 12, 16), 2)
    reachable[0] = False
    with pytest.raises(FeedError):
        fetcher.calendar(dt.date(2026, 12, 13), 7)


def test_an_unreadable_disk_copy_is_ignored(settings, monkeypatch):
    settings.path("calendar_cache").write_text("{not json", encoding="utf-8")
    _gcalcli_answers(monkeypatch, [False])
    with pytest.raises(FeedError):
        Feeds(settings).calendar(dt.date(2026, 12, 13), 7)


# --- events kept in family_calendar.toml (localcal) ---------------------------

_FAMILY = """
calendar = "Family"

[[event]]
date = 2026-12-15
start = "17:00"
end = "19:00"
title = "Walnut Room"

[[event]]
date = 2026-12-13
until = 2026-12-15
title = "Stay: hotel"

[[event]]
date = 2026-12-25
title = "outside the window"
"""


def _family(fetcher, text: str) -> None:
    fetcher.settings.path("family_calendar").write_text(text, encoding="utf-8")


def test_the_family_file_is_drawn_in_the_window_and_never_cached(fetcher, monkeypatch):
    _gcalcli_answers(monkeypatch, [True])
    _family(fetcher, _FAMILY)
    week = fetcher.calendar(dt.date(2026, 12, 14), 7)
    family = [(e.date.isoformat(), e.title) for e in week.value.events if e.calendar == "Family"]
    # The stay began before the window and is drawn on each day it still runs.
    assert family == [
        ("2026-12-14", "Stay: hotel"),
        ("2026-12-15", "Stay: hotel"),
        ("2026-12-15", "Walnut Room"),
    ]
    family_cal = [c for c in week.value.calendars if c.name == "Family"]
    assert family_cal and not family_cal[0].writable
    # Google's own copy, in memory and on disk, holds none of it.
    saved = json.loads(fetcher.settings.path("calendar_cache").read_text(encoding="utf-8"))
    assert all(
        e["calendar"] != "Family" for entry in saved.values() for e in entry["value"]["events"]
    )
    again = fetcher.calendar(dt.date(2026, 12, 14), 7)
    assert sum(e.calendar == "Family" for e in again.value.events) == 3


def test_a_broken_family_file_leaves_the_calendar_alone(fetcher, monkeypatch):
    _gcalcli_answers(monkeypatch, [True])
    _family(fetcher, '[[event]]\ndate = 2026-12-15\nstart = "5pm"\ntitle = "x"\n')
    week = fetcher.calendar(dt.date(2026, 12, 14), 7)
    assert [e.title for e in week.value.events] == ["lift", "math", "holiday"]


def test_the_family_file_joins_a_stale_copy_too(fetcher, monkeypatch):
    reachable = [True]
    _gcalcli_answers(monkeypatch, reachable)
    fetcher.calendar(dt.date(2026, 12, 14), 7)
    reachable[0] = False
    _family(fetcher, _FAMILY)
    two = fetcher.calendar(dt.date(2026, 12, 15), 2)
    assert two.stale
    assert "Walnut Room" in [e.title for e in two.value.events]


def test_the_real_family_file_loads_if_there_is_one():
    from dashboard import localcal

    path = Path(__file__).resolve().parents[1] / "family_calendar.toml"
    if not path.exists():
        pytest.skip("no family_calendar.toml on this machine")
    assert localcal.load(path) is not None
