"""A company to try the web app with: a real SQLite database behind the real guard, and scripted answers.

FakeQuerion gives the words, so no model is needed. The library, the roles and every
query that a dashboard runs again are the real ones.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import sqlite3
from pathlib import Path
from typing import Any

from querion.app import Querion
from querion.config import Config, Role, SourceSettings
from querion.library import Library
from querion.mind.meaning import Meaning, Metric, Term
from querion.sources.base import Check, ColumnInfo, Source, TableInfo
from querion.testing import REVENUE, WEEKS, FakeQuerion, sample_answer
from querion.types import Answer, Chart, Event, File, OnEvent, Query, Question, Series, Table

BY_WEEK = "SELECT week, SUM(total) AS revenue FROM orders GROUP BY week ORDER BY week"
BY_PRODUCT = "SELECT product, SUM(total) AS revenue, COUNT(*) AS orders FROM orders GROUP BY product ORDER BY revenue DESC"
SALARIES = "SELECT name, salary FROM salaries ORDER BY salary DESC"
PRODUCTS = ["Indigo throw", "Block-print quilt", "Linen napkin set", "Kantha cushion", "Handloom runner"]
SHARES = [0.31, 0.27, 0.18, 0.14, 0.10]


class Shop(Source):
    kind, dialect = "sqlite", "sqlite"

    def __init__(self, name: str = "shop", settings: dict[str, Any] | None = None) -> None:
        super().__init__(name, settings or {"about": "Orders of the web shop"})
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.executescript("CREATE TABLE orders (week TEXT, product TEXT, total REAL); CREATE TABLE salaries (name TEXT, salary INTEGER);")
        for week, total in zip(WEEKS, REVENUE):
            for product, share in zip(PRODUCTS, SHARES):
                self.db.execute("INSERT INTO orders VALUES (?, ?, ?)", (week.isoformat(), product, round(total * share, 2)))
        self.db.executemany("INSERT INTO salaries VALUES (?, ?)", [("Asha", 90000), ("Vikram", 70000)])
        self.ran: list[str] = []

    async def check(self) -> Check:
        return Check(True, "SQLite 3, 2 tables", can_write=True)

    async def tables(self) -> list[TableInfo]:
        return [TableInfo("orders", [ColumnInfo("week", "date"), ColumnInfo("product", "text"), ColumnInfo("total", "real")]),
                TableInfo("salaries", [ColumnInfo("name", "text"), ColumnInfo("salary", "integer")])]

    async def query(self, sql: str, *, limit: int, timeout: float) -> Table:
        self.ran.append(sql)
        found = self.db.execute(sql)
        names = [c[0] for c in found.description]
        rows = [[dt.date.fromisoformat(v) if n == "week" else round(v, 2) if isinstance(v, float) else v for n, v in zip(names, row)]
                for row in found.fetchmany(limit)]
        return Table(names, rows)


def meaning(home: Path) -> Meaning:
    """The real file of meanings, with one metric that only the owner may know of."""
    known = Meaning(home / "meaning.yaml")
    known.metrics = [
        Metric("Revenue", "Delivered orders, without tax and refunds", "shop", "SELECT SUM(total) FROM orders", "₹", synonyms=["sales", "turnover"],
               good="up", confirmed=True),
        Metric("Best week", "The largest week so far", "shop", "SELECT MAX(revenue) FROM (SELECT SUM(total) AS revenue FROM orders GROUP BY week)", "₹"),
        Metric("Payroll", "What the staff costs in a month", "shop", "SELECT SUM(salary) FROM salaries", "₹", good="down"),
    ]
    known.terms = [Term("wholesale", "Orders from customers with a trade account")]
    return known


def config(home: Path, **web: Any) -> Config:
    return Config(
        company="Example Textiles", currency="INR", timezone="Asia/Kolkata", home=home, web=web,
        sources=[SourceSettings("shop", "sqlite", {"about": "Orders of the web shop"})],
        roles={"owner": Role("owner", manage=True), "sales": Role("sales", tables=["shop.orders"])},
    )


class Stand(FakeQuerion):
    """Chooses its answer by a word in the question, so that each kind can be seen."""

    file_options = Querion.file_options

    def __init__(self, settings: Config, delay: float = 0.0, files: Path | None = None) -> None:
        super().__init__(settings, delay=delay)
        self.library = Library(settings, [Shop()])
        self.meaning = meaning(settings.home)
        self.halt = asyncio.Event()
        self.answer_with: Answer | None = None          # whatever is asked
        self.files = files

    async def ask(self, question: Question, on_event: OnEvent | None = None) -> Answer:
        self.halt.clear()
        words = question.text.lower()
        if self.answer_with:
            return self.answer_with
        for key, make in (("product", products), ("business", business), ("salar", salaries), ("delete", refused), ("odd", odd), ("break", broken)):
            if key in words:
                self.answer = make(self)
                break
        else:
            self.answer = sample_answer()
        if "break" in words:
            raise RuntimeError("postgresql://owner:hunter2@db/prod is down")
        if on_event and "business" in words:
            await self._team(on_event)
        self.asked.append(question)
        events = [Event("status", "Reading orders by week")]
        events += [Event("query", q.table and "Revenue by week" or "", q) for q in self.answer.queries]
        said = self.answer.text.split(" ")
        events += [Event("text", " ".join(said[i:i + 4]) + " ") for i in range(0, len(said), 4)]
        events += [Event("chart", data=c) for c in self.answer.charts]
        for event in events:
            await asyncio.sleep(self.delay)
            if self.halt.is_set():
                return Answer("Stopped.", "stopped")
            if on_event:
                await on_event(event)
        while "wait" in words and not self.halt.is_set():
            await asyncio.sleep(0.02)
        return Answer("Stopped.", "stopped") if self.halt.is_set() else self.answer

    async def stop(self, thread: str) -> bool:
        self.halt.set()
        return await super().stop(thread)

    async def _team(self, on_event: OnEvent) -> None:
        jobs = {"Sales": "Compare revenue of last week with the weeks before", "Customers": "New and returning customers last week",
                "Returns": "Returned orders and their reasons", "Stock": "Products that will run out this month"}
        await on_event(Event("status", "4 helpers are at work"))
        for name, job in jobs.items():
            await on_event(Event("agent", name, {"state": "started", "job": job}))
        for name in ("Customers", "Sales", "Stock", "Returns"):
            await asyncio.sleep(self.delay * 6)
            await on_event(Event("agent", name, {"state": "done"}))


def _table(sql: str, id: str, title: str, columns: list[str], rows: list[list[Any]]) -> tuple[Table, Query]:
    return Table(columns, rows, source="shop", query=sql, id=id, title=title, seconds=0.031), Query("shop", sql, len(rows), 0.031, id)


def products(stand: Stand) -> Answer:
    total = sum(REVENUE)
    table, query = _table(BY_PRODUCT, "t2", "Products by revenue", ["product", "revenue", "orders"],
                          [[p, round(total * s, 2), 8] for p, s in zip(PRODUCTS, SHARES)])
    chart = Chart("bar", "Products by revenue", PRODUCTS, [Series("revenue", [r[1] for r in table.rows])], unit="₹", note="26 Oct to 20 Dec 2026", table="t2")
    return Answer("**Indigo throw** leads with ₹373,776.30, which is 31% of revenue.\n\n- Block-print quilt follows with ₹325,547.10\n"
                  "- The five products together made ₹1,205,730", tables=[table], charts=[chart], queries=[query], next=["Split it by week"], seconds=1.4)


def business(stand: Stand) -> Answer:
    names = ["2026-07-01", "2026-08-01", "2026-09-01", "2026-10-01", "2026-11-01", "2026-12-01"]
    online, shop = [412000, 398000, 455000, 501000, 587000, 611000], [220000, 231000, 224000, 262000, 249000, 271000]
    months = [dt.date.fromisoformat(n) for n in names]
    table, query = _table("SELECT month, online, store FROM revenue_by_month ORDER BY month", "t3", "Revenue by month", ["month", "online", "store"],
                          [[m, a, b] for m, a, b in zip(months, online, shop)])
    charts = [Chart("line", "Revenue by channel", months, [Series("Online", online), Series("Store", shop)], unit="₹", note="July to December 2026", table="t3"),
              Chart("waterfall", "What changed since November", ["November", "New customers", "Returning", "Refunds", "December"],
                    [Series("Change", [836000, 61000, 22000, -37000, 882000])], unit="₹", note="1 to 22 December, compared with the same days"),
              Chart("heatmap", "Orders by day and hour", [f"{h}:00" for h in range(9, 21, 2)],
                    [Series(d, [(i * 7 + k * 5) % 23 + 4 for i in range(6)]) for k, d in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat"))], unit="orders")]
    text = ("December is your best month so far: **₹882,000** by the 22nd, up 5.5% on November.\n\n### What drives it\n\n"
            "1. New customers added ₹61,000, mostly online\n2. Refunds grew to ₹37,000, and `Kantha cushion` is half of them\n\n"
            "| Channel | December | Change |\n| --- | ---: | ---: |\n| Online | ₹611,000 | +4.1% |\n| Store | ₹271,000 | +8.8% |\n\n"
            "Stock of the **Indigo throw** lasts about 16 days at this pace.")
    return Answer(text, headline="December is your best month so far.", tables=[table], charts=charts, queries=[query],
                  next=["Why did refunds grow?", "Which products run out first?", "Send me this every Monday at 9"], notes=["Every figure was found in a result."], seconds=11.8)


def salaries(stand: Stand) -> Answer:
    table, query = _table(SALARIES, "t4", "Salaries", ["name", "salary"], [["Asha", 90000], ["Vikram", 70000]])
    return Answer("Asha earns the most, with ₹90,000.", tables=[table], queries=[query], seconds=0.4)


def refused(stand: Stand) -> Answer:
    return Answer("I can only read your data, so I can't delete customers. I can list the test customers for you.", "refused", next=["List the test customers"])


NASTY = '<img src=x onerror="document.title=\'owned\'"><script>document.title="owned"</script>'


def odd(stand: Stand) -> Answer:
    """Data that tries to become part of the page."""
    table, query = _table("SELECT 1 -- " + NASTY, "t5", NASTY, ["name", NASTY], [[NASTY, 12345], ["=HYPERLINK(\"http://evil\")", 7]])
    chart = Chart("bar", NASTY, [NASTY, "b"], [Series(NASTY, [12345, 7])], note=NASTY, table="t5")
    return Answer(f"Look: {NASTY} and [a link](javascript:alert(1)) and ![p](https://evil.example/p.png) with 12,345.",
                  tables=[table], charts=[chart], queries=[query], next=[NASTY], notes=[NASTY], files=_note(stand))


def _note(stand: Stand) -> list[File]:
    if not stand.files:
        return []
    path = stand.files / "made.txt"
    path.write_text("made")
    return [File('../../<b>"made".txt', path, "text/plain")]


def broken(stand: Stand) -> Answer:
    return Answer("never seen")
