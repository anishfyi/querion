import datetime as dt
from decimal import Decimal

import pytest

from querion.guard.numbers import Known, figures
from querion.types import Table

WEEKS = Table(["week", "revenue", "orders"], [
    [dt.date(2026, 12, 7), Decimal("1240350.50"), 812], [dt.date(2026, 12, 14), Decimal("1414000.00"), 905]])


@pytest.mark.parametrize(("text", "values"), [
    ("₹12.4 lakh", [1_240_000]), ("Rs. 1,24,035", [124_035]), ("$1.2M and 3.4k", [1_200_000, 3_400]), ("up 14%", [14]),
    ("2 crore", [20_000_000]), ("-₹500", [-500]), ("fell 3.5 percentage points", [3.5]), ("0.42", [0.42]),
    ("on 23 December 2026 at 09:00", []), ("2026-12-23", []), ("the last 8 weeks", []), ("Q3 2026 and FY 2026-27", []),
    ("1. First\n2. Second", []), ("run `select 9999`", []), ("the 15th order", []), ("December 2026", []), ("1 to 23 November", []),
    ("2,026 orders", [2026]), ("14 percent", [14]),
])
def test_figures_are_read_as_people_write_them(text, values):
    assert [f.value for f in figures(text)] == pytest.approx(values)


@pytest.mark.parametrize("text", [
    "Revenue was ₹12.4 lakh from 812 orders.", "It rose 14% to ₹14,14,000.", "Together ₹26.5 lakh.", "That is ₹1,73,650 more.",
    "About ₹1,562 an order.", "93 more orders.", "Orders rose 11.5%.", "about 900 orders",
])
def test_figures_that_were_read_or_follow_pass(text):
    assert Known([WEEKS]).trace(text).missing == []


@pytest.mark.parametrize(("text", "wrong"), [
    ("Revenue was ₹12.5 lakh.", ["₹12.5 lakh"]), ("It rose 18%.", ["18%"]), ("We had 1,000 orders.", ["1,000"]),
    ("812 orders worth ₹99,999", ["₹99,999"]), ("₹12.41 lakh", ["₹12.41 lakh"]),
])
def test_figures_from_nowhere_are_caught(text, wrong):
    assert Known([WEEKS]).trace(text).missing == wrong


def test_what_the_question_says_is_known():
    assert Known([WEEKS], said="Did we pass 50,000 orders?").trace("No, not 50,000 orders.").ok


def test_a_share_kept_as_a_fraction_matches_percent():
    assert Known([Table(["rate"], [[0.0375]])]).trace("3.75% of orders").read == ["3.75%"]


def test_a_cut_table_gives_no_totals():
    cut = Table(["n"], [[100], [250]], truncated=True)
    assert Known([cut]).trace("350 in total").missing == ["350"]


def test_a_large_result_stays_quick():
    import time
    big = Table(["a", "b"], [[i * 1.5, i] for i in range(5000)])
    began = time.perf_counter()
    Known([big]).trace("7,498.5 and 4,999")
    assert time.perf_counter() - began < 0.5


def test_a_query_that_already_counts_in_lakh_matches():
    lakh = Known([Table(["place", "lakh"], [["Stores", 28.8], ["Online", 22.7]])])
    assert lakh.trace("Stores made ₹28.8 lakh, online ₹22.7 lakh, together ₹51.5 lakh.").ok
    assert lakh.trace("Stores made ₹29.8 lakh.").missing == ["₹29.8 lakh"]
