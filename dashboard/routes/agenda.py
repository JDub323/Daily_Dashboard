r"""The week grid's calendar and the todo list in it.

One line typed into the box becomes an event or a todo. Two pieces turn it
into one: `calparse` turns the line into a title and a span, and `todo.route`
reads the calendar off the words typed -- `\event`, a "quoted" name, `\gym`, a
class and an exam word. There is no guess anywhere in it.
"""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter

from .. import feeds, logs, state, todo
from ..config import Settings
from ..db import Repository
from ..deps import Cfg, Fetch, Repo, Today
from ..feeds import FeedError, Feeds
from ..models import api

log = logs.get(__name__)


def _week_start(date: dt.date, starts_on: int) -> dt.date:
    """The Monday (or Sunday) of `date`'s week."""
    return date - dt.timedelta(days=(date.weekday() - starts_on) % 7)


def _calendars(cfg: Settings) -> todo.Calendars:
    return todo.Calendars(
        default=cfg.calendar.default_calendar,
        classes=cfg.todo.class_calendar,
        exams=cfg.todo.exam_calendar,
        gym=cfg.calendar.gym_calendar,
    )


def _resolve_line(cfg: Settings, resolved: todo.Resolved, writable: list[str]) -> api.ResolvedEvent:
    """One read line -> what the box draws, and what the write will do."""
    parsed = resolved.parsed

    if resolved.undated:
        # No event, so no calendar to pick, and a preview naming one would
        # promise a Google event that never arrives.
        #
        # `parsed.warning` is dropped on purpose. On one of these it is always
        # "no day found; used today", which is the thing the line just declared
        # on purpose -- printing it would be the preview arguing with the
        # sentence. What replaces it is the one piece of typing an undated line
        # genuinely throws away: a clock with no day to hang it on is not
        # stored, and silently dropping it is how you find out in a fortnight.
        warning = None
        if parsed is not None and parsed.start is not None:
            warning = "a time needs a day — the clock on this line is ignored"
        return api.ResolvedEvent(
            title=parsed.title if parsed else resolved.raw,
            date=None,
            calendar=None,
            source="todo",
            warning=warning,
            raw=resolved.raw,
            aliases=[api.AliasHit(key=h.key, name=h.name) for h in resolved.hits],
            is_todo=True,
            undated=True,
            error=resolved.error,
        )

    calendar, source, error = (None, "default", None)
    if parsed is not None and resolved.error is None:
        calendar, source, error = todo.route(resolved, _calendars(cfg), writable)

    return api.ResolvedEvent(
        title=parsed.title if parsed else resolved.raw,
        date=parsed.date if parsed else dt.date.today(),
        start=parsed.start.strftime("%H:%M") if parsed and parsed.start else None,
        end=parsed.end.strftime("%H:%M") if parsed and parsed.end else None,
        calendar=calendar,
        source=source,
        warning=parsed.warning if parsed else None,
        raw=resolved.raw,
        aliases=[api.AliasHit(key=h.key, name=h.name) for h in resolved.hits],
        is_todo=calendar in cfg.todo.todo_calendars,
        recurrence=resolved.recurrence.label() if resolved.recurrence else None,
        dates=resolved.dates(),
        error=resolved.error or error,
    )


def _write_line(
    cfg: Settings,
    fetch: Feeds,
    repo: Repository,
    resolved: todo.Resolved,
    line: api.ResolvedEvent,
) -> int:
    """Write one line's events, and its rows if it is work. Returns the events.

    A repeating line is N independent events and N independent rows -- see the
    `todo` table for why -- and they are written in order so that a failure
    part-way leaves the earlier weeks standing rather than rolling back work
    Google has already accepted. The row is written *after* its event, so a row
    existing is the claim that the event does.
    """
    parsed = resolved.parsed
    assert parsed is not None  # callers check `line.error` first
    series = uuid.uuid4().hex[:12] if resolved.recurrence else None
    subject = resolved.subject
    written = 0

    if resolved.undated:
        # The one write in this file that never touches Google. `dates()` is
        # already empty for these, so the loop below would do nothing at all --
        # but "does nothing, therefore writes no event" is a thing to state
        # rather than to leave the reader to work out from two files away.
        repo.add_todo(
            raw=resolved.raw,
            title=parsed.title,
            subject=subject,
            calendar=None,
            due_date=None,
            start=None,
            end=None,
            series=None,
            event_id=None,
            event_url=None,
        )
        return 0

    for date in resolved.dates():
        when = (
            date.isoformat()
            if parsed.start is None
            else f"{date.isoformat()} {parsed.start.strftime('%H:%M')}"
        )
        event = fetch.add_calendar_event(
            calendar=line.calendar,
            title=parsed.title,
            when=when,
            duration=1 if parsed.all_day else parsed.duration_minutes,
            all_day=parsed.all_day,
        )
        written += 1
        if line.is_todo:
            repo.add_todo(
                raw=resolved.raw,
                title=parsed.title,
                subject=subject,
                calendar=line.calendar,
                due_date=date,
                start=parsed.start,
                end=parsed.end,
                series=series,
                event_id=event.event_id,
                event_url=event.url,
            )
    return written


def _read_box(
    cfg: Settings, fetch: Feeds, body: api.TodoWriteRequest, *, strict: bool = False
) -> list[tuple[todo.Resolved, api.ResolvedEvent]]:
    """The whole box, read. Writes nothing and never raises on bad input.

    A line that cannot be written comes back carrying its own `error` rather
    than failing the request, because the request is thirty other lines that
    are fine.

    `strict` is the add: there the calendar list must be read, since it is what
    checks a quoted name. The preview reads it if it can and checks nothing if
    it cannot -- it must not stop previewing because gcalcli blinked.
    """
    lines = todo.resolve_all(
        body.text,
        body.today or dt.date.today(),
        cfg.todo.subjects,
        default_weeks=cfg.todo.recur_weeks,
    )
    try:
        writable = [c.name for c in fetch.calendars() if c.writable]
    except (FeedError, OSError):
        if strict:
            raise
        writable = []
    return [(line, _resolve_line(cfg, line, writable)) for line in lines]


router = APIRouter()


@router.get("/api/calendar")
def calendar(fetch: Fetch, cfg: Cfg, date: Today, weeks: int = 0) -> api.CalendarResponse:
    """One week of the grid. `weeks` pages, 0 being the week `date` is in."""
    start = _week_start(date, cfg.calendar.week_starts_on) + dt.timedelta(weeks=weeks)
    got = fetch.calendar(start, 7)
    return got.value.model_copy(update={"feed": feeds.feed_meta(got)})


@router.post("/api/calendar/preview")
def calendar_preview(cfg: Cfg, fetch: Fetch, body: api.TodoWriteRequest) -> api.CalendarPreview:
    """What the box means. Writes nothing, on purpose.

    Called on every keystroke (debounced), so it must never be the thing
    that creates an event and must not depend on gcalcli being reachable.

    It returns a line per line, errors included, because that is what makes
    a pasted reading list reviewable *before* twelve events exist.
    """
    return api.CalendarPreview(lines=[line for _, line in _read_box(cfg, fetch, body)])


@router.post("/api/calendar/add")
def calendar_add(
    cfg: Cfg, fetch: Fetch, repo: Repo, body: api.TodoWriteRequest
) -> api.CalendarWrite:
    """Write the lines that can be written, and hand back the ones that cannot.

    Partial by design. All-or-nothing on a forty-line paste means one typo
    costs thirty-nine good lines, and the box keeps what failed with the
    error attached, so the fix is an edit rather than a retype.
    """
    read = _read_box(cfg, fetch, body, strict=True)
    if not read:
        return api.CalendarWrite()

    written: list[api.ResolvedEvent] = []
    failed: list[api.ResolvedEvent] = []
    events = 0

    for resolved, line in read:
        if line.error is not None or resolved.parsed is None:
            failed.append(line)
            continue
        try:
            events += _write_line(cfg, fetch, repo, resolved, line)
        except (feeds.FeedError, ValueError) as e:
            failed.append(line.model_copy(update={"error": str(e)}))
            continue
        written.append(line)

    log.info("calendar add: %d lines -> %d events, %d refused", len(written), events, len(failed))
    return api.CalendarWrite(written=written, failed=failed, events=events)


# -- the todo list -----------------------------------------------------


@router.get("/api/todo")
def todo_list(cfg: Cfg, repo: Repo, date: Today) -> api.TodoPanel:
    return state.todo_panel(cfg, repo, date)


@router.post("/api/todo/done")
def todo_done(cfg: Cfg, fetch: Fetch, repo: Repo, body: api.TodoDoneRequest) -> api.TodoPanel:
    """Tick an item, and take its event off the calendar.

    In that order, and the order is the point. The tick is local and
    commits first, so it holds whether or not gcalcli answers; the delete
    is a network call whose failure is recorded against the item rather
    than raised, because an unreachable Google is not a reason to refuse to
    mark homework done. An item left with its event standing shows that
    way in the panel and can be retried.
    """
    item = repo.set_todo_done(body.todo_id, body.done)
    # An undated item has no event and never had one, so there is nothing
    # here to take down. It arrives with `event_deleted` already set and
    # would clear the guard on that alone; naming the case says why, and
    # says it beside the two null fields the call below would otherwise
    # reach for.
    undated = item.due_date is None or item.calendar is None
    if body.done and not item.event_deleted and not undated:
        try:
            fetch.delete_calendar_event(
                calendar=item.calendar,
                title=item.title,
                date=item.due_date,
                event_id=item.event_id,
            )
        except feeds.FeedError as e:
            # The one case that leaves the flag alone: either gcalcli could
            # not be reached, or the day held more than one event by that
            # name and it refused to guess. Both mean something may still
            # be on the calendar, which is what the panel then says.
            log.warning("todo %d ticked; its event stayed: %s", item.id, e)
        else:
            # Deleted, or found to be already gone. Both are "there is
            # nothing of this left in Google", which is the question the
            # flag answers -- distinguishing them would only let the panel
            # claim an event is standing when it demonstrably is not.
            repo.mark_todo_event_deleted(item.id)
    return state.todo_panel(cfg, repo, body.today or dt.date.today())


@router.post("/api/todo/move")
def todo_move(cfg: Cfg, fetch: Fetch, repo: Repo, body: api.TodoMoveRequest) -> api.TodoPanel:
    """Put an open item on another day, and move its event with it.

    gcalcli cannot edit an event, so a move is a new event and the old one
    taken down -- in that order. Writing first means the worst a failure
    can do is leave the work on the calendar twice, which the panel then
    says; deleting first would risk leaving it on the calendar nowhere,
    under a row that still claims an event.

    An undated item gets its first event here, filed where a dated line
    about its subject would have gone. A done item is refused: its event
    is already gone or stuck, and neither is improved by a new day.
    """
    item = repo.todo(body.todo_id)
    today = body.today or dt.date.today()
    if item.done:
        raise ValueError("a finished item has no day to change — mark it still to do first")
    if item.due_date == body.date:
        return state.todo_panel(cfg, repo, today)

    # An undated item has never been filed. It goes where the same line
    # with a day in it would have: Homework for a class, else the default.
    calendar = item.calendar or (
        cfg.todo.class_calendar if item.subject else cfg.calendar.default_calendar
    )
    if item.start is None:
        when, duration, all_day = body.date.isoformat(), 1, True
    else:
        when = f"{body.date.isoformat()} {item.start.strftime('%H:%M')}"
        # `start` and `end` are set together -- the table CHECKs it.
        assert item.end is not None
        start = dt.datetime.combine(body.date, item.start)
        span = dt.datetime.combine(body.date, item.end) - start
        duration, all_day = max(int(span.total_seconds() // 60), 1), False
    # A FeedError here is the 503 handler's: nothing has changed yet.
    event = fetch.add_calendar_event(
        calendar=calendar,
        title=item.title,
        when=when,
        duration=duration,
        all_day=all_day,
    )
    repo.move_todo(
        item.id,
        due_date=body.date,
        calendar=calendar,
        event_id=event.event_id,
        event_url=event.url,
    )

    warning = None
    if item.due_date is not None and item.calendar is not None and not item.event_deleted:
        try:
            fetch.delete_calendar_event(
                calendar=item.calendar,
                title=item.title,
                date=item.due_date,
                event_id=item.event_id,
            )
        except feeds.FeedError as e:
            log.warning("todo %d moved; its old event stayed: %s", item.id, e)
            warning = f"moved — but it is still on the calendar on {item.due_date}: {e}"
    log.info("todo %d moved %s -> %s", item.id, item.due_date, body.date)
    return state.todo_panel(cfg, repo, today).model_copy(update={"warning": warning})
