"""Checks that every figure in an answer comes from something that was read.

A figure passes when it equals a value in one of the results at the precision it is
written with, or follows from a small result by plain arithmetic (a total, a share, a
difference, a change in percent). A figure that comes from nowhere goes back to the
analyst before the answer counts as finished.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np

from querion.types import Table

_SCALES = {
    "k": 1e3, "thousand": 1e3, "hazaar": 1e3, "hazar": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "l": 1e5,
    "m": 1e6, "mn": 1e6, "million": 1e6, "crore": 1e7, "crores": 1e7, "cr": 1e7, "b": 1e9, "bn": 1e9, "billion": 1e9,
}
_FIGURE = re.compile(
    r"(?<![\w.,/:#-])(?P<sign>[-+\u2212])?(?P<money>(?:Rs\.?|INR|USD|EUR|GBP|[₹$€£])\s?)?(?P<sign2>[-\u2212])?"
    r"(?P<digits>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<scale>thousand|hazaar|hazar|lakhs?|lacs?|million|crores?|billion|mn|bn|cr|[kKmMbBL])(?![A-Za-z]))?"
    r"(?P<percent>\s?(?:%|percent\b|per cent\b|percentage points?\b|points?\b|pp\b))?(?![\w]|[.,:/-]\d)",
)
_ABOUT = re.compile(r"(?:about|around|roughly|nearly|almost|over|under|more than|less than|just above|just below|close to|some|approximately|~|≈|kareeb|lagbhag)\s*$", re.I)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_IGNORED = [
    re.compile(p, re.I) for p in (
        r"```.*?```", r"`[^`]*`", r"https?://\S+",
        r"\b\d{4}-\d{2}(?:-\d{2})?(?:[T ]\d{2}:\d{2}(?::\d{2})?)?\b", r"\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b", r"\b\d{1,2}:\d{2}(?::\d{2})?(?:\s?[ap]m)?\b",
        r"\b\d{1,2}\s?[ap]m\b",
        rf"\b\d{{1,2}}(?:st|nd|rd|th)?(?:\s*(?:to|and|-)\s*\d{{1,2}}(?:st|nd|rd|th)?)?\s+(?:of\s+)?{_MONTH}\b(?:,?\s+\d{{4}})?",
        rf"\b{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:\s*(?:to|and|-)\s*\d{{1,2}})?\b(?:,?\s+\d{{4}})?", rf"\b{_MONTH}\s+\d{{4}}\b",
        r"\bFY\s?\d{2,4}(?:\s?-\s?\d{2,4})?\b", r"\b(?:Q[1-4]|H[12]|week|W)\s?\d{0,2}(?:\s+\d{4})?\b", r"\b\d+(?:st|nd|rd|th)\b",
        r"^\s*\d+[.)]\s", r"\b(?:19|20)\d{2}\b(?!\s*(?:orders|customers|units|items|people|%))", r"\bt\d+\b",
    )
]
_SMALL = 12          # "3 stores", "the last 8 weeks": counting words, not figures to trace


@dataclass
class Figure:
    text: str
    value: float
    step: float                 # half of this is how far a true value may be
    percent: bool = False
    start: int = 0
    scale: float = 1.0          # 100,000 for "12.4 lakh"


@dataclass
class Trace:
    read: list[str] = field(default_factory=list)        # stands in a result as it is
    derived: list[str] = field(default_factory=list)     # follows from a small result
    missing: list[str] = field(default_factory=list)     # comes from nowhere

    @property
    def ok(self) -> bool:
        return not self.missing


def figures(text: str) -> list[Figure]:
    """The figures in a text, without dates, times, list numbers and small counts."""
    for pattern in _IGNORED:
        text = pattern.sub(lambda m: " " * len(m.group()), text) if pattern.flags & re.M else re.sub(
            pattern.pattern, lambda m: " " * len(m.group()), text, flags=re.I | re.S | re.M)
    out = []
    for match in _FIGURE.finditer(text):
        digits = match["digits"].replace(",", "")
        scale = _SCALES[match["scale"].lower()] if match["scale"] else 1.0
        value = float(digits) * scale
        plain = not (match["money"] or match["scale"] or match["percent"] or "." in digits)
        if plain and value <= _SMALL:
            continue
        step = scale * 10.0 ** -(len(digits.partition(".")[2]))
        if plain or not match["scale"]:
            whole = digits.rstrip("0") if "." not in digits else digits
            if _ABOUT.search(text[:match.start()]) and "." not in digits:
                step = max(step, 10.0 ** (len(digits) - len(whole)) * scale)
        if match["sign"] in ("-", "\u2212") or match["sign2"]:
            value = -value
        out.append(Figure(match.group().strip(), value, step, bool(match["percent"]), match.start(), scale))
    return out


class Known:
    """Every value the analyst has read, ready to look up. Add results as they come in."""

    def __init__(self, tables: Iterable[Table] = (), said: str = "") -> None:
        self._read: list[np.ndarray] = []
        self._derived: list[np.ndarray] = []
        self._changes: list[np.ndarray] = []
        self._sorted: dict[str, np.ndarray] | None = None
        for table in tables:
            self.add(table)
        if said:
            self.say(said)

    def say(self, text: str) -> None:
        """Figures in the question or in saved readings count as known."""
        self._put(self._read, [f.value for f in figures(text)])

    def add(self, table: Table) -> None:
        columns = []
        for index, kind in enumerate(table.kinds):
            cells = [row[index] for row in table.rows if index < len(row)]
            if kind == "number":
                values = np.array([float(c) if _number(c) else np.nan for c in cells], dtype=float)
                columns.append(values)
                self._put(self._read, values)
            elif kind == "text":
                self._put(self._read, [f.value for c in cells[:2000] if isinstance(c, str) and len(c) < 200 for f in figures(c)])
        self._put(self._read, [len(table.rows)])
        if columns and not table.truncated:
            self._work_out(columns)

    def _work_out(self, columns: list[np.ndarray]) -> None:
        rows = len(columns[0])
        for values in columns:
            clean = values[~np.isnan(values)]
            if not len(clean):
                continue
            total = clean.sum()
            self._put(self._derived, [total, clean.mean(), np.median(clean), clean.max() - clean.min()])
            if total and rows <= 60:
                self._put(self._changes, clean / total * 100)
            if 2 <= len(clean) <= 12:
                self._pairs(clean[:, None], clean[None, :])
            elif len(clean) <= 400:
                self._pairs(clean[1:], clean[:-1])
                self._pairs(clean[-1:], clean[:1])
        if rows <= 60:
            for i, left in enumerate(columns[:12]):
                for right in columns[i + 1:12]:
                    self._pairs(left, right)
                    self._pairs(right, left)

    def _pairs(self, new: np.ndarray, old: np.ndarray) -> None:
        with np.errstate(all="ignore"):
            self._put(self._derived, new - old)
            self._put(self._derived, new / old)
            self._put(self._changes, (new - old) / np.abs(old) * 100)
            self._put(self._changes, new / old * 100)

    def _put(self, into: list[np.ndarray], values: Iterable[float] | np.ndarray) -> None:
        array = np.abs(np.asarray(values if isinstance(values, np.ndarray) else list(values), dtype=float)).ravel()
        array = array[np.isfinite(array)]
        if len(array):
            into.append(array)
            self._sorted = None

    def _ready(self) -> dict[str, np.ndarray]:
        if self._sorted is None:
            self._sorted = {
                name: np.sort(np.concatenate(parts)) if parts else np.empty(0)
                for name, parts in (("read", self._read), ("derived", self._derived), ("changes", self._changes))
            }
        return self._sorted

    def trace(self, text: str) -> Trace:
        out, sets = Trace(), self._ready()
        for figure in figures(text):
            value, reach = abs(figure.value), figure.step / 2
            sizes = {1.0, figure.scale, 100.0 if figure.percent else 1.0}       # a query may already count in lakh, or give 0.14 for 14%
            if any(_near(sets["read"], value / size, reach / size) for size in sizes):
                out.read.append(figure.text)
            elif any(_near(sets["changes" if figure.percent else "derived"], value / size, reach / size) for size in {1.0, figure.scale}):
                out.derived.append(figure.text)
            else:
                out.missing.append(figure.text)
        return out


def _number(cell: object) -> bool:
    return cell is not None and not isinstance(cell, (str, bool, dt.date))


def _near(ordered: np.ndarray, value: float, reach: float) -> bool:
    reach = reach * 1.0001 + abs(value) * 1e-9
    at = int(np.searchsorted(ordered, value - reach))
    return at < len(ordered) and ordered[at] <= value + reach
