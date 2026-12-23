"""The right answers themselves: worked out twice, and fair on any date."""

import collections
import datetime as dt

import pytest

from evals import bank
from evals.figures import direction, find, fits

from .company import TODAY, folder, questions


def test_both_ways_agree_on_every_question():
    items, faults = questions()
    assert faults == []
    assert len(items) == 120 and len({i.id for i in items}) == 120
    count = collections.Counter(i.group for i in items)
    assert set(count) == set(bank.GROUPS) and min(count.values()) >= 4


def test_every_question_checks_something():
    for item in questions()[0]:
        for turn in item.turns:
            assert set(turn.spec) & {"values", "list", "range", "any", "say", "cannot", "refuse"}, item.id
            assert "{" not in turn.ask, f"{item.id}: a placeholder was left in"


def test_the_two_ways_are_different_queries_on_different_databases():
    for item in questions()[0]:
        for turn in item.turns:
            if "sql" in turn.spec:
                assert " ".join(turn.spec["sql"].lower().split()) != " ".join(turn.spec["check"].lower().split()), item.id


def test_a_mistake_in_one_of_the_two_is_found():
    reference = bank.Reference(folder())
    try:
        right = {"sql": "SELECT COUNT(*) AS n FROM good", "check": "SELECT COUNT(DISTINCT order_id) FROM lines", "ask": "?"}
        assert bank._work_out(reference, right)[1] == []
        wrong = {**right, "check": "SELECT COUNT(*) FROM lines"}
        assert "don't agree" in bank._work_out(reference, wrong)[1][0]
        broken = {**right, "sql": "SELECT nothing FROM good"}
        assert "BinderException" in bank._work_out(reference, broken)[1][0]
    finally:
        reference.close()


@pytest.mark.parametrize("first, second, same", [
    ([{"a": "x", "n": 1.0}], [{"b": "x", "m": 1}], True),
    ([{"n": 100.0}], [{"n": 100.02}], False),
    ([{"a": "x"}, {"a": "y"}], [{"a": "y"}, {"a": "x"}], False),
    ([{"n": 1}], [{"n": 1}, {"n": 2}], False),
])  # fmt: skip
def test_differ(first, second, same):
    assert (bank.differ(first, second) == "") == same


def test_questions_that_make_no_sense_on_a_day_are_left_out():
    assert bank.fits_today("month_under_way", TODAY) and not bank.fits_today("month_under_way", dt.date(2027, 1, 2))
    assert bank.fits_today("calm_weeks", TODAY) and not bank.fits_today("calm_weeks", dt.date(2026, 11, 12))
    assert bank.fits_today("diwali_later", TODAY) and not bank.fits_today("diwali_later", dt.date(2026, 11, 12))
    with pytest.raises(bank.BankError):
        bank.fits_today("full_moon", TODAY)


@pytest.mark.parametrize("text, values", [
    ("₹12.4 lakh and Rs. 1,24,035", [1240000, 124035]),
    ("INR 1.2 crore, 12.4k orders, 3.5M sessions", [12000000, 12400, 3500000]),
    ("up 14.5% to 1,234,567.89", [14.5, 1234567.89]),
    ("12.4 लाख", [1240000]),
    ("On 14 November 2026 at 9:30 there were 7 orders", [7]),
    ("1. Pune\n2. Delhi", []),
    ("order EX-160000 in Q3 of FY 2026-27", []),
    ("between -5% and +7%", [-5, 7]),
    ("Rs 2037", [2037]),
])  # fmt: skip
def test_finding_figures(text, values):
    assert [round(f.value, 2) for f in find(text)] == values


@pytest.mark.parametrize("text, exact, unit, right", [
    ("₹12.4 lakh", 1240350, "money", True),
    ("₹12 lakh", 1240350, "money", False),
    ("₹2.0 lakh", 204902, "money", True),
    ("₹1.24 crore", 1240350, "money", False),
    ("Rs 12,40,350", 1240350, "money", True),
    ("12,40,350", 1240351, "count", False),
    ("about 12,400", 12403, "count", True),
    ("12,400", 12450, "count", False),
    ("14%", 14.3, "percent", True),
    ("15%", 14.3, "percent", False),
    ("14%", 0.143, "percent", False),
    ("2.4 of every 100", 2.44, "rate", True),
    ("₹14", 14, "count", False),
])  # fmt: skip
def test_rounding(text, exact, unit, right):
    assert fits(find(text)[0], exact, unit) == right


@pytest.mark.parametrize("text, sign", [
    ("up 14%", 1), ("sales fell by 14%", -1), ("14% lower than before", -1), ("+14%", 1), ("-14%", -1), ("14% of all orders", 0),
    ("Online rose 34%, while stores fell 12%", 1),
])  # fmt: skip
def test_direction(text, sign):
    assert direction(text, next(f for f in find(text) if f.unit == "percent")) == sign
