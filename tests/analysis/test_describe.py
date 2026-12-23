import datetime as dt
from decimal import Decimal

import numpy as np

from querion.analysis.describe import describe
from querion.types import Table


def test_against_numpy():
    values = np.random.default_rng(1).normal(100, 20, 501)
    out = describe(Table(["v"], [[float(v)] for v in values])).column("v")
    assert np.isclose(out.mean, values.mean()) and np.isclose(out.median, np.median(values))
    assert np.isclose(out.quarter, np.quantile(values, 0.25)) and np.isclose(out.three_quarters, np.quantile(values, 0.75))


def test_exact_for_money_and_large_numbers():
    out = describe(Table(["m", "big"], [[Decimal("0.10"), 10 ** 30], [Decimal("0.20"), 10 ** 30 + 1]]))
    assert out.column("m").total == Decimal("0.30") and out.column("big").total == 2 * 10 ** 30 + 1
    assert out.column("big").median == 10 ** 30


def test_says_what_looks_odd():
    rows = [[i, "paid" if i % 2 else "Paid ", None if i % 3 else "x", "12", 5, True] for i in range(30)]
    rows.append([99999, "paid", None, "13", 5, False])
    text = describe(Table(["n", "status", "note", "code", "same", "flag"], rows)).text
    assert "n has 1 value far from the rest" in text
    assert "status has the same words in different spellings" in text
    assert "code holds numbers written as text" in text
    assert "same always has the same value" in text and "note is empty in 68% of rows" in text


def test_dates_repeats_and_empty():
    day = dt.date(2028, 2, 29)
    out = describe(Table(["d"], [[day], [day], [None], ["2026-12-31"]]))
    assert out.column("d").kind == "date" and out.column("d").low == dt.date(2026, 12, 31) and out.doubles == 1
    assert describe(Table(["a", "b"], [])).text == "The table is empty. It has the columns a, b."
    assert describe(Table([], [])).text == "The table is empty."
    assert describe(Table(["a"], [[None], [float("nan")]])).column("a").kind == "empty"
    one = describe(Table(["a"], [[-3]])).column("a")
    assert one.median == one.mean == -3 and one.negatives == 1
