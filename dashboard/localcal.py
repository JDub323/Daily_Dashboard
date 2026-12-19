"""Events the dashboard draws that are not on any Google calendar.

He wanted his family's plans on the week grid over winter break, so each
week's lifts and runs could be placed around them, but not copied onto his own
Google calendars, where they would sit on his phone as duplicates. The family
calendar belongs to another account, he has no secret iCal address for it, and
Claude does not sign in to his accounts, so the events were copied from his
screenshots into `family_calendar.toml` (gitignored: it is his family's
schedule).

The file's events are merged into every calendar window `Feeds.calendar` hands
out, after its caching, so neither the in-memory copy nor the disk copy ever
holds them. They come under one calendar name, listed as `reader`: drawn and
coloured like the US holidays feed, never offered as somewhere to add.

Times are written as the server's clock reads them (Eastern, which is also
what his screenshots showed), because that is what gcalcli's own rows are.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from . import filecache
from .models.api import CalendarEvent, CalendarInfo, CalendarResponse

log = logging.getLogger(__name__)

_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class LocalEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: dt.date
    title: str
    start: str | None = None
    """"HH:MM", 24-hour. Absent for an all-day event."""
    end: str | None = None
    """"HH:MM". May be before `start`: an evening that runs past midnight,
    which the grid already draws to the end of its day."""
    until: dt.date | None = None
    """An all-day event's last day, inclusive. It is drawn as one chip a day,
    which is how a stay or a trip reads as where he is that day."""

    @field_validator("start", "end")
    @classmethod
    def _clock(cls, value: str | None) -> str | None:
        if value is not None and not _CLOCK.match(value):
            raise ValueError(f"{value!r} is not an HH:MM time")
        return value

    @model_validator(mode="after")
    def _shape(self) -> LocalEvent:
        if self.end is not None and self.start is None:
            raise ValueError(f"{self.title!r} has an end but no start")
        if self.until is not None:
            if self.start is not None:
                raise ValueError(f"{self.title!r}: only an all-day event can run until a day")
            if self.until < self.date:
                raise ValueError(f"{self.title!r} ends before it starts")
        return self


class LocalCalendar(BaseModel):
    model_config = ConfigDict(extra="forbid")

    calendar: str = "Family"
    event: list[LocalEvent] = []


def load(path: Path) -> LocalCalendar | None:
    """None when there is no file; raises `ValueError` when it does not load."""
    if not path.exists():
        return None
    return LocalCalendar(**tomllib.loads(path.read_text(encoding="utf-8")))


#: `load`, re-read only when the file changes -- see `filecache`.
cached = filecache.on_mtime(load)


def events_in(book: LocalCalendar, start: dt.date, days: int) -> list[CalendarEvent]:
    """The file's events falling in `[start, start + days)`, a row per day."""
    end = start + dt.timedelta(days=days)
    out: list[CalendarEvent] = []
    for item in book.event:
        last = item.until or item.date
        day = max(item.date, start)
        while day <= last and day < end:
            out.append(
                CalendarEvent(
                    date=day,
                    start=item.start,
                    end=item.end,
                    title=item.title,
                    calendar=book.calendar,
                )
            )
            day += dt.timedelta(days=1)
    return out


def merge(value: CalendarResponse, path: Path) -> CalendarResponse:
    """`value` with the file's events for its window added.

    A file that does not load is logged and left out: a typo in it must never
    take the week grid down with it.
    """
    if value.start is None:
        return value
    try:
        book = cached(path)
    except (OSError, ValueError) as e:
        log.warning("%s did not load, so it is left off the calendar: %s", path.name, e)
        return value
    if book is None:
        return value
    extra = events_in(book, value.start, value.days)
    if not extra:
        return value
    calendars = list(value.calendars)
    if not any(c.name == book.calendar for c in calendars):
        calendars.append(CalendarInfo(name=book.calendar, access="reader"))
    events = sorted(
        [*value.events, *extra],
        key=lambda e: (e.date, e.start is not None, e.start or ""),
    )
    return value.model_copy(update={"events": events, "calendars": calendars})
