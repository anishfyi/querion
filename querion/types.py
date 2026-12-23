"""The words every part of Querion shares.

A Question comes in through a channel, the analyst works on it, and an Answer
goes back out. Results from sources are Tables. Nothing here does any work.
"""

from __future__ import annotations

import datetime as dt
import decimal
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

ColumnKind = Literal["number", "text", "date", "time", "bool", "other"]


def new_id(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex[:12]


def kind_of(value: Any) -> ColumnKind:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float, decimal.Decimal)):
        return "number"
    if isinstance(value, dt.datetime):
        return "time"
    if isinstance(value, dt.date):
        return "date"
    if isinstance(value, str):
        return "text"
    return "other"


@dataclass
class Table:
    """Rows from one read. `id` is how the analyst and the checks refer to it."""

    columns: list[str]
    rows: list[list[Any]]
    kinds: list[ColumnKind] = field(default_factory=list)
    truncated: bool = False
    source: str = ""
    query: str = ""
    seconds: float = 0.0
    id: str = ""
    title: str = ""

    def __post_init__(self) -> None:
        if not self.kinds:
            self.kinds = [self._kind(i) for i in range(len(self.columns))]

    def _kind(self, index: int) -> ColumnKind:
        for row in self.rows:
            if index < len(row) and row[index] is not None:
                return kind_of(row[index])
        return "other"

    def records(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, row)) for row in self.rows]


@dataclass
class Series:
    name: str
    values: list[float | None]


ChartKind = Literal["bar", "column", "line", "area", "stacked", "pie", "scatter", "number", "waterfall", "heatmap"]


@dataclass
class Chart:
    """One chart, described once and drawn as a picture, a page, a slide or live video.

    For scatter, `x` holds numbers. For heatmap, each series is one row. For number,
    the first value of the first series is the big figure and `note` the line below it.
    """

    kind: ChartKind
    title: str
    x: list[Any]
    series: list[Series]
    unit: str = ""           # "₹", "$", "%" or a word such as "orders"
    note: str = ""           # one line of context, for example the period
    highlight: list[Any] = field(default_factory=list)   # x values to point at
    x_title: str = ""
    y_title: str = ""
    table: str = ""          # id of the Table it came from

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind, "title": self.title, "x": [str(v) if isinstance(v, (dt.date, dt.datetime)) else v for v in self.x],
            "series": [{"name": s.name, "values": s.values} for s in self.series], "unit": self.unit, "note": self.note,
            "highlight": self.highlight, "x_title": self.x_title, "y_title": self.y_title, "table": self.table,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Chart:
        return cls(
            kind=data["kind"], title=data.get("title", ""), x=list(data.get("x") or []),
            series=[Series(s.get("name", ""), list(s.get("values") or [])) for s in data.get("series") or []],
            unit=data.get("unit", ""), note=data.get("note", ""), highlight=list(data.get("highlight") or []),
            x_title=data.get("x_title", ""), y_title=data.get("y_title", ""), table=data.get("table", ""),
        )


@dataclass
class File:
    """A file that Querion made, or that a person sent."""

    name: str
    path: Path
    media_type: str = "application/octet-stream"


@dataclass
class Section:
    heading: str
    text: str = ""
    chart: Chart | None = None
    table: Table | None = None


@dataclass
class Report:
    """What slides, spreadsheets, dashboards and Power BI projects are built from."""

    title: str
    sections: list[Section]
    subtitle: str = ""
    company: str = ""
    as_of: dt.datetime | None = None
    queries: list[Query] = field(default_factory=list)


@dataclass
class Query:
    """One read that Querion ran, kept so that a person can check it."""

    source: str
    text: str
    rows: int = 0
    seconds: float = 0.0
    table: str = ""


@dataclass
class Person:
    """Who asks. `channel` and `id` identify them; the role decides what they may see."""

    channel: str
    id: str
    name: str = ""
    role: str = ""


@dataclass
class Question:
    text: str
    person: Person
    thread: str = ""               # the same thread remembers what was said
    channel: str = ""
    files: list[File] = field(default_factory=list)
    spoken: bool = False           # on a call: short sentences, no tables
    language: str = ""
    id: str = field(default_factory=lambda: new_id("q_"))


EventKind = Literal["status", "text", "query", "table", "chart", "file", "agent", "correction"]


@dataclass
class Event:
    """Progress while an answer is being made.

    status      a short line such as "Reading orders for this week"
    text        a piece of the answer, in order; join them for the text so far
    correction  the text so far was replaced; `text` is the whole new text
    query       a Query has run (`data` is the Query)
    table, chart, file   something ready to show (`data` holds it)
    agent       a helper started or finished (`text` names its job)
    """

    kind: EventKind
    text: str = ""
    data: Any = None


OnEvent = Callable[[Event], Awaitable[None]]


@dataclass
class Answer:
    text: str                                    # Markdown, or plain sentences when spoken
    status: Literal["done", "refused", "unsure", "stopped", "error"] = "done"
    headline: str = ""                           # the first sentence, for notifications
    tables: list[Table] = field(default_factory=list)
    charts: list[Chart] = field(default_factory=list)
    files: list[File] = field(default_factory=list)
    queries: list[Query] = field(default_factory=list)
    next: list[str] = field(default_factory=list)     # good follow-up questions
    notes: list[str] = field(default_factory=list)    # what the checks found
    seconds: float = 0.0
    first_words: float = 0.0
    dollars: float = 0.0
    rounds: int = 0              # requests to the model, helpers included
    id: str = field(default_factory=lambda: new_id("a_"))
