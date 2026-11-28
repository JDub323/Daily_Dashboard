"""Boxing: rounds, round cards and spar cards -- the models.

Their own module so the shared `api.py` and `domain.py` carry only the two
hooks that join them to a session: `SessionRequest.rounds` / `.spars` and
`HealthPanel.boxing`. See `dashboard/rounds.py` for the working parts and
migration 45 for the tables.

The ontology this follows: a round is a block inside a session, as a lift is.
So rounds and spars ride on `POST /api/session` and land as children of the
`training_session` row, in its transaction, under one delivery proof. Nothing
here is free-floating -- a later redesign into one entry per outing keys off
the session id, and these come along.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from .common import Base, ClockTime, HeadShots, Measured, RoundMode

CardId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,31}$")]
"""A card's id in `rounds.toml`. Checked for shape and never against the file,
for `LiftEntry`'s reason: the file is edited and the phone's queue is not."""

FILM_PATTERN = r"^https?://\S{3,}$"
"""A link and nothing else. `web/m/rounds.js` refuses the same pattern before a
spar is queued, because a 422 is what the queue drops -- and it would drop the
whole session with it."""

FilmLink = Annotated[str, Field(min_length=10, max_length=500, pattern=FILM_PATTERN)]


# --- what the phone posts ------------------------------------------------------


class RoundEntry(Base):
    """One round, as done. `n` is not here: it is the round's place in the
    list, numbered by the server so two rounds cannot claim the same one."""

    mode: RoundMode
    seconds: int = Field(ge=1, le=900)
    """What ran -- a pause is not counted, an early end counts what it got to."""
    planned: int | None = Field(default=None, ge=10, le=900)
    """What the clock was set to. None on a round typed in afterwards."""
    started: ClockTime | None = None
    card: CardId | None = None
    source: Measured = Measured.clock


class SparEntry(Base):
    """One spar, one partner -- the card he asked for on 2026-11-18."""

    opponent: str | None = Field(default=None, max_length=40)
    strength: int = Field(ge=1, le=5)
    """The partner's, against him: 1 much weaker, 3 even, 5 much stronger."""
    rounds: int = Field(ge=1, le=20)
    round_s: int = Field(ge=30, le=600)
    rounds_source: Measured = Measured.typed
    """`clock` when the rounds and their length were taken off the round clock."""
    offense: int = Field(ge=1, le=5)
    defense: int = Field(ge=1, le=5)
    cardio: int = Field(ge=1, le=5)
    head: HeadShots
    film: FilmLink | None = None
    note: str | None = Field(default=None, max_length=200)

    @field_validator("opponent", "note", "film", mode="before")
    @classmethod
    def _blank_is_absent(cls, value: object) -> object:
        """An empty box is no answer, not a zero-length one the table refuses."""
        if isinstance(value, str) and not value.strip():
            return None
        return value


class SparFilmRequest(Base):
    """The film link, added after the fact -- someone else films and sends it.
    None takes it off again. `date` is the day whose panel comes back, as on
    every other write -- `DateBody`'s shape, which lives in `api.py`."""

    date: dt.date
    spar_id: int
    film: FilmLink | None = None

    @field_validator("film", mode="before")
    @classmethod
    def _blank_is_absent(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


def check_spars(kind: str, spars: list[SparEntry]) -> None:
    """A spar card belongs on a sparring session. Refused rather than moved,
    for the reason `SessionRequest` refuses a focus that disagrees with its
    kind: the phone only offers the card under sparring, so a body that
    disagrees is a client bug."""
    if spars and kind != "sparring":
        raise ValueError("a spar card goes on a sparring session")


# --- what was stored -------------------------------------------------------------


class RoundLog(Base):
    id: int
    session_id: int
    date: dt.date
    n: int
    mode: RoundMode
    seconds: int
    planned: int | None = None
    started: str | None = None
    card: str | None = None
    source: Measured


class SparLog(Base):
    id: int
    session_id: int
    date: dt.date
    opponent: str | None = None
    strength: int
    rounds: int
    round_s: int
    rounds_source: Measured
    offense: int
    defense: int
    cardio: int
    head: HeadShots
    film: str | None = None
    note: str | None = None


# --- what the phone draws ------------------------------------------------------------


class CardRound(Base):
    """One round of a card: what to work on, and what the holder does."""

    do: str = Field(min_length=2, max_length=160)
    holder: str | None = Field(default=None, max_length=160)
    """For mitts: written for whoever is holding, who has not read the card."""


class RoundCard(Base):
    """A drafted workout for one mode, one focus per round -- `rounds.toml`.

    `every` is a line that holds for every round (the Engine card's "sharp
    exhale on every punch"); `split` cuts each round into segments the clock
    calls out with a beep, named by `split_names` -- 20 s steady, 10 s all out.
    """

    id: CardId
    name: str = Field(min_length=2, max_length=40)
    mode: RoundMode
    rounds: int = Field(ge=1, le=30)
    round_s: int = Field(ge=10, le=900)
    rest_s: int = Field(ge=0, le=600)
    aim: str | None = Field(default=None, max_length=200)
    """Why this card exists: which goal, or which part of last year's loss."""
    holder: str | None = Field(default=None, max_length=200)
    before: str | None = Field(default=None, max_length=200)
    after: str | None = Field(default=None, max_length=200)
    every: str | None = Field(default=None, max_length=160)
    between: str | None = Field(default=None, max_length=160)
    """What to do in the rest -- breathing, mostly, since that went first."""
    split: list[int] = Field(default_factory=list, max_length=12)
    split_names: list[str] = Field(default_factory=list, max_length=12)
    round: list[CardRound] = Field(default_factory=list, max_length=30)
    fix: bool = False
    """A fix-it card: the phone asks what is being fixed before the clock
    starts, and the session the rounds go up with carries the answer."""
    draft: bool = True
    """Every card starts as a draft, for a coach to change. Set it false once
    one has been gone over."""

    @model_validator(mode="after")
    def _shape(self) -> RoundCard:
        if self.round and len(self.round) != self.rounds:
            raise ValueError(
                f"card {self.id!r}: {len(self.round)} rounds written, `rounds` says {self.rounds}"
            )
        if not self.round and not self.every:
            raise ValueError(f"card {self.id!r}: give each round a focus, or an `every` line")
        if self.split:
            if any(s < 3 for s in self.split):
                raise ValueError(f"card {self.id!r}: a split segment is at least 3 s")
            if self.split_names and len(self.split_names) != len(self.split):
                raise ValueError(f"card {self.id!r}: one name per split segment")
        return self


class RoundPreset(Base):
    """A timing: rounds x length, and the rest between."""

    id: str
    name: str
    rounds: int = Field(ge=1, le=30)
    round_s: int = Field(ge=10, le=900)
    rest_s: int = Field(ge=0, le=600)
    source: Literal["athlete", "cards"]
    """`athlete` for the bouts and the club's mitts circuit, out of
    `athlete.toml`; `cards` for one written in `rounds.toml`."""


class BoxingPanel(Base):
    """Everything the round clock and the spar card need, on the health panel.

    The week's counts are not summed here. The phone sums them, because it is
    the one that also holds rounds not yet sent -- the clock's draft and the
    queue -- and a count that leaves those out is wrong in exactly the gym it
    is read in. So this sends the days, and `web/m/rounds.js` does the week.
    """

    presets: list[RoundPreset] = Field(default_factory=list)
    cards: list[RoundCard] = Field(default_factory=list)
    week: dict[str, str] = Field(default_factory=dict)
    """`rounds.toml`'s `[week]`: a weekday (`mon`..`sun`) to the card id that
    follows practice that day, or `choose` for pick-any. Days left blank are
    absent."""
    cards_error: str | None = None
    """A `rounds.toml` that would not load, in a sentence. Said out loud rather
    than raised: every log on the phone answers with this panel, and a typo in
    a card must not stop a meal being logged."""

    rounds_by_day: dict[dt.date, dict[RoundMode, int]] = Field(default_factory=dict)
    """Rounds logged per day per mode, over the last fortnight."""
    spar_days: list[dt.date] = Field(default_factory=list)
    """Days with a spar on them over the last fortnight: a spar card, or a
    sparring session that was not a touch spar. Touch spars are partner drills
    at practice most weekdays; counting them would break the club's rule by
    Wednesday of every week."""

    usual: dict[RoundMode, int] = Field(default_factory=dict)
    """His rounds a week before the pit opened -- `[training.rounds_now]`."""
    spar_max: int = 3
    """`[training].spar_max`: the club's three a week, never two days running."""

    rounds_today: list[RoundLog] = Field(default_factory=list)
    spars_recent: list[SparLog] = Field(default_factory=list)
    """The last week's spar cards -- the session list's lines, and the film
    box for any whose link has not come in yet."""
    opponents: list[str] = Field(default_factory=list)
    """Partners sparred before, most recent first -- the spar card's quick picks."""
