"""Numbers and dates as people read them.

The same value must read the same on a chart, a slide, a page and a spreadsheet,
so every part of the outputs takes its words from here. Nothing is rounded more
than its label says: a short number keeps three figures, a full one keeps them all.
"""

from __future__ import annotations

import datetime as dt
import decimal
import math
import re
from collections.abc import Sequence
from typing import Any

MINUS = "\u2212"
SYMBOLS = {
    "INR": "₹",
    "RS": "₹",
    "RS.": "₹",
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "JPY": "¥",
    "CNY": "¥",
    "KRW": "₩",
    "TRY": "₺",
    "RUB": "₽",
    "VND": "₫",
    "NGN": "₦",
    "PHP": "₱",
    "UAH": "₴",
    "ILS": "₪",
    "KZT": "₸",
    "THB": "฿",
}
_PREFIXES = set(SYMBOLS.values()) | {
    "$",
    "A$",
    "C$",
    "S$",
    "NZ$",
    "HK$",
    "US$",
    "R$",
    "Rp",
    "RM",
    "R",
    "AED",
    "SAR",
    "CHF",
    "SEK",
    "NOK",
    "DKK",
    "PLN",
}
_WESTERN = [(1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")]
_INDIAN = [(1e7, "Cr"), (1e5, "L")]
_LONG = {"T": " trillion", "B": " billion", "M": " million", "K": " thousand", "Cr": " crore", "L": " lakh"}

_grouping = "western"


def use(grouping: str) -> None:
    """Set how numbers are grouped everywhere: "western" (1.2M) or "indian" (12 lakh)."""
    global _grouping
    if grouping not in ("western", "indian"):
        raise ValueError("Numbers can be grouped as western or indian.")
    _grouping = grouping


def grouping(choice: str = "") -> str:
    return choice or _grouping


def clean(value: Any) -> float | None:
    """A number that can be drawn, or None for a gap."""
    if value is None or isinstance(value, bool):
        return None if value is None else float(value)
    if isinstance(value, (int, float, decimal.Decimal)):
        out = float(value)
        return out if math.isfinite(out) else None
    if isinstance(value, str):
        try:
            out = float(value.replace(",", ""))
        except ValueError:
            return None
        return out if math.isfinite(out) else None
    return None


def split_unit(unit: str) -> tuple[str, str, str]:
    """The unit as (before the number, after the number, a word for the caption)."""
    unit = (unit or "").strip()
    if not unit:
        return "", "", ""
    head, _, rest = unit.partition(" ")
    symbol = SYMBOLS.get(head.upper(), head)
    if symbol in _PREFIXES:
        gap = "\u00a0" if symbol[-1].isalpha() else ""
        return symbol + gap, f"\u00a0{rest}" if rest else "", ""
    if unit == "%" or unit.lower() in ("percent", "per cent"):
        return "", "%", ""
    if unit[0] in _PREFIXES:  # "₹/order"
        return unit[0], unit[1:], ""
    if len(unit) <= 3 or unit in ("mins", "°C", "°F"):
        return "", f"\u00a0{unit}", ""
    return "", "", unit


def group(digits: str, choice: str = "") -> str:
    """Put separators in a run of digits: 12,345,678 or 1,23,45,678."""
    if grouping(choice) == "indian" and len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while head:
            parts.append(head[-2:])
            head = head[:-2]
        return ",".join(reversed(parts)) + "," + tail
    return f"{int(digits):,}"


def _plain(value: float, decimals: int, choice: str, trim: bool = True) -> str:
    text = str(
        decimal.Decimal(repr(abs(float(value)))).quantize(decimal.Decimal(1).scaleb(-decimals), decimal.ROUND_HALF_UP)
    )  # 1.095 is 1.10
    whole, _, part = text.partition(".")
    if trim:
        part = part.rstrip("0")
    return group(whole, choice) + (f".{part}" if part else "")


def _sign(value: float, text: str) -> str:
    return MINUS if value < 0 and re.search(r"[1-9]", text) else ""


def step_of(value: float, choice: str = "") -> tuple[float, str]:
    """What to divide by, and the letter that says so."""
    size = abs(value)
    for limit, letter in _INDIAN if grouping(choice) == "indian" else _WESTERN:
        if letter == "K" and size < 9999.5:
            break
        if size >= limit * 0.9995:
            return limit, letter
    return 1.0, ""


def _decimals(value: float) -> int:
    size = abs(value)
    if size == 0 or size >= 99.95:
        return 0
    if size >= 9.995:
        return 1
    if size >= 0.995:
        return 2
    return min(8, 2 - math.floor(math.log10(size)))


def short(value: float | None, unit: str = "", *, numbers: str = "", like: float | None = None, long: bool = False) -> str:
    """₹1.21M. `like` keeps the scale of another number, so that a figure can count up to it."""
    if value is None:
        return ""
    before, after, _ = split_unit(unit)
    by, letter = step_of(value if like is None else like, numbers)
    scaled = value / by
    goal = (value if like is None else like) / by
    if letter or after == "%":
        places = (
            _decimals(goal) if after != "%" else (0 if abs(goal) >= 99.95 or float(goal).is_integer() else 1 if abs(goal) >= 0.95 else 2)
        )
    elif float(goal).is_integer():
        places = 0
    elif abs(goal) >= 999.5:
        places = 0
    elif before and abs(goal) < 999.5:
        places = 2 if abs(goal) < 99.995 else 0
    else:
        places = _decimals(goal)
    keep = bool(before) and not letter and places == 2 and abs(goal) >= 0.01  # ₹12.50, not ₹12.5
    text = _plain(scaled, places, numbers, trim=not keep and like is None)
    return f"{_sign(value, text)}{before}{text}{_LONG[letter] if long and letter else letter}{after}"


def full(value: float | None, unit: str = "", *, numbers: str = "", word: bool = False) -> str:
    """₹1,205,730. Every figure before the point, and up to two after it."""
    if value is None:
        return ""
    before, after, name = split_unit(unit)
    if float(value).is_integer():
        places = 0
    elif abs(value) >= 0.995:
        places = 2
    else:
        places = min(8, 2 - math.floor(math.log10(abs(value))))
    text = _plain(value, places, numbers, trim=not (before and places == 2))
    return f"{_sign(value, text)}{before}{text}{after}{f' {name}' if word and name else ''}"


def ticks(low: float, high: float, count: int) -> list[float]:
    """Round steps that cover low to high, about `count` of them."""
    if high <= low:
        high = low + (abs(low) or 1)
    rough = (high - low) / max(1, count)
    power = 10 ** math.floor(math.log10(rough))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= rough * 0.999)
    first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
    return [round(i * step, 12) for i in range(first, last + 1)]


def tick_labels(values: Sequence[float], unit: str = "", *, numbers: str = "") -> list[str]:
    """One style for the whole axis: the same letter and enough decimals to tell steps apart."""
    if not values:
        return []
    before, after, _ = split_unit(unit)
    top = max(abs(v) for v in values)
    by, letter = step_of(top, numbers)
    step = min((abs(b - a) for a, b in zip(values, values[1:])), default=top) or 1
    if letter and step < by * 0.999:  # 200K, 400K ... 1M, the way people say it
        each = [short(v, unit, numbers=numbers) for v in values]
        if all(abs(v / (n := step_of(v, numbers)[0]) - round(v / n, 2)) < 1e-9 for v in values) and len(set(each)) == len(each):
            return each
    places = next((d for d in range(0, 9) if abs(round(step / by, d) - step / by) < step / by * 1e-6), 8)
    out = []
    for value in values:
        text = _plain(value / by, places, numbers)
        zero = not re.search(r"[1-9]", text)
        out.append(f"{_sign(value, text)}{before}{text}{'' if zero else letter}{after}")
    return out


# ---- dates ----

_ISO = re.compile(r"^(\d{4})-(\d{2})(?:-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?)?$")
_PERIOD = re.compile(
    r"^(?:(?:week|wk|w|day|month|quarter|q|h|fy|cw|step|stage)[ -]?\d+|\d{1,2}(?::\d{2})?(?: ?[ap]m)?|\d+ ?(?:-|to) ?\d+|\d+\+|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|mon|tue|wed|thu|fri|sat|sun)[a-z]*)\b",
    re.I,
)
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def as_time(value: Any) -> dt.datetime | None:
    """A date in any of the shapes a chart can hold, without a time zone."""
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day)
    if isinstance(value, str) and (found := _ISO.match(value.strip())):
        year, month, day, hour, minute, second = (int(g) if g else 0 for g in found.groups())
        try:
            return dt.datetime(year, month, day or 1, hour, minute, second)
        except ValueError:
            return None
    return None


def times(xs: Sequence[Any]) -> list[dt.datetime] | None:
    """The x values as times when every one of them is a date."""
    out = [as_time(x) for x in xs]
    return [t for t in out if t] if out and all(out) else None


def day(value: dt.date) -> str:
    return f"{value.day} {_MONTHS[value.month - 1]}"


def pace(moments: Sequence[dt.datetime]) -> str:
    """How far apart the dates are: hour, day, month, quarter or year."""
    if any(m.hour or m.minute for m in moments):
        return "hour"
    if len(moments) < 2 or any(m.day != 1 for m in moments):
        return "day"
    ordered = sorted(moments)
    gap = min((b - a).days for a, b in zip(ordered, ordered[1:]))
    if gap >= 360 and all(m.month == ordered[0].month for m in moments):
        return "year" if ordered[0].month == 1 else "month"
    return "quarter" if gap >= 89 else "month" if gap >= 28 else "day"


def x_labels(xs: Sequence[Any]) -> list[tuple[str, str]]:
    """A short label for each x, with a second line where the year or day changes."""
    moments = times(xs)
    if moments:
        rhythm, out, last = pace(moments), [], None
        years = len({m.year for m in moments}) > 1
        for m in moments:
            if rhythm == "year":
                out.append((str(m.year), ""))
                continue
            if rhythm == "hour":
                turn = m.date()
                main, sub = f"{m.hour:02d}:{m.minute:02d}", day(m)
                sub = sub if len({x.date() for x in moments}) > 1 else ""
            else:
                turn = m.year
                main = {"month": _MONTHS[m.month - 1], "quarter": f"{_MONTHS[m.month - 1]}-{_MONTHS[(m.month + 1) % 12]}"}.get(
                    rhythm, day(m)
                )
                sub = str(m.year) if years or rhythm in ("month", "quarter") else ""
            out.append((main, sub if turn != last else ""))
            last = turn
        return out
    return [(word(x), "") for x in xs]


def long_label(x: Any, xs: Sequence[Any] = ()) -> str:
    """The whole date, for a tooltip or a table."""
    moment = as_time(x)
    if not moment:
        return word(x)
    rhythm = pace(times(xs) or [moment])
    if rhythm == "year":
        return str(moment.year)
    if rhythm == "month":
        return f"{_MONTHS[moment.month - 1]} {moment.year}"
    if rhythm == "quarter":
        return f"{_MONTHS[moment.month - 1]} to {_MONTHS[(moment.month + 1) % 12]} {moment.year}"
    return f"{day(moment)} {moment.year}" + (f", {moment.hour:02d}:{moment.minute:02d}" if rhythm == "hour" else "")


def word(x: Any) -> str:
    if x is None or x == "":
        return "(blank)"
    if isinstance(x, bool):
        return "Yes" if x else "No"
    if isinstance(x, (int, float, decimal.Decimal)):
        value = float(x)
        return str(int(value)) if value.is_integer() and 1000 <= value < 3000 else full(value)  # 2026 is a year
    return " ".join(str(x).split())


def in_order(xs: Sequence[Any]) -> bool:
    """True when the x values follow one another, so that some labels can be left out."""
    if times(xs):
        return True
    if all(isinstance(x, (int, float, decimal.Decimal)) and not isinstance(x, bool) for x in xs):
        return True
    return bool(xs) and all(isinstance(x, str) and _PERIOD.match(x.strip()) for x in xs)


def same(a: Any, b: Any) -> bool:
    """Is this the x value that was meant? Dates may have become text on the way."""
    first, second = as_time(a), as_time(b)
    if first and second:
        return first == second
    return a == b or word(a).casefold() == word(b).casefold()


def moment(value: dt.datetime | dt.date | None) -> str:
    """23 December 2026, 09:00"""
    if value is None:
        return ""
    text = f"{value.day} {value.strftime('%B')} {value.year}"
    if isinstance(value, dt.datetime):
        text += f", {value.hour:02d}:{value.minute:02d}"
        if value.tzinfo and (zone := value.tzname()):
            text += f" {zone}"
    return text


# ---- table cells ----

_NAME = re.compile(
    r"(?:^|_|\s)(?:id|ids|year|code|pin|pincode|zip|postcode|phone|mobile|sku|no|number|ref|reference|invoice|hsn|gstin)$", re.I
)


def is_name(column: str) -> bool:
    """Is this number a name, such as an order id or a year? Then it takes no separators and no total."""
    return bool(_NAME.search(re.sub(r"(?<=[a-z])(?=[A-Z])", "_", str(column).strip())))


_ONLY = re.compile(
    r"(^|[_ ])(avg|average|mean|median|rate|ratio|share|percent|percentage|pct|price|per|min|max|minimum|maximum|lat|latitude|"
    r"lng|lon|longitude|score|rank|rating|index|age|margin|balance|temperature|growth|change)([_ ]|$)|%",
    re.I,
)


def sums(column: str) -> bool:
    """Does a total of this column say anything? Averages, rates, prices and ids don't add up."""
    return not is_name(column) and not _ONLY.search(re.sub(r"(?<=[a-z])(?=[A-Z])", "_", str(column).strip()))


def cell(value: Any, column: str = "", *, numbers: str = "") -> str:
    """One value of a table, as people read it."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dt.datetime):
        text = f"{day(value)} {value.year}"
        return text if not (value.hour or value.minute or value.second) else f"{text}, {value.hour:02d}:{value.minute:02d}"
    if isinstance(value, dt.date):
        return f"{day(value)} {value.year}"
    if isinstance(value, (int, float, decimal.Decimal)):
        if is_name(column) and float(value).is_integer():
            return str(int(value))
        return full(clean(value), numbers=numbers)
    return str(value)
