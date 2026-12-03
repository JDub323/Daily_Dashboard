"""Yesterday's meals, asked the next morning.

Asked for 2026-11-25, the first half of "C, then B" on the diet logging design
page. A usual meal was already two taps from a nudge, and the log still went
blank for whole days -- 21 Nov had nothing, 19 and 22 Nov one meal each -- and
a week with three such days has no energy balance at all (`MIN_DAYS_FOR_INTAKE`).
So the morning check-in, which he answers every day, asks about each meal slot
yesterday left empty: the likeliest plates for it, then skipped or not sure.
Nothing is logged without a tap.

The slots are `[[feel.meals]]`, the same three the push nudges use: a slot runs
from its `since` to the next one's. A meal is in a slot the way `feel` reads
it -- an exact minute where there is one, a remembered hour at its half -- and
a snack never fills one.

Pure: the history comes in as lists, as in `menu.py` and `health.py`.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from . import feel, menu
from .models import api
from .models import domain as d
from .models.common import GapAnswer, MealSize

CHOICES = 3
"""Plates offered per slot. Three because the slot is lunch, and lunch is the
chicken salad, the Tso's chicken or the chicken and sweet potato: one guess
would be wrong a third of the time and the fallback is the name box."""


def spans(nudges: Sequence[Any]) -> list[tuple[str, int, int]]:
    """Each slot as `(name, start, end)` in minutes, `end` exclusive."""
    starts = [nudge.span[0] for nudge in nudges]
    return [
        (nudge.name, starts[i], starts[i + 1] if i + 1 < len(starts) else 24 * 60)
        for i, nudge in enumerate(nudges)
    ]


def _at(meal: d.MealLog) -> int:
    """Minutes past midnight, a remembered hour at its half (`feel._mod`)."""
    return meal.hour * 60 + (meal.minute if meal.minute is not None else 30)


def slot_of(meal: d.MealLog, slots: Sequence[tuple[str, int, int]]) -> str | None:
    """Which slot a meal fills, or None for a snack or a meal before the first."""
    if meal.is_snack:
        return None
    at = _at(meal)
    return next((name for name, start, end in slots if start <= at < end), None)


def usual_hour(
    history: Sequence[d.MealLog], nudges: Sequence[Any], slot: int, date: dt.date
) -> int:
    """The hour this slot is usually eaten on `date`'s weekday: the nudge's
    minute without its `AFTER_MIN`, kept inside the slot. Recalled meals do
    not count (`feel.usual_minutes` skips them): their hour is this answer."""
    _, start, end = spans(nudges)[slot]
    minute = feel.meal_due(history, nudges, slot, date) - feel.AFTER_MIN
    return max(start, min(end - 1, minute)) // 60


def _words(slug: str, labels: Mapping[str, str]) -> str:
    """A plate's words as the phone draws it away from its parent."""
    own = labels.get(slug) or slug.rpartition(".")[2].replace("_", " ")
    parent, dot, _ = slug.partition(".")
    if not dot:
        return own
    return f"{labels.get(parent) or parent.replace('_', ' ')} · {own}"


def choices(
    history: Sequence[d.MealLog],
    slots: Sequence[tuple[str, int, int]],
    slot: str,
    date: dt.date,
    labels: Mapping[str, str],
) -> list[api.GapChoice]:
    """The likeliest plates for `slot` on `date`, at most `CHOICES`.

    Counted over named meals in that slot before `date`: one each, and one
    more on the same weekday, so a Tuesday lunch leans to what Tuesdays are
    without ignoring the rest of the week. Ties go to whichever was eaten
    last."""
    score: Counter[str] = Counter()
    last: dict[str, dt.date] = {}
    for meal in history:
        if not meal.preset or meal.date >= date or slot_of(meal, slots) != slot:
            continue
        score[meal.preset] += 1 + (meal.date.weekday() == date.weekday())
        last[meal.preset] = max(meal.date, last.get(meal.preset, meal.date))
    ranked = sorted(score, key=lambda slug: (-score[slug], -last[slug].toordinal(), slug))
    return [api.GapChoice(slug=slug, label=_words(slug, labels)) for slug in ranked[:CHOICES]]


def open_gaps(
    date: dt.date,
    history: Sequence[d.MealLog],
    nudges: Sequence[Any],
    answered: Mapping[str, GapAnswer],
    labels: Mapping[str, str],
) -> list[api.MealGap]:
    """`date`'s slots with no meal in them and no answer, in the order they
    fall. `history` is the meals up to and including `date`."""
    slots = spans(nudges)
    filled = {slot_of(meal, slots) for meal in history if meal.date == date}
    return [
        api.MealGap(
            date=date,
            slot=name,
            hour=usual_hour(history, nudges, i, date),
            choices=choices(history, slots, name, date, labels),
        )
        for i, (name, _, _) in enumerate(slots)
        if name not in filled and name not in answered
    ]


def meal_for(slug: str, named: Sequence[d.MealLog]) -> dict[str, Any]:
    """What an `ate` logs, besides the date and hour: the plate's learned
    size, quality and flags over its own meals -- its parent's if it has none
    -- as the phone's one tap would have. A plate with no meals at all is a
    medium plate of quality 3, the same as a photo meal before its numbers."""
    own = [meal for meal in named if meal.preset == slug and not meal.recalled]
    parent, dot, _ = slug.partition(".")
    fills = menu.learned(own) or (
        menu.learned([m for m in named if m.preset == parent and not m.recalled]) if dot else None
    )
    return {
        "preset": slug,
        "size": fills.size if fills else MealSize.medium,
        "quality": fills.quality if fills else 3,
        "flags": list(fills.flags) if fills else [],
    }
