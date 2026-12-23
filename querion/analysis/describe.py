"""A quick look at a table: for each column what is in it, what is missing and what looks odd."""

from __future__ import annotations

import datetime as dt
import math
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Any

from querion.analysis.values import Number, exact, kind, label, moment, number, percent, plain, show
from querion.types import Table


@dataclass
class Column:
    name: str
    kind: str                                       # number, date, text, yes/no, empty or mixed
    filled: int
    empty: int
    different: int
    low: Any = None
    high: Any = None
    total: Number | None = None
    mean: float | None = None
    median: float | None = None
    quarter: float | None = None                    # a quarter of the values lie below this
    three_quarters: float | None = None
    zeros: int = 0
    negatives: int = 0
    common: list[tuple[str, int]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class Description:
    rows: int
    columns: list[Column]
    doubles: int = 0                                # rows that repeat an earlier one
    text: str = ""
    truncated: bool = False

    def column(self, name: str) -> Column:
        return next(c for c in self.columns if c.name.lower() == name.lower())

    def table(self) -> Table:
        rows = [[c.name, c.kind, c.filled, c.empty, c.different, c.low, c.median, c.mean, c.high] for c in self.columns]
        names = ["column", "kind", "filled", "empty", "different", "lowest", "median", "mean", "highest"]
        return Table(names, rows, source="calculation", title="What is in this table")


def describe(table: Table) -> Description:
    columns = [_column(table, i, name) for i, name in enumerate(table.columns)]
    seen, doubles = set(), 0
    for row in table.rows:
        key = tuple(str(v) for v in row)
        doubles += key in seen
        seen.add(key)
    out = Description(len(table.rows), columns, doubles, truncated=table.truncated)
    out.text = _words(out)
    return out


def _column(table: Table, place: int, name: str) -> Column:
    cells = [row[place] if place < len(row) else None for row in table.rows]
    filled = [c for c in cells if c is not None and c != "" and not (isinstance(c, (float, Decimal)) and number(c) is None)]
    out = Column(name, "empty", len(filled), len(cells) - len(filled), len({str(c) for c in filled}))
    if not filled:
        return out
    if all(isinstance(c, bool) for c in filled):
        out.kind = "yes/no"
        out.common = [(("yes" if v else "no"), n) for v, n in Counter(filled).most_common()]
    elif all(number(c) is not None for c in filled):
        _numbers(out, [number(c) for c in filled])                          # type: ignore[misc]
    elif all(isinstance(c, (dt.date, dt.datetime)) or (isinstance(c, str) and moment(c)) for c in filled):
        out.kind = "date"
        days = sorted(moment(c) for c in filled)                            # type: ignore[type-var]
        out.low, out.high = (d.date() if d.time() == dt.time() else d for d in (days[0], days[-1]))         # type: ignore[union-attr]
    else:
        out.kind = "text" if all(isinstance(c, str) for c in filled) else "mixed"
        out.common = [(label(v), n) for v, n in Counter(str(c) for c in filled).most_common(5)] if out.different < len(filled) else []
        if out.kind == "text" and sum(_like_number(c) for c in filled) > 0.9 * len(filled):
            out.notes.append("holds numbers written as text")
        if len({c.strip().lower() for c in filled if isinstance(c, str)}) < len({c for c in filled if isinstance(c, str)}):
            out.notes.append("has the same words in different spellings")
    if out.different == 1 and len(filled) > 1:
        out.notes.append("always has the same value")
    if out.empty and out.empty >= 0.2 * len(cells):
        out.notes.append(f"is empty in {percent(out.empty / len(cells))} of rows")
    return out


def _numbers(out: Column, values: list[Number]) -> None:
    out.kind = "number"
    ordered = sorted(values, key=Fraction)
    total = sum((exact(v) for v in ordered), Fraction(0))
    out.low, out.high, out.total = ordered[0], ordered[-1], plain(total, kind(values))
    out.mean = plain(total / len(ordered))                                  # type: ignore[assignment]
    out.quarter, out.median, out.three_quarters = (_quantile(ordered, q) for q in (Fraction(1, 4), Fraction(1, 2), Fraction(3, 4)))
    out.zeros, out.negatives = sum(not v for v in ordered), sum(v < 0 for v in ordered)
    if len(ordered) >= 20 and out.three_quarters > out.quarter:             # type: ignore[operator]
        reach = 3 * (exact(out.three_quarters) - exact(out.quarter))
        far = sum(exact(v) > exact(out.three_quarters) + reach or exact(v) < exact(out.quarter) - reach for v in ordered)
        if far:
            out.notes.append(f"has {far:,} value{'' if far == 1 else 's'} far from the rest")
    if out.negatives and out.negatives <= 0.05 * len(ordered):
        out.notes.append(f"has {out.negatives:,} negative value{'' if out.negatives == 1 else 's'}")


def _quantile(ordered: list[Number], share: Fraction) -> Any:
    place = share * (len(ordered) - 1)
    low = math.floor(place)
    if place == low:
        return ordered[low]
    a, b = exact(ordered[low]), exact(ordered[low + 1])
    return plain(a + (b - a) * (place - low), kind(ordered))


def _like_number(text: Any) -> bool:
    try:
        float(str(text).replace(",", "").strip())
    except ValueError:
        return False
    return True


def _words(out: Description) -> str:
    if not out.rows:
        return f"The table is empty. It has the columns {', '.join(c.name for c in out.columns)}." if out.columns else "The table is empty."
    text = [f"{out.rows:,} row{'' if out.rows == 1 else 's'} and {len(out.columns)} column{'' if len(out.columns) == 1 else 's'}."]
    for c in out.columns[:12]:
        if c.kind == "number":
            text.append(f"{c.name} runs from {show(c.low)} to {show(c.high)}, with a median of {show(c.median)}.")
        elif c.kind == "date":
            text.append(f"{c.name} runs from {c.low} to {c.high}.")
    text += [f"{c.name} {note}." for c in out.columns for note in c.notes][:8]
    if out.doubles:
        text.append(f"{out.doubles:,} row{' repeats' if out.doubles == 1 else 's repeat'} an earlier one.")
    if out.truncated:
        text.append("The table was cut off, so this covers only a part of it.")
    return " ".join(text)
