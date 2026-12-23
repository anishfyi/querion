import datetime as dt
import sqlite3

import pytest
from shop import NOW

from querion.mind.meaning import Metric
from querion.mind.metricsql import MetricError, adds_up, literal, over, series, split, stored, times_of, with_places
from querion.mind.periods import Calendar
from querion.mind.reads import read
from querion.sources.base import ColumnInfo, TableInfo

INDIA = Calendar("Asia/Kolkata", year_starts=4)


async def value(app, sql):
    return (await read(app, "shop", sql)).rows[0][0]


async def test_a_day_starts_at_midnight_in_india(app):
    revenue = app.meaning.metric("sales")
    # Today's orders were placed at 00:30, 02:30, 04:30 (06:30 was cancelled) and 08:30: 100 + 110 + 120 + 140.
    assert await value(app, over(revenue, INDIA.read("today", NOW), "duckdb")) == 470
    assert await value(app, over(revenue, INDIA.read("last week", NOW), "duckdb")) == 7 * 1320
    assert await value(app, over(app.meaning.metric("Orders"), INDIA.read("today", NOW), "duckdb")) == 4


async def test_many_periods_in_one_query(app):
    days = INDIA.split(INDIA.read("last 30 days", NOW), "day", NOW)
    queries = series(app.meaning.metric("Revenue"), days, "duckdb")
    assert len(queries) == 1
    table = await read(app, "shop", queries[0])
    assert sorted(table.rows)[0] == ["2026-11-23 00:00", 1320] and {r[1] for r in table.rows} == {1320} and len(table.rows) == 30
    assert len(series(app.meaning.metric("Revenue"), days * 8, "duckdb")) > 1


async def test_split_a_total_and_a_rate(app):
    week = INDIA.read("last week", NOW)
    pieces = split(app.meaning.metric("Revenue"), "channel", week, "duckdb")
    table = await read(app, "shop", pieces.sql)
    assert not pieces.rate and dict(table.rows) == {"web": 7 * 700, "app": 7 * 620}
    pieces = split(app.meaning.metric("AOV"), "channel", week, "duckdb")
    table = await read(app, "shop", pieces.sql)
    assert pieces.rate and table.columns == ["channel", "value", "weight"]
    assert {r[0]: r[1] / r[2] for r in table.rows} == {"web": 140, "app": 155}
    placed = split(app.meaning.metric("Orders"), "channel", week, "duckdb")
    assert dict((await read(app, "shop", placed.sql)).rows) == {"web": 35, "app": 28}


def test_a_percentage_is_taken_apart():
    metric = Metric("Margin", sql="SELECT 100.0 * (SUM(a) - SUM(b)) / NULLIF(SUM(a), 0) AS m FROM t", time_column="day")
    pieces = split(metric, "t.city", INDIA.read("yesterday", NOW), "postgres")
    assert pieces.percent and pieces.rate and pieces.sql == (
        "SELECT t.city AS city, (SUM(a) - SUM(b)) AS value, SUM(a) AS weight FROM t WHERE day >= '2026-12-22' AND day < '2026-12-23' "
        "GROUP BY t.city LIMIT 5000")


@pytest.mark.parametrize("sql", [
    "SELECT a, SUM(b) FROM t", "SELECT SUM(b) FROM t GROUP BY c", "SELECT (SELECT SUM(b) FROM t) / (SELECT SUM(c) FROM u)",
    "SELECT SUM(b) FROM t UNION ALL SELECT 1", "SELECT SUM(",
])
def test_what_cannot_be_split_says_so(sql):
    with pytest.raises(MetricError):
        split(Metric("X", sql=sql, time_column="day"), "city", INDIA.read("yesterday", NOW))
    with pytest.raises(MetricError, match="isn't a column"):
        split(Metric("X", sql="SELECT SUM(b) FROM t", time_column="day"), "city; DROP TABLE t", INDIA.read("yesterday", NOW))


def test_bounds_in_the_form_the_column_has():
    start = INDIA.read("yesterday", NOW).start
    assert literal(start, "utc") == "'2026-12-21 18:30:00'"
    assert literal(start, "zone", "postgres") == "'2026-12-21 18:30:00+00:00'"
    assert literal(start, "local") == "'2026-12-22 00:00:00'" and literal(start, "date") == "'2026-12-22'"
    assert literal(start, "utc", "clickhouse") == "toDateTime('2026-12-21 18:30:00', 'UTC')"
    now = INDIA.now(NOW)
    assert literal(now, "date", end=True) == "'2026-12-24'" and literal(now, "date") == "'2026-12-23'"


def test_how_a_column_keeps_time():
    assert stored("timestamp with time zone") == "zone" and stored("TIMESTAMPTZ") == "zone" and stored("DATE") == "date"
    assert stored("timestamp without time zone") == "utc" and stored("DATETIME") == "utc"
    assert stored("TIMESTAMP", dialect="bigquery") == "zone" and stored("TIMESTAMP_NTZ", dialect="snowflake") == "utc"
    assert stored("TEXT", "ordered_on") == "date" and stored("TEXT", "created_at") == "utc"
    metric = Metric("X", sql="SELECT SUM(a) FROM shop.sales s", time_column="s.at")
    assert times_of(metric, [TableInfo("shop.sales", [ColumnInfo("at", "date")])]) == "date"
    assert times_of(Metric("X", time_column="at", times="local")) == "local"


def test_places_inside_quotes_and_dates():
    day = INDIA.read("yesterday", NOW)
    metric = Metric("X", sql="SELECT SUM(a) FROM t WHERE at >= '{start}' AND at < {end} AND d >= {start_date};")
    assert over(metric, day) == "SELECT SUM(a) FROM t WHERE at >= '2026-12-21 18:30:00' AND at < '2026-12-22 18:30:00' AND d >= '2026-12-22'"
    with pytest.raises(MetricError, match="needs a period"):
        over(metric, None)
    with pytest.raises(MetricError, match="no time column"):
        over(Metric("Conversion", sql="SELECT 1"), day)
    with pytest.raises(MetricError, match="no query yet"):
        over(Metric("Empty"), day)


def test_sqlite_text_times_in_any_form():
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE t (a INTEGER, at TEXT)")
    connection.executemany("INSERT INTO t VALUES (?, ?)", [
        (1, "2026-12-21T18:30:00Z"), (2, "2026-12-22 18:29:59"), (4, "2026-12-22T23:59:59+05:30"), (8, "2026-12-22 18:30:00"), (16, "2026-12-21 18:29:59")])
    sql = over(Metric("X", sql="SELECT SUM(a) FROM t", time_column="at"), INDIA.read("yesterday", NOW), "sqlite")
    assert connection.execute(sql).fetchone()[0] == 7


def test_what_adds_up():
    assert adds_up(Metric("a", sql="SELECT SUM(x) - SUM(y) FROM t")) and adds_up(Metric("a", sql="SELECT COUNT(*) FROM t WHERE at >= {start}"))
    assert not adds_up(Metric("a", sql="SELECT AVG(x) FROM t")) and not adds_up(Metric("a", sql="SELECT COUNT(DISTINCT c) FROM t"))


def test_dates_in_a_query_become_places():
    week = INDIA.read("last week", NOW)
    sql, times = with_places("SELECT SUM(a) FROM t WHERE at >= '2026-12-13 18:30:00' AND at < '2026-12-20 18:30:00'", week)
    assert sql == "SELECT SUM(a) FROM t WHERE at >= {start} AND at < {end}" and times == "utc"
    sql, times = with_places("SELECT SUM(a) FROM t WHERE d >= '2026-12-14' AND d < '2026-12-21'", week)
    assert sql == "SELECT SUM(a) FROM t WHERE d >= {start_date} AND d < {end_date}" and times == ""
    other = "SELECT SUM(a) FROM t WHERE d BETWEEN '2026-12-14' AND '2026-12-20'"
    assert with_places(other, week) == (other, "")


def test_clock_change_in_the_bounds():
    ny = Calendar("America/New_York")
    day = ny.read("8 March 2026", dt.datetime(2026, 6, 1))
    sql = over(Metric("X", sql="SELECT SUM(a) FROM t", time_column="at"), day)
    assert "at >= '2026-03-08 05:00:00' AND at < '2026-03-09 04:00:00'" in sql
