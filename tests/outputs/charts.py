"""Charts for the tests: one of each kind, and the awkward ones."""

import datetime as dt
import random

from querion.types import Chart, Series

WEEKS = [dt.date(2026, 10, 26) + dt.timedelta(weeks=i) for i in range(8)]
DAYS = [dt.date(2026, 10, 1) + dt.timedelta(days=i) for i in range(60)]
MONTHS = [dt.date(2025 + m // 12, m % 12 + 1, 1) for m in range(5, 17)]


def walk(seed: int, n: int, start: float, step: float) -> list[float]:
    dice, out = random.Random(seed), []
    for _ in range(n):
        start = max(0.0, start + dice.uniform(-step, step * 1.15))
        out.append(round(start))
    return out


def all_charts() -> dict[str, Chart]:
    dice = random.Random(7)
    baskets = [dice.randint(3, 40) for _ in range(45)]
    return {
        "column": Chart(
            "column",
            "Delivered revenue by week",
            WEEKS,
            [Series("Revenue", walk(1, 8, 150000, 30000))],
            unit="₹",
            note="26 Oct to 20 Dec 2026",
        ),
        "bar": Chart(
            "bar",
            "Five products bring in most of the money",
            ["Handloom cotton saree, indigo", "Linen kurta", "Block print bedsheet, king size, hand finished", "Jute tote", "Shawl"],
            [Series("Revenue", [4820000, 3110000, 2650000, 910000, 640000])],
            unit="₹",
            highlight=["Jute tote"],
        ),
        "line": Chart(
            "line",
            "Online sales passed the shops",
            MONTHS,
            [Series("Online", walk(2, 12, 210, 60)), Series("Shops", walk(3, 12, 400, 8)), Series("Wholesale", walk(4, 12, 90, 9))],
            unit="orders",
        ),
        "area": Chart("area", "Daily orders", DAYS, [Series("Orders", walk(5, 60, 300, 30))], unit="orders", note="1 Oct to 29 Nov 2026"),
        "stacked": Chart(
            "stacked",
            "Most revenue comes from the south",
            MONTHS[:8],
            [Series(n, walk(6 + i, 8, 500000 / (i + 1), 40000)) for i, n in enumerate(("South", "North", "West", "East"))],
            unit="₹",
        ),
        "pie": Chart(
            "pie",
            "UPI is how most people pay",
            ["UPI", "Card", "Cash on delivery", "Net banking", "Wallet", "EMI", "Gift card", "Transfer"],
            [Series("Orders", [5120, 2210, 1480, 610, 220, 130, 90, 40])],
            unit="orders",
        ),
        "scatter": Chart(
            "scatter",
            "Bigger baskets take longer to pack",
            baskets,
            [Series("Minutes", [b * 0.6 + dice.uniform(0, 6) for b in baskets])],
            unit="min",
            x_title="Items in the order",
            y_title="Minutes to pack",
        ),
        "number": Chart(
            "number",
            "Delivered revenue",
            ["Last 8 weeks", "The 8 weeks before"],
            [Series("Revenue", [1205730, 1101220])],
            unit="₹",
            note="26 October to 20 December 2026",
        ),
        "waterfall": Chart(
            "waterfall",
            "Why revenue changed",
            ["Q3", "Price", "Orders", "Mix", "Returns", "Q4"],
            [Series("Revenue", [1200000, 140000, -260000, 60000, -45000, 1095000])],
            unit="₹",
        ),
        "heatmap": Chart(
            "heatmap",
            "Orders come in on weekday evenings",
            ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
            [Series(n, walk(20 + i, 7, 100 * (i + 1), 40)) for i, n in enumerate(("Morning", "Midday", "Evening"))],
            unit="orders",
        ),
    }


def hard_charts() -> dict[str, Chart]:
    return {
        "sixty columns": Chart("column", "Orders a day", DAYS, [Series("Orders", walk(30, 60, 300, 60))], unit="orders"),
        "sixty names": Chart(
            "column",
            "Revenue by city",
            [f"City number {i}" for i in range(60)],
            [Series("Revenue", [9e6 / (i + 1) for i in range(60)])],
            unit="₹",
        ),
        "twelve lines": Chart(
            "line",
            "A long title that has to run over two lines because it says a great deal about a thing that people would like to know more of",
            MONTHS,
            [Series(f"Store {k}", walk(40 + k, 12, 900000 / (k + 1), 60000)) for k in range(12)],
            unit="₹",
        ),
        "gaps": Chart(
            "line",
            "Cold room",
            DAYS[:30],
            [Series("Temperature", [None if i in (4, 5, 12, 14, 29) else -18 + i % 5 for i in range(30)])],
            unit="°C",
            highlight=["2026-10-09"],
        ),
        "money in and out": Chart(
            "stacked", "Cash", MONTHS[:6], [Series("Sales", [5e5] * 6), Series("Costs", [-4e5, -6e5, -3e5, -2e5, -5e5, -5e5])], unit="₹"
        ),
        "losses": Chart(
            "column", "Profit", MONTHS[:9], [Series("Profit", [120000, 40000, -35000, -80000, 20000, 90000, 160000, -15000, 0])], unit="₹"
        ),
        "loss as shares": Chart("pie", "Margin", ["North", "South"], [Series("Margin", [-4, 9])], unit="%"),
        "one point": Chart("column", "Revenue today", ["Today"], [Series("Revenue", [48210.5])], unit="₹"),
        "hindi": Chart(
            "bar",
            "इस महीने की बिक्री ₹12 लाख रही",
            ["दिल्ली", "मुंबई", "बेंगलुरु और आसपास के शहर"],
            [Series("बिक्री", [520000, 410000, 180000])],
            unit="₹",
            note="दिसंबर 2026",
        ),
        "nothing": Chart("line", "No rows came back", [], []),
        "all empty": Chart("column", "No values", ["a", "b"], [Series("x", [None, None])]),
        "zeros": Chart("area", "Nothing sold", ["Mon", "Tue", "Wed"], [Series("Orders", [0, 0, 0])], unit="orders"),
        "wide steps": Chart(
            "waterfall",
            "Why profit changed",
            ["Profit in the third quarter", "Higher prices on sarees", "Fewer wholesale orders", "Cost of cotton yarn"],
            [Series("Profit", [800000, 240000, -310000, -120000])],
            unit="₹",
        ),
        "many groups": Chart(
            "column", "Regions by month", MONTHS, [Series(f"Region {k}", walk(60 + k, 12, 3e5, 6e4)) for k in range(10)], unit="₹"
        ),
        "rates": Chart("bar", "Conversion", [f"Campaign {i}" for i in range(50)], [Series("Rate", [50 - i for i in range(50)])], unit="%"),
        "grid of changes": Chart(
            "heatmap",
            "Change by region",
            ["Q1", "Q2", "Q3", "Q4"],
            [Series("North", [-20, 4, None, 12]), Series("South", [3, -8, 15, 20])],
            unit="%",
        ),
        "big grid": Chart(
            "heatmap",
            "By hour",
            list(range(24)),
            [Series(f"Shop with a long name {k}", walk(80 + k, 24, 20000, 9000)) for k in range(40)],
            unit="₹",
        ),
        "huge": Chart("number", "Registered users", [""], [Series("Users", [148239012278])], unit="users"),
        "tiny": Chart("line", "Error rate", WEEKS, [Series("Rate", [0.0012, 0.0011, 0.0019, 0.0007, 0.0008, 0.0021, 0.0011, 0.0009])]),
        "strange": Chart(
            "column",
            'A <script>alert("x")</script> & \x07 title',
            ["<b>", "&amp;", 'a"b'],
            [Series("<i>", [1, 2, 3]), Series("&", [3, 2, 1])],
            unit="<",
        ),
    }
