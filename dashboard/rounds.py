"""Boxing: the round clock's cards and timings, and what it counts.

Asked for 2026-11-18, two days before the pit opened. He does not wear the
watch boxing, so the phone's round clock is the only thing that can time his
punching work; this module is the laptop's half of it.

Three sources, and the ontology's rule for each:

- **`athlete.toml`** (context, hand-edited, gitignored): the bout timings --
  3 x 1:15, 3 x 1:30, 3 x 2:00, a minute's rest -- the club's mitts circuit,
  his rounds a week before the pit (`[training.rounds_now]`) and the spar rule.
  Read and never written. Absent is the ordinary state of a fresh clone, and
  then there are no bout presets and the rule falls back to the club's three.
- **`rounds.toml`** (the asked, hand-edited, tracked): the round cards. Drafted
  workouts, one focus per round, that double as drafts to show a coach -- he
  wants to build that relationship, and a card he can hand over is an easy way
  in. Validated at load, like `workouts.toml`, but a broken file is *reported*
  on the panel rather than raised: every log on the phone answers with the
  health panel, and a typo in a card must not stop a meal being logged.
- **`round_log` / `spar_log`** (the done, migration 45): children of the
  session they were part of.

The week is summed on the phone, not here -- see `BoxingPanel`.
"""

from __future__ import annotations

import datetime as dt
import logging
import tomllib
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import Field, ValidationError

from .models.boxing import BoxingPanel, RoundCard, RoundPreset
from .models.common import Base, RoundMode

log = logging.getLogger(__name__)

LOOKBACK_DAYS = 14
"""How far back the panel sends rounds and spar days. A week for the count,
and a second one so a Sunday still knows about Saturday's spar."""

FILM_DAYS = 7
"""How long a spar keeps asking for its film link."""

SPAR_MAX = 3
"""The club's rule when `athlete.toml` does not say: three a week."""

# The keys `[training.rounds_now]` uses, onto the modes. His baseline was
# written before the modes were, in his words.
USUAL_KEYS = {"shadow": RoundMode.shadow, "bag": RoundMode.bag, "mitts": RoundMode.mitts}


# --- rounds.toml ---------------------------------------------------------------


class PresetSpec(Base):
    name: str = Field(min_length=2, max_length=40)
    rounds: int = Field(ge=1, le=30)
    round_s: int = Field(ge=10, le=900)
    rest_s: int = Field(ge=0, le=600)


WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
"""`[week]`'s keys, in `date.weekday()` order."""

CHOOSE = "choose"
"""The `[week]` value for a pick-any day."""


class WeekSpec(Base):
    """`[week]`: which card follows practice on each weekday. Blank is "not
    decided yet", and the phone then lets him pick."""

    mon: str = ""
    tue: str = ""
    wed: str = ""
    thu: str = ""
    fri: str = ""
    sat: str = ""
    sun: str = ""


class CardsFile(Base):
    preset: list[PresetSpec] = Field(default_factory=list)
    card: list[RoundCard] = Field(default_factory=list)
    week: WeekSpec = Field(default_factory=WeekSpec)


def load_cards(path: Path) -> CardsFile | None:
    """Read `rounds.toml`. None when there is no file. Raises on a bad one."""
    if not path.exists():
        return None
    loaded = CardsFile(**tomllib.loads(path.read_text(encoding="utf-8")))
    ids = Counter(card.id for card in loaded.card)
    twice = sorted(i for i, n in ids.items() if n > 1)
    if twice:
        raise ValueError(f"card id used twice: {', '.join(twice)}")
    unknown = sorted(
        f"{day} = {value!r}"
        for day, value in week_of(loaded).items()
        if value != CHOOSE and value not in ids
    )
    if unknown:
        raise ValueError(f"[week] names a card that does not exist: {', '.join(unknown)}")
    return loaded


def week_of(file: CardsFile | None) -> dict[str, str]:
    """`[week]` with the blank days left out."""
    if file is None:
        return {}
    days = file.week.model_dump()
    return {day: days[day].strip() for day in WEEKDAYS if days[day].strip()}


_cards: tuple[Path, float, CardsFile | None] | None = None


def cards(path: Path) -> CardsFile | None:
    """`load_cards`, cached on the file's mtime -- see `workouts.workouts`."""
    global _cards
    stamp = path.stat().st_mtime if path.exists() else 0.0
    if _cards is not None and _cards[0] == path and _cards[1] == stamp:
        return _cards[2]
    loaded = load_cards(path)
    _cards = (path, stamp, loaded)
    return loaded


def card_error(error: Exception) -> str:
    """A bad `rounds.toml`, in one line the phone can print."""
    if isinstance(error, ValidationError):
        first = error.errors()[0]
        where = ".".join(str(p) for p in first.get("loc", ()))
        return f"rounds.toml: {where}: {first.get('msg', 'invalid')}"
    return f"rounds.toml: {error}"


# --- athlete.toml ------------------------------------------------------------------


def athlete(path: Path) -> dict[str, Any]:
    """The parts of `athlete.toml` the clock reads, or {} with no file.

    Read here rather than through a shared loader, which the athlete-profile
    work is adding alongside this; when that lands, this becomes a call to it.
    A file that will not parse is logged and treated as absent -- it is the
    profile's to validate, and the clock still runs on its own presets."""
    if not path.exists():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        log.exception("athlete.toml did not load; the round clock goes on without it")
        return {}


def presets(facts: dict[str, Any], file: CardsFile | None) -> list[RoundPreset]:
    """The bouts first, in order, then the club's mitts circuit, then any the
    cards file adds. Each bout is named by its place in the tournament and its
    timing, because "bout 2" alone does not say how long to go."""
    out: list[RoundPreset] = []
    for bout in (facts.get("tournament") or {}).get("bout") or []:
        try:
            n, rounds = int(bout["n"]), int(bout["rounds"])
            round_s, rest_s = int(bout["round_s"]), int(bout["rest_s"])
        except (KeyError, TypeError, ValueError):
            continue
        out.append(
            RoundPreset(
                id=f"bout{n}",
                name=f"bout {n}",
                rounds=rounds,
                round_s=round_s,
                rest_s=rest_s,
                source="athlete",
            )
        )
    circuit = (facts.get("training") or {}).get("mitts_circuit") or {}
    if {"rounds", "round_s", "rest_s"} <= circuit.keys():
        out.append(
            RoundPreset(
                id="mitts_circuit",
                name="mitts circuit",
                rounds=int(circuit["rounds"]),
                round_s=int(circuit["round_s"]),
                rest_s=int(circuit["rest_s"]),
                source="athlete",
            )
        )
    for i, spec in enumerate(file.preset if file else []):
        out.append(RoundPreset(id=f"preset{i + 1}", source="cards", **spec.model_dump()))
    return out


def usual(facts: dict[str, Any]) -> dict[RoundMode, int]:
    """`[training.rounds_now]`, onto the modes. Non-numbers are skipped."""
    now = (facts.get("training") or {}).get("rounds_now") or {}
    out: dict[RoundMode, int] = {}
    for key, mode in USUAL_KEYS.items():
        value = now.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            out[mode] = value
    return out


def spar_max(facts: dict[str, Any]) -> int:
    value = (facts.get("training") or {}).get("spar_max")
    return (
        value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else SPAR_MAX
    )


# --- the panel -------------------------------------------------------------------------


def athlete_path(cfg: Any) -> Path:
    """`[paths].athlete` once the profile work adds it; the repo root's
    `athlete.toml` until then, which is where it lives."""
    if hasattr(cfg.paths, "athlete"):
        return cfg.path("athlete")
    return (cfg.root / "athlete.toml").resolve()


def panel(cfg: Any, repo: Any, today: dt.date) -> BoxingPanel:
    """The clock's presets and cards, and a fortnight of what it counts."""
    facts = athlete(athlete_path(cfg))
    error = None
    try:
        file = cards(cfg.path("rounds"))
    except (OSError, ValueError, tomllib.TOMLDecodeError) as caught:
        # ValidationError is a ValueError. Logged whole, said short -- the
        # rule `logs.py` sets for every panel.
        log.exception("rounds.toml did not load")
        file, error = None, card_error(caught)

    start = today - dt.timedelta(days=LOOKBACK_DAYS - 1)
    by_day: dict[dt.date, Counter[RoundMode]] = {}
    rounds_today = []
    for entry in repo.rounds_between(start, today):
        by_day.setdefault(entry.date, Counter())[entry.mode] += 1
        if entry.date == today:
            rounds_today.append(entry)

    return BoxingPanel(
        presets=presets(facts, file),
        cards=file.card if file else [],
        week=week_of(file),
        cards_error=error,
        rounds_by_day={day: dict(counts) for day, counts in sorted(by_day.items())},
        spar_days=repo.spar_days(start, today),
        usual=usual(facts),
        spar_max=spar_max(facts),
        rounds_today=rounds_today,
        spars_recent=repo.spars_between(today - dt.timedelta(days=FILM_DAYS - 1), today),
        opponents=repo.opponents(),
    )


def sparred_on(repo: Any, date: dt.date) -> bool:
    """Whether `date` had a spar on it -- what the next morning's ping asks
    after. Same rule as the week's count: a touch spar is not one."""
    return bool(repo.spar_days(date, date))
