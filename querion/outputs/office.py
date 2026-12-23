"""What PowerPoint and Excel share: number formats, and a chart made ready for their drawing.

Both draw the chart themselves, so all we can hand over is numbers, names, colours and a format
for each number. This module decides those once, so a figure reads the same in both places.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from querion.outputs import figures as fig
from querion.outputs import look, shape
from querion.types import Chart, Series

L = look.LIGHT
STEPS = ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K"), (1.0, ""))


_WORDS = str.maketrans({'"': "'", ";": ",", "&": "+", "<": None, ">": None, "\n": " "})


def _quote(words: str) -> str:
    """Words inside a number format. They come from data, and some writers don't escape them."""
    words = words.translate(_WORDS)
    return f'"{words}"' if words else ""


def _pair(before: str, digits: str, after: str) -> str:
    """The format for values above and below zero, with our longer minus sign."""
    return f"{_quote(before)}{digits}{_quote(after)};{_quote(fig.MINUS + before)}{digits}{_quote(after)}"


def _places(step: float) -> int:
    """How many places a step of this size needs."""
    return 0 if step >= 0.999 or step <= 0 else min(8, math.ceil(-math.log10(step) - 1e-6))


def label_format(unit: str, values: Sequence[float | None], numbers: str = "", *, raw: bool = False) -> tuple[float, str]:
    """What to divide by, and the format, so that Office prints ₹1.21M and not 1210000.

    Office can leave out thousands but not lakh, so for lakh and crore the numbers themselves are
    divided and the series says so. With `raw` they stay whole, and commas go the Indian way.
    """
    before, after, _ = fig.split_unit(unit)
    known = [abs(v) for v in values if v is not None]
    top = max(known, default=0.0)
    by, letter = fig.step_of(top, numbers)
    indian = numbers == "indian"
    if indian and raw and letter:
        return 1.0, whole_format(unit, numbers)
    thousands = 0 if indian or not letter else int(round(math.log10(by) / 3))
    places = 0
    if letter or after == "%" or any(not float(v).is_integer() for v in known):
        places = 0 if top / by >= 100 else 1 if top / by >= 10 else 2 if top / by >= 0.1 or not top else _places(top) + 1
        while places and all(abs(round(v / by, places - 1) - v / by) < 1e-9 for v in known):
            places -= 1
        places = min(places, 1) if after == "%" and top >= 1 else places
    digits = "#,##0" + (f".{'0' * places}" if places else "") + "," * thousands
    return (by if indian and letter else 1.0), f"{_pair(before, digits, letter + after)};{_quote(before)}0{_quote(after)}"


def places(values: Sequence[float | None], most: int = 2) -> int:
    """The places that these numbers need, at most `most`, or a few more when all of them are tiny."""
    known = [v for v in values if v is not None][:5000]
    top = max((abs(v) for v in known), default=0.0)
    most = most if top >= 0.1 or not top else _places(top) + 1
    need = 0
    for value in known:
        while need < most and abs(round(value, need) - value) > 1e-9 * max(1e-3, abs(value)):
            need += 1
    return need


def whole_format(unit: str, numbers: str = "", places: int = 0) -> str:
    """The whole number with its unit, for a cell."""
    before, after, _ = fig.split_unit(unit)
    dot = f".{'0' * places}" if places else ""
    if numbers == "indian":
        parts = [r"##\,##\,##\,##0", r"##\,##\,##0", "##,##0"]
        crore, lakh, rest = (f"{_quote(before)}{p}{dot}{_quote(after)}" for p in parts)
        return f"[>=10000000]{crore};[>=100000]{lakh};{rest}"
    return _pair(before, f"#,##0{dot}", after)


def axis_format(unit: str, values: Sequence[float | None], numbers: str = "", by: float = 1.0) -> str:
    """The format of the steps on an axis: fewer places than the values, and ₹1.0M after ₹800K."""
    before, after, _ = fig.split_unit(unit)
    known = [v / by for v in values if v is not None]
    low, high = min([0.0, *known]), max([0.0, *known])
    far = max(-low, high) or 1.0
    step = next(m * 10 ** math.floor(math.log10(far / 10)) for m in (1, 2, 5, 10) if m * 10 ** math.floor(math.log10(far / 10)) >= far / 10)
    end = math.ceil(far / step - 1e-9) * step
    zero = f"{_quote(before)}0{_quote(after)}"
    if by != 1:
        dot = f".{'0' * _places(step)}" if _places(step) else ""
        return f"{_pair(before, f'#,##0{dot}', fig.step_of(by, numbers)[1] + after)};{zero}"
    if numbers == "indian":
        return whole_format(unit, numbers, _places(step)) if low >= 0 else _pair(before, "#,##0", after)
    at = next(i for i, (size, _) in enumerate(STEPS) if (end >= size * 0.999 and (size > 1000 or far >= 9999.5)) or size == 1)

    def digits(i: int) -> str:
        places = _places(step / STEPS[i][0])
        return f"#,##0{'.' + '0' * places if places else ''}{',' * int(round(math.log10(STEPS[i][0]) / 3))}"

    size, letter = STEPS[at]
    if low < 0 or at >= len(STEPS) - 2:
        return f"{_pair(before, digits(at), letter + after)};{zero}"
    below, small = STEPS[at + 1]
    upper, lower = (f"{_quote(before)}{digits(i)}{_quote(mark + after)}" for i, mark in ((at, letter), (at + 1, small)))
    return f"[>={size:.0f}]{upper};[>={below:.0f}]{lower};{zero}"


def names_of(chart: Chart) -> list[str]:
    return [" ".join(p for p in pair if p) for pair in fig.x_labels(chart.x)]


@dataclass
class Ready:
    """One chart as Office needs it. The values are still whole; `by` says what to divide them by."""

    kind: str
    names: list[str]
    series: list[Series]
    colours: list[str]
    by: float = 1.0
    form: str = "General"
    axis: str = "General"
    note: str = ""
    pointed: list[bool] = field(default_factory=list)
    other: bool = False  # the last name stands for the small ones together

    @property
    def values(self) -> list[float]:
        """Every value as it is drawn, with stacks added up."""
        known = [v / self.by for s in self.series for v in s.values if v is not None]
        if self.kind == "stacked":
            for row in zip(*(s.values for s in self.series)):
                known += [math.fsum(v / self.by for v in row if v and v > 0), math.fsum(v / self.by for v in row if v and v < 0)]
        return known


def colours(series: Sequence[Series]) -> list[str]:
    """Colours in fixed order; what is left over is grey."""
    if len(series) == 1:
        return [L.one]
    out: list[str] = []
    slot = 0
    for one in series:
        if shape.is_other(one.name) or slot >= len(L.series):
            out.append(L.other)
        else:
            out.append(L.series[slot])
            slot += 1
    return out


def fewer(series: Sequence[Series], adds: bool) -> tuple[list[Series], str]:
    """At most eight series, and a note on the rest. Where values add up, the rest becomes Other."""
    if len(series) <= 8:
        return list(series), ""
    kept, left = shape.fold(series, 7 if adds else 8)
    if not adds:
        return kept, f"The 8 largest of {len(series)} series are shown."
    left += [s for s in kept if shape.is_other(s.name)]
    kept = [s for s in kept if not shape.is_other(s.name)]
    return [*kept, shape.total(left)], f"Other is {len(left)} smaller series together."


def ready(chart: Chart, numbers: str = "", *, room: float = 0, raw: bool = False) -> Ready:
    """Choose the native kind, keep the largest and fold the rest. `room` is the letters for one name."""
    kind = "bar" if chart.kind == "pie" else chart.kind
    if kind == "scatter" and any(fig.clean(v) is None for v in chart.x):
        kind = "column"
    if kind == "area" and len(chart.series) > 1:
        kind = "line"  # areas in front of each other hide one another
    series, names = list(chart.series), names_of(chart)
    notes, other = [], False
    if len(series) > 8:
        series, note = fewer(series, kind == "stacked" or (kind in ("column", "bar") and shape.adds_up(chart.unit)))
        notes.append(note)
    if room and kind == "column" and not fig.in_order(chart.x) and max(map(len, names), default=0) > room:
        kind = "bar"
    if kind == "bar" and len(names) > 20:
        weight = [sum(abs(s.values[i] or 0) for s in series) for i in range(len(names))]
        other = shape.adds_up(chart.unit)
        keep = sorted(sorted(range(len(names)), key=lambda i: weight[i], reverse=True)[: 17 if other else 18])
        rest = [i for i in range(len(names)) if i not in set(keep)]
        notes.append(f"The {len(keep)} largest of {len(names)} are shown" + (", and the rest together as Other." if other else "."))
        names = [names[i] for i in keep] + ([f"Other ({len(rest)})"] if other else [])
        series = [
            Series(s.name, [s.values[i] for i in keep] + ([math.fsum(s.values[i] or 0 for i in rest)] if other else [])) for s in series
        ]
    by, form = label_format(chart.unit, [v for s in series for v in s.values], numbers, raw=raw)
    made = Ready(kind, names, series, colours(series), by, form, note=" ".join(notes), other=other)
    made.axis = axis_format(chart.unit, [v * by for v in made.values], numbers, by)
    if chart.highlight and len(names) == len(chart.x):
        hits = [any(fig.same(v, p) for p in chart.highlight) for v in chart.x]
        made.pointed = hits if any(hits) else []
    return made


def parts(chart: Chart) -> list[tuple[str, float]]:
    """The shares of a pie, largest first unless they have an order of their own, at most six."""
    found = [(fig.long_label(k, chart.x), v) for k, v in zip(chart.x, chart.series[0].values) if v]
    if not fig.in_order(chart.x):
        found.sort(key=lambda p: (not shape.is_other(p[0]), p[1]), reverse=True)
    if len(found) > 6:
        ranked = sorted((p for p in found if not shape.is_other(p[0])), key=lambda p: p[1], reverse=True)[:5]
        keep = [p for p in found if p in ranked]
        found = [*keep, ("Other", math.fsum(p[1] for p in found) - math.fsum(p[1] for p in keep))]
    return found


@dataclass
class Bridge:
    """A waterfall as stacked columns whose lowest part can't be seen, which every Office can edit."""

    steps: list[tuple[str, float, float, str, float]]
    rows: dict[str, list[float | None]]
    floor: float
    low: float
    high: float


BRIDGE = {"Total": L.total, "Up": L.up, "Down": L.down}


def bridge(chart: Chart) -> Bridge:
    steps = shape.steps(chart)
    names = ("Start", "Total", "Up", "Down", "Start below", "Up below", "Down below")
    rows: dict[str, list[float | None]] = {k: [None] * len(steps) for k in names}
    levels = [v for s in steps for v in (s[1], s[2]) if not (s[3] == "total" and v == 0)] or [0.0]
    low, high, floor = min(levels), max(levels), 0.0
    if low > 0 and high - low < high * 0.3:
        under = low - ((high - low) or high) * 0.5
        floor = max([t for t in fig.ticks(0, high, 10) if t <= under], default=0.0)
    for i, (_, start, end, kind, _value) in enumerate(steps):
        under, over = min(start, end), max(start, end)
        name = {"total": "Total", "up": "Up", "down": "Down"}[kind]
        if kind == "total":
            rows["Total"][i] = end
        elif under >= 0:
            rows["Start"][i], rows[name][i] = under, over - under
        elif over <= 0:
            rows["Start below"][i], rows[f"{name} below"][i] = over, under - over
        else:
            rows[name][i], rows[f"{name} below"][i] = over, under
    return Bridge(steps, {k: v for k, v in rows.items() if any(n is not None for n in v)}, floor, min(0.0, low), max(0.0, high))


def signed(form: str, kind: str) -> str:
    """The format of a change: +₹140K for a rise and −₹45K for a fall, whatever sign the bar has."""
    body = form.split(";")[0]
    sign = {"Up": "+", "Down": fig.MINUS}.get(kind, "")
    signed_body = (f'"{sign}{body[1:]}' if body.startswith('"') else f'"{sign}"{body}') if sign else body
    return f"{signed_body};{signed_body if sign else form.split(';')[1]}"
