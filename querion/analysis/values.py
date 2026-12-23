"""Reading numbers and dates out of a Table, writing them in words, and a little statistics."""

from __future__ import annotations

import datetime as dt
import math
import re
from collections.abc import Sequence
from decimal import Decimal
from fractions import Fraction
from statistics import NormalDist
from typing import Any

from querion.types import Table

Number = int | float | Decimal


class AnalysisError(ValueError):
    """The table can't be used for this. The message says what is missing."""


def column(table: Table, name: str) -> int:
    """The place of a column, whatever its case."""
    if name in table.columns:
        return table.columns.index(name)
    folded = [c.lower() for c in table.columns]
    if folded.count(name.lower()) == 1:
        return folded.index(name.lower())
    raise AnalysisError(f"There is no column '{name}'. This table has: {', '.join(table.columns) or 'no columns'}.")


def number(value: Any) -> Number | None:
    """The number in a cell. Empty cells, text, NaN and infinity are None."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):          # numpy
        value = value.item()
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return value if isinstance(value, int) else None


def numbers(table: Table, name: str) -> list[Number | None]:
    place = column(table, name)
    found = [number(row[place]) for row in table.rows]
    if table.rows and all(v is None for v in found) and any(row[place] is not None for row in table.rows):
        raise AnalysisError(f"The column '{name}' doesn't hold numbers.")
    return found


def exact(value: Number | Fraction | None) -> Fraction:
    return Fraction(0) if value is None else Fraction(value)


def plain(value: Fraction, like: str = "float") -> Number:
    """Back from a Fraction: whole numbers stay whole, and decimals stay decimals when the data had them."""
    if value.denominator == 1:
        return value.numerator
    if like == "int" and abs(value) > 2 ** 53:              # half a unit doesn't matter there, the other digits do
        return round(value)
    if like == "decimal":
        for places in range(1, 31):
            if (value * 10 ** places).denominator == 1:
                return Decimal((value * 10 ** places).numerator).scaleb(-places)
    return float(value)


def kind(values: Sequence[Number | None]) -> str:
    if any(isinstance(v, float) for v in values):
        return "float"
    return "decimal" if any(isinstance(v, Decimal) for v in values) else "int"


def moment(value: Any) -> dt.datetime | None:
    """A date or time in a cell, without its zone. Text in the usual ISO forms counts."""
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day)
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"\d{4}-\d\d", text):
            text += "-01"
        if not re.match(r"\d{4}-\d\d-\d\d", text):
            return None
        try:
            return dt.datetime.fromisoformat(text).replace(tzinfo=None)
        except ValueError:
            return None
    return None


def label(value: Any) -> str:
    """The name of a group. Text from data is shown on one line and never longer than a line."""
    if value is None or value == "":
        return "(empty)"
    if isinstance(value, dt.datetime) and value.time() == dt.time():
        value = value.date()
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text if len(text) <= 80 else text[:77] + "..."


_BEFORE = {"₹", "$", "€", "£", "¥", "₩", "₺", "₦", "R$", "A$", "C$", "US$"}


def show(value: Number | None, unit: str = "", *, digits: int | None = None, sign: bool = False) -> str:
    """A number as people write it: ₹1,205,730, 12.4%, 1,204 orders."""
    if value is None:
        return "no value"
    if digits is None:
        size = abs(value)
        digits = 0 if size == int(size) or size >= 1000 else 1 if size >= 100 else 2 if size >= 1 else 3 if size >= 0.1 else 4
        digits = 2 if digits and unit in _BEFORE else digits
    whole = isinstance(value, int) and digits <= 0                  # a big whole number must not pass through float
    text = f"{abs(value):,d}" if whole else f"{abs(value):,.{digits}f}"
    if "." in text and unit not in _BEFORE:
        text = text.rstrip("0").rstrip(".")
    minus = value < 0 and any(c in "123456789" for c in text)
    front = "-" if minus else "+" if sign and value > 0 else ""
    if unit in _BEFORE:
        return f"{front}{unit}{text}"
    return f"{front}{text}{unit}" if unit in ("", "%") else f"{front}{text} {unit}"


def percent(part: float, *, sign: bool = False) -> str:
    """A share given as 0 to 1, as a percentage."""
    value = part * 100
    size = abs(value)
    return show(value, "%", digits=0 if size >= 10 else 1 if size >= 1 or size == 0 else 2, sign=sign)


def join(words: Sequence[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}" if words else ""


def rounded(values: Sequence[Number | Fraction], digits: int = 0) -> list[Number]:
    """Round so that the rounded values still add up to the rounded total (largest remainder)."""
    step = Fraction(1, 10 ** digits)
    parts = [exact(v) / step for v in values]
    low = [p.numerator // p.denominator for p in parts]
    total = sum(parts, Fraction(0))
    missing = round(total) - sum(low)
    order = sorted(range(len(parts)), key=lambda i: parts[i] - low[i], reverse=True)
    for i in order[:max(0, missing)]:
        low[i] += 1
    return [v if digits == 0 else float(v * step) for v in low]


# Statistics --------------------------------------------------------------------------------------

_NORMAL = NormalDist()


def normal_cdf(z: float) -> float:
    return _NORMAL.cdf(z)


def normal_ppf(p: float) -> float:
    return _NORMAL.inv_cdf(p)


def _beta(a: float, b: float, x: float) -> float:
    """The regularised incomplete beta function, by its continued fraction."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    if x > (a + 1) / (a + b + 2):
        return 1 - _beta(b, a, 1 - x)
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)) / a
    tiny = 1e-300
    c, d = 1.0, 1 - (a + b) * x / (a + 1)
    d = 1 / (d if abs(d) > tiny else tiny)
    out = d
    for m in range(1, 400):
        for top in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)), -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1 + top * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + top / c
            c = c if abs(c) > tiny else tiny
            out *= c * d
        if abs(c * d - 1) < 1e-14:
            break
    return front * out


def t_cdf(t: float, freedom: float) -> float:
    if freedom > 1e6:
        return normal_cdf(t)
    tail = 0.5 * _beta(freedom / 2, 0.5, freedom / (freedom + t * t))
    return 1 - tail if t > 0 else tail


def t_ppf(p: float, freedom: float) -> float:
    if p == 0.5:
        return 0.0
    if p < 0.5:
        return -t_ppf(1 - p, freedom)
    low, high = 0.0, 2.0
    while t_cdf(high, freedom) < p and high < 1e8:
        high *= 2
    for _ in range(80):
        middle = (low + high) / 2
        low, high = (middle, high) if t_cdf(middle, freedom) < p else (low, middle)
    return (low + high) / 2


def fisher(a: int, b: int, c: int, d: int) -> float:
    """Two-sided exact test for the table [[a, b], [c, d]]: the chance of a split this uneven or more."""
    row, other, col = a + b, c + d, a + c
    everything = row + other

    def log_choose(n: int, k: int) -> float:
        return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)

    def chance(x: int) -> float:
        return log_choose(row, x) + log_choose(other, col - x) - log_choose(everything, col)

    seen = chance(a)
    ways = [chance(x) for x in range(max(0, col - other), min(row, col) + 1)]
    return min(1.0, math.fsum(math.exp(w) for w in ways if w <= seen + 1e-7))
