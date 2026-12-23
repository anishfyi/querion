"""Is the difference real, or could it be chance? For rates (conversion) and for means (order value).

Rates use the score test, or Fisher's exact test when the counts are small, with Newcombe's
interval. Means use Welch's test, which doesn't assume that both groups scatter alike. With
several groups, each is compared with the first and the p-values are corrected (Holm), because
the more one looks, the more one finds.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

from querion.analysis.values import AnalysisError, column, fisher, label, normal_cdf, normal_ppf, number, percent, show, t_cdf, t_ppf
from querion.types import Table


@dataclass
class Group:
    name: str
    count: int
    value: float                    # the rate (0 to 1) or the mean
    hits: int = 0                   # for rates
    spread: float = 0.0             # standard deviation, for means
    middle: float | None = None     # median, when the single values are known


@dataclass
class Pair:
    """One group against the baseline."""

    group: str
    baseline: str
    difference: float
    low: float
    high: float
    chance: float                   # p-value, corrected when there are several groups
    sure: bool
    relative: float | None = None   # difference as a share of the baseline
    needed: int | None = None       # people in each group to settle a difference of this size
    text: str = ""


@dataclass
class Comparison:
    kind: str                       # "rate" or "mean"
    groups: list[Group]
    pairs: list[Pair]
    text: str = ""
    notes: list[str] = field(default_factory=list)
    name: str = ""

    def table(self) -> Table:
        rows = [[p.group, p.baseline, p.difference, p.low, p.high, p.chance, p.sure] for p in self.pairs]
        return Table(["group", "against", "difference", "likely from", "likely to", "chance alone", "sure"], rows, source="calculation",
                     title=f"Difference in {self.name or self.kind}")


def compare(
    table: Table, group: str, value: str = "", *, successes: str = "", trials: str = "", mean: str = "", spread: str = "", count: str = "",
    baseline: str = "", name: str = "", unit: str = "", confidence: float = 0.95,
) -> Comparison:
    """Compare groups. Give one of these:

    value                       one row for each person or order. Yes/no and 0/1 are read as a rate
    successes, trials           one row for each group, already counted
    mean, spread, count         one row for each group: average, standard deviation (sample), number of rows
    """
    if successes and trials:
        kind, groups = "rate", _counted(table, group, successes, trials)
    elif mean and spread and count:
        kind, groups = "mean", _averaged(table, group, mean, spread, count)
    elif value:
        kind, groups = _single(table, group, value)
    else:
        raise AnalysisError("Give `value`, or `successes` and `trials`, or `mean`, `spread` and `count`.")
    if len(groups) < 2:
        raise AnalysisError(f"There is only one group in '{group}', so nothing to compare." if groups else "There are no rows to compare.")
    if baseline:
        found = [g for g in groups if g.name.lower() == baseline.lower()]
        if not found:
            raise AnalysisError(f"There is no group '{baseline}'. The groups are: {', '.join(g.name for g in groups[:12])}.")
        groups = [found[0], *[g for g in groups if g is not found[0]]]
    base, others = groups[0], groups[1:]
    tests = [(_rates if kind == "rate" else _means)(g, base, confidence) for g in others]
    corrected = _holm([t[3] for t in tests])
    out = Comparison(kind, groups, [], name=name or value or ("rate" if kind == "rate" else mean))
    for other, (difference, low, high, _), chance in zip(others, tests, corrected):
        pair = Pair(other.name, base.name, difference, low, high, chance, chance < 1 - confidence and min(base.count, other.count) > 1)
        pair.relative = difference / base.value if base.value > 0 else None
        pair.needed = None if pair.sure else _needed(kind, base, other)
        pair.text = _pair_words(out, pair, base, other, unit)
        out.pairs.append(pair)
    if len(others) > 1:
        out.notes.append(f"Corrected for comparing {len(others)} groups.")
    _look(out, table, group, value)
    out.text = " ".join([p.text for p in out.pairs[:5]] + out.notes)
    return out


# Reading -----------------------------------------------------------------------------------------

def _counted(table: Table, group: str, successes: str, trials: str) -> list[Group]:
    g, s, t = (column(table, c) for c in (group, successes, trials))
    sums: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for row in table.rows:
        hits, tries = number(row[s]), number(row[t])
        if hits is None or tries is None:
            continue
        sums[label(row[g])][0] += int(hits)
        sums[label(row[g])][1] += int(tries)
    for key, (hits, tries) in sums.items():
        if not 0 <= hits <= tries:
            raise AnalysisError(f"{key} has {hits:,} successes in {tries:,} trials, which can't be a rate.")
    return [Group(key, tries, hits / tries, hits) for key, (hits, tries) in sums.items() if tries]


def _averaged(table: Table, group: str, mean: str, spread: str, count: str) -> list[Group]:
    g, m, s, n = (column(table, c) for c in (group, mean, spread, count))
    out = []
    for row in table.rows:
        average, scatter, size = number(row[m]), number(row[s]), number(row[n])
        if average is None or not size:
            continue
        out.append(Group(label(row[g]), int(size), float(average), spread=float(scatter or 0)))
    if len({x.name for x in out}) != len(out):
        raise AnalysisError(f"Send one row for each group in '{group}'.")
    return out


def _single(table: Table, group: str, value: str) -> tuple[str, list[Group]]:
    g, v = column(table, group), column(table, value)
    cells: dict[str, list] = defaultdict(list)
    for row in table.rows:
        found = number(row[v])
        if found is not None:
            cells[label(row[g])].append(found)
    everything = {x for part in cells.values() for x in part}
    if everything and everything <= {0, 1}:
        return "rate", [Group(k, len(p), sum(p) / len(p), int(sum(p))) for k, p in cells.items()]
    out = []
    for key, part in cells.items():
        values = [float(x) for x in part]
        average = math.fsum(values) / len(values)
        scatter = math.sqrt(math.fsum((x - average) ** 2 for x in values) / (len(values) - 1)) if len(values) > 1 else 0.0
        ordered = sorted(values)
        half = len(ordered) // 2
        middle = ordered[half] if len(ordered) % 2 else (ordered[half - 1] + ordered[half]) / 2
        out.append(Group(key, len(values), average, spread=scatter, middle=middle))
    return "mean", out


# Tests -------------------------------------------------------------------------------------------

def _wilson(hits: int, count: int, z: float) -> tuple[float, float]:
    p, square = hits / count, z * z
    middle = (p + square / (2 * count)) / (1 + square / count)
    reach = z * math.sqrt(p * (1 - p) / count + square / (4 * count * count)) / (1 + square / count)
    return max(0.0, middle - reach), min(1.0, middle + reach)


def _rates(one: Group, base: Group, confidence: float) -> tuple[float, float, float, float]:
    z = normal_ppf(0.5 + confidence / 2)
    difference = one.value - base.value
    (l1, u1), (l0, u0) = _wilson(one.hits, one.count, z), _wilson(base.hits, base.count, z)
    low = difference - math.hypot(one.value - l1, u0 - base.value)
    high = difference + math.hypot(u1 - one.value, base.value - l0)
    pooled = (one.hits + base.hits) / (one.count + base.count)
    smallest = min(one.count, base.count) * min(pooled, 1 - pooled)
    if smallest < 10 and one.count + base.count < 200_000:
        return difference, low, high, fisher(one.hits, one.count - one.hits, base.hits, base.count - base.hits)
    error = math.sqrt(pooled * (1 - pooled) * (1 / one.count + 1 / base.count))
    return difference, low, high, 2 * normal_cdf(-abs(difference) / error) if error else 1.0


def _means(one: Group, base: Group, confidence: float) -> tuple[float, float, float, float]:
    difference = one.value - base.value
    if min(one.count, base.count) < 2:
        return difference, -math.inf, math.inf, 1.0
    a, b = one.spread ** 2 / one.count, base.spread ** 2 / base.count
    if not a + b:
        return difference, difference, difference, 1.0 if not difference else 0.0
    freedom = (a + b) ** 2 / (a * a / (one.count - 1) + b * b / (base.count - 1))
    error = math.sqrt(a + b)
    reach = t_ppf(0.5 + confidence / 2, freedom) * error
    return difference, difference - reach, difference + reach, min(1.0, 2 * t_cdf(-abs(difference) / error, freedom))


def _holm(chances: list[float]) -> list[float]:
    order = sorted(range(len(chances)), key=lambda i: chances[i])
    out, highest = [0.0] * len(chances), 0.0
    for place, i in enumerate(order):
        highest = max(highest, min(1.0, chances[i] * (len(chances) - place)))
        out[i] = highest
    return out


def _needed(kind: str, base: Group, other: Group) -> int | None:
    """People in each group so that a difference of this size would be found four times out of five."""
    gap = other.value - base.value
    if not gap:
        return None
    z = normal_ppf(0.975) + normal_ppf(0.8)
    if kind == "rate":
        scatter = base.value * (1 - base.value) + other.value * (1 - other.value)
    else:
        scatter = base.spread ** 2 + other.spread ** 2
    size = z * z * scatter / gap ** 2
    return math.ceil(size) if 1 < size < 1e9 else None


# Words -------------------------------------------------------------------------------------------

def _pair_words(out: Comparison, pair: Pair, base: Group, other: Group, unit: str) -> str:
    def said(value: float) -> str:
        return percent(value) if out.kind == "rate" else show(value, unit)

    def gap(value: float, word: str = " points") -> str:
        return show(value * 100, digits=2 if abs(value) < 0.1 else 1) + word if out.kind == "rate" else show(value, unit)

    if not pair.difference:
        return f"{other.name} and {base.name} are the same: {said(base.value)}."
    way = "higher" if pair.difference > 0 else "lower"
    first = (f"{other.name} is {way} than {base.name}: {said(other.value)} against {said(base.value)}, "
             f"a difference of {gap(abs(pair.difference))}")
    if min(base.count, other.count) < 2:
        return f"{first}. One of them has a single value, so this says nothing yet."
    low, high = sorted((abs(pair.low), abs(pair.high))) if pair.low * pair.high > 0 else (0.0, 0.0)
    if pair.sure:
        how = "is very unlikely to be chance" if pair.chance < 0.01 else "is unlikely to be chance"
        between = f" (likely between {gap(low, '')} and {gap(high)})" if low != high else ""
        return f"{first}{between}. That {how} (p {_p(pair.chance)})."
    more = ""
    if pair.needed and pair.needed > min(base.count, other.count):
        more = f" To settle a difference of this size you need about {_round_up(pair.needed):,} in each group."
    return f"{first}. That could well be chance (p {_p(pair.chance)}), so treat it as no proven difference.{more}"


def _p(chance: float) -> str:
    return "below 0.001" if chance < 0.001 else f"{chance:.3f}" if chance < 0.1 else f"{chance:.2f}"


def _round_up(count: int) -> int:
    size = 10 ** max(0, len(str(count)) - 2)
    return -(-count // size) * size


def _look(out: Comparison, table: Table, group: str, value: str) -> None:
    if out.kind != "mean":
        return
    if any(g.count < 20 for g in out.groups):
        out.notes.append("Some groups have fewer than 20 values, so one odd value can decide it.")
    for g in out.groups:
        if g.middle is not None and g.count >= 20 and g.middle > 0 and g.value > 2 * g.middle:
            out.notes.append(f"A few large values pull the average of {g.name} up. Its middle value is {show(g.middle)}.")
            break
