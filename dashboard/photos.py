"""Photo meals: a picture now, the numbers later.

Asked for 2026-11-18 for the meals that are not one of his plates -- the
dining-hall special, a protein bar, a plate at a friend's. The camera button on
the phone logs the meal at once with its time and the picture (`save` below,
`POST /api/meal/photo`); logging never waits on an estimate.

The estimate comes from a scheduled local Claude task a few times a day -- his
choice, free and hours late, over a paid vision call per photo (about $0.001 on
Haiku 5.5 or $0.02 on Sonnet 5.5; he declined both). The task runs
`./batch.sh --photo-context`, which prints everything below as JSON: the
waiting photos with paths it can open, his plates so it can match the nearest,
the plates eaten without numbers, the rules and the schema. It writes
`batches/plates-photo-<stamp>.json` and checks it with `--validate-plates`; the
server takes the file in on its next panel read (`plates.absorb`), turning each
photo into a plate -- a new one, or a variation of the nearest -- so running it
back is one tap.

Pictures live in `[paths].photos`, never in the database or in git.
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import re
import secrets
from pathlib import Path
from typing import Any

from . import dining, logs, plates, recall
from .config import Settings
from .db.repository import Repository

log = logs.get(__name__)

MAX_BYTES = 3_000_000

KINDS = {b"\xff\xd8\xff": ".jpg", b"\x89PNG\r\n\x1a\n": ".png"}


def save(directory: Path, data: str, date: dt.date) -> str | None:
    """Write one photo and return its file name, or None when it is not a
    JPEG or PNG -- the meal is logged either way, with its photo `failed`."""
    text = data.split(",", 1)[1] if data.startswith("data:") else data
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        log.warning("photo meal: the picture is not base64")
        return None
    suffix = next((ext for magic, ext in KINDS.items() if raw.startswith(magic)), None)
    if suffix is None or len(raw) > MAX_BYTES:
        log.warning("photo meal: not a JPEG or PNG under %d bytes", MAX_BYTES)
        return None
    directory.mkdir(parents=True, exist_ok=True)
    name = f"{date.isoformat()}-{secrets.token_hex(4)}{suffix}"
    (directory / name).write_bytes(raw)
    return name


def windows_path(path: Path) -> str:
    """`/mnt/c/Users/...` as `C:\\Users\\...` -- the task runs on Windows and
    opens the picture there. Any other path is returned as it is."""
    text = str(path)
    found = re.match(r"^/mnt/([a-z])/(.*)$", text)
    if not found:
        return text
    return f"{found.group(1).upper()}:\\" + found.group(2).replace("/", "\\")


BRIEF = """\
Estimate each waiting meal photo, and give numbers to the plates listed in
`unfilled`. Write one JSON file in the schema below to `output_windows_path`
(the same file as `output_path`, seen from Windows), then run the validate
command. Nothing else in the repo changes. With `nothing_to_do` true, stop.

For each photo (open `windows_path` to see it; read its `note` too):
1. Packaged product (a protein shake, a bar, a can): read the nutrition label
   in the photo if it shows, else use that product's published numbers. One
   item per product, `source` = "label", confidence omitted.
2. Anything else (dining hall, homemade, restaurant): list the components you
   can see, each with grams as served and kcal / protein / carbs / fat, `source`
   = "estimate" and a `confidence` from 0 to 1. Be honest: portions from a
   photo are rarely better than 0.5.
3. Match it against `plates`. If it is one of them as listed, name that slug in
   `photos[].plate`. Then read its portions off the photo -- how many tenders,
   how much rice -- and if they are not what the plate's items say, add an
   entry for that slug with `refine: true` and the items as you see them,
   using the plate's own item names where they are the same food. Refine
   replaces only items that are estimates and are no more confident than
   yours; anything he typed stays. If it is one of them with a real
   difference (more chicken, a different side), make a variation: slug
   "<parent>.<what_differs>", label = the difference in a few words, with its
   own full item list. Otherwise a new base plate: a short lowercase slug and a
   label he would recognise ("stir fry + rice").
4. `size` from the total: under 550 kcal small, under 950 medium, else large.
   `quality` 1-5 for how processed (5 = whole ingredients cooked plainly,
   1 = fast food / candy). `flags` from: protein, fried, snack, salty.

5. When a photo has a `menu` (the dining hall's menu for that meal, per
   serving) and it is a dining hall plate, find what you see on it. Use the
   menu's name for the item and its numbers times the servings you see, still
   `source` = "estimate", with a `confidence` for the serving count (up to
   0.8). The feed has some wrong numbers -- a juice at 17 kcal, a dressing per
   pound -- so overrule a line that is plainly wrong. A photo that is not from
   the dining hall ignores the menu.

A waiting meal with no `windows_path` was described in words alone: estimate
it from its `note`, every confidence 0.5 or under. A meal with `rough` true is
a big shared meal -- a holiday dinner, a buffet -- and its note says how much
of it he ate: estimate one plate of the likely dishes scaled by that, every
confidence 0.4 or under, as a new plate named for the occasion.

For each plate in `unfilled`: give it items from its words alone, all
`estimate`, with confidences.

For each plate in `borrowed`: it is a variation with no items of its own, so
it counts as its parent (`parent_items`). Read its label against the parent:
"no sp" means no sweet potato, "extra chicken" means more of it. Give it its
own full item list -- a plain copy of the parent's when nothing differs -- so
it is not asked about again.
"""

RULES = [
    "slugs: lowercase a-z0-9 and underscores, at most one dot (parent.variation), 2-64 chars",
    "labels: at most 40 characters",
    "every estimate item has a confidence; label items have none",
    "numbers in grams and kcal; leave a number out rather than guess zero",
    "photos[].meal_id must be one of the waiting photos",
    "never set replace: true -- that is for his own edits",
    "refine: true only on a slug already in `plates`, never with replace",
]

SCHEMA = {
    "plates": [
        {
            "slug": "stir_fry_rice",
            "label": "stir fry + rice",
            "items": [
                {
                    "name": "white rice",
                    "grams": 200,
                    "kcal": 260,
                    "protein": 5,
                    "carbs": 57,
                    "fat": 1,
                    "source": "estimate",
                    "confidence": 0.5,
                },
            ],
        }
    ],
    "photos": [
        {
            "meal_id": 123,
            "plate": "stir_fry_rice",
            "size": "medium",
            "quality": 3,
            "flags": ["protein"],
        }
    ],
}


def context(settings: Settings, repo: Repository, today: dt.date) -> dict[str, Any]:
    """What one run of the photo task needs, as JSON."""
    folder = settings.path("photos")
    items = repo.plate_items()
    names = repo.meal_names()
    used = repo.plates_eaten()
    # A photo already estimated in a file the server has not read in yet is
    # not waiting any more: the laptop slept between the two runs, and the
    # second one would estimate it again (meal 152, 2026-11-24).
    queued = pending_photo_ids(settings.path("batches"))
    # And a meal Claude Code is looking at right now, or whose questions are
    # waiting for him (`dashboard/ask.py`), is not the batch's yet: its answer
    # is on its way, and an estimate made without his answers would land
    # first and close the questions.
    queued |= repo.open_ask_ids()
    rough = repo.rough_meal_ids()
    photos_waiting = [row for row in repo.waiting_photos() if row[0] not in queued]
    menus = _menus(settings, {row[1] for row in photos_waiting})
    slots = recall.spans(settings.feel.meals)
    waiting = [
        {
            "meal_id": meal_id,
            "date": date.isoformat(),
            "at": f"{hour:02d}:{minute or 0:02d}",
            "windows_path": windows_path(folder / file) if file else None,
            "note": note,
            "rough": meal_id in rough,
            "menu": dining.context(menus.get(date), _slot(slots, hour, minute)),
        }
        for meal_id, date, hour, minute, file, note in photos_waiting
    ]
    unfilled = [
        {"slug": slug, "label": label}
        for slug, label, _ in names
        if slug in used and not plates.items_for(slug, items)[0]
    ]
    # A variation with no items counts as its parent, which is wrong for one
    # that leaves something off: "no sp" was counting the sweet potato.
    borrowed = []
    for slug, label, _ in names:
        parent_items, borrows = plates.items_for(slug, items)
        if slug in used and borrows:
            borrowed.append(
                {
                    "slug": slug,
                    "label": label,
                    "parent_items": [item.model_dump(exclude_none=True) for item in parent_items],
                }
            )
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    out = settings.path("batches") / f"{plates.PREFIX}photo-{stamp}.json"
    return {
        "date": today.isoformat(),
        "nothing_to_do": not waiting and not unfilled and not borrowed,
        "waiting": waiting,
        "plates": plate_list(repo),
        "unfilled": unfilled,
        "borrowed": borrowed,
        "output_path": str(out),
        "output_windows_path": windows_path(out),
        "validate": f"./batch.sh --validate-plates {out}",
        "brief": BRIEF,
        "rules": RULES,
        "schema": SCHEMA,
    }


def plate_list(repo: Repository) -> list[dict[str, Any]]:
    """His plates that have numbers, each with its items -- what an estimate
    matches a photo against."""
    items = repo.plate_items()
    out = []
    for slug, label, _ in repo.meal_names():
        own = plates.items_for(slug, items)[0]
        if own:
            out.append(
                {
                    "slug": slug,
                    "label": label,
                    "items": [item.model_dump(exclude_none=True) for item in own],
                }
            )
    return out


def _menus(settings: Settings, dates: set[dt.date]) -> dict[dt.date, dining.Day]:
    """The dining hall's menu for each date a photo waits on, fetched now for
    a date not cached yet -- this runs from the batch, where a request is
    fine. Empty with `[dining]` off."""
    if not settings.dining.enabled:
        return {}
    folder = settings.path("dining")
    out: dict[dt.date, dining.Day] = {}
    for date in dates:
        day = dining.load(folder, date)
        if day is None:
            dining.refresh(settings, folder, date)
            day = dining.load(folder, date)
        if day is not None:
            out[date] = day
    return out


def _slot(slots: list[tuple[str, int, int]], hour: int, minute: int | None) -> str | None:
    """Which meal a photo's time falls in, as `recall.slot_of` reads a meal."""
    at = hour * 60 + (minute if minute is not None else 30)
    return next((name for name, start, end in slots if start <= at < end), None)


def check(path: Path, repo: Repository, *, batch: bool = True) -> list[str]:
    """What is wrong with a written file, against the database as it stands.
    Empty is good. `batch=False` is his Doc, which may replace items."""
    try:
        file = plates.PlateFile.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"does not parse: {e}"]
    return check_file(file, repo, queued=pending_photo_ids(path.parent, besides=path), batch=batch)


def check_file(
    file: plates.PlateFile,
    repo: Repository,
    *,
    queued: set[int] | frozenset[int] = frozenset(),
    batch: bool = True,
) -> list[str]:
    """`check` on a file already parsed -- also what `dashboard/ask.py` runs
    on Claude Code's answer. `queued` are photos some other file has."""
    out = plates.problems(file)
    waiting = {row[0] for row in repo.waiting_photos()}
    names = {slug for slug, _, _ in repo.meal_names()}
    known = names | {p.slug for p in file.plates}
    for photo in file.photos:
        if photo.meal_id not in waiting:
            out.append(f"photo {photo.meal_id} is not waiting")
        elif photo.meal_id in queued:
            out.append(f"photo {photo.meal_id} is already estimated in a file not read in yet")
        if photo.plate not in known:
            out.append(f"photo {photo.meal_id} names {photo.plate!r}, which has no plate entry")
    for entry in file.plates:
        if entry.replace and batch:
            out.append(f"{entry.slug}: replace is for his own edits, not the batch")
        if entry.refine and entry.slug not in names:
            out.append(f"{entry.slug}: refine is for a plate he already has; this one is new")
    return out


def pending_photo_ids(directory: Path, besides: Path | None = None) -> set[int]:
    """Every photo named in an import file the server has not read in yet --
    `plates.waiting`, less `besides`. A file that does not parse names none:
    the server will refuse it, and the photo is waiting again."""
    out: set[int] = set()
    for path in plates.waiting(directory):
        if besides is not None and path.resolve() == besides.resolve():
            continue
        try:
            file = plates.PlateFile.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.update(photo.meal_id for photo in file.photos)
    return out
