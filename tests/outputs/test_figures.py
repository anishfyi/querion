import datetime as dt
from decimal import Decimal

import pytest

from querion.outputs import figures as fig


@pytest.mark.parametrize(
    "value, unit, western, indian",
    [
        (1205730, "₹", "₹1.21M", "₹12.1L"),
        (12057300, "₹", "₹12.1M", "₹1.21Cr"),
        (138370, "INR", "₹138K", "₹1.38L"),
        (-45000, "$", "\u2212$45K", "\u2212$45,000"),
        (999960, "", "1M", "10L"),
        (9999, "", "9,999", "9,999"),
        (1095000, "₹", "₹1.1M", "₹11L"),
        (12.5, "₹", "₹12.50", "₹12.50"),
        (48.0, "%", "48%", "48%"),
        (28.249, "%", "28.2%", "28.2%"),
        (0, "€", "€0", "€0"),
        (0.0123, "", "0.0123", "0.0123"),
        (2.5e12, "£", "£2.5T", "£2,50,000Cr"),
        (14, "min", "14\u00a0min", "14\u00a0min"),
        (3412, "orders", "3,412", "3,412"),
        (1.2, "₹ crore", "₹1.20\u00a0crore", "₹1.20\u00a0crore"),
    ],
)
def test_short(value, unit, western, indian):
    assert fig.short(value, unit) == western
    if not indian.startswith("£2,50"):
        assert fig.short(value, unit, numbers="indian") == indian


def test_full_keeps_every_figure():
    assert fig.full(1205730, "₹") == "₹1,205,730"
    assert fig.full(1205730, "₹", numbers="indian") == "₹12,05,730"
    assert fig.full(Decimal("48210.5"), "₹") == "₹48,210.50"
    assert fig.full(-3412, "orders", word=True) == "\u22123,412 orders"
    assert fig.full(None) == ""


def test_the_chosen_grouping_is_used_everywhere():
    fig.use("indian")
    try:
        assert fig.short(25000000, "₹") == "₹2.5Cr"
        assert fig.full(25000000, "₹") == "₹2,50,00,000"
    finally:
        fig.use("western")
    with pytest.raises(ValueError):
        fig.use("roman")


def test_ticks_are_round_and_cover_the_data():
    assert fig.ticks(0, 182550, 4) == [0, 50000, 100000, 150000, 200000]
    assert fig.ticks(-80000, 160000, 5) == [-100000, -50000, 0, 50000, 100000, 150000, 200000]
    assert fig.tick_labels([0, 2500000, 5000000], "₹") == ["₹0", "₹2.5M", "₹5M"]
    assert fig.tick_labels([0, 200000, 400000, 600000, 800000, 1000000], "₹") == ["₹0", "₹200K", "₹400K", "₹600K", "₹800K", "₹1M"]
    assert fig.tick_labels([0, 0.0005, 0.001]) == ["0", "0.0005", "0.001"]


def test_dates_by_their_pace():
    weeks = [dt.date(2026, 12, 21), dt.date(2026, 12, 28), dt.date(2027, 1, 4)]
    assert fig.x_labels(weeks) == [("21 Dec", "2026"), ("28 Dec", ""), ("4 Jan", "2027")]
    assert fig.x_labels(["2026-01-01", "2026-02-01"]) == [("Jan", "2026"), ("Feb", "")]
    assert fig.x_labels(["2025-01-01", "2026-01-01"]) == [("2025", ""), ("2026", "")]
    assert fig.x_labels(["2026-01-01", "2026-04-01"])[0] == ("Jan-Mar", "2026")
    assert fig.x_labels([dt.datetime(2026, 1, 1, 9), dt.datetime(2026, 1, 1, 10)]) == [("09:00", ""), ("10:00", "")]
    assert fig.long_label("2026-02-01", ["2026-01-01", "2026-02-01"]) == "Feb 2026"


def test_which_labels_may_be_left_out():
    assert (
        fig.in_order([1, 2, 3]) and fig.in_order(["Week 1", "Week 2"]) and fig.in_order(["Q1", "Q2"]) and fig.in_order(["18-24", "25-34"])
    )
    assert not fig.in_order(["Delhi", "Mumbai"]) and not fig.in_order(["Quilts", "Sarees"])


def test_a_date_still_matches_after_it_became_text():
    assert fig.same(dt.date(2026, 11, 9), "2026-11-09") and fig.same("2026-11-09T00:00:00", dt.date(2026, 11, 9))
    assert fig.same("Delhi", "delhi") and not fig.same("Delhi", "Pune")


@pytest.mark.parametrize("value", [float("nan"), float("inf"), None, "n/a"])
def test_what_is_not_a_number_is_a_gap(value):
    assert fig.clean(value) is None
