import datetime as dt
import time

import pytest

from querion.config import Config
from querion.mind.periods import UTC, Calendar

NOW = dt.datetime(2026, 12, 23, 14, 50)          # a Wednesday
INDIA = Calendar("Asia/Kolkata", year_starts=4)
PLAIN = Calendar("UTC")


def dates(period):
    return (period.start.date().isoformat(), period.last_day.isoformat())


@pytest.mark.parametrize(("text", "first", "last", "over"), [
    ("today", "2026-12-23", "2026-12-23", False),
    ("yesterday", "2026-12-22", "2026-12-22", True),
    ("the day before yesterday", "2026-12-21", "2026-12-21", True),
    ("this week", "2026-12-21", "2026-12-27", False),
    ("last week", "2026-12-14", "2026-12-20", True),
    ("Last week's", "2026-12-14", "2026-12-20", True),
    ("the week before last", "2026-12-07", "2026-12-13", True),
    ("last to last week", "2026-12-07", "2026-12-13", True),
    ("this month", "2026-12-01", "2026-12-31", False),
    ("last month", "2026-11-01", "2026-11-30", True),
    ("last 8 full weeks", "2026-10-26", "2026-12-20", True),
    ("past 7 days", "2026-12-16", "2026-12-22", True),
    ("last 7 days including today", "2026-12-17", "2026-12-23", False),
    ("last three months", "2026-09-01", "2026-11-30", True),
    ("this quarter", "2026-10-01", "2026-12-31", False),
    ("last quarter", "2026-07-01", "2026-09-30", True),
    ("Q1", "2026-04-01", "2026-06-30", True),
    ("Q4", "2026-01-01", "2026-03-31", True),
    ("Q1 last year", "2025-04-01", "2025-06-30", True),
    ("first quarter of FY 2025-26", "2025-04-01", "2025-06-30", True),
    ("H1", "2026-04-01", "2026-09-30", True),
    ("FY 2026-27", "2026-04-01", "2027-03-31", False),
    ("FY27", "2026-04-01", "2027-03-31", False),
    ("fy2026", "2025-04-01", "2026-03-31", True),
    ("this financial year", "2026-04-01", "2027-03-31", False),
    ("last FY", "2025-04-01", "2026-03-31", True),
    ("November", "2026-11-01", "2026-11-30", True),
    ("last December", "2025-12-01", "2025-12-31", True),
    ("December", "2026-12-01", "2026-12-31", False),
    ("Nov 2025", "2025-11-01", "2025-11-30", True),
    ("november last year", "2025-11-01", "2025-11-30", True),
    ("1 to 23 December", "2026-12-01", "2026-12-23", False),
    ("1-23 Dec 2025", "2025-12-01", "2025-12-23", True),
    ("December 1\u201323, 2025", "2025-12-01", "2025-12-23", True),
    ("from 1 Nov to 15 Dec", "2026-11-01", "2026-12-15", True),
    ("15 December to 10 January", "2026-12-15", "2027-01-10", False),
    ("2026-12-01 to 2026-12-15", "2026-12-01", "2026-12-15", True),
    ("25 December", "2025-12-25", "2025-12-25", True),
    ("29 February", "2024-02-29", "2024-02-29", True),
    ("23/4/2026", "2026-04-23", "2026-04-23", True),
    ("since 1 November", "2026-11-01", "2026-12-23", False),
    ("since Monday", "2026-12-21", "2026-12-23", False),
    ("on Friday", "2026-12-18", "2026-12-18", True),
    ("last weekend", "2026-12-19", "2026-12-20", True),
    ("first 10 days of December", "2026-12-01", "2026-12-10", True),
    ("second week of November", "2026-11-08", "2026-11-14", True),
    ("last 3 days of November", "2026-11-28", "2026-11-30", True),
    ("second half of November", "2026-11-16", "2026-11-30", True),
    ("3 days ago", "2026-12-20", "2026-12-20", True),
    ("same month last year", "2025-12-01", "2025-12-31", True),
    # Hinglish and Hindi
    ("aaj", "2026-12-23", "2026-12-23", False),
    ("kal", "2026-12-22", "2026-12-22", True),
    ("parso", "2026-12-21", "2026-12-21", True),
    ("pichle hafte", "2026-12-14", "2026-12-20", True),
    ("is hafte", "2026-12-21", "2026-12-27", False),
    ("is mahine", "2026-12-01", "2026-12-31", False),
    ("pichle mahine ka", "2026-11-01", "2026-11-30", True),
    ("pichle teen mahine", "2026-09-01", "2026-11-30", True),
    ("pichle 7 din mein", "2026-12-16", "2026-12-22", True),
    ("2 hafte pehle", "2026-12-07", "2026-12-13", True),
    ("is mahine ab tak", "2026-12-01", "2026-12-23", False),
    ("1 november se ab tak", "2026-11-01", "2026-12-23", False),
    ("कल", "2026-12-22", "2026-12-22", True),
    ("पिछले हफ्ते", "2026-12-14", "2026-12-20", True),
    ("इस महीने", "2026-12-01", "2026-12-31", False),
    ("पिछले 7 दिन", "2026-12-16", "2026-12-22", True),
])
def test_reads_a_phrase(text, first, last, over):
    period = INDIA.read(text, NOW)
    assert period is not None
    assert dates(period) == (first, last)
    assert period.over is over


@pytest.mark.parametrize("text", [
    "", "revenue", "before November", "after yesterday", "end of November", "3/4/2026", "every Monday", "it may be so",
    "top 2025 customers",
    "order 2025", "order #2025", "last week of revenue by city", "31 February 2026", "not in November", "excluding last week",
    "what is week 48",
    "December 23 to 1", "last 0 days", "last 99999 days",
])
def test_says_nothing_when_unsure(text):
    assert INDIA.read(text, NOW) is None


def test_kal_is_tomorrow_in_a_sentence_about_the_future():
    past, ahead = INDIA.find("kal kitni sale hui", NOW), INDIA.find("kal kitni sale hogi", NOW)
    assert dates(past[0].period)[0] == "2026-12-22"
    assert dates(ahead[0].period)[0] == "2026-12-24" and ahead[0].period.future


def test_finds_two_periods_and_where_they_stand():
    text = "Compare revenue in November with October 2025"
    found = INDIA.find(text, NOW)
    assert [f.period.label for f in found] == ["November 2026", "October 2025"]
    assert text[found[0].start:found[0].end] == "November"


def test_same_period_last_year_points_at_the_other_period():
    found = INDIA.find("revenue this month so far against the same period last year", NOW)
    assert [f.period.label for f in found] == ["1 to 23 December 2026", "1 to 23 December 2025"]
    assert found[0].period.end.time() == found[1].period.end.time() == dt.time(14, 50)
    assert INDIA.read("same period last year", NOW) is None
    week = INDIA.read("same period last year", NOW, of=INDIA.read("last week", NOW))
    assert dates(week) == ("2025-12-15", "2025-12-21")            # Monday to Sunday again


def test_doubt_is_said_out_loud():
    assert "starts in April" in INDIA.read("this year", NOW).doubt
    assert PLAIN.read("this year", NOW).doubt == ""
    assert "ends in 2026" in INDIA.read("Q1 2026", NOW).doubt
    assert "21 December" in INDIA.read("last Monday", NOW).doubt


@pytest.mark.parametrize(("text", "before"), [
    ("today so far", "22 December 2026"),
    ("this week so far", "14 to 16 December 2026"),
    ("this month so far", "1 to 23 November 2026"),
    ("1 to 23 December", "1 to 23 November 2026"),
    ("last week", "7 to 13 December 2026"),
    ("last 8 weeks", "31 August to 25 October 2026"),
    ("November", "October 2026"),
    ("last 7 days", "9 to 15 December 2026"),
    ("5 to 9 December", "30 November to 4 December 2026"),
    ("last quarter", "April to June 2026"),
    ("last FY", "April 2024 to March 2025"),
])
def test_before_is_the_same_part(text, before):
    assert INDIA.before(INDIA.read(text, NOW)).label == before


def test_so_far_is_the_same_length_to_the_minute():
    now = INDIA.now(NOW)
    for grain in ("day", "week", "month"):
        part = INDIA.so_far(INDIA.unit(grain, 0, now), now)
        old = INDIA.before(part)
        assert part.end - part.start == old.end - old.start
        assert old.end.time() == dt.time(14, 50)


def test_a_short_month_before_gives_as_many_days_right_before():
    now = dt.datetime(2026, 3, 30, 10, 0)
    part = PLAIN.so_far(PLAIN.unit("month", 0, now), now)
    old = PLAIN.before(part)
    assert old.label == "30 January to 28 February 2026"
    assert old.end - old.start == part.end - part.start
    first_days = PLAIN.so_far(PLAIN.unit("month", 0, dt.datetime(2026, 3, 28, 10)), dt.datetime(2026, 3, 28, 10))
    assert PLAIN.before(first_days).label == "1 to 28 February 2026"


def test_month_ends_and_leap_days():
    assert PLAIN.read("last month", dt.datetime(2026, 3, 31, 9)).label == "February 2026"
    assert PLAIN.read("last month", dt.datetime(2028, 3, 31, 9)).days == 29
    assert PLAIN.last_year(PLAIN.read("february 2028", dt.datetime(2028, 3, 1))).days == 28
    assert PLAIN.last_year(PLAIN.read("february 2025", dt.datetime(2026, 3, 1))).days == 29
    leap = PLAIN.read("29 february 2028", dt.datetime(2028, 3, 1))
    assert PLAIN.last_year(leap).label == "28 February 2027"
    assert PLAIN.read("yesterday", dt.datetime(2027, 1, 1, 0, 5)).label == "31 December 2026"


def test_the_exact_second_a_period_ends():
    end = dt.datetime(2026, 12, 21, 0, 0)
    assert PLAIN.read("last week", end).label == "14 to 20 December 2026"
    assert PLAIN.read("14 to 20 December", end).over is True
    assert PLAIN.read("14 to 20 December", end - dt.timedelta(seconds=1)).over is False


def test_clock_changes():
    ny = Calendar("America/New_York")
    spring = ny.read("8 March 2026", dt.datetime(2026, 6, 1))
    autumn = ny.read("1 November 2026", dt.datetime(2026, 12, 1))
    assert spring.end.astimezone(UTC) - spring.start.astimezone(UTC) == dt.timedelta(hours=23)
    assert autumn.end.astimezone(UTC) - autumn.start.astimezone(UTC) == dt.timedelta(hours=25)
    # Cairo skips midnight itself: the day starts at 01:00.
    cairo = Calendar("Africa/Cairo")
    day = cairo.read("24 April 2026", dt.datetime(2026, 6, 1))
    assert day.start.hour == 1 and day.start.astimezone(UTC) == dt.datetime(2026, 4, 23, 22, tzinfo=UTC)
    # "today so far" on the day after a change still compares the same hours on the clock
    now = ny.now(dt.datetime(2026, 3, 9, 9, 30))
    assert ny.before(ny.so_far(ny.unit("day", 0, now), now)).end.strftime("%d %H:%M") == "08 09:30"


def test_a_moment_from_another_zone_is_moved_to_the_company():
    late = dt.datetime(2026, 12, 22, 20, 0, tzinfo=UTC)            # already the 23rd in India
    assert INDIA.read("today", late).label == "23 December 2026"


def test_week_starts_on_sunday():
    sunday = Calendar("UTC", week_starts="sunday")
    assert dates(sunday.read("this week", NOW)) == ("2026-12-20", "2026-12-26")


def test_split_covers_the_period_without_gaps():
    period = INDIA.read("1 November to 23 December", NOW)
    parts = INDIA.split(period, "week", NOW)
    assert parts[0].start == period.start and parts[-1].end == period.end
    assert all(a.end == b.start for a, b in zip(parts, parts[1:]))
    assert len(INDIA.split(INDIA.read("last FY", NOW), "month", NOW)) == 12


def test_settings_and_bad_settings():
    calendar = Calendar.from_config(Config(timezone="Asia/Kolkata", week_starts="sunday", year_starts=4))
    assert calendar.year_starts == 4
    with pytest.raises(ValueError, match="time zone"):
        Calendar("India/Delhi")
    with pytest.raises(ValueError, match="day of the week"):
        Calendar(week_starts="someday")


def test_quick_even_on_long_text():
    text = "revenue in november " * 400
    begin = time.perf_counter()
    INDIA.find(text, NOW)
    assert time.perf_counter() - begin < 2.0
    begin = time.perf_counter()
    for _ in range(50):
        INDIA.find("How was revenue last week compared to the week before last?", NOW)
    assert (time.perf_counter() - begin) / 50 < 0.02


def test_most_belongs_to_the_question_and_most_of_to_the_period():
    calendar = Calendar("Asia/Kolkata")
    now = dt.datetime(2026, 12, 23, 14, 50)
    assert len(calendar.find("which city sold most last week", now)) == 1
    assert calendar.find("what happened most of last week", now) == []
