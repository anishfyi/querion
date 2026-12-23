"""Dashboards: the queries of an answer, kept, and run again for whoever opens the page.

A tile keeps how its chart was made from its table, so that new rows give a new chart.
When that can't be told for certain, the tile shows the new rows as a table instead.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from querion.types import Chart, Series, Table
from querion.web import shapes


def from_answer(kept: dict[str, Any], again: Callable[[str], bool]) -> list[dict[str, Any]]:
    """The tiles for an answer: one for each chart, or for each table when it has no charts.

    `again` says whether a source takes a query, so that only what can be run again is saved.
    """
    tables = {t["id"]: t for t in kept.get("tables") or [] if t.get("id") and t.get("query") and again(t["source"])}
    tiles: list[dict[str, Any]] = []
    for chart in kept.get("charts") or []:
        table = tables.get(chart.get("table", ""))
        if not table:
            continue
        how = binding(chart, table)
        tiles.append(_tile(chart.get("title") or table.get("title") or "Chart", table, _look(chart) if how else None, how))
    return tiles or [_tile(t.get("title") or "Table", t, None, None) for t in tables.values()]


def _tile(title: str, table: dict[str, Any], chart: dict[str, Any] | None, how: dict[str, Any] | None) -> dict[str, Any]:
    return {"title": title, "source": table["source"], "query": table["query"], "chart": chart, "how": how}


def _look(chart: dict[str, Any]) -> dict[str, Any]:
    return {k: chart.get(k, "") for k in ("kind", "title", "unit", "x_title", "y_title")}


def binding(chart: dict[str, Any], table: dict[str, Any]) -> dict[str, Any] | None:
    """Which columns a chart was drawn from, found by comparing its values with the table's.

    Two shapes are known. "wide": one column for x and one for each series. "long": one
    column for x, one with the series' names and one with the values.
    """
    x, series, rows, columns = chart.get("x") or [], chart.get("series") or [], table["rows"], table["columns"]
    if not series or not rows:
        return None
    by_column = [[row[i] for row in rows] for i in range(len(columns))]
    if chart.get("kind") == "number":
        first = (series[0].get("values") or [None])[0]
        found = [i for i, values in enumerate(by_column) if first is not None and _same([first], values[:1])]
        return {"shape": "number", "value": columns[found[0]]} if len(found) == 1 and len(rows) == 1 else None

    def pick(values: list[Any], name: str, but: set[int]) -> int | None:
        found = [i for i, column in enumerate(by_column) if i not in but and _same(values, column)]
        named = [i for i in found if columns[i].lower().replace("_", " ") == name.lower().replace("_", " ")]
        return (named or found)[0] if len(named) == 1 or len(found) == 1 else None

    at = pick(x, chart.get("x_title") or "", set())
    if at is not None:
        taken, chosen = {at}, []
        for one in series:
            got = pick(one.get("values") or [], one.get("name") or "", taken)
            if got is None:
                break
            taken.add(got)
            chosen.append({"name": one.get("name") or columns[got], "column": columns[got]})
        if len(chosen) == len(series):
            return {"shape": "wide", "x": columns[at], "series": chosen}
    names = {str(s.get("name")) for s in series}
    for across, column in enumerate(by_column):
        if any(v is None for v in column) or not set(column) <= set(x) or not set(x) <= set(column):
            continue
        for of, labels in enumerate(by_column):
            if of == across or {str(v) for v in labels} != names:
                continue
            for value in range(len(columns)):
                if value not in (across, of) and _pivot(rows, across, of, value) == {
                    (str(s.get("name")), _plain(v)): _plain(n) for s in series for v, n in zip(x, s.get("values") or []) if n is not None
                }:
                    return {"shape": "long", "x": columns[across], "series": columns[of], "value": columns[value]}
    return None


def draw(look: dict[str, Any], how: dict[str, Any], table: Table) -> Chart | None:
    """The same chart from new rows, or nothing when the columns are no longer there."""
    where = {name: i for i, name in enumerate(table.columns)}
    if not table.rows:
        return None
    try:
        if how["shape"] == "number":
            x: list[Any] = []
            series = [Series(look.get("title", ""), [table.rows[0][where[how["value"]]]])]
        elif how["shape"] == "wide":
            x = [row[where[how["x"]]] for row in table.rows]
            series = [Series(s["name"], [row[where[s["column"]]] for row in table.rows]) for s in how["series"]]
        else:
            a, b, c = where[how["x"]], where[how["series"]], where[how["value"]]
            x = list(dict.fromkeys(row[a] for row in table.rows))
            cells = {(str(row[b]), row[a]): row[c] for row in table.rows}
            series = [Series(name, [cells.get((name, v)) for v in x]) for name in dict.fromkeys(str(row[b]) for row in table.rows)]
    except (KeyError, IndexError):
        return None
    return Chart(kind=look["kind"], title=look.get("title", ""), x=x, series=series, unit=look.get("unit", ""),
                 x_title=look.get("x_title", ""), y_title=look.get("y_title", ""), table=table.id)


def _plain(value: Any) -> Any:
    value = shapes.cell(value)
    return round(float(value), 6) if isinstance(value, (int, float)) and not isinstance(value, bool) else value


def _same(left: list[Any], right: list[Any]) -> bool:
    return len(left) == len(right) and all(_plain(a) == _plain(b) for a, b in zip(left, right))


def _pivot(rows: list[list[Any]], across: int, of: int, value: int) -> dict[tuple[str, Any], Any] | None:
    out: dict[tuple[str, Any], Any] = {}
    for row in rows:
        key = (str(row[of]), _plain(row[across]))
        if key in out:
            return None
        if row[value] is not None:
            out[key] = _plain(row[value])
    return out
