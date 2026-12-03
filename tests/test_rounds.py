"""Boxing: rounds, round cards and spar cards.

The tables (migration 45), the session route carrying rounds and spars, the
cards file, the presets out of `athlete.toml`, the morning-after ping, and the
contract between the phone's vocabulary and the server's. Nothing here reads
the real `athlete.toml`: the tests that want one write it to `tmp_path`.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from dashboard import feel, rounds
from dashboard.config import FeelSettings
from dashboard.db import schema
from dashboard.models.boxing import FILM_PATTERN, RoundCard
from dashboard.models.common import HeadShots, RoundMode, Symptom

from .conftest import TODAY

ROOT = Path(__file__).resolve().parents[1]
DATE = TODAY.isoformat()
YESTERDAY = TODAY - dt.timedelta(days=1)

SPAR = {
    "opponent": "Sam",
    "strength": 3,
    "rounds": 3,
    "round_s": 120,
    "offense": 4,
    "defense": 3,
    "cardio": 2,
    "head": "1-2",
    "film": "https://youtu.be/abc123xyz",
    "note": "kept my range in round one",
}


def session(**fields) -> dict:
    return {"date": DATE, "kind": "boxing", "rpe": 7, "minutes": 40, "started": "17:00", **fields}


def clocked(mode: str = "mitts", n: int = 1, seconds: int = 120) -> list[dict]:
    return [
        {
            "mode": mode,
            "seconds": seconds,
            "planned": 120,
            "started": "17:0" + str(i),
            "card": "mitts_range",
            "source": "clock",
        }
        for i in range(n)
    ]


@pytest.fixture
def athlete(tmp_path, monkeypatch) -> Path:
    """A small athlete file, pointed at by `rounds.athlete_path`."""
    path = tmp_path / "athlete.toml"
    path.write_text(
        """
[[tournament.bout]]
n = 1
rounds = 3
round_s = 75
rest_s = 60

[[tournament.bout]]
n = 2
rounds = 3
round_s = 90
rest_s = 60

[training]
spar_max = 3

[training.mitts_circuit]
rounds = 6
round_s = 120
rest_s = 60

[training.rounds_now]
shadow = 4
bag = 0
mitts = 6
partner_drill_hours = "1-2"
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(rounds, "athlete_path", lambda cfg: path)
    return path


# --- the tables -------------------------------------------------------------------


def test_the_migration_keeps_every_feel_tag_and_takes_neck() -> None:
    """`feel_tag` is rebuilt to widen its CHECK; what was in it comes across."""
    conn = sqlite3.connect(":memory:")
    try:
        _migrate_and_check(conn)
    finally:
        conn.close()


def _migrate_and_check(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = ON")
    for version, sql in sorted(schema.MIGRATIONS):
        if version > 41:
            break
        conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
    conn.execute(
        "INSERT INTO feel_log (id, date, hour, energy, mood) VALUES (1, ?, 9, 2, 3)", (DATE,)
    )
    conn.execute("INSERT INTO feel_tag VALUES (1, 'drained', NULL), (1, 'headache', 2)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO feel_tag VALUES (1, 'neck', 1)")

    assert schema.migrate(conn) >= 1
    assert sorted(conn.execute("SELECT tag, severity FROM feel_tag").fetchall()) == [
        ("drained", None),
        ("headache", 2),
    ]
    conn.execute("INSERT INTO feel_tag VALUES (1, 'neck', 1)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO round_log (session_id, n, mode, seconds, source) "
            "VALUES (1, 1, 'uppercut', 60, 'clock')"
        )


def test_rounds_and_spars_go_with_their_session(client, repo) -> None:
    panel = client.post(
        "/api/session",
        json=session(
            kind="sparring",
            rounds=clocked("spar", 3),
            spars=[SPAR],
        ),
    ).json()
    session_id = panel["sessions_today"][0]["id"]
    box = panel["boxing"]
    assert [(r["n"], r["mode"], r["session_id"]) for r in box["rounds_today"]] == [
        (1, "spar", session_id),
        (2, "spar", session_id),
        (3, "spar", session_id),
    ]
    assert box["rounds_by_day"] == {DATE: {"spar": 3}}
    assert [(s["opponent"], s["head"], s["film"]) for s in box["spars_recent"]] == [
        ("Sam", "1-2", SPAR["film"]),
    ]
    assert box["opponents"] == ["Sam"]
    assert box["spar_days"] == [DATE]

    client.post("/api/session/delete", json={"date": DATE, "session_id": session_id})
    assert repo.rounds_between(TODAY, TODAY) == []
    assert repo.spars_between(TODAY, TODAY) == []


def test_a_session_with_no_boxing_posts_the_body_it_always_did(client) -> None:
    panel = client.post("/api/session", json=session()).json()
    assert panel["boxing"]["rounds_today"] == []


@pytest.mark.parametrize(
    "extra",
    [
        {"spars": [SPAR]},  # a spar card on a boxing session
        {"kind": "sparring", "spars": [{**SPAR, "film": "youtube"}]},  # not a link
        {"kind": "sparring", "spars": [{**SPAR, "head": "lots"}]},
        {"kind": "sparring", "spars": [{**SPAR, "strength": 6}]},
        {"rounds": [{"mode": "uppercut", "seconds": 60}]},
        {"rounds": [{"mode": "bag", "seconds": 60, "card": "Range Card"}]},
        {"rounds": [{"mode": "bag", "seconds": 0}]},
    ],
)
def test_a_boxing_body_that_cannot_be_read_back_is_a_422(client, extra) -> None:
    assert client.post("/api/session", json=session(**extra)).status_code == 422


def test_a_blank_box_on_the_spar_card_is_no_answer(client) -> None:
    body = session(kind="sparring", spars=[{**SPAR, "opponent": " ", "film": "", "note": ""}])
    spar = client.post("/api/session", json=body).json()["boxing"]["spars_recent"][0]
    assert (spar["opponent"], spar["film"], spar["note"]) == (None, None, None)


def test_the_film_link_comes_later(client) -> None:
    body = session(kind="sparring", spars=[{**SPAR, "film": None}])
    spar_id = client.post("/api/session", json=body).json()["boxing"]["spars_recent"][0]["id"]
    link = "https://drive.google.com/file/d/xyz"
    got = client.post("/api/spar/film", json={"date": DATE, "spar_id": spar_id, "film": link})
    assert got.json()["boxing"]["spars_recent"][0]["film"] == link
    cleared = client.post("/api/spar/film", json={"date": DATE, "spar_id": spar_id, "film": ""})
    assert cleared.json()["boxing"]["spars_recent"][0]["film"] is None
    assert (
        client.post("/api/spar/film", json={"date": DATE, "spar_id": 999, "film": link}).status_code
        == 404
    )
    assert (
        client.post(
            "/api/spar/film", json={"date": DATE, "spar_id": spar_id, "film": "nope"}
        ).status_code
        == 422
    )


def test_a_touch_spar_is_not_a_spar_but_a_spar_card_always_is(repo) -> None:
    """Touch spars are partner drills most weekdays; counting them would break
    the club's three-a-week by Wednesday."""
    touch = repo.add_session(YESTERDAY, "sparring", 6, 20, focus="sparring.touch")
    repo.add_session(TODAY - dt.timedelta(days=3), "sparring", 8, 20, focus="sparring.full")
    repo.add_session(TODAY - dt.timedelta(days=4), "sparring", 8, 20)
    assert repo.spar_days(TODAY - dt.timedelta(days=6), TODAY) == [
        TODAY - dt.timedelta(days=4),
        TODAY - dt.timedelta(days=3),
    ]
    from dashboard.models.boxing import SparEntry

    repo.add_spars(touch.id, [SparEntry(**SPAR)])
    assert YESTERDAY in repo.spar_days(TODAY - dt.timedelta(days=6), TODAY)
    assert rounds.sparred_on(repo, YESTERDAY)
    assert not rounds.sparred_on(repo, TODAY)


def test_opponents_are_most_recent_first_and_once_each(repo) -> None:
    from dashboard.models.boxing import SparEntry

    for days, who in [(5, "Sam"), (3, "Alex"), (1, "sam")]:
        s = repo.add_session(TODAY - dt.timedelta(days=days), "sparring", 8, 20)
        repo.add_spars(s.id, [SparEntry(**{**SPAR, "opponent": who})])
    assert repo.opponents() == ["sam", "Alex"]


# --- the cards file -----------------------------------------------------------------


def test_the_real_cards_file_loads() -> None:
    """The file in the repo is the one the phone draws. A typo in it must fail
    here, not in a gym."""
    file = rounds.load_cards(ROOT / "rounds.toml")
    assert file is not None
    ids = [card.id for card in file.card]
    assert {"range", "counter", "engine"} <= set(ids)
    assert len(ids) == len(set(ids))
    mitts = [card for card in file.card if card.mode is RoundMode.mitts]
    # Readable by whoever holds: every mitts round says what the holder does.
    assert mitts and all(r.holder for card in mitts for r in card.round)


def test_a_card_must_say_what_each_round_is() -> None:
    base = {"id": "x1", "name": "X card", "mode": "bag", "rounds": 3, "round_s": 120, "rest_s": 60}
    with pytest.raises(ValueError, match="2 rounds written"):
        RoundCard(**base, round=[{"do": "jab"}, {"do": "cross"}])
    with pytest.raises(ValueError, match="give each round a focus"):
        RoundCard(**base)
    assert RoundCard(**base, every="sharp exhale").every == "sharp exhale"
    with pytest.raises(ValueError, match="one name per split"):
        RoundCard(**base, every="go", split=[20, 10], split_names=["steady"])


def test_a_broken_cards_file_is_said_on_the_panel_not_raised(settings, repo, tmp_path) -> None:
    """Every log on the phone answers with this panel; a typo in a card must
    not stop a meal being logged."""
    bad = tmp_path / "rounds.toml"
    bad.write_text('[[card]]\nid = "x"\nname = "X"\nmode = "bag"\n', encoding="utf-8")
    cfg = settings.model_copy(
        update={"paths": settings.paths.model_copy(update={"rounds": str(bad)})}
    )
    panel = rounds.panel(cfg, repo, TODAY)
    assert panel.cards == [] and panel.cards_error and "rounds.toml" in panel.cards_error


def test_two_cards_cannot_share_an_id(tmp_path) -> None:
    card = (
        '[[card]]\nid = "same"\nname = "One"\nmode = "bag"\n'
        'rounds = 1\nround_s = 60\nrest_s = 0\nevery = "go"\n'
    )
    path = tmp_path / "rounds.toml"
    path.write_text(card + card, encoding="utf-8")
    with pytest.raises(ValueError, match="used twice"):
        rounds.load_cards(path)


# --- athlete.toml -------------------------------------------------------------------


def test_the_presets_are_the_bouts_then_the_circuit_then_the_file(settings, repo, athlete) -> None:
    panel = rounds.panel(settings, repo, TODAY)
    named = [(p.name, p.rounds, p.round_s, p.rest_s, p.source) for p in panel.presets]
    assert named[:3] == [
        ("bout 1", 3, 75, 60, "athlete"),
        ("bout 2", 3, 90, 60, "athlete"),
        ("mitts circuit", 6, 120, 60, "athlete"),
    ]
    assert all(source == "cards" for *_, source in named[3:])
    assert panel.usual == {RoundMode.shadow: 4, RoundMode.bag: 0, RoundMode.mitts: 6}
    assert panel.spar_max == 3


def test_no_athlete_file_means_no_bout_presets_and_the_clubs_rule(
    settings, repo, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(rounds, "athlete_path", lambda cfg: tmp_path / "absent.toml")
    panel = rounds.panel(settings, repo, TODAY)
    assert all(p.source == "cards" for p in panel.presets)
    assert panel.usual == {} and panel.spar_max == rounds.SPAR_MAX


# --- the morning after ----------------------------------------------------------------


def test_the_first_ping_after_a_spar_asks_about_headache_and_neck(settings, repo) -> None:
    cfg = settings.model_copy(update={"feel": FeelSettings(pings=True)})
    sent: list[dict] = []
    repo.add_session(YESTERDAY, "sparring", 8, 20, focus="sparring.full")
    repo.draw_pings(TODAY, ["12:00", "17:30"])
    noon = dt.datetime.combine(TODAY, dt.time(12, 0))
    feel.tick(cfg, repo, noon, lambda _c, _r, body: sent.append(body) or 1)
    feel.tick(
        cfg, repo, noon.replace(hour=17, minute=30), lambda _c, _r, body: sent.append(body) or 1
    )
    assert "headache" in sent[0]["body"] and "neck" in sent[0]["body"]
    assert "headache" not in sent[1]["body"]


def test_no_spar_yesterday_is_the_ordinary_ping() -> None:
    window = FeelSettings(pings=True).windows[0]
    assert feel.message(window, TODAY, 0)["title"] == "how do you feel?"


# --- the phone and the server agree ---------------------------------------------------

SCRIPT = """
const m = await import("./web/m/rounds.js");
const logs = await import("./web/app/logs.js");
console.log(JSON.stringify({
  modes: m.MODES.map((x) => x.value),
  head: m.HEAD,
  film: m.FILM_RE.source,
  carries: [...m.CARRIES],
  neck: logs.SYMPTOMS.some(([, v]) => v === "neck"),
}));
"""


@pytest.fixture(scope="module")
def phone() -> dict:
    node = shutil.which("node")
    if node is None:  # pragma: no cover - a machine without Node
        pytest.skip("node is not on PATH")
    done = subprocess.run(
        [node, "--input-type=module", "-e", SCRIPT],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_modes_are_the_same_seven_in_the_same_order(phone) -> None:
    assert phone["modes"] == [mode.value for mode in RoundMode]


def test_the_head_buckets_and_the_film_rule_match(phone) -> None:
    assert phone["head"] == [bucket.value for bucket in HeadShots]
    assert phone["film"] == FILM_PATTERN.replace("/", "\\/")


def test_clocked_rounds_ride_only_on_boxing_and_sparring(phone) -> None:
    assert sorted(phone["carries"]) == ["boxing", "sparring"]


def test_neck_is_a_symptom_on_both_sides(phone) -> None:
    assert phone["neck"] and Symptom.neck.value == "neck"
