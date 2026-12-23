import datetime as dt

import pytest

from querion.analysis.cohorts import cohorts, retention
from querion.analysis.values import AnalysisError
from querion.types import Table


def orders(rows):
    return Table(["customer", "at"], [[who, dt.datetime.fromisoformat(day)] for who, day in rows])


ROWS = [
    ("a", "2026-01-05"), ("a", "2026-01-28"), ("a", "2026-02-03"), ("a", "2026-04-01"),
    ("b", "2026-01-31"), ("b", "2026-03-15"),
    ("c", "2026-02-28"), ("c", "2026-03-01"),
    ("d", "2026-04-09"),
]


def test_counts_worked_out_by_hand():
    out = cohorts(orders(ROWS), "customer", "at", until=dt.date(2026, 5, 1))
    assert [(r.start.isoformat(), r.size, r.kept) for r in out.rows] == [
        ("2026-01-01", 2, [2, 1, 1, 1]), ("2026-02-01", 1, [1, 1, 0]), ("2026-04-01", 1, [1])]
    assert out.average[1] == pytest.approx(2 / 3) and out.average[0] == 1


def test_a_month_that_is_not_over_stays_empty():
    out = cohorts(orders(ROWS), "customer", "at", until=dt.date(2026, 4, 12))
    assert [r.kept for r in out.rows] == [[2, 1, 1], [1, 1]]            # April is running
    asked_nothing = cohorts(orders(ROWS), "customer", "at")
    assert [r.kept for r in asked_nothing.rows] == [[2, 1, 1], [1, 1]] and "newest month is left out" in asked_nothing.text


def test_counted_rows_give_the_same():
    table = Table(["started", "active", "people"], [
        ["2026-01", "2026-01", 2], ["2026-01", "2026-02", 1], ["2026-01", "2026-03", 1], ["2026-01", "2026-04", 1],
        ["2026-02", "2026-02", 1], ["2026-02", "2026-03", 1], ["2026-04", "2026-04", 1]])
    out = retention(table, "started", "active", "people", until=dt.date(2026, 5, 1))
    assert out.table().rows == cohorts(orders(ROWS), "customer", "at", until=dt.date(2026, 5, 1)).table().rows
    with pytest.raises(AnalysisError, match="two rows for one month"):
        retention(Table(table.columns, [*table.rows, table.rows[0]]), "started", "active", "people")


def test_weeks_that_start_on_sunday():
    rows = orders([("a", "2026-12-20"), ("a", "2026-12-26"), ("b", "2026-12-21")])
    assert len(cohorts(rows, "customer", "at", grain="week", until=dt.date(2027, 1, 10)).rows) == 2
    assert len(cohorts(rows, "customer", "at", grain="week", until=dt.date(2027, 1, 10), week_starts=6).rows) == 1


def test_edges():
    assert "no finished period" in cohorts(orders([]), "customer", "at").text
    one = cohorts(orders([("a", "2028-02-29")]), "customer", "at")
    assert one.rows[0].size == 1 and "No group has finished" in one.text
    out = cohorts(Table(["customer", "at"], [[None, dt.date(2026, 1, 1)], ["a", dt.date(2026, 1, 2)], ["a", None]]), "customer", "at")
    assert "2 rows without a person or a date" in " ".join(out.notes)


def test_table_and_chart():
    out = cohorts(orders(ROWS), "customer", "at", until=dt.date(2026, 5, 1))
    assert out.table().columns == ["started", "people", "month 0", "month 1", "month 2", "month 3"]
    assert out.table().rows[-1][0] == "All" and out.table(shares=False).rows[0][2:] == [2, 1, 1, 1]
    assert out.chart().kind == "heatmap" and out.chart().series[0].values[1] == 50
