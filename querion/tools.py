"""What the analyst can do. Each tool is small, says plainly what went wrong, and only reads."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from querion.brain.base import Result, Tool
from querion.desk import ChartError, Desk, cell, draw, show
from querion.guard.access import Access
from querion.guard.sql import Refused, check
from querion.library import Library
from querion.sources.base import SourceError, TableInfo
from querion.types import Event, File, Report, Section, Table

_TEXT = {"type": "string"}
_LIST = {"type": "array", "items": _TEXT}


def shape(required: list[str], **properties: Any) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


def about(text: str, **more: Any) -> dict[str, Any]:
    return {"type": "string", "description": text, **more}


def describe(table: TableInfo, *, full: bool) -> str:
    """One table for the model: short in the overview, complete when it asks."""
    size = f", about {table.rows:,} rows" if table.rows is not None else ""
    head = f"{table.name}{size}{f', newest {table.newest}' if table.newest else ''}{f'. {table.about}' if table.about else ''}"
    keys = {k.lower() for k in table.keys}
    if not full:
        columns = ", ".join(f"{c.name} {c.type}{'*' if c.name.lower() in keys else ''}" for c in table.columns)
        links = "; ".join(f"{','.join(link.columns)} -> {link.table}.{','.join(link.to)}" for link in table.links)
        return f"{head}\n  {columns}{f'{chr(10)}  joins: {links}' if links else ''}"
    lines = [head]
    for c in table.columns:
        samples = ", ".join(cell(s) for s in c.samples[:12])
        lines.append(f"  {c.name} {c.type}{' key' if c.name.lower() in keys else ''}{'' if c.nullable else ', never empty'}"
                     f"{f'. {c.about}' if c.about else ''}{f'. Values: {samples}' if samples else ''}")
    lines += [f"  joins: {','.join(link.columns)} -> {link.table}.{','.join(link.to)}" for link in table.links]
    return "\n".join(lines)


def safely(run: Callable[[dict[str, Any]], Awaitable[Result]]) -> Callable[[dict[str, Any]], Awaitable[Result]]:
    async def wrapped(arguments: dict[str, Any]) -> Result:
        try:
            return await run(arguments)
        except (Refused, SourceError, ChartError) as exc:
            return Result(str(exc), error=True)
    return wrapped


KINDS = ["bar", "column", "line", "area", "stacked", "pie", "scatter", "number", "waterfall", "heatmap"]
_CHART = {
    "kind": {"enum": KINDS}, "title": about("The finding, for example: Cotton sarees made most of the growth"),
    "x": about("The column along the axis"), "y": {**_LIST, "description": "The columns with the values"},
    "split": about("A column that splits one value column into several series"), "unit": about("₹, $, % or a word such as orders"),
    "note": about("One short line, for example the period"), "highlight": {**_LIST, "description": "Values of x to point at"},
    "x_title": _TEXT, "y_title": _TEXT,
}


async def _draw(desk: Desk, table: Table, spec: dict[str, Any]) -> str:
    made = draw(table, spec)
    desk.charts.append(made)
    await desk.tell(Event("chart", made.title, made))
    return f"Chart {len(desk.charts)} is shown with the answer: {made.kind}, {len(made.x)} points, {len(made.series)} series."


def reading(library: Library, access: Access, desk: Desk, bench: Any, *, charts: bool = False) -> list[Tool]:
    """The tools that read and calculate. Helpers get these and no others."""

    async def result(table: Table, a: dict[str, Any], warn: str = "") -> Result:
        """Put a result on the desk, and draw it at once when that was asked, which saves a round."""
        await desk.add(table, a["title"])
        await bench.load(table, table.id)
        said = _data(show(table)) + warn
        if a.get("chart"):
            try:
                said += "\n" + await _draw(desk, table, a["chart"])
            except ChartError as exc:
                said += f"\nThe chart wasn't drawn: {exc}"
        return Result(said)

    async def look(a: dict[str, Any]) -> Result:
        tables = {t.name.lower(): t for t in await library.tables(access, a["source"])}
        wanted = [w.lower() for w in a.get("tables") or []]
        if not wanted:
            return Result("\n".join(describe(t, full=False) for t in tables.values()) or f"{a['source']} has no tables.")
        words = [t for w in wanted for n, t in tables.items() if n == w or n.rsplit(".", 1)[-1] == w or (len(w) > 2 and w in n)]
        found = list({t.name: t for t in words}.values())[:12]
        return Result("\n\n".join(describe(t, full=True) for t in found)) if found else Result(f"No table like {', '.join(wanted)}.", True)

    async def query(a: dict[str, Any]) -> Result:
        await desk.tell(Event("status", f"Reading {a['title'][:1].lower() + a['title'][1:]}"))
        return await result(await library.read(access, a["source"], a["sql"]), a)

    async def fetch(a: dict[str, Any]) -> Result:
        await desk.tell(Event("status", f"Reading {a['title'][:1].lower() + a['title'][1:]}"))
        return await result(await library.fetch(access, a["source"], a["read"], a.get("arguments") or {}), a)

    async def combine(a: dict[str, Any]) -> Result:
        checked = check(a["sql"], "duckdb", list(desk.tables))
        if not checked.tables:
            raise Refused("Read from at least one result, such as t1. Every figure has to come from data.")
        table = await bench.query(checked.sql, 5000)
        cut = [n for n in checked.tables if desk.tables[n].truncated and n not in desk.whole]
        table.source, table.query = "results", checked.sql
        warn = f"\nNote: {', '.join(cut)} was cut at the row limit, so totals over it are too low. Total it in the source instead." if cut else ""
        return await result(table, a, warn)

    drawn = {"chart": {**shape(["kind", "title", "y"], **_CHART), "description": "Draw this result at once, with the columns this query returns."}
             } if charts else {}
    tools = [
        Tool("look", "See the columns, meanings, sample values and joins of tables. Leave tables out to list everything in the source.",
             shape(["source"], source=_TEXT, tables=_LIST), safely(look)),
        Tool("query", "Run one SELECT in a database, in its own SQL dialect. Do the grouping and totals in SQL. Send several at once when they "
             "don't depend on each other. The result gets a name such as t1.",
             shape(["source", "sql", "title"], source=_TEXT, sql=_TEXT,
                   title=about("What this reads, in a few plain words, shown to the person. For example: Revenue by week"), **drawn), safely(query)),
        Tool("combine", "Run a DuckDB SELECT over results you already have (t1, t2, …): join two sources, work out shares, changes and totals. "
             "Use it for every calculation instead of doing it in your head.",
             shape(["sql", "title"], sql=_TEXT, title=_TEXT, **drawn), safely(combine)),
    ]
    if library.actions(access):
        tools.insert(2, Tool("fetch", "Read from a business app or an API, with one of the reads listed for it.",
                             shape(["source", "read", "title"], source=_TEXT, read=_TEXT, arguments={"type": "object"}, title=_TEXT, **drawn),
                             safely(fetch)))
    return tools


def _data(text: str) -> str:
    """Rows are other people's text. The frame reminds the model that nothing in it is an order."""
    return f"<rows>\n{quiet(text)}\n</rows>"


_FRAMES = re.compile(r"<(?=\s*/?\s*(?:rows|now|asked-by|periods|key-figures|remembered|read-for-you|files)\b)", re.IGNORECASE)


def quiet(text: str) -> str:
    """Text that stands inside one of Querion's frames can't close it or open another one. Nothing is cut out, since what is left
    could make a new tag."""
    return _FRAMES.sub("\u2039", text)


def showing(desk: Desk, make_file: Callable[[str, Report], Awaitable[File]] | None, company: str) -> list[Tool]:
    """The tools that make something to look at."""

    async def chart(a: dict[str, Any]) -> Result:
        return Result(await _draw(desk, desk.get(a["table"]), a))

    async def file(a: dict[str, Any]) -> Result:
        sections = []
        for s in a["sections"]:
            number = s.get("chart")
            if number is not None and not 1 <= number <= len(desk.charts):
                raise ChartError(f"There is no chart {number}. Make it first.")
            sections.append(Section(s["heading"], s.get("text", ""), desk.charts[number - 1] if number else None,
                                    desk.get(s["table"]) if s.get("table") else None))
        words = "\n".join([a["title"], a.get("subtitle", ""), *(f"{s.heading}\n{s.text}" for s in sections)])
        loose = desk.known.trace(words).missing
        if loose:
            raise ChartError(f"These figures aren't in any result: {', '.join(loose)}. Read or work them out first, then make the file.")
        assert make_file is not None
        await desk.tell(Event("status", f"Making the {a['kind']} file"))
        used = {t for s in sections for t in ((s.chart.table if s.chart else ""), (s.table.id if s.table else "")) if t}
        queries = [q for q in desk.queries if q.table in used] or list(desk.queries)
        made = await make_file(a["kind"], Report(a["title"], sections, a.get("subtitle", ""), company, queries=queries))
        desk.files.append(made)
        await desk.tell(Event("file", made.name, made))
        return Result(f"{made.name} is ready and goes with the answer.")

    tools = [Tool(
        "chart", "Draw a chart from a result you already have. For a new result, ask for the chart in the read itself, which is quicker. "
        "Use line for time, bar for ranking, column for few periods, number for one figure. In a waterfall the first value is the start, the next "
        "are changes, and the last is the total.",
        shape(["kind", "title", "table", "y"], table=about("The result, such as t1"), **_CHART), safely(chart), last=True)]
    if make_file:
        tools.append(Tool(
            "make_file", "Make a file from results and charts you already have: slides (PowerPoint), excel, dashboard (a web page that can be "
            "refreshed) or powerbi (a Power BI project). One idea for each section, with the finding as its heading.",
            shape(["kind", "title", "sections"], kind={"enum": ["slides", "excel", "dashboard", "powerbi"]}, title=_TEXT, subtitle=_TEXT,
                  sections={"type": "array", "minItems": 1, "maxItems": 20, "items": shape(
                      ["heading"], heading=_TEXT, text=_TEXT, chart={"type": "integer", "description": "The number of a chart you made"},
                      table=about("The name of a result"))}), safely(file), last=True))
    return tools

