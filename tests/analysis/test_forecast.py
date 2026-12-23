import datetime as dt

import numpy as np
import pytest

from querion.analysis.forecast import forecast
from querion.analysis.values import AnalysisError
from querion.types import Table

WEEK = np.array([0, 1, 2, 1, 3, 8, 6]) * 6.0


def daily(values, start=dt.date(2026, 1, 1)):
    return Table(["day", "orders"], [[start + dt.timedelta(days=i), float(v)] for i, v in enumerate(values)])


def monthly(values, year=2022):
    return Table(["month", "revenue"], [[f"{year + i // 12}-{i % 12 + 1:02d}", v] for i, v in enumerate(values)])


def test_a_clean_pattern_is_continued():
    n = 84
    truth = [200 + 2 * i + WEEK[i % 7] for i in range(n + 14)]
    out = forecast(daily(truth[:n]), steps=14)
    assert out.enough and out.error < 0.01
    for point, real in zip(out.points, truth[n:]):
        assert point.value == pytest.approx(real, rel=0.02)
    assert out.points[0].time.date() == dt.date(2026, 1, 1) + dt.timedelta(days=n)


def test_months_have_a_season_after_two_years():
    shape = [80, 85, 95, 100, 105, 110, 100, 95, 105, 150, 170, 130]
    truth = [1000 * shape[i % 12] + 500 * i for i in range(54)]
    out = forecast(monthly(truth[:48]), steps=6)
    assert [p.time.strftime("%Y-%m") for p in out.points] == ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"]
    assert np.mean([abs(p.value - t) / t for p, t in zip(out.points, truth[48:])]) < 0.05
    young = forecast(monthly(truth[:20]), steps=3)
    assert any("time of year" in n for n in young.notes)


@pytest.mark.parametrize("make", [
    lambda rng, n: 100 + rng.normal(0, 10, n),
    lambda rng, n: 200 + WEEK[np.arange(n) % 7] + rng.normal(0, 8, n),
    lambda rng, n: 200 + 0.8 * np.arange(n) + WEEK[np.arange(n) % 7] + rng.normal(0, 8, n),
    lambda rng, n: 500 + np.cumsum(rng.normal(0, 5, n)),
    lambda rng, n: rng.poisson(6, n).astype(float),
])
@pytest.mark.parametrize("size", [12, 60])
def test_the_range_holds_as_often_as_it_says(make, size):
    """The promise is 80%. Two hundred made-up histories per case, so chance alone moves this by a few points."""
    rng, hits, total = np.random.default_rng(11), 0, 0
    for _ in range(200):
        y = make(rng, size + 7)
        out = forecast(daily(y[:size]), steps=min(7, size // 2), level=0.8)
        for point, real in zip(out.points, y[size:]):
            hits += point.low <= real <= point.high
            total += 1
    assert 0.72 <= hits / total <= 0.97


def test_it_beats_the_simple_guess_where_there_is_something_to_learn():
    rng = np.random.default_rng(5)
    out = forecast(daily(200 + WEEK[np.arange(120) % 7] + rng.normal(0, 8, 120)))
    assert out.error < out.guess_error and "off by" in out.text


def test_too_little_and_nothing():
    few = forecast(daily([1, 2, 3]))
    assert not few.enough and few.points == [] and "too little history to forecast orders: 3 days" in few.text
    assert "no history" in forecast(Table(["day", "orders"], []), "orders", "day").text
    assert not forecast(daily([5])).enough


def test_flat_and_all_zero():
    out = forecast(daily([0] * 30))
    assert out.enough and {p.value for p in out.points} == {0.0} and "has been 0 every day" in out.text
    assert forecast(daily([-4] * 30)).points[0].value == -4


def test_never_below_zero_for_what_cannot_be():
    rng = np.random.default_rng(2)
    out = forecast(daily(np.maximum(0, 30 - np.arange(40)) + rng.integers(0, 3, 40)))
    assert all(p.low >= 0 and p.value >= 0 for p in out.points)
    negative = forecast(daily(-50 + rng.normal(0, 20, 60)))
    assert any(p.low < 0 for p in negative.points)


def test_missing_days_and_a_running_day():
    table = daily([10, 11, 12, 11, 10, 11, 12, 11, 10, 11, 12, 1])
    del table.rows[5]
    out = forecast(table, drop_last=True)
    assert out.history.values[5] == 0 and out.history.times[-1].day == 11
    assert any("1 day had no row and counts as 0" in n for n in out.notes)
    assert forecast(table, missing="line").history.values[5] == 11


def test_looks_no_further_than_the_history_allows():
    out = forecast(daily([10, 12, 11, 13, 12, 14, 13, 15, 14, 16]), steps=30)
    assert len(out.points) == 5 and any("5 ahead, not 30" in n for n in out.notes)


def test_very_large_values():
    out = forecast(daily([10 ** 18 + i * 10 ** 15 for i in range(30)]))
    assert out.enough and out.points[0].value > 10 ** 18


def test_bad_tables():
    with pytest.raises(AnalysisError, match="no column with dates"):
        forecast(Table(["a", "b"], [["x", 1]] * 10))
    twice = daily([1, 2, 3] * 5)
    twice.rows[1][0] = twice.rows[0][0]
    with pytest.raises(AnalysisError, match="more than once"):
        forecast(twice)


def test_leap_day_and_month_ends_in_the_calendar():
    out = forecast(daily(range(20, 60), dt.date(2028, 1, 20)), steps=3)
    assert [p.time.date().isoformat() for p in out.points] == ["2028-02-29", "2028-03-01", "2028-03-02"]


def test_table_and_chart():
    out = forecast(daily(range(1, 40)), steps=5, name="orders")
    assert len(out.table().rows) == 5 and out.table().columns[0] == "day"
    chart = out.chart(past=10)
    assert len(chart.x) == 15 and all(len(s.values) == 15 for s in chart.series)
