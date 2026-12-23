"""Getting a chart's data ready to draw: clean numbers, fewer series, and the timing of the marks."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from querion.outputs import figures as fig
from querion.outputs.prose import clean
from querion.types import Chart, Series

OTHER = ("other", "others", "rest", "all other")


def tidy(chart: Chart) -> Chart:
    """The same chart with clean words and numbers, one value for each x, and no empty series."""
    xs = [clean(x) if isinstance(x, str) else x for x in chart.x]
    size = max([len(xs), *(len(s.values) for s in chart.series)], default=0)
    if chart.kind == "number":
        xs += [""] * (size - len(xs))
    else:
        xs += list(range(len(xs) + 1, size + 1))
    series = []
    for one in chart.series:
        values = [fig.clean(v) for v in one.values] + [None] * (size - len(one.values))
        if any(v is not None for v in values):
            series.append(Series(" ".join(clean(str(one.name or "")).split()), values))
    words = {name: clean(getattr(chart, name) or "") for name in ("title", "unit", "note", "x_title", "y_title")}
    return replace(chart, x=xs, series=series, **words)


def adds_up(unit: str) -> bool:
    """May values be summed? Shares, rates and amounts per something may not."""
    unit = unit.strip().lower()
    return not (unit in ("%", "percent", "per cent", "x", "ratio", "°c", "°f", "pp") or "/" in unit or " per " in f" {unit} ")


def is_other(name: str) -> bool:
    return name.strip().lower() in OTHER


def fold(series: Sequence[Series], limit: int) -> tuple[list[Series], list[Series]]:
    """The largest `limit` series in their own order, and the ones left over."""
    if len(series) <= limit:
        return list(series), []

    def size(one: Series) -> float:
        known = [abs(v) for v in one.values if v is not None]
        return -1.0 if is_other(one.name) else sum(known)

    keep = set(sorted(range(len(series)), key=lambda i: size(series[i]), reverse=True)[:limit])
    return [s for i, s in enumerate(series) if i in keep], [s for i, s in enumerate(series) if i not in keep]


def total(series: Sequence[Series], name: str = "Other") -> Series:
    """The series added together. A gap counts as nothing unless every one of them has it."""
    rows = zip(*(s.values for s in series))
    return Series(name, [None if all(v is None for v in row) else math.fsum(v for v in row if v is not None) for row in rows])


def steps(chart: Chart) -> list[tuple[str, float, float, str, float]]:
    """A waterfall as bars: name, from, to, kind (total, up or down) and the value to print."""
    values = [v or 0.0 for v in chart.series[0].values] if chart.series else []
    names = [" ".join(p for p in pair if p) for pair in fig.x_labels(chart.x)]
    if not values:
        return []
    out = [(names[0], 0.0, values[0], "total", values[0])]
    level = values[0]
    room = max(abs(v) for v in values) * 0.005 or 1e-9
    for i, value in enumerate(values[1:], 1):
        if i == len(values) - 1 and i > 1 and abs(value - level) <= room:
            out.append((names[i], 0.0, value, "total", value))
            return out
        out.append((names[i], level, level + value, "up" if value >= 0 else "down", value))
        level += value
    if len(values) > 1:
        out.append(("Total", 0.0, level, "total", level))
    return out


@dataclass
class Hit:
    """A place that answers to a pointer or the keyboard: what it says, and where."""

    label: str
    rows: list[tuple[str, str, str]]  # colour, name, value
    box: tuple[float, float, float, float]
    points: list[tuple[float, float, str]] = field(default_factory=list)


def mixed(series: Sequence[Series]) -> bool:
    """Do some values go up and others down? Then a stack has a net, which needs a mark of its own."""
    known = [v for s in series for v in s.values if v]
    return bool(known) and min(known) < 0 < max(known)


def ease(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return 1 - (1 - t) ** 3


def stage(progress: float, i: int, n: int, spread: float = 0.6) -> float:
    """The progress of mark i of n. Marks start one after another and all end by 1."""
    if progress >= 1:
        return 1.0
    return ease(progress * (1 + spread) - spread * i / max(1, n - 1 or 1))


def trim(marks: list[float], low: float, high: float) -> tuple[list[float], float, float]:
    """Leave out the last step of an axis when the data hardly enters it, so that the marks get the room."""
    if len(marks) > 2 and marks[-1] - high > (marks[-1] - marks[-2]) * 0.3 and high > marks[-2]:
        return marks[:-1], marks[0], high
    return marks, marks[0], marks[-1]


def num(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def alt(chart: Chart, numbers: str = "") -> str:
    """The chart in words, for people who can't see it."""
    kind = {
        "column": "Column chart",
        "bar": "Bar chart",
        "stacked": "Stacked chart",
        "number": "Figure",
        "pie": "Shares",
        "heatmap": "Heat map",
    }
    parts = [f"{kind.get(chart.kind, chart.kind.capitalize() + ' chart')}. {chart.title}".strip().rstrip(".") + "."]
    data = tidy(chart)
    if chart.kind == "number":
        value = data.series[0].values[0] if data.series and data.series[0].values else None
        return f"{chart.title}: {fig.full(value, chart.unit, numbers=numbers, word=True) or 'no value'}." + (
            f" {chart.note}." if chart.note else ""
        )
    if data.x and data.series:
        first, last = fig.long_label(data.x[0], data.x), fig.long_label(data.x[-1], data.x)
        parts.append(f"{len(data.x)} points from {first} to {last}." if len(data.x) > 1 else f"{first}.")
        for one in data.series[:4]:
            known = [(v, x) for v, x in zip(one.values, data.x) if v is not None]
            if known and chart.kind != "scatter":
                top, low = max(known, key=lambda k: k[0]), min(known, key=lambda k: k[0])
                name = f"{one.name}: " if one.name else ""
                parts.append(
                    f"{name}highest {fig.full(top[0], chart.unit, numbers=numbers)} at {fig.long_label(top[1], data.x)}, "
                    f"lowest {fig.full(low[0], chart.unit, numbers=numbers)} at {fig.long_label(low[1], data.x)}."
                )
    return " ".join(parts)
