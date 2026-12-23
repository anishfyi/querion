"""Which values are out of the ordinary, given the weekday, the recent level and the usual scatter.

Medians are used throughout, so that one wild value can't hide itself or its neighbours by
widening what counts as normal. `unusual` judges a single new value and is what alerts use.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from querion.analysis.series import SEASONS, regular, time_column, value_column
from querion.analysis.values import AnalysisError, label, numbers, show
from querion.types import Table

USUAL = 3.5             # how many times the usual scatter a value has to be away
LEAST = 8


@dataclass
class Odd:
    """One value that stands out, with what would have been normal."""

    label: str
    value: float
    expected: float
    low: float
    high: float
    score: float                # distance in units of the usual scatter; negative below
    row: int = -1

    @property
    def direction(self) -> str:
        return "up" if self.value > self.expected else "down"


@dataclass
class Outliers:
    enough: bool
    found: list[Odd] = field(default_factory=list)      # the most unusual first
    checked: int = 0
    text: str = ""
    name: str = ""

    def table(self) -> Table:
        rows = [[o.label, o.value, o.expected, o.low, o.high] for o in self.found]
        names = ["when", "value", "expected", "normal from", "normal to"]
        return Table(names, rows, source="calculation", title=f"Unusual values of {self.name}")


@dataclass
class Verdict:
    """Is the newest value out of the ordinary?"""

    unusual: bool
    value: float
    expected: float = 0.0
    low: float = 0.0
    high: float = 0.0
    score: float = 0.0
    enough: bool = True
    direction: str = ""         # "up", "down" or ""


def outliers(
    table: Table, value: str = "", time: str = "", *, sensitivity: float = USUAL, name: str = "", unit: str = "", missing: str = "zero",
) -> Outliers:
    """Find values that stand out over time, or among groups when the table has no dates."""
    dated = bool(time) or _has_dates(table)
    if dated:
        data = regular(table, value, time, missing=missing)
        y, labels = np.array(data.values, dtype=float), [_said(t, data.grain) for t in data.times]
        season = SEASONS[data.grain] if data.grain in ("day", "month", "quarter") else 1
    else:
        column = value or value_column(table)
        name = name or column
        cells = [(i, float(v)) for i, v in enumerate(numbers(table, column)) if v is not None]
        y = np.array([v for _, v in cells], dtype=float)
        labels, season = [label(table.rows[i][0]) for i, _ in cells], 1
    name = name or value or "the values"
    out = Outliers(len(y) >= LEAST, checked=len(y), name=name)
    if not out.enough:
        out.text = f"{len(y)} value{'' if len(y) == 1 else 's'} of {name} {'is' if len(y) == 1 else 'are'} too few to say what is normal."
        return out
    expected = _level(y, season) if dated else np.full(len(y), np.median(y))
    scale = _scatter(y - expected) * (_caution(len(y), season) if dated else 1.0)
    low, high = _normal(expected, scale, sensitivity, y)
    score = _score(y, expected, low, high) * sensitivity
    for i in np.argsort(-np.abs(score), kind="stable"):
        if abs(score[i]) <= sensitivity:
            break
        out.found.append(Odd(labels[i], float(y[i]), float(expected[i]), float(low[i]), float(high[i]), float(score[i]), int(i)))
    out.text = _words(out, unit)
    return out


def unusual(history: Sequence[float], latest: float, *, season: int = 1, sensitivity: float = USUAL, direction: str = "") -> Verdict:
    """Judge `latest` against the values before it, oldest first. `season` is 7 when the values are days.

    `direction` "up" or "down" only reports that side, as in "tell me when refunds go above normal".
    """
    past = np.array([v for v in history if v is not None and math.isfinite(v)], dtype=float)
    latest = float(latest)
    need = max(LEAST, 2 * season)
    if len(past) < need:
        return Verdict(False, latest, enough=False)
    past = past[-max(56, 8 * season):]
    n = len(past)
    rhythm = _rhythm(past - _rolling(past, max(season, 5)), season)
    flat = past - rhythm[np.arange(n) % season]
    # What would have been expected at each past point, using only the points before it.
    window = 2 * season if season > 1 else 10
    said = np.array([np.median(flat[max(0, t - window):t]) for t in range(4, n)])
    misses = flat[4:] - said
    expected = float(np.median(flat[-window:]) + rhythm[n % season])
    if past.min() >= 0:
        expected = max(0.0, expected)
    drift = float(np.median(misses))                        # a steady climb is normal, too
    expected += drift
    caution = _caution(n, season if rhythm.any() else 1)
    middle = np.array([expected])
    low, high = _normal(middle, _scatter(misses - drift) * caution, sensitivity * caution, past, reach=sensitivity)
    score = float(_score(np.array([latest]), middle, low, high)[0]) * sensitivity
    side = "up" if score > 0 else "down" if score < 0 else ""
    odd = abs(score) > sensitivity and (not direction or direction == side)
    return Verdict(odd, latest, expected, float(low[0]), float(high[0]), score, True, side)


# How normal is worked out --------------------------------------------------------------------------

def _has_dates(table: Table) -> bool:
    try:
        time_column(table)
    except AnalysisError:
        return False
    return True


def _rolling(y: np.ndarray, width: int) -> np.ndarray:
    """The median of the values around each point. Near the ends the window leans inwards."""
    n, half = len(y), width // 2
    out = np.empty(n)
    for i in range(n):
        low = min(max(0, i - half), max(0, n - width))
        out[i] = np.median(y[low:low + width])
    return out


def _rhythm(rest: np.ndarray, season: int) -> np.ndarray:
    """What each weekday or month adds. Zero until there are three rounds to learn it from, and zero when it's only noise."""
    if season <= 1 or len(rest) < 3 * season:
        return np.zeros(max(1, season))
    shape = np.array([np.median(rest[k::season]) for k in range(season)])
    shape = shape - np.median(shape)
    before = float(np.mean(np.abs(rest - np.median(rest))))
    left = float(np.mean(np.abs(rest - shape[np.arange(len(rest)) % season])))
    return shape if left <= before * (1 - 1.5 * season / len(rest)) else np.zeros(season)


def _caution(count: int, season: int) -> float:
    """Widen the scatter when it was learned from few values, because then it comes out too small."""
    rounds = count / season
    learned = 1.57 / rounds if season > 1 else 0.0          # the error of a median of that many values
    return (1 + 4 / count) * math.sqrt((1 + learned) / max(0.35, 1 - learned))


def _level(y: np.ndarray, season: int) -> np.ndarray:
    width = max(7, 2 * season + 1 if season > 1 else 9)
    rhythm = _rhythm(y - _rolling(y, max(season, 5)), season)
    flat = y - rhythm[np.arange(len(y)) % len(rhythm)]
    return _rolling(flat, min(width, len(y))) + rhythm[np.arange(len(y)) % len(rhythm)]


def _scatter(rest: np.ndarray) -> float:
    """The usual distance from what was expected."""
    scale = 1.4826 * float(np.median(np.abs(rest)))
    return scale or 1.2533 * float(np.mean(np.abs(rest)))   # zero when more than half the values are exactly as expected


def _normal(
    expected: np.ndarray, scale: float, sensitivity: float, seen: np.ndarray, *, reach: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """From where to where a value is normal."""
    low, high = expected - (reach or sensitivity) * scale, expected + (reach or sensitivity) * scale
    if np.all(seen >= 0):
        if np.all(seen == np.round(seen)):
            # Small counts jump about by chance alone. The square root of a count scatters by one half, whatever its size.
            root = np.sqrt(np.maximum(expected, 0) + 0.375)
            few = expected < 25
            high = np.where(few, np.maximum(high, (root + sensitivity / 2) ** 2 - 0.375), high)
            low = np.where(few, np.minimum(low, np.maximum(0, root - sensitivity / 2) ** 2 - 0.375), low)
        low = np.maximum(0.0, low)
    return low, high


def _score(y: np.ndarray, expected: np.ndarray, low: np.ndarray, high: np.ndarray) -> np.ndarray:
    """Distance from the expected value, where 1 is the edge of normal."""
    off = y - expected
    room = np.where(off > 0, high - expected, expected - low)
    same = np.abs(off) <= 1e-12 * np.maximum(1.0, np.abs(expected))
    return np.where(same, 0.0, np.where(room > 0, off / np.where(room > 0, room, 1.0), np.sign(off) * 99.0))


# Words -------------------------------------------------------------------------------------------

def _words(out: Outliers, unit: str) -> str:
    if not out.found:
        return f"Nothing stands out in {out.checked:,} values of {out.name}."
    many = len(out.found)
    first = [f"{o.label} was {show(_whole(o.value), unit)}, where {show(_round(o.expected), unit)} would be normal" for o in out.found[:3]]
    more = f" {many - 3:,} more also stand out." if many > 3 else ""
    return f"{many:,} of {out.checked:,} values of {out.name} stand{'s' if many == 1 else ''} out. {'. '.join(first)}.{more}"


def _round(value: float) -> float | int:
    return round(value) if abs(value) >= 100 else round(value, 1)


def _whole(value: float) -> float | int:
    return int(value) if float(value).is_integer() else value


def _said(time: dt.datetime, grain: str) -> str:
    if grain == "hour":
        return f"{time.day} {time:%B %Y %H:%M}"
    return f"{time:%B %Y}" if grain in ("month", "quarter") else str(time.year) if grain == "year" else f"{time.day} {time:%B %Y}"
