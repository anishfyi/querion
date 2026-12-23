import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from querion.mind.periods import UTC
from querion.mind.timing import Alert, TimingError, check, due_between, next_time, parse, words

INDIA, NEW_YORK = ZoneInfo("Asia/Kolkata"), ZoneInfo("America/New_York")


@pytest.mark.parametrize("text,cron,ask,to", [
    ("every Monday at 9 in #sales", "0 9 * * mon", "", "#sales"),
    ("Every Monday at 9, send me last week's revenue.", "0 9 * * mon", "last week's revenue", ""),
    ("send me last week's revenue every Monday at 9am please", "0 9 * * mon", "last week's revenue", ""),
    ("Can you post yesterday's orders to #ops every weekday at 9:30?", "30 9 * * mon-fri", "yesterday's orders", "#ops"),
    ("daily at 8pm: today's sales", "0 20 * * *", "today's sales", ""), ("every day at 9 and 17", "0 9,17 * * *", "", ""),
    ("every evening at 8 share sales so far today in the sales channel", "0 20 * * *", "sales so far today", "#sales"),
    ("on the 1st of every month at 10 send last month's P&L", "0 10 1 * *", "last month's P&L", ""),
    ("every month on the last day at 18:30", "30 18 L * *", "", ""), ("send revenue at 9:15 every 1st and 15th", "15 9 1,15 * *", "revenue", ""),
    ("every 31st at 9", "0 9 L * *", "", ""), ("first Monday of every month at 9 a cohort check", "0 9 * * mon#1", "a cohort check", ""),
    ("last Friday of the month at 4pm", "0 16 * * L5", "", ""), ("every Tuesday and Thursday at 11, refunds this week", "0 11 * * tue,thu", "refunds this week", ""),
    ("Mondays at 9: revenue last week by city", "0 9 * * mon", "revenue last week by city", ""),
    ("monday to friday at 18:00 today's sales", "0 18 * * mon-fri", "today's sales", ""), ("every 2 hours send orders today", "0 */2 * * *", "orders today", ""),
    ("every hour between 9 and 6 orders so far", "0 9-18 * * *", "orders so far", ""), ("every 30 minutes orders", "*/30 * * * *", "orders", ""),
    ("har somvar subah 9 baje pichle hafte ki sale bhejo", "0 9 * * mon", "pichle hafte ki sale", ""),
    ("roz shaam 7 baje aaj ki bikri bhejo", "0 19 * * *", "aaj ki bikri", ""), ("हर सोमवार सुबह 9 बजे पिछले हफ्ते की बिक्री भेजो", "0 9 * * mon", "पिछले हफ्ते की बिक्री", ""),
    ("har mahine ki 1 tarikh ko 10 baje pichle mahine ka hisaab", "0 10 1 * *", "pichle mahine ka hisaab", ""),
    ("every night at 12 send today's orders", "0 0 * * *", "today's orders", ""), ("every day at noon orders", "0 12 * * *", "orders", ""),
    ("every weekend at 10 sales", "0 10 * * sat,sun", "sales", ""), ("every Monday at 12pm x", "0 12 * * mon", "x", ""),
    ("every Monday at 12am x", "0 0 * * mon", "x", ""), ("every day at 07:00 x", "0 7 * * *", "x", ""),
])
def test_words_become_a_cron_line(text, cron, ask, to):
    plan = parse(text)
    assert (plan.cron, plan.ask, plan.to) == (cron, ask, to) and plan.alert is None
    assert check(plan.cron) == cron and not plan.when.startswith("cron")


@pytest.mark.parametrize("text", [
    "what was revenue on Monday", "revenue last month", "why did daily orders fall", "how many orders do we get every day", "on Monday at 9 send revenue",
    "send me revenue at 9", "which weekday sells most", "", "hello", "x" * 700, "tell me when is Diwali", "tell me if revenue was good last week",
    "tell me when the shop opens", "what are monthly sales",
])
def test_what_does_not_repeat_is_left_alone(text):
    assert parse(text) is None


@pytest.mark.parametrize("text,note", [
    ("every Tuesday at 5 refunds", "I read 5 as 17:00."), ("every Monday revenue", "no time, so I took 9:00"), ("weekly revenue report", "no day, so I took Monday"),
    ("every month at 9 revenue", "I took the 1st"), ("on the 30th of every month at 9", "without a 30th are left out"), ("every 31st at 9", "I take the last day"),
])
def test_what_was_left_open_is_said(text, note):
    assert note in parse(text).note


def test_the_companys_week_and_quarter():
    assert parse("weekly at 9 sales", week_starts="sunday").cron == "0 9 * * sun"
    assert parse("every quarter at 9 sales", year_starts=2).cron == "0 9 1 2,5,8,11 *"
    assert parse("today's sales every day at 18:00 on WhatsApp").channel == "whatsapp"


@pytest.mark.parametrize("text,why", [
    ("every 5 minutes orders", "15, 20 or 30 minutes"), ("every other week sales", "every other week"), ("every 5 hours orders", "doesn't fit into a day"),
    ("every day at 9:15 and 17:30 sales", "minutes are the same"), ("on the 45th of every month at 9", "days 1 to 31"),
])
def test_what_it_cannot_do_is_said(text, why):
    with pytest.raises(TimingError, match=why):
        parse(text)


@pytest.mark.parametrize("text,alert,to", [
    ("tell me when refunds go above normal", Alert("refunds", "up"), ""), ("alert me if orders drop below 50 a day", Alert("orders", "down", 50), ""),
    ("let me know when revenue is unusual", Alert("revenue"), ""), ("notify #ops when cancelled orders spike", Alert("cancelled orders", "up"), "#ops"),
    ("Tell us when refunds are above ₹10,000 a day.", Alert("refunds", "up", 10_000), ""), ("jab refunds zyada ho to batao", Alert("refunds", "up"), ""),
    ("agar orders 50 se kam ho to mujhe batana", Alert("orders", "down", 50), ""), ("warn me if sales fall", Alert("sales", "down"), ""),
    ("alert me when daily revenue crosses 5 lakh", Alert("revenue", "up", 500_000), ""), ("let me know if orders are below normal in #ops", Alert("orders", "down"), "#ops"),
    ("alert us when refunds exceed 2.5k this week", Alert("refunds", "up", 2500, "week"), ""), ("tell me when stock is too low", Alert("stock", "down"), ""),
])
def test_alerts(text, alert, to):
    plan = parse(text)
    assert plan.alert == alert and plan.to == to and check(plan.cron)


@pytest.mark.parametrize("cron,said", [
    ("0 9 * * mon", "every Monday at 9:00"), ("0 9 * * 1", "every Monday at 9:00"), ("30 9 * * 1-5", "every weekday at 9:30"), ("0 9 * * 0", "every Sunday at 9:00"),
    ("0 9,17 * * *", "every day at 9:00 and 17:00"), ("0 9 1,15 * *", "on the 1st and 15th of every month at 9:00"), ("5 8-22 * * *", "every hour from 8:05 to 22:05"),
    ("0 9 1 1,4,7,10 *", "on the 1st of January, April, July and October at 9:00"), ("0 9 L * *", "on the last day of every month at 9:00"),
    ("0 16 * * L5", "on the last Friday of every month at 16:00"), ("7 3 2 2 1", "cron 7 3 2 2 1"),
])
def test_a_cron_line_in_words(cron, said):
    assert words(cron) == said


@pytest.mark.parametrize("cron", ["* * * * *", "0 9 * *", "61 9 * * *", "*/5 * * * *", "0 9 31 2 *", "rm -rf /", "0 9 * * * *", ""])
def test_bad_cron_lines(cron):
    with pytest.raises(TimingError):
        check(cron)


def at(zone, *parts, fold=0):
    return dt.datetime(*parts, tzinfo=zone, fold=fold)


def test_the_last_day_of_every_month():
    days = due_between("0 9 L * *", at(INDIA, 2027, 1, 1), at(INDIA, 2028, 3, 1), INDIA)
    assert [d.day for d in days] == [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31, 31, 29]
    assert [d.day for d in due_between("0 9 30 * *", at(INDIA, 2027, 1, 1), at(INDIA, 2027, 4, 1), INDIA)] == [30, 30]


def test_when_clocks_go_forward():
    # 2:30 doesn't exist in New York on 14 March 2027, so the report comes at 3:30 that day, and once.
    found = due_between("30 2 * * *", at(NEW_YORK, 2027, 3, 13, 12), at(NEW_YORK, 2027, 3, 15, 12), NEW_YORK)
    assert [(d.day, d.hour, d.minute) for d in found] == [(14, 3, 30), (15, 2, 30)]


def test_when_clocks_go_back():
    # 1:30 comes twice in New York on 7 November 2027.
    found = due_between("30 1 * * *", at(NEW_YORK, 2027, 11, 6, 12), at(NEW_YORK, 2027, 11, 8, 12), NEW_YORK)
    assert [(d.day, d.astimezone(UTC).hour) for d in found] == [(7, 5), (8, 6)]
    between = dt.datetime(2027, 11, 7, 6, 0, tzinfo=UTC)                                 # the second 1:00, after the report went out
    assert next_time("30 1 * * *", between, NEW_YORK).day == 8
    assert (next_time("0 9 * * *", at(NEW_YORK, 2027, 11, 6, 10), NEW_YORK) - at(NEW_YORK, 2027, 11, 6, 9)).days == 1


def test_hours_stay_apart_on_a_day_with_a_clock_change():
    for day in (at(NEW_YORK, 2027, 3, 14), at(NEW_YORK, 2027, 11, 7)):
        found = due_between("0 * * * *", day, day + dt.timedelta(days=1), NEW_YORK)
        stamps = [d.timestamp() for d in found]
        assert stamps == sorted(set(stamps)) and 22 <= len(stamps) <= 25
