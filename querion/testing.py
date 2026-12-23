"""A stand-in for Querion, so that channels and outputs can be tried without data or a model."""

from __future__ import annotations

import asyncio
import datetime as dt

from querion.config import Config
from querion.types import Answer, Chart, Event, OnEvent, Query, Question, Report, Section, Series, Table

WEEKS = [dt.date(2026, 10, 26) + dt.timedelta(weeks=i) for i in range(8)]
REVENUE = [138370, 182550, 117030, 163170, 117060, 160390, 164240, 162920]


def sample_table() -> Table:
    return Table(["week", "revenue"], [[w, v] for w, v in zip(WEEKS, REVENUE)], source="shop", id="t1",
                 query="SELECT week, SUM(total) AS revenue FROM orders GROUP BY week ORDER BY week", seconds=0.04)


def sample_chart() -> Chart:
    return Chart("column", "Delivered revenue by week", WEEKS, [Series("Revenue", list(REVENUE))], unit="₹", note="26 Oct to 20 Dec 2026", table="t1")


def sample_report() -> Report:
    query = Query("shop", sample_table().query, rows=8, seconds=0.04, table="t1")
    return Report("Weekly revenue", [Section("Revenue is steady", "Delivered revenue was ₹1,205,730 over 8 weeks.", sample_chart(), sample_table())],
                  subtitle="26 October to 20 December 2026", company="Example Textiles", as_of=dt.datetime(2026, 12, 23, 9, 0), queries=[query])


def sample_answer() -> Answer:
    table = sample_table()
    return Answer(
        "Delivered revenue over the last 8 full weeks was **₹1,205,730**, about ₹150,716 a week.\n\nThe best week was 2 November.",
        headline="Delivered revenue over the last 8 full weeks was ₹1,205,730, about ₹150,716 a week.",
        tables=[table], charts=[sample_chart()], queries=[Query("shop", table.query, rows=8, seconds=0.04, table="t1")],
        next=["Why was 9 November low?", "Split it by product", "Make this a slide"], seconds=2.1, first_words=0.6,
    )


class FakeQuerion:
    """Takes the same calls as querion.app.Querion."""

    def __init__(self, config: Config | None = None, answer: Answer | None = None, delay: float = 0.0) -> None:
        self.config = config or Config(company="Example Textiles")
        self.answer = answer or sample_answer()
        self.delay = delay
        self.asked: list[Question] = []
        self.stopped: list[str] = []
        self.forgotten: list[str] = []

    async def ask(self, question: Question, on_event: OnEvent | None = None) -> Answer:
        self.asked.append(question)
        events = [Event("status", "Reading orders by week"), Event("query", data=self.answer.queries[0] if self.answer.queries else None)]
        words = self.answer.text.split(" ")
        events += [Event("text", " ".join(words[i:i + 4]) + " ") for i in range(0, len(words), 4)]
        events += [Event("chart", data=c) for c in self.answer.charts]
        for event in events:
            await asyncio.sleep(self.delay)
            if on_event:
                await on_event(event)
        return self.answer

    async def stop(self, thread: str) -> bool:
        self.stopped.append(thread)
        return True

    async def forget(self, thread: str) -> None:
        self.forgotten.append(thread)

    async def close(self) -> None: ...
