"""A regular series of numbers over time, made from the rows of a Table."""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from querion.analysis.values import AnalysisError, column, moment, number, numbers
from querion.types import Table

GRAINS = ["hour", "day", "week", "month", "quarter", "year"]
# How many steps make one round of the usual rhythm.
SEASONS = {"hour": 24, "day": 7, "week": 52, "month": 12, "quarter": 4, "year": 1}


@dataclass
class Regular:
    times: list[dt.datetime]
    values: list[float]
    grain: str
    filled: int = 0                     # steps that had no row
    name: str = ""                      # the column the values came from
    notes: list[str] = field(default_factory=list)


def step(when: dt.datetime, grain: str, count: int = 1) -> dt.datetime:
    if grain == "hour":
        return when + dt.timedelta(hours=count)
    if grain in ("day", "week"):
        return when + dt.timedelta(days=count * (7 if grain == "week" else 1))
    months = {"month": 1, "quarter": 3, "year": 12}[grain] * count
    total = when.year * 12 + when.month - 1 + months
    return when.replace(year=total // 12, month=total % 12 + 1, day=min(when.day, 28))


def grain_of(times: Sequence[dt.datetime]) -> str:
    gaps = Counter((b - a).total_seconds() / 86400 for a, b in zip(times, times[1:]) if b > a)
    if not gaps:
        return "day"
    size = min(gaps, key=lambda g: (-gaps[g], g))
    limits = [(0.05, "hour"), (2, "day"), (10, "week"), (45, "month"), (150, "quarter")]
    return next((name for limit, name in limits if size < limit), "year")


def moments(table: Table, name: str) -> list[dt.datetime | None]:
    place = column(table, name)
    found = [moment(row[place]) for row in table.rows]
    if table.rows and all(m is None for m in found):
        raise AnalysisError(f"The column '{name}' doesn't hold dates.")
    return found


def time_column(table: Table) -> str:
    """The first column with dates, when nobody named one."""
    for place, name in enumerate(table.columns):
        cells = [row[place] for row in table.rows if row[place] is not None]
        if cells and all(moment(c) is not None for c in cells[:50]):
            return name
    raise AnalysisError("This table has no column with dates.")


def value_column(table: Table, *, besides: str = "") -> str:
    found = [n for i, n in enumerate(table.columns) if n != besides and any(number(r[i]) is not None for r in table.rows)
             and not any(isinstance(r[i], str) for r in table.rows)]
    if len(found) == 1:
        return found[0]
    raise AnalysisError(f"Name the column to use. The ones with numbers are: {', '.join(found) or 'none'}.")


def regular(table: Table, value: str = "", time: str = "", *, missing: str = "zero", drop_last: bool = False) -> Regular:
    """One value for every step from the first row to the last.

    A query that groups by day has no row for a day without sales. `missing="zero"` counts such a day as 0, which is
    right for totals and counts. Use "line" for prices and rates: the gap is then bridged between its neighbours.
    """
    time = time or time_column(table)
    value = value or value_column(table, besides=time)
    pairs = sorted((m, v) for m, v in zip(moments(table, time), numbers(table, value)) if m is not None and v is not None)
    if len({m for m, _ in pairs}) != len(pairs):
        raise AnalysisError(f"Some dates in '{time}' appear more than once. Send one row for each date.")
    if drop_last and pairs:
        pairs.pop()
    if not pairs:
        return Regular([], [], "day", name=value)
    grain = grain_of([m for m, _ in pairs])
    known = {_mark(m, grain): float(v) for m, v in pairs}
    times, when, last = [], pairs[0][0], _mark(pairs[-1][0], grain)
    while _mark(when, grain) <= last and len(times) < 100_000:
        times.append(when)
        when = step(when, grain)
    values = [known.get(_mark(t, grain)) for t in times]
    gaps = values.count(None)
    notes = []
    if gaps:
        many = gaps > 1
        how = f"{'count' if many else 'counts'} as 0" if missing == "zero" else f"{'were' if many else 'was'} filled in from its neighbours"
        notes.append(f"{gaps:,} {grain}{'s' if many else ''} had no row and {how}.")
    return Regular(times, _fill(values, missing), grain, gaps, value, notes)


def _mark(when: dt.datetime, grain: str):
    if grain == "month":
        return when.year, when.month
    if grain == "quarter":
        return when.year, (when.month - 1) // 3
    if grain == "year":
        return when.year
    return when


def _fill(values: list[float | None], missing: str) -> list[float]:
    if missing == "zero":
        return [0.0 if v is None else v for v in values]
    out, last = [], next((v for v in values if v is not None), 0.0)
    for place, value in enumerate(values):
        if value is None:
            ahead = next(((i, v) for i, v in enumerate(values[place:], start=1) if v is not None), None)
            value = last + (ahead[1] - last) / ahead[0] if ahead else last
        out.append(value)
        last = value
    return out
