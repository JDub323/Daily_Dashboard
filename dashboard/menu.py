"""The meal menu: which names are on it, in what order, and what they fill in.

Every answer here is read off `meal_log` at request time. Nothing about a
name's standing is stored, so there is no status column to drift from the meals
that decide it, and deleting a mis-logged meal quietly un-says whatever it
said.

The rules, all of them his choices (2026-09-23):

- **A name earns its place** by being eaten twice inside three weeks. Until
  then it exists -- the phone's name box finds it -- but the tree does not
  draw it, so a one-off does not cost a slot on a screen you read twice a day.
  It was three times until 2026-10-26: with a handful of plates eaten in
  rotation, the third time was a week of typing the same name into the box.
- **It loses its place** after thirty days uneaten, and eating it once more puts
  it straight back. Earned is for good; only *recent* is lost.
- **Every one of those clocks counts days the log was kept**, not days on the
  calendar -- see `Kept`. A month off the log is not a month of not eating
  chicken and rice, and reading it as one emptied the whole menu on the first
  morning back.
- **A base meal's standing is its family's.** Chicken and rice eaten once plain
  and once with salsa has been eaten twice; the variation still earns its own
  slot inside the branch on its own meals.
- **What it fills in is learned**, never set: the answers given most often over
  its last ten meals. Tap a name, correct the quality, log it, and the next tap
  is a little more right. A variation with no meals of its own borrows its
  parent's.
- **The order moves once a week.** See `rank_anchor`.
- **The drinks that come with it are learned too** -- see `usual_drinks`. The
  phone logs them with the meal, so the plate that always comes with milk is
  one tap and not two ladders.

Pure, like `health.py`, and like `health.py` it never feeds a name into a
score. It reads `size`, `quality` and `flags` only to hand them back as
suggestions.
"""

from __future__ import annotations

import bisect
import datetime as dt
from collections import Counter, defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence
from typing import TypeVar

from . import plates
from .models import api
from .models import domain as d
from .models.common import MealFlag, ModKind

EARN_LOGS = 2
EARN_DAYS = 21
HIDE_DAYS = 30
FILL_LOGS = 10
HOUR_DAYS = 30
RANK_DAYS = 30
DRINK_MINUTES = 60
USUAL_DRINKS = 2

T = TypeVar("T", bound=Hashable)


def rank_anchor(today: dt.date) -> dt.date:
    """The Sunday on or before `today` -- the day the order was last decided.

    The menu is ranked by how often each thing was eaten in the thirty days up
    to this date rather than up to today, so the order holds still for a week
    at a time. That is the one finding the adaptive-menu research is unanimous
    about (split menus, Sears & Shneiderman; Findlater & McGrenere 2004): a
    list that reorders itself costs more than it saves once a thumb has
    learned where things are. The part that *should* move with the day is the
    phone's "likely now" row, and that is a separate row for exactly this
    reason.
    """
    return today - dt.timedelta(days=(today.weekday() + 1) % 7)


class Kept:
    """The days the meal log was kept, and the distance between two dates
    counted in them.

    Every window on this menu -- earning, fading, the likely-now hours, the
    rank -- used to be measured on the calendar, which is the right clock for
    a log that is always kept and the wrong one for this log. It went a month
    without a meal in it (2026-09-26 to 10-26, the dashboard paused for part
    of that), and on the first morning back every name had been "uneaten" for
    thirty days: the menu was empty exactly when it was wanted most. A day
    with no meal logged at all is a day the log says nothing about, so it
    does not move any of these clocks.

    Today always counts, logged or not -- it is the day being looked at, and a
    morning with breakfast still to come is not a gap. `None` means every
    calendar day was kept, which is the old reading and what the tests of the
    rules themselves use.
    """

    def __init__(self, days: Iterable[dt.date] | None, today: dt.date) -> None:
        self.days = None if days is None else sorted({*days, today})

    def between(self, since: dt.date, until: dt.date) -> int:
        """Kept days after `since`, up to and including `until`."""
        if self.days is None:
            return (until - since).days
        return bisect.bisect_right(self.days, until) - bisect.bisect_right(self.days, since)


def earned(dates: Sequence[dt.date], kept: Kept | None = None) -> bool:
    """Whether any two consecutive meals fall inside one 21-day window, of kept
    days.

    `dates` sorted. Consecutive is enough: if any two are inside a window, the
    two nearest each other are."""
    kept = kept or Kept(None, dt.date.max)
    return any(
        kept.between(dates[i], dates[i + EARN_LOGS - 1]) <= EARN_DAYS - 1
        for i in range(len(dates) - EARN_LOGS + 1)
    )


def _mode(values: Sequence[T]) -> T:
    """The commonest value, ties going to whichever was seen last -- the plate
    as it is now beats the plate as it was."""
    counts = Counter(values)
    latest = {value: i for i, value in enumerate(values)}
    return max(counts, key=lambda value: (counts[value], latest[value]))


def learned(meals: Sequence[d.MealLog]) -> api.MealFills | None:
    """What these meals, oldest first, say the name fills in.

    Size and quality are the mode. A flag is on if it was on for more than half
    of them, and at exactly half it follows the latest -- so a name logged
    twice, once as a snack and once not, fills in whatever it was last time.
    """
    recent = list(meals)[-FILL_LOGS:]
    if not recent:
        return None
    flags = [
        flag
        for flag in MealFlag
        if (on := sum(flag in meal.flags for meal in recent)) * 2 > len(recent)
        or (on * 2 == len(recent) and flag in recent[-1].flags)
    ]
    return api.MealFills(
        size=_mode([meal.size for meal in recent]),
        quality=_mode([meal.quality for meal in recent]),
        flags=flags,
    )


def _minute(hour: int, minute: int | None) -> int:
    return hour * 60 + (minute or 0)


def usual_drinks(meals: Sequence[d.MealLog], drinks: Sequence[d.DrinkLog]) -> list[api.UsualDrink]:
    """What these meals, oldest first, are usually drunk with.

    A drink goes with a meal if it was logged the same day within an hour of
    it -- the phone hands you the drink ladder straight after a meal, so most
    land on the same minute. The same rule as a flag in `learned`, over the
    same last ten meals: a drink is usual if it came with more than half of
    them, and at exactly half if it came with the latest. At most two, the
    commonest first, and the nearer in time where that ties.

    A drink is the whole of what the phone would post -- name, tags and
    amount -- because that is what gets logged again. Milk at 1 and milk at 2
    are two different habits, and averaging them would log a drink nobody had.
    """
    recent = list(meals)[-FILL_LOGS:]
    if not recent or not drinks:
        return []
    by_day: dict[dt.date, list[d.DrinkLog]] = defaultdict(list)
    for drink in drinks:
        by_day[drink.date].append(drink)

    seen: Counter[tuple] = Counter()
    gap: dict[tuple, int] = {}
    last: set[tuple] = set()
    for meal in recent:
        at = _minute(meal.hour, meal.minute)
        near: dict[tuple, int] = {}
        for drink in by_day.get(meal.date, []):
            apart = abs(_minute(drink.hour, drink.minute) - at)
            if apart <= DRINK_MINUTES:
                key = (drink.name, tuple(drink.tags), drink.amount)
                near[key] = min(apart, near.get(key, apart))
        for key, apart in near.items():
            seen[key] += 1
            gap[key] = min(apart, gap.get(key, apart))
        last = set(near)

    usual = [
        key
        for key, on in seen.items()
        if on * 2 > len(recent) or (on * 2 == len(recent) and key in last)
    ]
    usual.sort(key=lambda key: (-seen[key], gap[key]))
    return [
        api.UsualDrink(name=name, tags=list(tags), amount=amount)
        for name, tags, amount in usual[:USUAL_DRINKS]
    ]


def offered_mods(
    slug: str,
    family: Sequence[d.MealLog],
    items: plates.Items,
    labels: Mapping[str, str],
    given: Iterable[tuple[ModKind, str, dt.date]],
    clock: Kept,
    today: dt.date,
) -> list[api.OfferedMod]:
    """The modifier chips a plate offers, commonest first.

    The same rules as a name's place on the menu, one level down: a modifier
    is offered while it was used on this plate's family inside the last thirty
    kept days, or was listed for it (`given`) inside them. Used or not, after
    thirty days of nothing it stops being a chip -- it is still one search away
    on the phone, and one use brings it back.

    The family is the base plate's, variations included, because "no ranch"
    on the chicken salad is just as likely on the chicken salad with extra
    chicken. A `drop` is only offered while the plate still has the item; an
    `add` never offers the plate itself."""
    have = {item.name for item in plates.items_for(slug, items)[0]}
    uses: Counter[tuple[ModKind, str]] = Counter()
    for meal in family:
        if clock.between(meal.date, today) < HIDE_DAYS:
            uses.update((ModKind(mod.kind), mod.target) for mod in meal.mods)
    listed = {
        (ModKind(kind), target): when
        for kind, target, when in given
        if clock.between(when, today) < HIDE_DAYS
    }
    out = []
    for kind, target in {*uses, *listed}:
        if kind is ModKind.drop and target not in have:
            continue
        if kind is ModKind.add and target == slug:
            continue
        words = (
            f"no {target}"
            if kind is ModKind.drop
            else f"+ {labels.get(target) or target.rpartition('.')[2].replace('_', ' ')}"
        )
        out.append(api.OfferedMod(kind=kind, target=target, label=words, uses=uses[(kind, target)]))
    return sorted(out, key=lambda mod: (-mod.uses, mod.kind is ModKind.drop, mod.label))


def meal_menu(
    names: Iterable[tuple[str, str, dt.date | None]],
    meals: Sequence[d.MealLog],
    today: dt.date,
    *,
    kept: Iterable[dt.date] | None = None,
    drinks: Sequence[d.DrinkLog] = (),
    items: plates.Items | None = None,
    given_mods: Iterable[tuple[str, ModKind, str, dt.date]] = (),
) -> list[api.MealName]:
    """Every name, with its standing as of `today`.

    `names` is `Repository.meal_names`; `meals` is every meal with a name,
    oldest first. A meal naming a slug with no row is still counted -- under
    its slug spelled out -- and so is a variation's missing parent, because the
    write path makes both impossible and a menu that dropped them would be
    hiding the bug.

    `kept` is every day any meal was logged (`Repository.meal_days`); None
    reads every calendar day as kept. `drinks` is every drink on a day a named
    meal was eaten (`Repository.meal_drinks`). `items` is every plate's items
    (`Repository.plate_items`) and `given_mods` the modifiers listed for a
    plate before use (`Repository.plate_mods_given`).
    """
    items = items or {}
    given_by: dict[str, list[tuple[ModKind, str, dt.date]]] = defaultdict(list)
    for plate, kind, target, when in given_mods:
        given_by[plate].append((kind, target, when))
    clock = Kept(kept, today)
    by_slug: dict[str, list[d.MealLog]] = defaultdict(list)
    for meal in meals:
        if meal.preset and meal.date <= today:
            by_slug[meal.preset].append(meal)

    table = {slug: (label, given) for slug, label, given in names}
    for slug in [*by_slug, *(s.partition(".")[0] for s in [*by_slug, *table] if "." in s)]:
        table.setdefault(slug, (slug.rpartition(".")[2].replace("_", " "), None))

    anchor = rank_anchor(today)

    def family(slug: str) -> list[d.MealLog]:
        """A base meal's own meals and its variations', oldest first. A
        variation's family is itself."""
        if "." in slug:
            return by_slug.get(slug, [])
        rows = [
            meal
            for other, mine in by_slug.items()
            if other == slug or other.startswith(f"{slug}.")
            for meal in mine
        ]
        return sorted(rows, key=lambda meal: (meal.date, meal.hour, meal.minute or 0, meal.id))

    def weight(slug: str) -> int:
        """Meals in the thirty kept days up to the anchor. A base meal counts
        its variations too: chicken and rice eaten five ways is eaten a lot."""
        return sum(
            meal.date <= anchor and clock.between(meal.date, anchor) < RANK_DAYS
            for meal in family(slug)
        )

    # Rank within each level: by weight, then by label so that ties -- every
    # new name starts at zero -- sit still too.
    siblings: dict[str | None, list[str]] = defaultdict(list)
    for slug in table:
        parent, dot, _ = slug.partition(".")
        siblings[parent if dot else None].append(slug)
    rank: dict[str, int] = {}
    for group in siblings.values():
        ordered = sorted(group, key=lambda slug: (-weight(slug), table[slug][0].lower(), slug))
        rank.update({slug: i for i, slug in enumerate(ordered)})

    out = []
    for slug, (label, given) in table.items():
        rows = by_slug.get(slug, [])
        dates = [meal.date for meal in rows]
        parent, dot, _ = slug.partition(".")
        standing = [meal.date for meal in family(slug)]
        latest = max([*standing[-1:], *([given] if given else [])], default=None)
        live = (
            (given is not None or earned(standing, clock))
            and latest is not None
            and clock.between(latest, today) < HIDE_DAYS
        )
        # A recalled meal (the check-in's "yesterday" row) was eaten, so it
        # counts toward the standing above, but its hour, fills and missing
        # drinks are this menu's own guesses: learning from them would teach
        # the guess back to itself.
        lived = [meal for meal in rows if not meal.recalled]
        hours = [0] * 24
        for meal in lived:
            if clock.between(meal.date, today) < HOUR_DAYS:
                hours[meal.hour] += 1
        fills = learned(lived)
        usual = usual_drinks(lived, drinks)
        if fills is None and dot:
            elders = [meal for meal in by_slug.get(parent, []) if not meal.recalled]
            fills = learned(elders)
            usual = usual_drinks(elders, drinks)
        made_of, borrowed = plates.items_for(slug, items)
        base = parent if dot else slug
        offered = offered_mods(
            slug,
            family(base),
            items,
            {name: words for name, (words, _) in table.items()},
            [*given_by.get(base, []), *(given_by.get(slug, []) if dot else [])],
            clock,
            today,
        )
        out.append(
            api.MealName(
                slug=slug,
                label=label,
                parent=parent if dot else None,
                live=live,
                rank=rank[slug],
                fills=fills,
                drinks=usual,
                hours=hours,
                count=len(rows),
                last=dates[-1] if dates else None,
                items=made_of,
                borrowed=borrowed,
                macros=plates.total(made_of),
                mods=offered,
            )
        )
    return sorted(out, key=lambda name: name.slug)
