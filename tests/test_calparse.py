"""The quick-add grammar.

Cases are the ones actually typed into the box, plus the two that motivated
the parser existing at all -- a time range with no meridiem on either end, and
a title carrying digits that must not be read as a clock.
"""

from __future__ import annotations

import datetime as dt

import pytest

from dashboard.calparse import parse

MONDAY = dt.date(2026, 8, 17)


@pytest.mark.parametrize(
    ("text", "title", "date", "start", "end"),
    [
        # The two the feature was asked for.
        ("add move to ND 8am-10am wednesday", "Move to ND", "2026-08-19", "08:00", "10:00"),
        (
            "add real analysis test on wednesday from 9:25-10:30",
            "Real analysis test",
            "2026-08-19",
            "09:25",
            "10:30",
        ),
        # A bare range infers a meridiem from the opening hour: 9 is morning,
        # 2 is afternoon.
        ("office hours 2-3 tuesday", "Office hours", "2026-08-18", "14:00", "15:00"),
        # ...and an end that would land before its start crosses noon instead.
        ("study session 11-1 friday", "Study session", "2026-08-21", "11:00", "13:00"),
        ("dinner with Anna friday 6pm", "Dinner with Anna", "2026-08-21", "18:00", "19:00"),
        (
            "lunch with Nathan at 12:30 thursday",
            "Lunch with Nathan",
            "2026-08-20",
            "12:30",
            "13:30",
        ),
        # Naming today's own weekday means today, and "next" is a week past it.
        ("gym monday", "Gym", "2026-08-17", None, None),
        ("gym next monday", "Gym", "2026-08-24", None, None),
        ("flight home dec 20 all day", "Flight home", "2026-12-20", None, None),
        # "due" and "by" are fillers once the date has been lifted out. They
        # only ever glued the day to the thing that is due on it.
        ("pset 4 due tomorrow", "Pset 4", "2026-08-18", None, None),
        ("thornhill chapter 3 due by thursday", "Thornhill chapter 3", "2026-08-20", None, None),
    ],
)
def test_lines_that_get_typed(text, title, date, start, end):
    got = parse(text, MONDAY)
    assert got.title == title
    assert got.date.isoformat() == date
    assert (got.start.strftime("%H:%M") if got.start else None) == start
    assert (got.end.strftime("%H:%M") if got.end else None) == end


def test_a_number_in_the_title_is_not_a_time():
    """`pset 4` and a course code are the reason a bare digit is never a clock.

    A lone number becomes a time only with a meridiem or an explicit "at";
    anything else stays in the title where it was typed.
    """
    assert parse("CSE 20289 exam 8/19 at 10am", MONDAY).title == "CSE 20289 exam"
    assert parse("pset 4 due tomorrow", MONDAY).all_day
    assert parse("read chapter 12 friday", MONDAY).all_day


def test_a_line_with_no_day_lands_today_and_says_so():
    got = parse("lift 6am", MONDAY)
    assert got.date == MONDAY
    assert got.warning == "no day found; used today"


def test_a_date_that_has_gone_means_next_year():
    # Written in August, "feb 3" is not five months ago.
    assert parse("conference feb 3", MONDAY).date == dt.date(2027, 2, 3)


def test_duration_and_when_are_what_gcalcli_gets():
    got = parse("seminar wednesday 9:25-10:30", MONDAY)
    assert got.when() == "2026-08-19 09:25"
    assert got.duration_minutes == 65

    allday = parse("reading day friday", MONDAY)
    assert allday.when() == "2026-08-21"
    assert allday.all_day
