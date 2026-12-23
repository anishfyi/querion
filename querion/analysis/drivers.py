"""Why did it change? Splits the change between two periods over each dimension.

For a total such as revenue, each group's part is simply how much it moved, and the parts
add up to the whole change. For a rate such as average order value or conversion, a group
can matter in two ways, which are kept apart:

    mix    the group became a larger or smaller share of the whole
    rate   the group itself changed

With s the share, r the rate and R the overall rate, the change of a group's part is
    (s1 - s0) * ((r0 + r1) / 2 - (R0 + R1) / 2)   +   (s0 + s1) / 2 * (r1 - r0)
Summed over the groups that is R1 - R0 exactly, whatever order they come in. All sums are
done in fractions, so nothing is lost to rounding.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction

from querion.analysis.values import (
    AnalysisError,
    Number,
    column,
    exact,
    join,
    kind,
    label,
    numbers,
    percent,
    plain,
    rounded,
    show,
)
from querion.types import Chart, Series, Table

ZERO = Fraction(0)


@dataclass
class Part:
    """One group, for example Delhi."""

    group: str
    before: Number | None       # its total, or its rate; None when the rate can't be known
    after: Number | None
    change: Number              # what it adds to the whole change
    mix: Number = 0             # for rates, and for totals with a weight
    rate: Number = 0
    volume: Number = 0          # for totals with a weight: what overall growth gives this group
    share: float | None = None  # part of the whole change, 0 to 1; None when there was no change
    new: bool = False
    gone: bool = False
    surprise: float = 0.0       # how far it moved from what an even change would give, in the direction of the change

    def __post_init__(self) -> None:
        self.group = label(self.group)


@dataclass
class Dimension:
    name: str
    parts: list[Part]
    score: float = 0.0          # 0: every group changed alike. 1: a few groups carry the whole change
    named: list[str] = field(default_factory=list)      # the few groups that explain it
    missing: Number = 0         # total that this split doesn't show, when each dimension came from its own query


@dataclass
class Drivers:
    name: str
    before: Number | None
    after: Number | None
    change: Number
    kind: str                   # "total" or "rate"
    unit: str
    dimensions: list[Dimension]                         # the one that explains most comes first
    path: list[tuple[str, str]] = field(default_factory=list)      # for example city Delhi, then product Cotton
    path_share: float = 0.0
    text: str = ""
    notes: list[str] = field(default_factory=list)

    def dimension(self, name: str = "") -> Dimension:
        for found in self.dimensions:
            if not name or found.name.lower() == name.lower():
                return found
        raise AnalysisError(f"The change wasn't split by '{name}'.")

    def table(self, name: str = "", most: int = 0) -> Table:
        """The parts of one dimension, largest first, with a last row for the whole. The rows add up."""
        found = self.dimension(name)
        parts = _fold(found.parts, most) if most else found.parts
        weighted = self.kind == "rate" or any(p.volume for p in parts)
        columns = [found.name, "before", "after", "change"]
        if weighted:
            columns += ["mix effect", "rate effect"] if self.kind == "rate" else ["volume effect", "mix effect", "rate effect"]
        columns.append("share of change")
        rows = []
        for p in parts:
            effects = ([p.mix, p.rate] if self.kind == "rate" else [p.volume, p.mix, p.rate]) if weighted else []
            rows.append([p.group, p.before, p.after, p.change, *effects, p.share])
        places = range(4, 4 + (0 if not weighted else 2 if self.kind == "rate" else 3))
        sums = [_same_sum([row[i] for row in rows]) for i in places]
        rows.append(["Total", self.before, self.after, self.change, *sums, 1.0 if self.change else None])
        return Table(columns, rows, source="calculation", title=f"What changed {self.name} by {found.name}")

    def chart(self, name: str = "", most: int = 6, *, first: str = "Before", last: str = "After") -> Chart:
        """A waterfall: the first and last values are totals and the ones between are changes."""
        found = self.dimension(name)
        parts = _fold(found.parts, most)
        values = [_float(self.before), *[_float(p.change) for p in parts], _float(self.after)]
        return Chart("waterfall", f"What changed {self.name}, by {found.name}", [first, *[p.group for p in parts], last],
                     [Series(self.name, values)], unit=self.unit, highlight=list(found.named))

    def shown(self, name: str = "", digits: int = 0) -> list[tuple[str, Number]]:
        """Changes rounded for reading that still add up to the rounded whole."""
        parts = self.dimension(name).parts
        return list(zip([p.group for p in parts], rounded([p.change for p in parts], digits)))


def drivers(
    before: Table | Mapping[str, Table], after: Table | Mapping[str, Table], value: str, *, dimensions: Sequence[str] | None = None,
    weight: str = "", rate: bool = False, name: str = "", unit: str = "",
) -> Drivers:
    """Split the change of `value` between two tables.

    before, after   one table each with all dimensions as columns, or one table for each dimension: {"city": table}
    weight          the column to divide by: orders for average order value, visits for conversion
    rate            True when the figure itself is value / weight; with "%" as the unit it is shown out of 100
    """
    if rate and not weight:
        raise AnalysisError("A rate needs `weight`, the column it is divided by.")
    pairs = _pairs(before, after, value, weight, dimensions)
    name = name or value
    scale = Fraction(100) if rate and unit == "%" else Fraction(1)
    like = _like(pairs, value, weight, rate)
    found, totals = [], []
    for dimension, (one, two) in pairs.items():
        cells = _cells(one, two, dimension, value, weight)
        parts, total = _split(cells, rate, bool(weight), scale)
        totals.append((abs(total[1]) + abs(total[0]), total, dimension))
        found.append((dimension, parts, total))
    if not found:
        raise AnalysisError("Name at least one dimension to split by, for example city or product.")
    _, whole, _ = max(totals, key=lambda t: t[0])
    dims, change = [], whole[1] - whole[0]
    step = max(_step(parts, change) for _, parts, _ in found)
    if like == "float" and change:
        change = round(change / step) * step
    for dimension, parts, total in found:
        moved = total[1] - total[0]
        if like == "float":
            moved = _tidy(parts, moved, step)
        made = _dimension(dimension, parts, moved, like)
        made.missing = plain(change - moved, like)
        dims.append(made)
    dims.sort(key=lambda d: d.score, reverse=True)
    empty = [not any(t.rows for t in side) for side in (_tables(before), _tables(after))]
    out = Drivers(name, plain(whole[0], like), plain(whole[1], like), plain(change, like), "rate" if rate else "total", unit, dims)
    if isinstance(before, Table) and isinstance(after, Table) and len(dims) > 1 and change and not rate:
        _drill(out, before, after, value, change)
    _notes(out, empty)
    out.text = _words(out, empty)
    return out


# Reading the tables ------------------------------------------------------------------------------

def _tables(side: Table | Mapping[str, Table]) -> list[Table]:
    return [side] if isinstance(side, Table) else list(side.values())


def _pairs(before, after, value: str, weight: str, dimensions: Sequence[str] | None) -> dict[str, tuple[Table, Table]]:
    if isinstance(before, Table) != isinstance(after, Table):
        raise AnalysisError("Give both periods in the same form.")
    if isinstance(before, Table):
        names = list(dimensions or [])
        if not names:
            columns = before.columns or after.columns
            names = [c for c in columns if c.lower() not in (value.lower(), weight.lower())]
        return {n: (before, after) for n in names}
    names = list(dimensions or before)
    absent = [n for n in names if n not in before or n not in after]
    if absent:
        raise AnalysisError(f"There is no table for {join(absent)} in both periods.")
    return {n: (before[n], after[n]) for n in names}


def _like(pairs: Mapping[str, tuple[Table, Table]], value: str, weight: str, rate: bool) -> str:
    if rate:
        return "float"
    kinds = {kind(numbers(t, value)) for pair in pairs.values() for t in pair if t.columns}
    return "float" if "float" in kinds else "decimal" if "decimal" in kinds else "int"


_Cell = tuple[Fraction, Fraction, Fraction, Fraction]       # value before, value after, weight before, weight after


def _cells(one: Table, two: Table, dimension: str, value: str, weight: str) -> dict[str, _Cell]:
    cells: dict[str, list[Fraction]] = {}
    for side, table in enumerate((one, two)):
        if not table.columns:
            continue
        place = column(table, dimension)
        amounts = numbers(table, value)
        weights = numbers(table, weight) if weight else [None] * len(amounts)
        for row, amount, heavy in zip(table.rows, amounts, weights):
            cell = cells.setdefault(label(row[place]), [ZERO] * 4)
            cell[side] += exact(amount)
            cell[2 + side] += exact(heavy)
    if any(c[2] < 0 or c[3] < 0 for c in cells.values()):
        raise AnalysisError(f"The column '{weight}' has negative totals, so it can't be divided by.")
    return {k: tuple(v) for k, v in cells.items()}          # type: ignore[misc]


# The split ---------------------------------------------------------------------------------------

@dataclass
class _Raw:
    group: str
    before: Fraction | None
    after: Fraction | None
    change: Fraction
    mix: Fraction = ZERO
    rate: Fraction = ZERO
    volume: Fraction = ZERO
    base: Fraction = ZERO       # its part of the figure before: what an even change is measured against
    new: bool = False
    gone: bool = False


def _split(cells: dict[str, _Cell], rate: bool, weighted: bool, scale: Fraction) -> tuple[list[_Raw], tuple[Fraction, Fraction]]:
    v0, v1 = sum((c[0] for c in cells.values()), ZERO), sum((c[1] for c in cells.values()), ZERO)
    w0, w1 = sum((c[2] for c in cells.values()), ZERO), sum((c[3] for c in cells.values()), ZERO)
    parts: list[_Raw] = []
    if not weighted or not (w0 and w1):
        if rate:                                            # nothing to divide by in one period: no split is honest
            return [], (scale * v0 / w0 if w0 else ZERO, scale * v1 / w1 if w1 else ZERO)
        for group, (a, b, _, _) in cells.items():
            parts.append(_Raw(group, a, b, b - a, base=a, new=not a and bool(b), gone=bool(a) and not b))
        return parts, (v0, v1)
    whole0, whole1 = v0 / w0, v1 / w1
    middle, heavy = (whole0 + whole1) / 2, (w0 + w1) / 2
    for group, (a, b, x, y) in cells.items():
        s0, s1 = x / w0, y / w1
        # Without weight in a period a group has no rate there. Its own rate from the other period stands in, so all of it is mix.
        r0 = a / x if x else (b / y if y else ZERO)
        r1 = b / y if y else r0
        loose = (ZERO if y else b / w1) - (ZERO if x else a / w0)        # value without any weight, such as a fee with no order
        mix, own = (s1 - s0) * ((r0 + r1) / 2 - (middle if rate else ZERO)), (s0 + s1) / 2 * (r1 - r0) + loose
        raw = _Raw(group, a / x * scale if x else None, b / y * scale if y else None, ZERO)
        raw.new, raw.gone = not x and bool(y), bool(x) and not y
        if rate:
            raw.mix, raw.rate, raw.change, raw.base = mix * scale, own * scale, (mix + own) * scale, s0 * whole0 * scale
        else:
            raw.before, raw.after, raw.base = a, b, a
            raw.volume, raw.mix, raw.rate = (w1 - w0) * (a / w0 + b / w1) / 2, heavy * mix, heavy * own
            raw.change = b - a
        parts.append(raw)
    return parts, (whole0 * scale, whole1 * scale) if rate else (v0, v1)


def _dimension(name: str, raws: list[_Raw], change: Fraction, like: str) -> Dimension:
    base = sum((abs(r.base) for r in raws), ZERO)
    even = {id(r): (abs(r.base) / base if base else Fraction(1, max(1, len(raws)))) * change for r in raws}
    extra = {id(r): r.change - even[id(r)] for r in raws}
    moved = sum((abs(e) for e in extra.values()), ZERO) / 2
    size = max(abs(change), moved)
    up = change > 0 or (change == 0 and bool(raws) and max(raws, key=lambda r: abs(extra[id(r)])).change > 0)
    ranked = sorted(raws, key=lambda r: extra[id(r)] if up else -extra[id(r)], reverse=True)
    score, named = 0.0, []
    if size and len(raws) > 1:
        gained = held = ZERO
        for count, raw in enumerate(ranked[:3], start=1):
            step = extra[id(raw)] if up else -extra[id(raw)]
            if step <= 0:
                break
            gained += step
            held += abs(raw.base) / base if base else Fraction(1, len(raws))
            # A group with most of the business always has most of the change, so what counts is what goes beyond that.
            worth = float(gained / size) / math.sqrt(max(1e-9, 1 - float(held))) * (1 - 0.08 * (count - 1))
            if worth > score + (0.05 if count > 1 else 0):
                score, named = worth, [label(r.group) for r in ranked[:count]]
    parts = []
    for raw in raws:
        before, after = (None if v is None else plain(v, like) for v in (raw.before, raw.after))
        parts.append(Part(
            raw.group, before, after, plain(raw.change, like), mix=plain(raw.mix, like), rate=plain(raw.rate, like),
            volume=plain(raw.volume, like), share=float(raw.change / change) if change else None,
            new=raw.new, gone=raw.gone, surprise=float((extra[id(raw)] if up else -extra[id(raw)]) / size) if size else 0.0,
        ))
    parts.sort(key=lambda p: (-abs(p.change), p.group))
    return Dimension(name, parts, round(min(1.0, score), 4), named)


def _step(raws: Sequence[_Raw], total: Fraction) -> Fraction:
    """A power of two that every part and every sum of parts can be written in without a rounding error."""
    largest = max([abs(total), *[abs(x) for r in raws for x in (r.change, r.mix, r.rate, r.volume)]], default=ZERO)
    return Fraction(2) ** (math.frexp(float(largest))[1] - 48) if largest else Fraction(1)


def _tidy(raws: list[_Raw], total: Fraction, step: Fraction) -> Fraction:
    """Move the parts to that step so that they add up as plain floats too. Returns the total they add up to."""
    whole = round(total / step)
    changes = rounded([r.change / step for r in raws], 0)
    off = whole - sum(changes)                              # at most one step, from rounding the total
    if raws and off:
        changes[max(range(len(raws)), key=lambda i: abs(changes[i]))] += off
    for raw, change in zip(raws, changes):
        raw.change = change * step
        raw.mix, raw.volume = round(raw.mix / step) * step, round(raw.volume / step) * step
        if raw.rate or raw.mix or raw.volume:
            raw.rate = raw.change - raw.mix - raw.volume
    return whole * step


def _fold(parts: list[Part], most: int) -> list[Part]:
    """The largest parts, with the rest as one row, so that nothing is lost."""
    if len(parts) <= most + 1:
        return parts
    rest = parts[most:]

    def add(name: str) -> Number:
        return _same_sum([getattr(p, name) for p in rest])

    shares = [p.share for p in rest if p.share is not None]
    joined = Part(f"{len(rest):,} others", None, None, add("change"), mix=add("mix"), rate=add("rate"), volume=add("volume"),
                  share=math.fsum(shares) if shares else None)
    return [*parts[:most], joined]


def _same_sum(values: Sequence[Number]) -> Number:
    if any(isinstance(v, float) for v in values):
        return math.fsum(float(v) for v in values)
    return sum(values, Decimal(0) if any(isinstance(v, Decimal) for v in values) else 0)


def _float(value: Number | None) -> float | None:
    return None if value is None else float(value)


# A closer look -----------------------------------------------------------------------------------

def _drill(out: Drivers, before: Table, after: Table, value: str, change: Fraction) -> None:
    """Follow the change one level down: inside Delhi, was it one product?"""
    top = out.dimensions[0]
    if top.score < 0.4 or len(top.named) != 1:
        return
    group = top.named[0]
    inside = [_only(t, top.name, group) for t in (before, after)]
    best: tuple[float, str, Part] | None = None
    for other in out.dimensions[1:]:
        cells = _cells(inside[0], inside[1], other.name, value, "")
        parts, total = _split(cells, False, False, Fraction(1))
        if len(parts) < 2 or not total[1] - total[0]:
            continue
        made = _dimension(other.name, parts, total[1] - total[0], "float")
        lead = next((p for p in made.parts if made.named == [p.group]), None)
        if lead and made.score >= 0.4 and (lead.share or 0) >= 0.6 and (best is None or made.score > best[0]):
            best = (made.score, other.name, lead)
    out.path = [(top.name, group)]
    out.path_share = float(exact(next(p for p in top.parts if p.group == group).change) / change)
    if best:
        out.path.append((best[1], best[2].group))
        out.path_share = float(exact(best[2].change) / change)


def _only(table: Table, name: str, group: str) -> Table:
    if not table.columns:
        return table
    place = column(table, name)
    return Table(table.columns, [r for r in table.rows if label(r[place]) == group], kinds=table.kinds)


# Words -------------------------------------------------------------------------------------------

def _notes(out: Drivers, empty: list[bool]) -> None:
    lost = [d for d in out.dimensions if d.missing and abs(float(d.missing)) > 0.005 * max(abs(float(out.change)), 1e-9)]
    if lost:
        out.notes.append(f"The split by {join([d.name for d in lost])} doesn't cover the whole change. Some rows have no value there.")
    if any(empty) and not all(empty):
        out.notes.append(f"There are no rows for the period {'before' if empty[0] else 'after'}. Check that its data has arrived.")
    if out.kind == "rate" and out.dimensions and out.change:
        for dimension in out.dimensions:
            both = [p for p in dimension.parts if p.before is not None and p.after is not None and p.before != p.after]
            against = [p for p in both if (p.after > p.before) != (out.change > 0)]          # type: ignore[operator]
            if len(both) > 1 and len(against) == len(both):
                way = "rose" if out.change < 0 else "fell"
                out.notes.append(f"Every {dimension.name} {way} on its own. The total moved the other way only because the mix changed.")
                break


def _words(out: Drivers, empty: list[bool]) -> str:
    unit = out.unit
    if all(empty):
        return f"There is nothing to compare: both periods have no rows for {out.name}."
    if out.kind == "rate" and not out.dimensions[0].parts:
        return f"{_title(out.name)} can't be compared, because one of the periods has nothing to divide by."
    if not out.change:
        first = f"{_title(out.name)} didn't change: {show(out.after, unit)} in both periods."
        top = out.dimensions[0]
        moves = [p for p in top.parts if p.change][:2]
        if len(moves) == 2:
            one, two = (f"{p.group} {'rose' if p.change > 0 else 'fell'} by {show(abs(p.change), unit)}" for p in moves)
            first += f" Under it, {one} and {two}."
        return first
    way = "rose" if out.change > 0 else "fell"
    size = show(abs(out.change), "points" if out.kind == "rate" and unit == "%" else unit)
    known = out.before is not None and exact(out.before) > 0 and unit != "%"
    relative = f" ({percent(abs(float(exact(out.change) / exact(out.before))))})" if known else ""
    text = [f"{_title(out.name)} {way} by {size}{relative}, from {show(out.before, unit)} to {show(out.after, unit)}."]
    top = out.dimensions[0]
    if out.kind == "rate":
        text += _rate_words(top, out)
    elif top.score >= 0.4 and top.named:
        named = [p for p in top.parts if p.group in top.named]
        together = _same_sum([p.change for p in named])
        share = float(exact(together) / exact(out.change))
        part = f"{percent(share)} of the change" if 0 < share <= 1 else "more than the whole change, so other groups made up for some of it"
        verb = "explains" if len(named) == 1 else "explain"
        text.append(f"By {top.name}, {join([p.group for p in named])} {verb} most of it: {show(together, unit, sign=True)}, {part}.")
        fresh = [p.group for p in named if p.new], [p.group for p in named if p.gone]
        if fresh[0]:
            text.append(f"{join(fresh[0])} had nothing in the period before.")
        if fresh[1]:
            text.append(f"{join(fresh[1])} had nothing in the period after.")
        if len(out.path) > 1:
            text.append(f"Inside {out.path[0][1]}, most of it is {out.path[1][0]} {out.path[1][1]}.")
        even = [d.name for d in out.dimensions[1:] if d.score < 0.15]
        if even:
            text.append(f"It changed about evenly by {join(even)}.")
    else:
        text.append(f"No single group explains it: the change is spread over every {join([d.name for d in out.dimensions])}.")
    return " ".join(text + out.notes)


def _rate_words(top: Dimension, out: Drivers) -> list[str]:
    unit = "points" if out.unit == "%" else out.unit
    mix, own = _same_sum([p.mix for p in top.parts]), _same_sum([p.rate for p in top.parts])
    text = [f"By {top.name}, {show(own, unit, sign=True)} comes from changes inside the groups and {show(mix, unit, sign=True)} "
            "from a different mix of groups."]
    if top.parts:
        first = top.parts[0]
        why = "its own rate" if abs(first.rate) >= abs(first.mix) else "its share of the whole"
        text.append(f"The largest part is {first.group}, {show(first.change, unit, sign=True)}, through {why}.")
    return text


def _title(name: str) -> str:
    return name[:1].upper() + name[1:].replace("_", " ")
