"""The desk of one conversation: every result, chart and file it has, and which figures are known."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

from querion.guard.numbers import Known
from querion.types import Chart, Event, File, OnEvent, Query, Series, Table

_SHOWN = 40              # rows the model sees of one result
_WIDE = 160              # characters it sees of one cell


class ChartError(ValueError):
    pass


class Desk:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.tables: dict[str, Table] = {}
        self.whole: set[str] = set()                        # uploaded files, of which combine reads every row, also past the row limit
        self.known = Known()
        self._count = 0
        self.begin(None)

    def begin(self, on_event: OnEvent | None) -> None:
        """A new question: results stay, what is shown with the answer starts afresh."""
        self.on_event = on_event
        self.charts: list[Chart] = []
        self.files: list[File] = []
        self.queries: list[Query] = []
        self.shown: list[Table] = []

    async def tell(self, event: Event) -> None:
        if self.on_event:
            await self.on_event(event)

    async def add(self, table: Table, title: str) -> Table:
        self._count += 1
        table.id, table.title = f"t{self._count}", title
        self.tables[table.id] = table
        self.known.add(table)
        self.shown.append(table)
        query = Query(table.source, table.query, len(table.rows), table.seconds, table.id)
        self.queries.append(query)
        await self.tell(Event("query", title, query))
        await self.tell(Event("table", title, table))
        return table

    def place(self, table: Table) -> None:
        """Put something here that was read before, such as the saved key figures. It isn't shown as a new read."""
        self.tables[table.id] = table
        self.known.add(table)

    def get(self, name: str) -> Table:
        table = self.tables.get(name.strip().lower())
        if table is None:
            raise ChartError(f"There is no result called {name}. There is: {', '.join(self.tables) or 'none yet'}.")
        return table


def cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        value = int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, float):
        return f"{value:.6g}" if abs(value) < 1 else f"{value:.4f}".rstrip("0").rstrip(".")
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ", timespec="minutes")
    text = str(value).replace("\n", " ").replace("|", "/")
    return text if len(text) <= _WIDE else text[:_WIDE - 1] + "…"


def show(table: Table, rows: int = _SHOWN) -> str:
    """A result as the model reads it: the first rows, and totals over all of them."""
    lines = [f"{table.id}: {len(table.rows):,} rows{', cut at the limit, so no totals' if table.truncated else ''}", " | ".join(table.columns)]
    lines += [" | ".join(cell(v) for v in row) for row in table.rows[:rows]]
    if len(table.rows) > rows:
        lines.append(f"… {len(table.rows) - rows:,} more rows are in {table.id}. Use combine to read or total them.")
        if not table.truncated:
            for i, kind in enumerate(table.kinds):
                values = [float(r[i]) for r in table.rows if kind == "number" and r[i] is not None]
                if values:
                    low, high = cell(min(values)), cell(max(values))
                    lines.append(f"{table.columns[i]} over all rows: total {cell(sum(values))}, lowest {low}, highest {high}")
    if not table.rows:
        lines.append("(no rows match)")
    return "\n".join(lines)


def beginning(table: Table, rows: int = 5) -> str:
    """The first rows of a long table, with what kind of value each column holds."""
    head = " | ".join(f"{name} ({kind})" for name, kind in zip(table.columns, table.kinds))
    return "\n".join([head, *(" | ".join(cell(v) for v in row) for row in table.rows[:rows])])


def _column(table: Table, name: str) -> int:
    for i, column in enumerate(table.columns):
        if column.lower() == name.strip().lower():
            return i
    raise ChartError(f"{table.id} has no column {name}. It has: {', '.join(table.columns)}.")


def _value(value: Any, table: Table, name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return float(value)
    raise ChartError(f"The column {name} in {table.id} doesn't hold numbers.")


def draw(table: Table, spec: dict[str, Any]) -> Chart:
    """Make a chart from a result. The values are taken from the rows, never typed by the model."""
    kind = spec["kind"]
    names = list(spec.get("y") or [])
    if not names:
        raise ChartError("Say which columns to draw in y.")
    if kind == "number":
        index = _column(table, names[0])
        if not table.rows:
            raise ChartError(f"{table.id} is empty.")
        x: list[Any] = [""]
        series = [Series(names[0], [_value(table.rows[0][index], table, names[0])])]
    else:
        if not spec.get("x"):
            raise ChartError("Say which column goes along x.")
        along = _column(table, spec["x"])
        if spec.get("split"):
            by, index = _column(table, spec["split"]), _column(table, names[0])
            x = list(dict.fromkeys(row[along] for row in table.rows))
            place = {v: i for i, v in enumerate(x)}
            groups: dict[str, list[float | None]] = {}
            for row in table.rows:
                line = groups.setdefault(cell(row[by]) or "(empty)", [None] * len(x))
                if line[place[row[along]]] is not None:
                    raise ChartError(f"{table.id} has more than one row for {cell(row[along])} and {cell(row[by])}. Group it first.")
                line[place[row[along]]] = _value(row[index], table, names[0])
            series = [Series(name, values) for name, values in groups.items()]
        else:
            x = [row[along] for row in table.rows]
            if len(set(map(str, x))) < len(x) and kind != "scatter":
                raise ChartError(f"{spec['x']} repeats in {table.id}. Group it first, or name the second column in split.")
            series = [Series(n, [_value(row[_column(table, n)], table, n) for row in table.rows]) for n in names]
    if len(x) > (2000 if kind in ("scatter", "line", "area") else 60):
        raise ChartError(f"That is {len(x):,} points, too many for this chart. Group them or keep the largest.")
    if not x:
        raise ChartError(f"{table.id} is empty, so there is nothing to draw.")
    lit = {str(v) for v in spec.get("highlight") or []}
    return Chart(kind, spec["title"], [cell(v) if isinstance(v, Decimal) else v for v in x], series, spec.get("unit", ""), spec.get("note", ""),
                 [v for v in x if str(v) in lit or cell(v) in lit], spec.get("x_title", ""), spec.get("y_title", ""), table.id)
