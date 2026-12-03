"""The dining hall's menu, from its public feed.

Asked for 2026-11-25, the second half of "C, then B" on the diet logging
design page. He eats at North Dining Hall three times a day, and dining.nd.edu
serves its menus through Nutrislice, whose JSON feed is public: no login, no
key, nothing paid. One request per meal period returns that period's week,
every station and item, and per serving its calories, protein, carbs and fat.

It is used behind the scenes, never as a list to scroll -- today's lunch alone
is 215 entries under about 45 stations, and picking a plate item by item would
cost more taps than the one-tap plates already do. Two things read it:

- **The meal nudge** (`feel.meal_message`) names his usual plate when its main
  item is on today ("Tso's chicken is on at Global Compass"), and the tap opens
  the eat tab with that plate picked.
- **The photo batch** (`photos.context`) gets the day's menu beside each
  dining hall photo, so a plate is matched to real rows instead of guessed.

Nothing on the phone depends on it. With the feed down, or `[dining]` off, the
nudge says what it always said and the photos are estimated as before.

The feed's own numbers have errors: a pizza is listed per whole pie (2,473
kcal), the house ranch per pound, orange juice at 17 kcal for 6 fl oz. Items
over `MAX_KCAL` a serving are dropped, which catches the first two kinds; the
third is passed along, and the photo brief says the numbers can be wrong.

Cached a day per file in `[paths].dining`, written whole by `refresh`. The
clock read here is minutes since a file was written, never what day it is.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from pydantic import Field

from . import feeds, logs
from .models import domain as d
from .models.common import Base

log = logs.get(__name__)

API = (
    "https://{site}.api.nutrislice.com/menu/api/weeks/school/{hall}"
    "/menu-type/{period}/{year}/{month:02d}/{day:02d}/"
)

PERIODS = ("breakfast", "brunch", "lunch", "dinner")
"""The menu types fetched. `late-lunch` and `special` are left out: neither is
a meal he eats, and every period is a two-megabyte week."""

FOR_SLOT = {
    "breakfast": ("breakfast", "brunch"),
    "lunch": ("lunch", "brunch"),
    "dinner": ("dinner",),
}
"""Which periods answer a `[[feel.meals]]` slot. Brunch is the weekend's
breakfast and lunch at once."""

MAX_KCAL = 1500.0
"""Over this a serving is a whole tray or a pound of dressing, not a portion."""

UNITS = {"z": "oz", "flz": "fl oz"}


class Item(Base):
    """One thing on the menu, per its listed serving."""

    station: str
    name: str
    serving: str | None = None
    kcal: float | None = None
    protein: float | None = None
    carbs: float | None = None
    fat: float | None = None


class Day(Base):
    """One day's menu at one hall, by period."""

    date: dt.date
    hall: str
    fetched: dt.datetime
    periods: dict[str, list[Item]] = Field(default_factory=dict)

    def items(self, slot: str) -> list[tuple[str, Item]]:
        """Every item that answers a meal slot, with its period."""
        return [
            (period, item)
            for period in FOR_SLOT.get(slot, (slot,))
            for item in self.periods.get(period, [])
        ]


# --- the feed ---------------------------------------------------------------------


def _serving(food: dict[str, Any]) -> str | None:
    info = food.get("serving_size_info") or {}
    amount, unit = info.get("serving_size_amount"), info.get("serving_size_unit")
    if not amount:
        return None
    return f"{amount} {UNITS.get(unit, unit or '')}".strip()


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def parse_week(data: dict[str, Any]) -> dict[dt.date, list[Item]]:
    """One period's week from the feed, by day. A station header names the
    station for the items after it; an item with no food or no calories is
    dropped, and so is one over `MAX_KCAL` a serving."""
    out: dict[dt.date, list[Item]] = {}
    for day in data.get("days") or []:
        date = dt.date.fromisoformat(day["date"])
        station = ""
        items: list[Item] = []
        for row in day.get("menu_items") or []:
            if row.get("is_station_header") or row.get("is_section_title"):
                station = (row.get("text") or "").strip()
                continue
            food = row.get("food") or {}
            facts = food.get("rounded_nutrition_info") or {}
            kcal = _number(facts.get("calories"))
            name = (food.get("name") or "").strip()
            if not name or kcal is None or kcal > MAX_KCAL:
                continue
            items.append(
                Item(
                    station=station or "?",
                    name=name,
                    serving=_serving(food),
                    kcal=kcal,
                    protein=_number(facts.get("g_protein")),
                    carbs=_number(facts.get("g_carbs")),
                    fat=_number(facts.get("g_fat")),
                )
            )
        if items:
            out[date] = items
    return out


def fetch_week(
    cfg: Any, date: dt.date, get: Callable[[str], str] | None = None
) -> dict[dt.date, Day]:
    """Every period's week around `date`, as days. One request per period; a
    period that fails is missing from the days, and the rest still arrive."""
    get = get or (lambda url: feeds.http_get(url, timeout=30))
    now = dt.datetime.now().replace(microsecond=0)
    days: dict[dt.date, Day] = {}
    for period in PERIODS:
        url = API.format(
            site=cfg.dining.site,
            hall=cfg.dining.hall,
            period=period,
            year=date.year,
            month=date.month,
            day=date.day,
        )
        try:
            week = parse_week(json.loads(get(url)))
        except (*feeds.TRANSPORT_ERRORS, ValueError, KeyError) as error:
            log.warning("dining: %s for %s failed: %s", period, date, error)
            continue
        for day, items in week.items():
            days.setdefault(day, Day(date=day, hall=cfg.dining.hall, fetched=now))
            days[day].periods[period] = items
    return days


# --- the cache ----------------------------------------------------------------------


def path_for(folder: Path, date: dt.date) -> Path:
    return folder / f"{date.isoformat()}.json"


def load(folder: Path, date: dt.date) -> Day | None:
    """The cached menu for `date`, or None. A file that does not parse is
    treated as absent: the next refresh writes over it."""
    try:
        return Day.model_validate_json(path_for(folder, date).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def fresh(folder: Path, date: dt.date, hours: int) -> bool:
    """Whether `date`'s file was written in the last `hours`."""
    try:
        age = dt.datetime.now().timestamp() - path_for(folder, date).stat().st_mtime
    except OSError:
        return False
    return age < hours * 3600


def refresh(cfg: Any, folder: Path, date: dt.date, get: Callable[[str], str] | None = None) -> int:
    """Fetch the week around `date` and write a file per day. Returns how many
    days were written; zero when the feed gave nothing, which leaves every
    file as it was."""
    days = fetch_week(cfg, date, get)
    folder.mkdir(parents=True, exist_ok=True)
    for day in days.values():
        target = path_for(folder, day.date)
        partial = target.with_suffix(".part")
        partial.write_text(day.model_dump_json(), encoding="utf-8")
        partial.replace(target)
    return len(days)


_lock = threading.Lock()


def refresh_in_background(cfg: Any, folder: Path, date: dt.date) -> bool:
    """Start a refresh off the request path when `date`'s file is missing or
    stale. True if one started. Never two at once, and every failure is
    logged rather than raised -- a menu that could not be fetched is a nudge
    that says less, never a request that fell over."""
    if not cfg.dining.enabled or fresh(folder, date, cfg.dining.refresh_hours):
        return False
    if not _lock.acquire(blocking=False):
        return False

    def run() -> None:
        try:
            wrote = refresh(cfg, folder, date)
            log.info("dining: %d day(s) of %s cached", wrote, cfg.dining.hall)
        except Exception:  # a background fetch must not die loud
            log.exception("dining: refresh failed")
        finally:
            _lock.release()

    threading.Thread(target=run, name="dining-refresh", daemon=True).start()
    return True


# --- matching a plate -----------------------------------------------------------------


STOP = {"and", "with", "w", "the", "a", "of", "on", "in", "or"}


def _words(text: str) -> set[str]:
    """A name as a set of words: lower case, apostrophes dropped, a trailing
    plural `s` taken off a long word -- "General Tso's Chicken" and "general
    tso chicken" are the same three words."""
    plain = re.sub(r"['’]", "", text.lower())
    words = {w for w in re.split(r"[^a-z0-9]+", plain) if w and w not in STOP}
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words}


def main_item(items: Sequence[d.PlateItem]) -> d.PlateItem | None:
    """The item a plate is named for: the most protein, the most kcal where
    that ties or is missing. The chicken in the chicken salad, not the
    spinach."""
    known = [item for item in items if item.protein is not None or item.kcal is not None]
    if not known:
        return None
    return max(known, key=lambda item: (item.protein or 0.0, item.kcal or 0.0))


EXTRA_WORDS = 1
"""Words a menu item may have beyond the plate's: "garden herb chicken" is
"Garden Herb Grilled Chicken", and "chicken" is not "Drunken Noodles with
Chicken"."""


def on_menu(name: str, offered: Iterable[tuple[str, Item]]) -> Item | None:
    """The menu item that is `name`, or None. Every word of the name must be
    in the item's, the item may add at most `EXTRA_WORDS`, and a one-word name
    never matches -- "chicken" is on every menu. Naming a plate that is not on
    would be worse than naming none."""
    want = _words(name)
    if len(want) < 2:
        return None
    for _, item in offered:
        have = _words(item.name)
        if want <= have and len(have - want) <= EXTRA_WORDS:
            return item
    return None


def plate_on(
    day: Day | None,
    slot: str,
    plates: Iterable[tuple[str, Sequence[d.PlateItem]]],
) -> tuple[str, Item] | None:
    """The first of `plates` (slug, items), in the order given, whose main
    item is on `day`'s menu for `slot`, with the menu item that matched."""
    if day is None:
        return None
    offered = day.items(slot)
    for slug, items in plates:
        main = main_item(items)
        found = on_menu(main.name, offered) if main else None
        if found is not None:
            return slug, found
    return None


def context(day: Day | None, slot: str | None = None) -> dict[str, Any] | None:
    """A day's menu as the photo batch reads it: by period, then station, each
    item as one short line. All periods, or a slot's."""
    if day is None:
        return None
    periods = FOR_SLOT.get(slot, ()) if slot else tuple(day.periods)
    out: dict[str, dict[str, list[str]]] = {}
    for period in periods:
        for item in day.periods.get(period, []):
            facts = " / ".join(
                f"{value:g}{unit}"
                for value, unit in (
                    (item.kcal, " kcal"),
                    (item.protein, "g P"),
                    (item.carbs, "g C"),
                    (item.fat, "g F"),
                )
                if value is not None
            )
            line = f"{item.name} ({item.serving or 'serving'}): {facts}"
            out.setdefault(period, {}).setdefault(item.station, []).append(line)
    return {"hall": day.hall, "date": day.date.isoformat(), "periods": out}
