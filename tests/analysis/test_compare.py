import numpy as np
import pytest

from querion.analysis.compare import compare
from querion.analysis.values import AnalysisError
from querion.types import Table


def counted(*rows):
    return Table(["variant", "orders", "visits"], [list(r) for r in rows])


def rates(*rows, **options):
    return compare(counted(*rows), "variant", successes="orders", trials="visits", **options)


def test_rates_against_newcombe_1998():
    pair = rates(("B", 48, 80), ("A", 56, 70)).pairs[0]
    assert pair.difference == pytest.approx(0.2)
    assert (pair.low, pair.high) == (pytest.approx(0.0524, abs=1e-4), pytest.approx(0.3339, abs=1e-4))
    assert pair.sure


def test_small_counts_use_the_exact_test():
    pair = rates(("before", 11, 14), ("after", 1, 10)).pairs[0]
    assert pair.chance == pytest.approx(0.002759, abs=1e-6)


def test_means_against_a_published_welch_example():
    a = [27.5, 21.0, 19.0, 23.6, 17.0, 17.9, 16.9, 20.1, 21.9, 22.6, 23.1, 19.6, 19.0, 21.7, 21.4]
    b = [27.1, 22.0, 20.8, 23.4, 23.4, 23.5, 25.8, 22.0, 24.8, 20.2, 21.9, 22.1, 22.9, 20.5, 24.4]
    out = compare(Table(["g", "v"], [["b", x] for x in b] + [["a", x] for x in a]), "g", "v")
    assert out.pairs[0].chance == pytest.approx(0.021, abs=5e-4)
    summary = Table(["g", "m", "s", "n"], [["b", np.mean(b), np.std(b, ddof=1), 15], ["a", np.mean(a), np.std(a, ddof=1), 15]])
    assert compare(summary, "g", mean="m", spread="s", count="n").pairs[0].chance == pytest.approx(out.pairs[0].chance)


def test_plain_words():
    text = rates(("old", 480, 10000), ("new", 560, 10000)).text
    assert "new is higher than old: 5.6% against 4.8%, a difference of 0.8 points" in text and "unlikely to be chance" in text
    text = rates(("old", 48, 1000), ("new", 56, 1000)).text
    assert "could well be chance" in text and "in each group" in text


def test_the_same_groups_rarely_look_different():
    rng, wrong = np.random.default_rng(6), 0
    for _ in range(600):
        a, b = rng.binomial(400, 0.1, 2)
        wrong += rates(("a", int(a), 400), ("b", int(b), 400)).pairs[0].sure
    assert wrong / 600 < 0.075
    wrong = 0
    for _ in range(300):
        rows = [["a", float(v)] for v in rng.normal(50, 5, 30)] + [["b", float(v)] for v in rng.normal(50, 20, 12)]
        wrong += compare(Table(["g", "v"], rows), "g", "v").pairs[0].sure
    assert wrong / 300 < 0.085


def test_several_groups_are_corrected():
    one = rates(("a", 100, 1000), ("b", 128, 1000)).pairs[0]
    out = rates(("a", 100, 1000), ("b", 128, 1000), ("c", 101, 1000), ("d", 99, 1000))
    assert out.pairs[0].chance == pytest.approx(one.chance * 3) and "Corrected for comparing 3 groups" in out.text


def test_yes_and_no_rows_are_a_rate():
    rows = [["a", True]] * 30 + [["a", False]] * 70 + [["b", True]] * 60 + [["b", False]] * 40
    out = compare(Table(["g", "bought"], rows), "g", "bought")
    assert out.kind == "rate" and out.pairs[0].difference == pytest.approx(0.3) and out.pairs[0].sure


def test_edges():
    assert "are the same" in rates(("a", 0, 50), ("b", 0, 50)).text
    assert not rates(("a", 0, 5), ("b", 1, 5)).pairs[0].sure
    single = compare(Table(["g", "v"], [["a", 4], ["b", 9.5]]), "g", "v")
    assert not single.pairs[0].sure and "says nothing yet" in single.text
    flat = compare(Table(["g", "v"], [["a", 5]] * 4 + [["b", 7]] * 4), "g", "v")
    assert flat.pairs[0].sure and flat.pairs[0].low == flat.pairs[0].high == 2
    lost = compare(Table(["g", "v"], [["a", -500]] * 4 + [["b", -100], ["b", -110], ["b", -90]]), "g", "v")
    assert lost.pairs[0].relative is None and lost.pairs[0].difference == 400
    with pytest.raises(AnalysisError, match="only one group"):
        rates(("a", 1, 2))
    with pytest.raises(AnalysisError, match="no rows"):
        rates()
    with pytest.raises(AnalysisError, match="can't be a rate"):
        rates(("a", 9, 2), ("b", 1, 2))
    with pytest.raises(AnalysisError, match="no group 'z'"):
        rates(("a", 1, 2), ("b", 1, 2), baseline="z")


def test_a_skewed_average_gets_a_warning():
    rows = [["a", 10.0]] * 29 + [["a", 9000.0]] + [["b", 10.0]] * 30
    assert "large values pull the average of a up" in compare(Table(["g", "v"], rows), "g", "v").text
