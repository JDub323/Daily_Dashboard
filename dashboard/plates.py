"""Plates: what a meal is made of, in numbers.

A plate is a `meal_name` -- the same slug a meal's `preset` holds -- and its
items (`plate_item`) carry grams, kcal, protein, carbs and fat, each with where
the number came from (`ItemSource`). A meal's numbers are its plate's, less any
item it dropped, plus every plate it added on top (`meal_mod`). Asked for
2026-11-18 so that the week's fuel has real numbers behind it.

**History follows the plate** -- his choice. Nothing here is copied onto a
meal: the totals are worked out each time a meal is read, from the plate as it
is now. Correcting the chicken salad corrects every chicken salad ever logged,
which is right, because it was the same plate and the old number was a worse
guess at it. A plate that genuinely changed is a variation, and a variation
with no items of its own borrows its parent's, the way it borrows its fills.

Pure, like `menu.py` and `health.py`. The repository reads the items and hands
them in; nothing here touches the database. `health.py` reads the *totals*
(`MealLog.macros`), which are composition, and never the name they were found
through -- the identity rule from migration 33 survives.

The import file -- how numbers arrive from the prefilled Doc and from the photo
batch -- is at the bottom.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import Field, model_validator

from . import logs
from .db.connection import transaction
from .models import api
from .models import domain as d
from .models.common import (
    MEAL_LABEL_MAX,
    Base,
    ItemSource,
    MealFlag,
    MealSize,
    MealSlug,
    ModKind,
)

if TYPE_CHECKING:
    from .db.repository import Repository

log = logs.get(__name__)

TRUST = [ItemSource.estimate, ItemSource.label, ItemSource.typed]
"""Least trusted first. A total takes the first of these any item has."""

NUMBERS = ("kcal", "protein", "carbs", "fat")

Items = Mapping[str, Sequence[d.PlateItem]]


def items_for(slug: str, items: Items) -> tuple[list[d.PlateItem], bool]:
    """A plate's items, and whether they are its parent's.

    A variation with none of its own is the parent with a different name --
    "chicken salad · extra chicken" before anyone has said how much extra --
    so it borrows. A base plate never borrows; it has what it has."""
    own = list(items.get(slug, ()))
    parent, dot, _ = slug.partition(".")
    if own or not dot:
        return own, False
    borrowed = list(items.get(parent, ()))
    return borrowed, bool(borrowed)


def total(parts: Sequence[d.PlateItem], *, partial: bool = False) -> d.Macros | None:
    """What these items add up to, or None for none.

    Each number is the sum over the items that have it, so an item missing
    its fat still counts for its protein -- and makes the whole `partial`,
    because the fat total is then a floor rather than an answer."""
    if not parts:
        return None
    sums: dict[str, float | None] = {}
    for key in NUMBERS:
        known = [value for item in parts if (value := getattr(item, key)) is not None]
        sums[key] = round(sum(known), 1) if known else None
        partial = partial or len(known) < len(parts)
    confidence = [item.confidence for item in parts if item.confidence is not None]
    return d.Macros(
        **sums,
        partial=partial,
        source=min((item.source for item in parts), key=TRUST.index),
        confidence=min(confidence) if confidence else None,
    )


def meal_macros(
    preset: str | None, mods: Iterable[d.MealMod], items: Items
) -> d.Macros | None:
    """One meal's numbers: its plate, less what it dropped, plus what it added.

    None when nothing it names has any items -- every meal logged before plates
    had numbers, and every meal with no name. A plate with no items under an
    add-on that has some is `partial`: the doughnut is known and the plate it
    rode on is not, and the sum must not read as the whole meal."""
    mods = list(mods)
    dropped = {mod.target for mod in mods if mod.kind is ModKind.drop}
    parts: list[d.PlateItem] = []
    partial = False
    if preset:
        base, _ = items_for(preset, items)
        partial = not base
        parts += [item for item in base if item.name not in dropped]
    for mod in mods:
        if mod.kind is ModKind.add:
            extra, _ = items_for(mod.target, items)
            partial = partial or not extra
            parts += extra
    return total(parts, partial=partial)


def intake_days(
    meals: Sequence[d.MealLog], today: dt.date, days: int = 7
) -> list[api.DayIntake]:
    """The last `days` days in numbers, oldest first.

    Only meals whose numbers are whole are summed -- a partial meal would make
    a day look lighter than it was -- and `counted` says how many those were,
    so a day where one plate of four had numbers reads as exactly that."""
    start = today - dt.timedelta(days=days - 1)
    out = {start + dt.timedelta(days=i): api.DayIntake(date=start + dt.timedelta(days=i))
           for i in range(days)}
    for meal in meals:
        day = out.get(meal.date)
        if day is None:
            continue
        day.meals += 1
        numbers = meal.macros
        if numbers is None or numbers.partial or numbers.kcal is None:
            continue
        day.counted += 1
        for key in NUMBERS:
            setattr(day, key, round(getattr(day, key) + (getattr(numbers, key) or 0.0), 1))
    return list(out.values())


# --- the import file -----------------------------------------------------------
#
# How numbers arrive. Two writers, one shape: the prefilled Doc he edits once
# (imported by a Claude session reading it), and the photo batch, a scheduled
# local Claude task a few times a day. Both write `batches/plates-<stamp>.json`
# and the server takes it in on the next panel read (`absorb`), the same hand-
# off the trick of the day uses -- the file is the only thing either writer
# touches, so nothing on Windows ever opens the database.
#
#   {"plates": [{"slug": "chicken_salad", "label": "chicken salad",
#                "replace": false,
#                "items": [{"name": "chicken breast", "grams": 510, "kcal": 840,
#                           "protein": 158, "carbs": 0, "fat": 18,
#                           "source": "estimate", "confidence": 0.6}],
#                "mods": [{"kind": "add", "target": "sweet_potato"},
#                         {"kind": "drop", "target": "ranch"}]}]}
#
# `replace` is what a file says about his corrections. False (the default) is
# the batch: a plate that already has items keeps them, so an estimate never
# writes over a number he typed. True is the Doc, where the list he wrote is the
# list. An add-on named in `mods` is a plate like any other and gets its own
# entry if it has numbers.


class PlateEntry(Base):
    slug: MealSlug
    label: str | None = Field(default=None, min_length=1, max_length=MEAL_LABEL_MAX)
    replace: bool = False
    refine: bool = False
    """The photo batch's answer for one of his usual plates seen in a photo:
    its portions as seen, written over the plate's *estimated* items only --
    see `Repository._refine_plate`."""
    items: list[d.PlateItem] = Field(default_factory=list, max_length=40)
    mods: list[api.MealModRequest] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def names_differ(self) -> PlateEntry:
        names = [item.name for item in self.items]
        if len(set(names)) != len(names):
            raise ValueError(f"{self.slug}: two items share a name")
        if self.replace and self.refine:
            raise ValueError(f"{self.slug}: replace and refine are two different writers")
        return self


class PhotoEstimate(Base):
    """What the photo batch made of one photo meal: the plate it is now (one
    of `plates`, or an existing one), and the size, quality and flags the
    estimate says -- written over the placeholders the meal was logged with."""

    meal_id: int
    plate: MealSlug
    label: str | None = Field(default=None, min_length=1, max_length=MEAL_LABEL_MAX)
    size: MealSize
    quality: int = Field(ge=1, le=5)
    flags: list[MealFlag] = Field(default_factory=list, max_length=len(MealFlag))


class PlateFile(Base):
    plates: list[PlateEntry] = Field(default_factory=list, max_length=400)
    photos: list[PhotoEstimate] = Field(default_factory=list, max_length=100)


def problems(file: PlateFile) -> list[str]:
    """What is wrong with a file that parsed -- the checks a model can fail
    without the schema noticing. Empty is good."""
    out = []
    for entry in file.plates:
        names = {item.name for item in entry.items}
        for mod in entry.mods:
            if mod.kind is ModKind.drop and names and mod.target not in names:
                out.append(f"{entry.slug}: drops {mod.target!r}, which is not one of its items")
        for item in entry.items:
            if item.source is ItemSource.estimate and item.confidence is None:
                out.append(f"{entry.slug}: estimate {item.name!r} has no confidence")
    return out


def apply(repo: Repository, file: PlateFile, today: dt.date) -> int:
    """Write a file's plates, then settle its photos onto them. Returns how
    many plates gained items. A photo whose meal was deleted, or was settled by
    an earlier file, is passed over."""
    written = 0
    for entry in file.plates:
        written += repo.set_plate(
            entry.slug, entry.label, entry.items, replace=entry.replace, refine=entry.refine
        )
        for mod in entry.mods:
            repo.give_plate_mod(entry.slug, mod.kind, mod.target, today, mod.label)
    for photo in file.photos:
        repo.settle_photo(photo)
    return written


PREFIX = "plates-"


def waiting(directory: Path) -> list[Path]:
    """The import files not yet taken in, oldest name first."""
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.glob(f"{PREFIX}*.json") if p.is_file())


def absorb(directory: Path, repo: Repository, today: dt.date) -> list[str]:
    """Take in every waiting file, each in its own transaction, and rename it
    `.done` -- or `.bad`, with the reason logged, when it does not parse. A bad
    file is never retried: it would fail the same way on every panel read.
    Returns what happened, one line a file."""
    said = []
    for path in waiting(directory):
        try:
            file = PlateFile.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            log.warning("plate file %s refused: %s", path.name, e)
            path.rename(path.with_suffix(".json.bad"))
            said.append(f"{path.name}: refused")
            continue
        with transaction(repo.conn):
            count = apply(repo, file, today)
        for line in problems(file):
            log.warning("plate file %s: %s", path.name, line)
        path.rename(path.with_suffix(".json.done"))
        said.append(f"{path.name}: {count} plates")
        log.info("plate file %s: %d plates written", path.name, count)
    return said
