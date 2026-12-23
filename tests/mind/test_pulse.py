import asyncio
import datetime as dt

import duckdb
import pytest
import shop
from shop import NOW, fill

from querion.config import Role
from querion.guard.access import Access
from querion.mind.meaning import Metric
from querion.mind.pulse import Pulse, Reading


class Clock:
    def __init__(self, app, when=NOW):
        self.app = app
        self.set(when)

    def set(self, when):
        self.at = when.replace(tzinfo=self.app.calendar.zone).timestamp()

    def __call__(self):
        return self.at


def ran(app):
    return app.library.shelves["shop"].source.ran


async def test_the_same_part_of_the_period_before(app):
    clock = Clock(app)
    pulse = Pulse(app, clock=clock)
    assert pulse.readings() == [] and pulse.text() == ""
    await pulse.refresh()
    revenue = {r.grain: r for r in pulse.readings() if r.metric == "Revenue"}
    # Yesterday until 14:50 had the orders of 00:30 to 14:30 without the cancelled one of 06:30.
    assert (revenue["day"].value, revenue["day"].before) == (470, 950)
    assert (revenue["week"].value, revenue["week"].before) == (2 * 1320 + 470, 2 * 1320 + 950)
    assert (revenue["month"].value, revenue["month"].before) == (22 * 1320 + 470, 22 * 1320 + 950)
    assert (revenue["month"].period, revenue["month"].against) == ("1 to 23 December 2026", "1 to 23 November 2026")
    assert revenue["day"].news == "bad" and revenue["day"].text == "Revenue today: ₹470, down 51% on the same hours yesterday."
    assert "Orders today: 4, down 43%" in pulse.text() and "Read at 14:50." in pulse.text()
    assert "This month is 1 to 23 December 2026, compared with 1 to 23 November 2026." in pulse.text()
    assert "Cancelled orders" not in pulse.text()                       # not confirmed, and others are
    assert len(ran(app)) <= 6


async def test_the_comparison_ends_where_the_data_ends(tmp_path):
    connection = shop.shop()
    connection.execute("DELETE FROM orders WHERE placed_at >= '2026-12-21 18:30:00'")          # loaded until the night of the 21st
    app = shop.app(tmp_path, connection)
    await app.library.open()
    pulse = Pulse(app, clock=Clock(app))
    await pulse.refresh()
    revenue = {r.grain: r for r in pulse.readings() if r.metric == "Revenue"}
    assert set(revenue) == {"week", "month"} and revenue["month"].value == revenue["month"].before == 21 * 1320
    assert revenue["month"].period == "1 to 21 December 2026" and revenue["month"].through == "2026-12-21"
    assert revenue["month"].moved == "the same" and "The data ends on 21 December" in pulse.text(spoken=True)
    # The query of Orders has its own places for the period, but it reads the same source.
    assert next(r for r in pulse.readings() if r.metric == "Orders" and r.grain == "month").value == 21 * 9


async def test_no_refunds_for_a_week_is_not_missing_data(tmp_path):
    connection = shop.shop()
    days = [dt.date(2026, 11, d) for d in (3, 9, 15)] + [dt.date(2026, 12, 14)]
    fill(connection, "refunds", "id INTEGER, amount INTEGER, refunded_on DATE", [[i, 100, d] for i, d in enumerate(days)])
    app = shop.app(tmp_path, connection)
    app.meaning.metrics.append(Metric("Refunds", source="shop", sql="SELECT SUM(amount) FROM refunds", unit="₹", time_column="refunded_on",
                                      good="down", confirmed=True))
    await app.library.open()
    pulse = Pulse(app, clock=Clock(app))
    await pulse.refresh()
    refunds = {r.grain: r for r in pulse.readings() if r.metric == "Refunds"}
    # A table by day has no finished today, so it is counted up to yesterday.
    assert refunds["month"].period == "1 to 22 December 2026" and (refunds["month"].value, refunds["month"].before) == (100, 300)
    assert refunds["month"].news == "good" and refunds["month"].through == "" and refunds["week"].value == 0


async def test_a_metric_that_stopped_is_cut_off_by_itself(tmp_path):
    connection = shop.shop()
    connection.execute("DELETE FROM payments WHERE paid_at >= '2026-12-10 18:30:00'")
    app = shop.app(tmp_path, connection)
    app.meaning.metrics.append(Metric("Paid", source="shop", sql="SELECT SUM(amount) / 100 FROM payments", unit="₹", time_column="paid_at", confirmed=True))
    await app.library.open()
    pulse = Pulse(app, clock=Clock(app))
    await pulse.refresh()
    paid = [r for r in pulse.readings() if r.metric == "Paid"]
    assert [r.period for r in paid] == ["1 to 10 December 2026"] and paid[0].value == paid[0].before == 14500
    assert all(r.through == "" for r in pulse.readings() if r.metric == "Revenue")


async def test_first_of_the_month_and_early_monday(app):
    clock = Clock(app, dt.datetime(2026, 12, 1, 9, 0))
    app.library.shelves["shop"].source.connection.execute("DELETE FROM orders WHERE placed_at >= '2026-11-30 18:30:00'")
    pulse = Pulse(app, clock=clock)
    await pulse.refresh()
    month = next(r for r in pulse.readings() if r.metric == "Revenue" and r.grain == "month")
    assert month.name == "last month" and month.period == "November 2026" and month.value == 30 * 1320
    assert month.text.endswith("on October.")


async def test_a_role_sees_only_its_numbers(app):
    pulse = Pulse(app, clock=Clock(app))
    await pulse.refresh()
    assert pulse.readings(Access(Role("stores", hide=["shop.orders.total"]))) and {
        r.metric for r in pulse.readings(Access(Role("stores", hide=["shop.orders.total"])))} == {"Orders"}
    assert pulse.text(Access(Role("x", tables=["shop.products"]))) == ""


async def test_after_a_restart_and_on_the_next_day(app):
    clock = Clock(app)
    await Pulse(app, clock=clock).refresh()
    before = len(ran(app))
    again = Pulse(app, clock=clock)
    await again.recover()
    assert next(r for r in again.readings() if r.grain == "day").value == 470 and len(ran(app)) == before
    clock.set(NOW + dt.timedelta(days=1))
    assert again.readings() == []                                        # yesterday's "today" is never told as today


async def test_one_broken_metric(app):
    clock = Clock(app)
    pulse = Pulse(app, clock=clock)
    await pulse.refresh()
    app.meaning.metric("AOV").sql = "SELECT SUM(nope) FROM orders"
    app.meaning.metrics.append(Metric("Ghost", source="shop", sql="SELECT COUNT(*) FROM ghosts", time_column="x", confirmed=True))
    clock.set(NOW + dt.timedelta(minutes=20))
    await pulse.refresh()
    assert set(pulse.faults) == {"Average order value", "Ghost"}
    kept = next(r for r in pulse.readings() if r.metric == "Average order value")
    assert kept.read_at < next(r for r in pulse.readings() if r.metric == "Revenue").read_at        # the last good one, with its own time
    app.meaning.metrics = [m for m in app.meaning.metrics if m.name != "Average order value"]
    clock.set(NOW + dt.timedelta(minutes=40))
    await pulse.refresh()
    assert not [r for r in pulse.readings() if r.metric == "Average order value"]


async def test_drafts_only_when_nothing_is_confirmed(app):
    for metric in app.meaning.metrics:
        metric.confirmed = False
    pulse = Pulse(app, clock=Clock(app))
    await pulse.refresh()
    assert "Nobody has confirmed yet how Revenue, Orders" in pulse.text()


async def test_an_empty_shop(tmp_path):
    connection = duckdb.connect()
    fill(connection, "orders", "id INTEGER, status TEXT, total INTEGER, placed_at TIMESTAMP", [])
    app = shop.app(tmp_path, connection)
    await app.library.open()
    pulse = Pulse(app, clock=Clock(app))
    await pulse.refresh()
    found = {(r.metric, r.grain): r for r in pulse.readings()}
    assert found["Revenue", "day"].value == 0 and found["Revenue", "day"].change is None
    assert found["Average order value", "day"].value is None and found["Average order value", "day"].text.endswith("no data.")


def reading(value, before, unit="", good="up"):
    return Reading("M", "s", unit, good, True, "month", "this month", "", "", "October", value, before, 0, "")


@pytest.mark.parametrize("value,before,unit,moved", [
    (110, 100, "", "up 10%"), (95.5, 100, "", "down 4.5%"), (100, 100, "", "the same"), (100.01, 100, "", "the same"), (12.4, 10, "%", "up 2.4 points"),
    (5, 0, "₹", "up from ₹0"), (0, 0, "", ""), (None, 5, "", ""), (-50, -100, "₹", "up 50%"), (10**20, 10**18, "", "up 9,900%"), (0, 40, "", "down 100%"),
])
def test_words_for_a_change(value, before, unit, moved):
    assert reading(value, before, unit).moved == moved


def test_down_can_be_good():
    assert reading(5, 10, good="down").news == "good" and reading(5, 10).news == "bad" and reading(5, 5).news == "" and reading(5, 10, good="").news == ""


async def test_two_callers_share_one_round_and_the_loop_keeps_it_fresh(app):
    clock = Clock(app)
    pulse = Pulse(app, clock=clock)
    await asyncio.gather(pulse.refresh(), pulse.refresh())
    count = len(ran(app))
    assert count <= 6
    pulse.start()
    pulse.start()
    await asyncio.sleep(0.05)
    assert len(ran(app)) == count                                        # still fresh
    clock.set(NOW + dt.timedelta(minutes=11))
    app.library._recent.clear()
    pulse.readings()                                                     # somebody asks, and that wakes it
    async with asyncio.timeout(5):
        while pulse.read_at < clock():
            await asyncio.sleep(0.01)
    assert len(ran(app)) > count
    await pulse.stop()


async def test_it_reads_seldom_when_that_costs_or_nobody_asks(app):
    clock = Clock(app)
    pulse = Pulse(app, clock=clock)
    assert pulse.every() == 600
    pulse._took = 30
    assert pulse.every() == 1500
    app.library.shelves["shop"].source.dialect = "bigquery"
    assert pulse.every() == 3600
    clock.set(NOW + dt.timedelta(days=2))
    assert pulse.every() == 6 * 3600
