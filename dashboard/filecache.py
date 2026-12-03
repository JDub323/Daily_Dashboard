"""Re-reading a hand-edited file only when it has changed.

The TOML files beside config.toml -- training, workouts, athlete, stats,
testday -- are edited by hand while the server runs, and editing one and
refreshing the page is the whole update cycle: no restart. Parsing one costs
nothing; the cache is there so a thirty-second poll does not re-read a file
that has not moved, not because reading is expensive.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

T = TypeVar("T")


def on_mtime(load: Callable[[Path], T]) -> Callable[[Path], T]:
    """`load`, run again only when the path or the file's mtime changes.

    An absent file reads as mtime 0.0, so `load` alone decides what absent
    means -- None for the optional files, an exception for the tracked ones --
    and the cache does not have to know which kind it is holding. A `load` that
    raises caches nothing, so a malformed file keeps raising until it is fixed,
    and the first call after the fix reads it.
    """
    last: tuple[Path, float, T] | None = None

    def read(path: Path) -> T:
        nonlocal last
        stamp = path.stat().st_mtime if path.exists() else 0.0
        if last is None or last[:2] != (path, stamp):
            last = (path, stamp, load(path))
        return last[2]

    return read
