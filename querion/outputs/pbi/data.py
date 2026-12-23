"""Rows and charts as tables of the model.

A chart is bound to the table that it was made from when that table holds exactly its numbers.
Otherwise it gets a small table of its own, so every number in the report is one that Querion read.
"""

from __future__ import annotations

import base64
import datetime as dt
import decimal
import json
import math
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from querion.outputs import figures as fig
from querion.outputs import office, prose, shape
from querion.outputs.dashboard import label
from querion.outputs.pbi import text
from querion.outputs.pbi.model import Column, Measure, Model, ModelTable
from querion.outputs.pbi.source import Connection
from querion.types import Chart, Series, Table

M_TYPES = {"string": "type text", "int64": "Int64.Type", "double": "type number", "boolean": "type logical", "dateTime": "type datetime"}
ROWS = 100_000  # rows that a file carries for one table
ROW = "Row"


@dataclass
class Bound:
    """Where a visual finds its numbers."""

    table: ModelTable
    x: str
    measures: list[Measure]
    split: str = ""  # the column whose values are the series
    names: list[str] = field(default_factory=list)  # the series, in order
    labels: list[str] = field(default_factory=list)  # the values of x as text; empty for dates
    sort: tuple[str, bool] = ("x", True)  # by "x" or "value", and whether it goes up


def typed(values: Sequence[Any], name: str = "") -> tuple[str, list[Any], bool]:
    """The type of a column, its values in that type, and whether it holds days."""
    known = [v for v in values if v is not None]
    if known and all(isinstance(v, bool) for v in known):
        return "boolean", list(values), False
    if known and all(isinstance(v, dt.date) for v in known):
        times = [fig.as_time(v) for v in values]
        return "dateTime", times, all(t.time() == dt.time() for t in times if t)
    if known and all(isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool) for v in known):
        numbers = [fig.clean(v) for v in known]
        whole = all(n is not None and n.is_integer() for n in numbers)
        most = max((abs(n) for n in numbers if n is not None), default=0)
        if whole and most >= 1e15 and fig.is_name(name):
            return "string", [None if v is None else str(int(v)) for v in values], False  # a screen shows 15 digits right
        if whole and most < 2**53:
            return "int64", [None if v is None else int(v) for v in values], False
        return "double", [fig.clean(v) for v in values], False
    return "string", [None if v is None else _words(v) for v in values], False


def _words(value: Any) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"{len(bytes(value))} bytes"
    if isinstance(value, (dict, list, tuple)):
        return prose.clean(json.dumps(value, ensure_ascii=False, default=str))
    return prose.clean(str(value))


def form_of(unit: str, values: Sequence[float | None], numbers: str = "") -> dict[str, str]:
    """The format of a measure. Lakh and crore need one that is worked out for each value."""
    before, after, _ = fig.split_unit(text.line(unit))
    before, after = (part.translate(str.maketrans({'"': "", "'": "\u2019", "\\": "", ";": ","})) for part in (before, after))
    places = office.places(values)
    places = 2 if places == 1 and before else places  # ₹48,210.50
    digits = "#,0" + (f".{'0' * places}" if places else "")
    head, tail = f'"{before}"' if before else "", f'"{after}"' if after else ""
    form = f"{head}{digits}{tail}"
    if head:
        form += f';"{fig.MINUS}{before}"{digits}{tail}'
    if numbers != "indian" or max((abs(v) for v in values if v is not None), default=0) < 1e5:
        return {"form": form}

    def words(by: str, digits: str, name: str) -> str:
        made = f'FORMAT(ABS(v) / {by}, "{digits}")'
        return f'''"'" & IF(v < 0, "{fig.MINUS}") & {text.dax_text(before)} & {made} & {text.dax_text(f" {name}{after}")} & "'"'''

    crore, lakh = words("10000000", "#,0.00", "crore"), words("100000", "0.0#", "lakh")
    small = text.dax_text(form)
    return {
        "form": form,
        "dynamic": f"VAR v = SELECTEDMEASURE() RETURN SWITCH(TRUE(), ABS(v) >= 10000000, {crore}, ABS(v) >= 100000, {lakh}, {small})",
    }


def columns_of(table: Table, live: bool = False) -> list[Column]:
    """The columns with names that read well.

    A column that Power BI reads again is a whole number only when it is an id. Money that is
    whole today may have paise tomorrow, and Int64 would round them away without a word.
    """
    taken: set[str] = {ROW.casefold()}
    out = []
    for i, raw in enumerate(table.columns):
        values = [row[i] if i < len(row) else None for row in table.rows[:ROWS]]
        type, cells, day = typed(values, raw)
        form = ""
        if type == "int64":
            form = "0" if fig.is_name(raw) else "#,0"
        elif type == "double":
            places = office.places([v for v in cells if v is not None])
            form = "#,0" + (f".{'0' * places}" if places else "")
        elif type == "dateTime":
            form = "d mmm yyyy" if day else "d mmm yyyy, hh:nn"
        if live and type == "int64" and not fig.is_name(raw):
            type = "double"
        plain = text.line(label(str(raw)).replace("[", "(").replace("]", ")"), 100)
        out.append(Column(text.unique(plain or f"Column {i + 1}", taken, 100), type, form, values=cells, day=day))
    return out


def rows_in_file(columns: Sequence[Column]) -> list[str]:
    """The rows as Power BI's own "Enter data" keeps them, so people can still edit them there."""
    size = max((len(c.values) for c in columns), default=0)
    rows = [[_cell(c.values[i], c) for c in columns] for i in range(size)]
    squeeze = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = squeeze.compress(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()) + squeeze.flush()
    fields = ", ".join(f"{text.m_name(c.name)} = _t" for c in columns)
    held = f'Binary.FromText("{base64.b64encode(packed).decode()}", BinaryEncoding.Base64)'
    data = f"Json.Document(Binary.Decompress({held}, Compression.Deflate))"
    return [
        f"Source = Table.FromRows({data}, let _t = ((type nullable text) meta [Serialized.Text = true]) in type table [{fields}])",
        f'Typed = Table.TransformColumnTypes(Source, {_types(columns)}, "en-US")',
    ]


def _types(columns: Sequence[Column]) -> str:
    pairs = (f"{{{text.m(c.name)}, {'type date' if c.day else M_TYPES[c.type]}}}" for c in columns)
    return "{" + ", ".join(pairs) + "}"


def _cell(value: Any, column: Column) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dt.datetime):
        return value.date().isoformat() if column.day else value.isoformat(timespec="seconds")
    if isinstance(value, float):
        return repr(value) if math.isfinite(value) else None
    return str(value)


def add_table(model: Model, table: Table, name: str, connect: Mapping[str, Connection]) -> ModelTable:
    """A result as it is, read again from its source when Power BI can, else with its rows in the file."""
    where = connect.get(table.source)
    live = bool(where and table.query.strip())
    columns = columns_of(table, live)
    story = [f"Read from {table.source}." if table.source else ""]
    if live and where:
        story.append("Power BI runs the query again on every refresh.")
        model.parameters |= where.parameters(table.source)
        # by place and not by name: Snowflake says WEEK where Querion says week
        named = ", ".join(text.m(c.name) for c in columns)
        m = [
            f"Source = {where.reads(table.source, table.query)}",
            f"Named = Table.RenameColumns(Source, List.Zip({{Table.ColumnNames(Source), {{{named}}}}}))",
            f"Typed = Table.TransformColumnTypes(Named, {_types(columns)})",
        ]
    else:
        m = rows_in_file(columns)
        if len(table.rows) > ROWS:
            story.append(f"The file holds the first {fig.full(ROWS)} of {fig.full(len(table.rows))} rows.")
    if table.truncated and not live:
        story.append("There were more rows than Querion read.")
    if table.query.strip():
        story.append(f"The query:\n{table.query.strip()[:4000]}")
    if needs_rows(table, columns):
        columns.append(Column(ROW, type="int64", form="0", values=list(range(1, len(table.rows[:ROWS]) + 1))))
        m.append(f"Counted = Table.AddIndexColumn(Typed, {text.m(ROW)}, 1, 1, Int64.Type)")
    made = ModelTable(model.table_name(name), columns, m, "\n".join(s for s in story if s), live=live)
    return model.add(made)


def adds(column: Column) -> bool:
    return column.type in ("int64", "double") and fig.sums(column.name) and column.name != ROW


def needs_rows(table: Table, columns: Sequence[Column]) -> bool:
    """Power BI shows equal rows as one. A row number keeps them apart, and keeps an order of its own."""
    fixed = [c.values for c in columns if not adds(c)]
    rows = list(zip(*fixed)) if fixed else []
    seen = {tuple(v.casefold() if isinstance(v, str) else v for v in row) for row in rows}
    return len(seen) < len(table.rows[:ROWS]) or (len(table.rows) > 1 and order_of(columns) is None)


def order_of(columns: Sequence[Column]) -> tuple[Column, bool] | None:
    """The column that the rows are sorted by, and whether it goes up."""
    for column in columns:
        values = [v.casefold() if isinstance(v, str) else v for v in column.values]
        if len(values) > 1 and None not in values and len(set(values)) > 1:
            pairs = list(zip(values, values[1:]))
            if all(a >= b for a, b in pairs):
                return column, False
            if all(a <= b for a, b in pairs):
                return column, True
    return None


# ---- charts


@dataclass
class Fit:
    """The columns of a result that hold a chart's points."""

    x: str
    values: list[str]
    split: str
    sort: tuple[str, bool]


def fit(chart: Chart, columns: Sequence[Column]) -> Fit | None:
    """Does this result hold exactly the points of the chart, in an order that Power BI can keep?"""
    points = [_same(x) for x in chart.x]
    if not points or len(set(points)) != len(points) or len({type(p) for p in points}) > 1:
        return None
    numeric = [c for c in columns if c.type in ("int64", "double")]
    for x in columns:
        mine = list(map(_same, x.values))
        if set(mine) != set(points):
            continue
        if len(mine) == len(points):  # one column for each series
            found = [_match(one, points, mine, [c for c in numeric if c is not x]) for one in chart.series]
            if all(found) and len(set(found)) == len(found) and (sort := _order(chart, points)):
                return Fit(x.name, found, "", sort)
        for split in (c for c in columns if c.type == "string" and c is not x):
            if len(chart.series) < 2 or set(split.values) != {s.name for s in chart.series}:
                continue
            for value in (c for c in numeric if c is not x):
                cells = {(a, b): v for a, b, v in zip(mine, split.values, value.values)}
                want = {(p, s.name): v for s in chart.series for p, v in zip(points, s.values) if v is not None}
                same = len(cells) == len(mine) and set(want) == set(cells) and all(_close(cells[k], v) for k, v in want.items())
                if same and (sort := _order(chart, points)):
                    return Fit(x.name, [value.name], split.name, sort)
    return None


def _match(one: Series, points: list[Any], mine: list[Any], columns: Sequence[Column]) -> str:
    want = dict(zip(points, one.values))
    fits = [c.name for c in columns if all(_close(v, want[p]) for p, v in zip(mine, c.values))]
    named = [name for name in fits if name.casefold() == text.line(label(one.name)).casefold()]
    return (named or fits or [""])[0]


def _order(chart: Chart, points: list[Any]) -> tuple[str, bool] | None:
    """How Power BI has to sort to show the points as the chart does. None when no sort does it."""

    def steady(values: list[Any]) -> bool | None:
        pairs = list(zip(values, values[1:]))
        return True if all(a < b for a, b in pairs) else False if all(a > b for a, b in pairs) else None

    names = steady([p.casefold() if isinstance(p, str) else p for p in points])
    if names is not None:
        return "x", names
    values = chart.series[0].values
    size = steady(list(values)) if len(chart.series) == 1 and None not in values else None
    return None if size is None else ("value", size)


def bind(model: Model, chart: Chart, held: ModelTable, found: Fit, numbers: str) -> Bound:
    """The chart on the table that it came from."""
    x, measures = held.column(found.x), []
    looks = form_of(chart.unit, [v for s in chart.series for v in s.values], numbers)
    for name, one in zip(found.values, chart.series):
        total = shape.adds_up(chart.unit) and fig.sums(name)
        made = model.measure(name if found.split or not one.name else one.name, held, name, total=total, **looks)
        if chart.unit or not made.form:  # a metric may know its unit when the chart doesn't say it
            made.form, made.dynamic = looks["form"], looks.get("dynamic", "")
        measures.append(made)
    names = sorted({v for v in held.column(found.split).values}, key=str.casefold) if found.split else [s.name for s in chart.series]
    labels = [] if x.type == "dateTime" else [str(v) for v in x.values]
    return Bound(held, x.name, measures, found.split, names, labels, found.sort)


def _same(value: Any) -> Any:
    """Dates and texts in one shape, so that a chart and its table can be compared."""
    if isinstance(value, bool) or value is None:
        return value
    moment = fig.as_time(value)
    if moment:
        return moment
    return float(value) if isinstance(value, (int, float, decimal.Decimal)) else str(value)


def _close(a: Any, b: Any) -> bool:
    first, second = fig.clean(a), fig.clean(b)
    return first is second if first is None or second is None else math.isclose(first, second, rel_tol=1e-9, abs_tol=1e-9)


def add_chart(model: Model, chart: Chart, name: str, numbers: str) -> Bound:
    """A table with the chart's own numbers: a row for each point of each series."""
    series = chart.series
    times = fig.times(chart.x)
    if times and len(set(times)) < len(times):
        times = None
    split = len(series) > 1
    x_name = text.line(chart.x_title, 60) or (rhythm(times) if times else "Name")
    before, after, unit = fig.split_unit(chart.unit)
    plain = unit.capitalize() or ("Amount" if before else "Share" if after == "%" and split else "Value")
    value_name = text.line(chart.y_title or ("" if split else series[0].name), 60) or plain
    taken = {ROW.casefold(), "order", "series order"}
    x_name, split_name = text.unique(x_name, taken), text.unique("Series", taken)
    value_name = text.unique(value_name, taken)
    seen: set[str] = set()
    labels = (
        []
        if times
        else [
            text.unique(text.line(fig.long_label(x, chart.x) if x not in (None, "") else "No name", 200) or "No name", seen)
            for x in chart.x
        ]
    )
    seen = set()
    names = [text.unique(text.line(s.name) or f"Series {i + 1}", seen) for i, s in enumerate(series)] if split else [series[0].name]
    points = [(i, k) for k in range(len(series)) for i in range(len(chart.x)) if series[k].values[i] is not None or not split]
    columns = []
    if times:
        day = all(t.time() == dt.time() for t in times)
        columns.append(Column(x_name, type="dateTime", form=_date_form(times), values=[times[i] for i, _ in points], day=day))
    else:
        columns.append(Column(x_name, sort_by="Order", values=[labels[i] for i, _ in points]))
        columns.append(Column("Order", type="int64", hidden=True, values=[i + 1 for i, _ in points]))
    if split:
        columns.append(Column(split_name, sort_by="Series order", values=[names[k] for _, k in points]))
        columns.append(Column("Series order", type="int64", hidden=True, values=[k + 1 for _, k in points]))
    values = [series[k].values[i] for i, k in points]
    looks = form_of(chart.unit, values, numbers)
    columns.append(Column(value_name, type="double", form=looks["form"], values=values))
    held = ModelTable(model.table_name(name), columns, rows_in_file(columns), "The numbers of one chart, as Querion read them.")
    model.add(held)
    words = value_name if split or not series[0].name else series[0].name
    total = shape.adds_up(chart.unit) and fig.sums(words)
    measure = model.measure(words, held, value_name, total=total, **looks)
    return Bound(held, x_name, [measure], split_name if split else "", names, labels)


def add_figure(model: Model, chart: Chart, name: str, numbers: str) -> Measure:
    """One big number. What it is compared with stays in the table beside it."""
    values = chart.series[0].values
    at = next((i for i, v in enumerate(values) if v is not None), 0)
    seen: set[str] = set()
    labels = [text.unique(text.line(fig.long_label(x, chart.x)) if x not in (None, "") else name, seen) for x in chart.x]
    looks = form_of(chart.unit, values, numbers)
    columns = [
        Column("Period", sort_by="Order", values=labels),
        Column("Order", type="int64", hidden=True, values=[i + 1 for i in range(len(labels))]),
        Column("Value", type="double", form=looks["form"], values=list(values)),
    ]
    held = model.add(ModelTable(model.table_name(name), columns, rows_in_file(columns), "One figure, as Querion read it."))
    measure = model.measure(name, held, "Value", **looks)
    measure.dax = f"CALCULATE(MAX({text.dax(held.name, 'Value')}), {text.dax(held.name, 'Order')} = {at + 1})"
    return measure


def add_points(model: Model, chart: Chart, name: str, numbers: str) -> Bound:
    """A scatter chart: a row for each point, with both of its numbers."""
    taken = {ROW.casefold(), "point", "series", "series order"}
    x_name = text.unique(text.line(chart.x_title, 60) or "Across", taken)
    y_name = text.unique(text.line(chart.y_title or (chart.series[0].name if len(chart.series) == 1 else ""), 60) or "Up", taken)
    split = len(chart.series) > 1
    seen: set[str] = set()
    names = [text.unique(text.line(s.name) or f"Series {i + 1}", seen) for i, s in enumerate(chart.series)]
    points = [
        (i, k) for k, s in enumerate(chart.series) for i, v in enumerate(s.values) if v is not None and fig.clean(chart.x[i]) is not None
    ]
    across, up = [fig.clean(chart.x[i]) for i, _ in points], [chart.series[k].values[i] for i, k in points]
    x_form = "#,0" + (f".{'0' * office.places(across)}" if office.places(across) else "")
    looks = form_of(chart.unit, up, numbers)
    columns = [
        Column("Point", type="int64", form="0", values=list(range(1, len(points) + 1))),
        Column(x_name, type="double", form=x_form, values=across),
        Column(y_name, type="double", form=looks["form"], values=up),
    ]
    if split:
        columns += [
            Column("Series", sort_by="Series order", values=[names[k] for _, k in points]),
            Column("Series order", type="int64", hidden=True, values=[k + 1 for _, k in points]),
        ]
    held = ModelTable(model.table_name(name), columns, rows_in_file(columns), "The points of one chart, as Querion read them.")
    model.add(held)
    first = model.measure(x_name, held, x_name, total=False, form=x_form)
    second = model.measure(y_name, held, y_name, total=False, **looks)
    return Bound(held, "Point", [first, second], "Series" if split else "", names)


def rhythm(times: Sequence[dt.datetime]) -> str:
    """Week, Day, Month and so on: what one step of these dates is."""
    ordered = sorted(times)
    gaps = {(b - a).days for a, b in zip(ordered, ordered[1:])}
    weeks = bool(gaps) and all(g and g % 7 == 0 for g in gaps) and fig.pace(times) == "day"
    return "Week" if weeks else fig.pace(times).capitalize()


def _date_form(times: Sequence[dt.datetime]) -> str:
    return {"year": "yyyy", "month": "mmm yyyy", "quarter": "mmm yyyy", "hour": "d mmm, hh:nn"}.get(fig.pace(times), "d mmm yyyy")
