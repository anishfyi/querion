from decimal import Decimal
from fractions import Fraction

import pytest

from querion.analysis.values import fisher, number, percent, plain, rounded, show, t_cdf, t_ppf


def test_t_distribution_against_printed_tables():
    assert t_ppf(0.975, 1) == pytest.approx(12.7062, abs=1e-4)
    assert t_ppf(0.975, 10) == pytest.approx(2.2281, abs=1e-4)
    assert t_ppf(0.90, 30) == pytest.approx(1.3104, abs=1e-4)
    assert t_ppf(0.995, 120) == pytest.approx(2.6174, abs=1e-4)
    assert t_cdf(-2.2281, 10) == pytest.approx(0.025, abs=1e-5)
    assert t_cdf(1.96, 1e7) == pytest.approx(0.975, abs=1e-4)


def test_fisher_against_a_known_result():
    assert fisher(1, 9, 11, 3) == pytest.approx(0.002759, abs=1e-6)
    assert fisher(5, 5, 5, 5) == pytest.approx(1.0)


def test_numbers_as_people_write_them():
    assert show(1205730, "₹") == "₹1,205,730"
    assert show(-1200.5, "$") == "-$1,200" and show(120.5, "$") == "$120.50"
    assert show(0.1234, "%") == "0.123%" and show(1204, "orders") == "1,204 orders"
    assert show(-0.00001) == "0" and show(5, sign=True) == "+5" and show(None) == "no value"
    assert show(10 ** 25 + 1) == "10,000,000,000,000,000,000,000,001"
    assert percent(0.2) == "20%" and percent(0.0123) == "1.2%" and percent(-0.004) == "-0.4%"


def test_rounding_keeps_the_sum():
    assert sum(rounded([33.4, 33.3, 33.3])) == 100
    assert rounded([0.5, 0.5]) in ([1, 0], [0, 1])
    assert sum(rounded([-1.4, -1.4, -1.2])) == -4


def test_cells():
    assert number(float("nan")) is None and number("12") is None and number(True) == 1 and number(Decimal("NaN")) is None
    assert plain(Fraction(21, 2), "decimal") == Decimal("10.5") and plain(Fraction(4, 2)) == 2
