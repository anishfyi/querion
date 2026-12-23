"""Reports that hold every chart, a table with awkward cells, and queries."""

import datetime as dt

from querion.types import Chart, Query, Report, Section, Series, Table
from tests.outputs.charts import all_charts, hard_charts

WHEN = dt.datetime(2026, 12, 23, 9, 0)
LONG = "This finding goes on for quite some time, because the person who asked wanted every detail of the reason to be in the title"


def table(rows: int = 40) -> Table:
    return Table(
        ["order_id", "customer", "city", "revenue", "last_sold"],
        [[1000 + i, f"=HYPERLINK({i})", "Pune", 1250.5 * i, dt.date(2026, 12, 1 + i % 28)] for i in range(rows)],
        ["number", "text", "text", "number", "date"],
        title="Orders",
        source="shop",
        query="SELECT order_id, customer, city, revenue, last_sold\nFROM orders",
        id="t9",
    )


def report(hard: bool = False) -> Report:
    charts = hard_charts() if hard else all_charts()
    sections = [Section(c.title or name, "What it **means**.\n\n- One reason", c) for name, c in charts.items()]
    sections += [Section("Every order", "The largest first.", None, table()), Section(LONG, "A sentence that says something. " * 90)]
    queries = [Query("shop", "SELECT week, SUM(total) FROM orders GROUP BY 1", 8, 0.2, "t1")]
    return Report("How the shop did", sections, "October to December 2026", "Example Textiles", WHEN, queries)


BREAKS = "x' = 1\n\tmeasure Evil = 1 // \"]#(lf)"  # tries to end a name and start an object of its own
WEEKS = [dt.date(2026, 10, 26) + dt.timedelta(weeks=i) for i in range(8)]
REVENUE = [1250000.5, 1310000, 1420000, 1290000, 1510000, 1610000, 1580000, 17205730]


def results() -> dict[str, Table]:
    """What queries returned: a fact table, a list it points to, and results that charts were made from."""
    day = dt.timedelta(days=1)
    regions = ["North", "South", "West"]
    return {
        "customers": Table(
            ["customer_id", "customer", "city"],
            [[i, f"Customer {i}", "Pune" if i % 2 else "Delhi"] for i in range(1, 21)],
            source="shop",
            query="SELECT customer_id, name AS customer, city FROM customers",
            id="c",
            title="Customers",
        ),
        "orders": Table(
            ["order_id", "customer_id", "placed_on", "shipped_on", "revenue", "discount_rate", "paid"],
            [[1000 + i, i % 20 + 1, WEEKS[i % 8], WEEKS[i % 8] + 2 * day, 100.25 * i, 0.1, bool(i % 2)] for i in range(200)],
            source="shop",
            query='SELECT *\n\tFROM "orders" -- "#(lf)" `x`',
            id="o",
            title="Orders",
        ),
        "weekly": Table(
            ["week", "revenue", "orders"],
            [[w, r, i * 7 + 50] for i, (w, r) in enumerate(zip(WEEKS, REVENUE))],
            source="shop",
            query="SELECT week, sum(total) revenue, count(*) orders FROM orders GROUP BY 1 ORDER BY 1;",
            id="w",
            title="Weekly",
        ),
        "regions": Table(
            ["month", "region", "revenue"],
            [[dt.date(2026, m, 1), r, m * k * 1000.0] for m in range(1, 7) for k, r in enumerate(regions, 1)],
            source="warehouse",
            query="select month, region, sum(x) revenue from t group by 1, 2",
            id="r",
            title="By region",
        ),
        "hostile": Table(
            [BREAKS, BREAKS, "a.b=c:d", "", "Row"],
            [["=1+1", "\u2028x", 1, None, 3], ["=1+1", "\u2028x", 1, None, 3]],
            source='sh"op\n',
            query="select 1\nref table Evil\n///x",
            id="h",
            title=BREAKS,
        ),
        "twice": Table(["n"], [[1], [1], [2]], source="shop", query="select n from t", id="s", title="CON"),
    }


def awkward() -> Report:
    """Figures, charts that were made from results, joins, equal rows, and names that try to break out."""
    held = results()
    months = [dt.date(2026, m, 1) for m in range(1, 7)]
    stacks = [Series(r, [m * k * 1000.0 for m in range(1, 7)]) for k, r in enumerate(["North", "South", "West"], 1)]
    quarter = Series("Revenue", [17205730, 15100000])
    sections = [
        Section("Revenue this quarter", "", Chart("number", "Revenue", ["This quarter", "Last quarter"], [quarter], unit="₹")),
        Section(
            "Repeat rate", "", Chart("number", "Repeat rate", ["This quarter", "Last quarter"], [Series("Rate", [31.2, 29.9])], unit="%")
        ),
        Section(
            "Revenue rose every week",
            "Because **more** people came.\n\n1. First\n2. Second [link](https://example.com/a)",
            Chart("line", "Revenue rose", WEEKS, [Series("Revenue", list(REVENUE))], unit="₹", table="w"),
        ),
        Section("South leads", "", Chart("stacked", "By region", months, stacks, unit="₹", table="r")),
        Section("Customers", "", None, held["customers"]),
        Section("Orders", "", None, held["orders"]),
        Section(BREAKS, BREAKS, None, held["hostile"]),
        Section("Numbers", "", None, held["twice"]),
    ]
    queries = [Query("shop", held["orders"].query, 200, 0.12, "o"), Query("warehouse", held["regions"].query, 18, 0.1, "r")]
    return Report('Q3: how "the shop" did / 50% up?', sections, "October to December", "Example & Co", WHEN, queries)
