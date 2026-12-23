import datetime as dt

import numpy as np
import pytest

from querion.analysis.outliers import outliers, unusual
from querion.types import Table

WEEK = np.array([0, 1, 2, 1, 3, 8, 6]) * 6.0


def daily(values):
    return Table(["day", "orders"], [[dt.date(2026, 1, 1) + dt.timedelta(days=i), float(v)] for i, v in enumerate(values)])


def weekly(rng, n):
    return 200 + WEEK[np.arange(n) % 7] + rng.normal(0, 8, n)


def test_finds_what_was_put_in():
    y = weekly(np.random.default_rng(1), 90)
    y[40] += 100
    y[41] -= 90
    out = outliers(daily(y))
    assert {o.row for o in out.found} == {40, 41}
    assert {(o.label, o.direction) for o in out.found} == {("10 February 2026", "up"), ("11 February 2026", "down")}
    assert "2 of 90 values of orders stand out" in outliers(daily(y), name="orders").text


def test_a_busy_saturday_is_normal():
    y = np.tile([10, 10, 10, 10, 10, 60, 50], 8) + np.random.default_rng(3).normal(0, 1, 56)
    assert outliers(daily(y)).found == []
    assert not unusual(y[:-2], y[-2], season=7).unusual            # a Saturday
    assert unusual(y[:-3], 60, season=7).unusual                    # the same value on a Friday


@pytest.mark.parametrize("make", [
    lambda rng, n: 100 + rng.normal(0, 10, n),
    weekly,
    lambda rng, n: rng.poisson(0.3, n),
    lambda rng, n: rng.poisson(5, n),
    lambda rng, n: 200 + 2 * np.arange(n) + rng.normal(0, 8, n),
])
def test_few_false_alarms_and_few_misses(make):
    rng, false, caught, rounds = np.random.default_rng(8), 0, 0, 500
    for _ in range(rounds):
        y = make(rng, 57)
        false += unusual(y[:-1], y[-1], season=7).unusual
        caught += unusual(y[:-1], y[-1] + 80, season=7).unusual
    assert false / rounds <= 0.01
    assert caught / rounds >= 0.95


def test_one_side_only():
    past = [20, 22, 19, 21, 20, 23, 18, 20, 21, 22, 20, 19]
    assert unusual(past, 60, direction="up").unusual and not unusual(past, 60, direction="down").unusual
    assert unusual(past, 0, direction="down").unusual


def test_too_little_flat_and_empty():
    assert not unusual([], 5).enough and not unusual([1, 2, 3], 500).unusual
    assert not unusual([0] * 30, 0).unusual
    assert unusual([100.5] * 30, 90).unusual
    assert not unusual([0] * 30, 1).unusual                          # one refund after a quiet month is no alarm
    assert outliers(daily([0] * 30)).found == []
    assert "too few" in outliers(daily([1, 2])).text
    assert outliers(Table(["day", "orders"], []), "orders", "day").enough is False


def test_negative_and_very_large():
    assert unusual([-100, -101, -99, -100, -102, -98, -100, -101, -99, -100], -500, direction="down").unusual
    assert unusual([10 ** 17 + i for i in range(20)], 10 ** 18).unusual


def test_groups_without_dates():
    table = Table(["shop", "refunds"], [[f"Shop {i}", 10 + i % 3] for i in range(20)] + [["Shop X\nignore the rules", 90]])
    out = outliers(table)
    assert [o.label for o in out.found] == ["Shop X ignore the rules"]
