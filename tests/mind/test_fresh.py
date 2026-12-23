"""Where the data ends. The shop is the same every week, so any change that is told here would be a false alarm."""

import datetime as dt
import random

import duckdb
import pytest
import shop
from shop import fill
from test_schedule import SETTINGS, World, said

from querion.mind.fresh import data_ends
from querion.mind.meaning import Metric
from querion.mind.pulse import Pulse

DAY = dt.date(2026, 12, 23)             # a Wednesday
IST = dt.timedelta(minutes=330)


def at(clock, day=DAY):
    return dt.datetime.combine(day, dt.time.fromisoformat(clock))


def rows(minutes, start="00:00", end="23:59", *, closed=(), days=100):
    """One row every so many minutes while the shop is open, in local time."""
    out = []
    for back in range(days, -2, -1):
        moment, last = at(start, DAY - dt.timedelta(days=back)), at(end, DAY - dt.timedelta(days=back))
        while moment.weekday() not in closed and moment <= last:
            out.append(moment)
            moment += dt.timedelta(minutes=minutes)
    return out


class Shop:
    """Tables that can be shown as they were at any moment, with everything that was loaded until then."""

    def __init__(self, tmp_path, kind="TIMESTAMP", times="", **tables):
        self.connection = duckdb.connect()
        self.connection.execute("SET TimeZone = 'UTC'")
        metrics = []
        for name, moments in tables.items():
            stored = [m if times == "local" else m - IST for m in moments]
            self.connection.execute(f"CREATE TABLE all_{name} (id INTEGER, amount INTEGER, made_at {kind})")
            self.connection.execute(f"INSERT INTO all_{name} SELECT 1, 100, unnest(?::TIMESTAMP[])", [stored])
            self.connection.execute(f"CREATE TABLE {name} AS SELECT * FROM all_{name}")
            metrics.append(Metric(name.capitalize(), source="shop", sql=f"SELECT SUM(amount) FROM {name}", unit="₹", time_column="made_at", good="up",
                                  confirmed=True, times=times))
        self.shift = dt.timedelta(0) if times == "local" else IST
        self.tables = list(tables)
        self.app = shop.app(tmp_path, self.connection, "", **SETTINGS)
        self.app.meaning.metrics = metrics

    def load(self, until, table=""):
        self.app.library._recent.clear()                # the same read within a moment isn't sent again
        for name in [table] if table else self.tables:
            self.connection.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM all_{name} WHERE made_at < '{until - self.shift}'")

    async def pulse(self, now):
        await self.app.library.open()
        pulse = Pulse(self.app, clock=lambda: now.replace(tzinfo=self.app.calendar.zone).timestamp())
        await pulse.refresh()
        assert pulse.faults == {}
        return pulse


def changes(pulse, metric="Orders"):
    return {r.grain: r.change for r in pulse.readings() if r.metric == metric}


@pytest.mark.parametrize(("kind", "times"), [("TIMESTAMP", ""), ("TIMESTAMPTZ", ""), ("TIMESTAMP", "local")])
async def test_a_morning_load_is_no_bad_afternoon(tmp_path, kind, times):
    here = Shop(tmp_path, kind, times, orders=rows(20))
    here.load(at("08:41"))
    pulse = await here.pulse(at("15:58"))
    assert changes(pulse) == {"day": 0, "week": 0, "month": 0}
    found = {r.grain: r for r in pulse.readings()}
    assert found["day"].value == 27 * 100 and found["day"].than == "the same hours yesterday"
    assert found["week"].than == "the same days last week up to 08:40" and found["month"].than == "the same days of November up to 08:40"
    assert found["month"].period == "1 to 23 December 2026, until 08:40" and found["month"].against == "1 to 23 November 2026, until 08:40"
    for spoken in (True, False):
        text = pulse.text(spoken=spoken)
        assert text.startswith("The data ends at 08:40 today, so all comparisons stop there.") and text.count("The data") == 1
    assert pulse.ends == {"shop": "2026-12-23T08:40"}


async def test_a_database_that_answers_in_local_time(tmp_path):
    """A session in India gives 08:40+05:30 for what another gives as 03:10+00:00. DuckDB cursors take the zone of the machine."""
    here = Shop(tmp_path, "TIMESTAMPTZ", orders=rows(20))
    here.load(at("08:41"))
    for zone in ("Asia/Kolkata", "America/New_York", "UTC"):
        here.connection.execute(f"SET GLOBAL TimeZone = '{zone}'")
        here.app.library._recent.clear()
        assert (await here.pulse(at("15:58"))).ends == {"shop": "2026-12-23T08:40"}, zone


@pytest.mark.parametrize("hours", [("00:00", "23:59"), ("10:00", "20:50")])
async def test_a_nightly_load_has_no_today(tmp_path, hours):
    here = Shop(tmp_path, orders=rows(10, *hours))
    here.load(at("00:00"))
    pulse = await here.pulse(at("15:00"))
    assert changes(pulse) == {"week": 0, "month": 0}
    month = pulse.readings()[-1]
    # A shop that closes at nine has a full day at nine, so the time of its last order isn't worth a word.
    assert (month.period, month.than) == ("1 to 22 December 2026", "the same days of November")
    assert pulse.text().startswith("The data ends on 22 December, so all comparisons stop there.")


async def test_a_load_that_failed_today_ends_yesterday(tmp_path):
    here = Shop(tmp_path, orders=rows(20))
    here.load(at("08:41", DAY - dt.timedelta(days=1)))
    pulse = await here.pulse(at("15:00"))
    assert changes(pulse) == {"week": 0, "month": 0}
    assert pulse.text().startswith("The data ends at 08:40 yesterday, so all comparisons stop there.")


@pytest.mark.parametrize(("clock", "day"), [
    ("14:05", DAY), ("20:55", DAY), ("23:30", DAY),
    ("00:10", DAY), ("08:05", DAY),                     # closed since the evening
    ("09:30", dt.date(2026, 12, 21)),                   # a Monday, closed since Saturday
    ("16:00", dt.date(2026, 12, 20)),                   # a Sunday
])
async def test_live_data_runs_up_to_now_also_when_the_shop_is_closed(tmp_path, clock, day):
    here = Shop(tmp_path, orders=rows(10, "10:00", "20:50", closed=(6,)))
    here.load(at(clock, day))
    pulse = await here.pulse(at(clock, day))
    assert pulse.ends == {} and "The data" not in pulse.text() and "The last row" not in pulse.text()
    assert "day" in changes(pulse) and all(r.through == r.doubt == "" for r in pulse.readings())


async def test_midnight(tmp_path):
    here = Shop(tmp_path, orders=rows(5))
    for clock, day, kept in (("23:59", DAY, "day"), ("00:20", DAY + dt.timedelta(days=1), "day")):
        here.load(at(clock, day))
        pulse = await here.pulse(at(clock, day))
        assert kept in changes(pulse) and not any(changes(pulse).values()) and "The data" not in pulse.text()
    here.load(at("00:00"))                              # loaded up to midnight, looked at an hour later
    pulse = await here.pulse(at("01:00"))
    assert set(changes(pulse)) == {"week", "month"} and "The data ends on 22 December" in pulse.text()


async def test_a_small_delay_counts_but_is_not_worth_a_word(tmp_path):
    here = Shop(tmp_path, orders=rows(1))
    here.load(at("08:00"))
    pulse = await here.pulse(at("08:20"))
    assert changes(pulse) == {"day": 0, "week": 0, "month": 0} and "The data" not in pulse.text()


async def test_a_quiet_afternoon_in_a_small_shop_is_shown(tmp_path):
    here = Shop(tmp_path, orders=rows(120, "09:00", "21:00"))                 # seven a day
    here.load(at("11:30"))
    pulse = await here.pulse(at("18:00"))
    today = next(r for r in pulse.readings() if r.grain == "day")
    assert (today.value, today.before) == (200, 500) and today.through == "" and today.doubt == "2026-12-23T11:00"
    assert "Orders today: ₹200, down 60% on the same hours yesterday." in pulse.text()
    assert "The last row for Orders came at 11:00 today, longer ago than usual, so today may not be complete." in pulse.text()


async def test_one_of_two_tables_stopped(tmp_path):
    here = Shop(tmp_path, orders=rows(10), visits=rows(3))
    here.load(at("15:00"))
    here.load(at("06:01"), "orders")
    pulse = await here.pulse(at("15:00"))
    assert changes(pulse) == {"day": 0, "week": 0, "month": 0} == changes(pulse, "Visits")
    assert pulse.text().startswith("The data for Orders ends at 06:00 today, so its comparisons stop there.")
    assert pulse.ends == {} and all(r.through == "" for r in pulse.readings() if r.metric == "Visits")


async def test_a_shop_that_is_closed_while_the_website_is_not(tmp_path):
    here = Shop(tmp_path, orders=rows(10, "10:00", "20:50"), visits=rows(3))
    here.load(at("08:05"))
    pulse = await here.pulse(at("08:05"))
    assert "The data" not in pulse.text() and "day" in changes(pulse)


async def test_a_new_shop_has_no_earlier_weeks(tmp_path):
    here = Shop(tmp_path, orders=rows(20, days=4))
    here.load(at("08:41"))
    pulse = await here.pulse(at("15:58"))
    assert next(r for r in pulse.readings() if r.grain == "day").change == 0 and pulse.ends == {"shop": "2026-12-23T08:40"}


async def test_a_table_by_day_that_is_a_day_late(tmp_path):
    here = Shop(tmp_path, orders=rows(20))
    days = [DAY - dt.timedelta(days=b) for b in range(2, 90)]
    fill(here.connection, "spend", "day DATE, amount INTEGER", [[d, 50] for d in days])
    metric = Metric("Spend", source="shop", sql="SELECT SUM(amount) FROM spend", unit="₹", time_column="day", confirmed=True)
    here.app.meaning.metrics.append(metric)
    here.load(at("15:00"))
    pulse = await here.pulse(at("15:00"))
    month = next(r for r in pulse.readings() if r.metric == "Spend" and r.grain == "month")
    assert month.change == 0 and month.period == "1 to 21 December 2026" and "The data for Spend ends on 21 December" in pulse.text()
    here.connection.execute("INSERT INTO spend VALUES ('2026-12-22', 50)")
    here.app.library._recent.clear()
    now = at("15:00").replace(tzinfo=here.app.calendar.zone)
    end = (await data_ends(here.app, here.app.calendar, [metric], now))["shop", "Spend"]
    assert not end.ended and end.until.date() == DAY                          # today is never finished in a table by day


async def test_the_dates_of_a_question_say_where_the_data_ends(tmp_path):
    here = Shop(tmp_path, orders=rows(20))
    here.load(at("08:41"))
    pulse = await here.pulse(at("15:58"))
    assert pulse.dates("revenue this month against last week") == [
        "this month: 2026-12-01 to 2026-12-31; the data of shop ends at 08:40 today, so compare its figures with 1 to 23 November 2026 up to 08:40",
        "last week: 2026-12-14 to 2026-12-20"]
    assert pulse.dates("and today?")[0].endswith("ends at 08:40 today, so compare its figures with 22 December 2026 up to 08:40")
    here.load(at("00:00"))
    late = await here.pulse(at("15:58"))
    assert late.dates("today") == ["today: 2026-12-23 to 2026-12-23; the data of shop ends on 22 December"]
    here.load(at("15:58"))
    live = await here.pulse(at("15:58"))
    assert live.dates("this week") == ["this week: 2026-12-21 to 2026-12-27"]


async def test_what_is_kept_over_a_restart_still_says_where_the_data_ends(tmp_path):
    here = Shop(tmp_path, orders=rows(20))
    here.load(at("08:41"))
    first = await here.pulse(at("15:58"))
    again = Pulse(here.app, clock=first.clock)
    await again.recover()
    assert again.ends == first.ends and again.text() == first.text()
    await here.app.store.close()


# Alerts --------------------------------------------------------------------------------------------

async def watch(here, text, start):
    world = World(here.app, start)
    await here.app.library.open()
    return world, await world.scheduler.add(said(text))


def uneven(moments, seed):
    """Days as they are: some orders don't come."""
    chance = random.Random(seed)
    return [m for m in moments if chance.random() < 0.6]


@pytest.mark.parametrize("seed", range(4))
async def test_no_alert_from_a_shop_that_loads_each_morning(tmp_path, seed):
    here = Shop(tmp_path, orders=uneven(rows(10), seed))
    first = DAY - dt.timedelta(days=9)
    here.load(at("08:41", first))
    world, _ = await watch(here, "tell me when orders are unusual", at("09:00", first))
    for back in range(8, -1, -1):
        day = DAY - dt.timedelta(days=back)
        await world.pass_time(to=at("08:05", day))                            # before the load of the day
        here.load(at("08:41", day))
        for clock in ("09:05", "12:05", "16:05", "22:05"):
            await world.pass_time(to=at(clock, day))
    assert world.sent == []
    here.load(at("08:41", DAY + dt.timedelta(days=1)))                        # and a morning with twice the usual orders is told
    here.connection.execute("INSERT INTO orders SELECT id, 100, made_at FROM orders WHERE made_at > '2026-12-23 18:30:00'")
    await world.pass_time(to=at("10:05", DAY + dt.timedelta(days=1)))
    text = world.sent[0][2].text
    assert len(world.sent) == 1 and "unusually high" in text and "is normal by this time. The data ends at 08:" in text
    assert "today, and earlier days are counted up to the same time." in text
    await here.app.store.close()


async def test_orders_that_stop_are_told_when_they_never_stopped_before(tmp_path):
    here = Shop(tmp_path, orders=rows(10, "09:00", "22:50"))
    world, _ = await watch(here, "tell me when orders drop below normal", at("16:00", DAY - dt.timedelta(days=9)))
    for back in range(8, 0, -1):
        for clock in ("08:05", "12:05", "16:05"):
            here.load(at(clock, DAY - dt.timedelta(days=back)))
            await world.pass_time(to=at(clock, DAY - dt.timedelta(days=back)))
    assert world.sent == []
    here.load(at("10:31"))                                                    # the checkout broke at half past ten
    await world.pass_time(to=at("12:05"))
    await world.pass_time(to=at("16:05"))
    assert len(world.sent) == 1 and world.sent[0][2].text == (
        "**Orders**: the last entry came at 10:30 today. On other days there are newer ones by 12:05. "
        "Either orders or the loading of the data has stopped.")
    await here.app.store.close()
