"""What the watch recorded, joined to what he logged.

He starts a Forerunner activity for lifts, runs and HIIT and types nothing
into it. `garmin.py` brings those activities in as `watch_activity` rows; this
module decides which of them are which `training_session`, and what an
unclaimed one offers to become.

Two ways an activity meets a session, and they end in the same row:

- **Claimed.** The phone lists today's unclaimed activities as "recorded, not
  logged", and one tap makes a session out of one: its day, its start, its
  minutes, and -- where the watch's Self Evaluation prompt asked -- its RPE.
  Those numbers are the watch's and the session says so
  (`minutes_source` / `rpe_source`), so a re-sync that revises the activity
  carries through.
- **Matched.** He logged the session by hand, and the activity arrived later
  (or earlier). The same date, a compatible kind and overlapping clocks join
  them. His typed numbers stand; the activity adds heart rate and the watch's
  view beside them. Logging by hand is therefore also how a watch number is
  overridden.

Heart rate rides along and is never scored here. Wrist optical HR under 16 oz
gloves is not a measurement, so nothing in this module reads it.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .models import api
from .models import domain as d
from .models.common import SessionKind, clock_minutes

# --- Garmin's types, in the session log's words ------------------------------


@dataclass(frozen=True)
class Kind:
    """What one Garmin activity type can be claimed as."""

    label: str
    """The type in plain words, for the phone's row."""

    options: tuple[api.ClaimOption, ...]
    """One button each. The first is the reading a match tries first."""

    auto: bool = True
    """Whether a sync may claim it unasked, as its first option. False where
    the first option is no likelier than the others -- see `auto_claim`."""

    ask: str | None = None
    """How the phone asks about it, where one tap on a button is not enough:
    `cardio` walks HIIT/steady and then the leaf ("cardio recorded, what
    kind?"); `practice` opens the post-practice page, whose HIIT type and RPE
    claim it. Both are pushed when a sync first finds one -- see `ping`."""


def _opt(label: str, kind: SessionKind, focus: str | None = None) -> api.ClaimOption:
    return api.ClaimOption(label=label, kind=kind, focus=focus)


# Since 2026-11-27 none of the cardio types claims itself: a morning on the
# watch is intervals or steady state, and which one -- and on what -- is the
# question the phone asks him, on a push, the moment the sync sees it.
_RUN = Kind(
    "run",
    (
        _opt("run", SessionKind.roadwork, "cardio.steady.run"),
        _opt("intervals", SessionKind.conditioning, "cardio.hiit.interval_run"),
    ),
    auto=False,
    ask="cardio",
)
_BIKE = Kind(
    "bike",
    (
        _opt("steady", SessionKind.roadwork, "cardio.steady.bike"),
        _opt("intervals", SessionKind.conditioning, "cardio.hiit.interval_bike"),
    ),
    auto=False,
    ask="cardio",
)

TYPES: dict[str, Kind] = {
    "strength_training": Kind("strength", (_opt("strength", SessionKind.strength),)),
    # HIIT on the watch is the start of practice: he wears it for the
    # finisher-first block and takes it off for the technique work. The
    # post-practice page asks which of five HIITs it was and how hard.
    "hiit": Kind("HIIT", (_opt("HIIT", SessionKind.conditioning),), auto=False, ask="practice"),
    # "Cardio" on the FR165 is whatever he did that was not a run or a lift:
    # an interval circuit some days, a steady machine others. The watch cannot
    # tell them apart, so the phone asks.
    "indoor_cardio": Kind(
        "cardio",
        (
            _opt("HIIT", SessionKind.conditioning),
            _opt("steady", SessionKind.roadwork),
        ),
        auto=False,
        ask="cardio",
    ),
    "running": _RUN,
    "treadmill_running": _RUN,
    "track_running": _RUN,
    "trail_running": _RUN,
    "indoor_running": _RUN,
    "cycling": _BIKE,
    "indoor_cycling": _BIKE,
    "elliptical": Kind(
        "elliptical", (_opt("elliptical", SessionKind.roadwork, "cardio.steady.elliptical"),)
    ),
    "stair_climbing": Kind(
        "stairs", (_opt("stairmaster", SessionKind.roadwork, "cardio.steady.stairmaster"),)
    ),
    "boxing": Kind("boxing", (_opt("boxing", SessionKind.boxing),)),
}


def kind_of(type_key: str) -> Kind:
    """The claim buttons for a Garmin type. A type nobody has mapped yet is
    still claimable, as `other`, under its own name."""
    known = TYPES.get(type_key)
    if known is not None:
        return known
    words = type_key.replace("_", " ")
    return Kind(words, (_opt(words, SessionKind.other),))


def kinds_for(type_key: str) -> set[SessionKind]:
    """Every session kind this type could have been logged as."""
    return {option.kind for option in kind_of(type_key).options}


# --- matching ------------------------------------------------------------------

SLACK_MINUTES = 15
"""How far apart two clocks may be and still be the same outing.

`started` on a session is after the warm-up; the watch starts when he presses
the button, which is usually before it. Overlap plus a quarter of an hour
absorbs that without letting a morning run claim the evening lift."""


def _span(start: str, minutes: int) -> tuple[int, int]:
    begin = clock_minutes(start)
    return begin, begin + minutes


def _overlaps(activity: d.WatchActivity, session: d.TrainingSession) -> bool:
    if session.started is None:
        return False
    a0, a1 = _span(activity.started, activity.minutes)
    s0, s1 = _span(session.started, session.minutes)
    return s0 <= a1 + SLACK_MINUTES and a0 <= s1 + SLACK_MINUTES


def pairs(
    activities: Sequence[d.WatchActivity], sessions: Sequence[d.TrainingSession]
) -> list[tuple[int, int]]:
    """`(activity_id, session_id)` for every unclaimed activity that is
    plainly one unlinked session. Pure, so it can be tested without a table.

    Same date and a kind the activity could have been, always. Then, by
    clock: a session with a start time is matched by overlap, closest start
    first. A session without one -- everything logged before migration 37 --
    is matched only when it is the one candidate on its day *and* the
    activity is the one candidate for it. Anything less certain stays
    unlinked: a wrong link moves heart rate onto the wrong session, which is
    worse than a missing one, and the claim button is still there.
    """
    linked = {s.garmin_activity_id for s in sessions if s.garmin_activity_id is not None}
    free_activities = [a for a in activities if a.id not in linked]
    free = [s for s in sessions if s.garmin_activity_id is None]
    out: list[tuple[int, int]] = []

    for activity in sorted(free_activities, key=lambda a: (a.date, a.started, a.id)):
        kinds = kinds_for(activity.type)
        candidates = [s for s in free if s.date == activity.date and s.kind in kinds]
        timed = [s for s in candidates if _overlaps(activity, s)]
        chosen: d.TrainingSession | None = None
        if timed:
            start = clock_minutes(activity.started)
            chosen = min(timed, key=lambda s: abs(clock_minutes(s.started or "00:00") - start))
        else:
            untimed = [s for s in candidates if s.started is None]
            if len(candidates) == 1 and len(untimed) == 1:
                session = untimed[0]
                rivals = [
                    a
                    for a in free_activities
                    if a.date == session.date and session.kind in kinds_for(a.type)
                ]
                if len(rivals) == 1:
                    chosen = session
        if chosen is not None:
            out.append((activity.id, chosen.id))
            free.remove(chosen)
    return out


def link(repo: Any, start: dt.date, end: dt.date) -> int:
    """Match and follow every activity dated `start`..`end`. Returns how many
    new links it made.

    Run after every sync, and after every hand-logged session, so the join
    happens whichever of the two arrives second.
    """
    activities = repo.activities_between(start, end)
    if not activities:
        return 0
    made = 0
    for activity_id, session_id in pairs(activities, repo.sessions_between(start, end)):
        repo.link_activity(session_id, activity_id)
        made += 1
    for activity in activities:
        repo.follow_activity(activity)
    return made


# --- claiming unasked ----------------------------------------------------------

AUTO_MIN_MINUTES = 5
"""Shorter than this and a sync leaves it for the tap: a treadmill warm-up
saved as its own activity, or a start pressed by mistake and saved at ten
seconds. Both happened on 2026-11-24."""


def auto_option(activity: d.WatchActivity) -> api.ClaimOption | None:
    """What a sync would claim this activity as, or None to leave it alone.

    Only an activity the watch asked about: the RPE is his answer or nothing,
    so one without it waits on the phone's row as before. Only one long
    enough to be an outing. And only a type whose first reading is the usual
    one -- a run is a run until he says it was intervals, but a Cardio
    activity is three things equally, and guessing would be the claim asking
    itself the question it exists to ask him.
    """
    if activity.rpe is None or activity.minutes < AUTO_MIN_MINUTES:
        return None
    kind = kind_of(activity.type)
    return kind.options[0] if kind.auto else None


def auto_claim(repo: Any, activity_ids: Sequence[int]) -> int:
    """Claim each of these that `auto_option` allows. Returns how many.

    The sync hands over only activities that became claimable on this pass
    -- new, or whose Self Evaluation answer just arrived -- so a session he
    deletes is never made again: by the next pass the activity is neither.
    Run after `link`, so a session he logged by hand first keeps the
    activity, and the claim here is refused as already logged.
    """
    made = 0
    for activity_id in activity_ids:
        activity = repo.activity(activity_id)
        option = auto_option(activity) if activity is not None else None
        if activity is None or option is None:
            continue
        try:
            repo.claim_activity(activity, option.kind, focus=option.focus)
        except ValueError:
            continue
        made += 1
    return made


# --- asking on a push ------------------------------------------------------------


def ping(activity: d.WatchActivity) -> dict[str, str] | None:
    """The push for an activity the phone has to ask about, or None.

    Same floor as claiming unasked: a start pressed by mistake and saved at
    ten seconds (two of them on 2026-11-24) is not worth a buzz. `url` opens
    the phone on the question; the service worker hands `go` to an open app.
    """
    if activity.minutes < AUTO_MIN_MINUTES:
        return None
    kind = kind_of(activity.type)
    tag = f"activity-{activity.id}"
    if kind.ask == "practice":
        return {
            "title": "HIIT recorded",
            "body": f"{activity.minutes} min — post-practice: which HIIT, RPE, notes",
            "tag": tag,
            "url": f"./?go=practice&activity={activity.id}",
        }
    if kind.ask == "cardio":
        return {
            "title": f"{kind.label} recorded",
            "body": f"{activity.minutes} min — what kind?",
            "tag": tag,
            "url": f"./?go=cardio&activity={activity.id}",
        }
    return None


# --- the phone's view ------------------------------------------------------------


def views(repo: Any, date: dt.date) -> list[api.ActivityView]:
    """Today's activities, each with the session that claimed it (or none)
    and the buttons that would claim it."""
    activities = repo.activities_between(date, date)
    if not activities:
        return []
    claimed = {
        s.garmin_activity_id: s.id
        for s in repo.sessions_between(date, date)
        if s.garmin_activity_id is not None
    }
    out = []
    for activity in activities:
        kind = kind_of(activity.type)
        out.append(
            api.ActivityView(
                **activity.model_dump(exclude={"minutes"}),
                label=kind.label,
                session_id=claimed.get(activity.id),
                claim=list(kind.options),
                ask=kind.ask,
            )
        )
    return out
