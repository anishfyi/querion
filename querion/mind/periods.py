"""Turns words such as "last week" or "pichle mahine" into an exact start and end.

Everything is worked out on the company's own calendar: its time zone, the day its week
starts and the month its financial year starts. A phrase that isn't fully understood gives
nothing, because a wrong period makes a right query answer the wrong question.

    calendar = Calendar("Asia/Kolkata", year_starts=4)
    calendar.read("last week")          Period(14 to 20 December 2026)
    calendar.find("sales in Nov vs Oct")   two periods, with their place in the text
    calendar.before(period)             the same length, one step earlier
"""

from __future__ import annotations

import calendar as _cal
import datetime as dt
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if TYPE_CHECKING:
    from querion.config import Config

UTC = dt.UTC
DAY = dt.timedelta(days=1)

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@dataclass(frozen=True)
class Period:
    """From `start` up to, but not including, `end`. Both carry the company's time zone."""

    start: dt.datetime
    end: dt.datetime
    name: str = ""              # what it was called: "last week"
    grain: str = "range"        # hour, day, week, month, quarter, half, year, fyear or range
    count: int = 1              # how many of the grain
    over: bool = True           # False while it is still running, so its figures will still grow
    cut: bool = False           # True when `end` is now instead of the end of the grain
    future: bool = False        # it hasn't started
    doubt: str = ""             # set when the words can be read in two ways; says how they were read

    @property
    def last_day(self) -> dt.date:
        return (self.end.replace(tzinfo=None) - dt.timedelta(microseconds=1)).date()

    @property
    def days(self) -> int:
        """Calendar days it touches."""
        return (self.last_day - self.start.date()).days + 1

    @property
    def label(self) -> str:
        """The dates in words: "14 to 20 December 2026"."""
        first, last = self.start.date(), self.last_day
        if self.grain == "hour" and self.end.replace(tzinfo=None) - self.start.replace(tzinfo=None) < 7 * DAY:
            return f"{_day(first)}, {self.start:%H:%M} to {_day(self.end.date())}, {self.end:%H:%M}"
        ends_month = (last + DAY).day == 1
        if first.day == 1 and ends_month and not self.cut:
            if (first.year, first.month) == (last.year, last.month):
                return f"{MONTHS[first.month - 1]} {first.year}"
            if first.month == 1 and last.month == 12:
                return str(first.year) if first.year == last.year else f"{first.year} to {last.year}"
            left = MONTHS[first.month - 1] + ("" if first.year == last.year else f" {first.year}")
            return f"{left} to {MONTHS[last.month - 1]} {last.year}"
        if first == last:
            return _day(first)
        if (first.year, first.month) == (last.year, last.month):
            return f"{first.day} to {_day(last)}"
        if first.year == last.year:
            return f"{first.day} {MONTHS[first.month - 1]} to {_day(last)}"
        return f"{_day(first)} to {_day(last)}"

    def __str__(self) -> str:
        return f"{self.name} ({self.label})" if self.name and self.name.lower() != self.label.lower() else self.label


@dataclass(frozen=True)
class Found:
    """A period, and the part of the text that named it."""

    period: Period
    start: int
    end: int


def _day(day: dt.date) -> str:
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


# Words ------------------------------------------------------------------------------------------

_B, _E = r"(?<![\w\u0900-\u097F])", r"(?:'s)?(?![\w\u0900-\u097F])"

_UNITS = {
    "hour": "hour|hours|hrs|hr|ghante|ghanta|घंटे|घंटा",
    "day": "day|days|din|dino|दिन|दिनों",
    "week": "week|weeks|wk|wks|hafte|hafta|haftey|hafton|hafte|saptah|हफ्ते|हफ्ता|हफ़्ते|हफ़्ता|सप्ताह",
    "month": "month|months|mahine|mahina|maheene|maheena|mahino|mahinon|महीने|महीना|महीनों",
    "quarter": "quarter|quarters|qtr|qtrs|timahi|तिमाही",
    "fyear": r"financial years?|fiscal years?|fin years?|fy|वित्त वर्ष|vitt varsh",
    "year": "year|years|yr|yrs|saal|sal|साल|वर्ष",
}
_UNIT = "(?:" + "|".join(sorted((w for words in _UNITS.values() for w in words.split("|")), key=len, reverse=True)) + ")"

_NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "couple of": 2, "a couple of": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14, "fifteen": 15, "twenty": 20,
    "thirty": 30, "sixty": 60, "ninety": 90,
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "che": 6, "saat": 7,
    "aath": 8, "nau": 9, "das": 10, "barah": 12, "pandrah": 15, "bees": 20, "tees": 30, "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5,
    "पाँच": 5, "छह": 6, "सात": 7, "दस": 10,
}
_NUMBER = r"(?:\d{1,4}|" + "|".join(sorted(_NUMBERS, key=len, reverse=True)) + ")"

_MONTH_OF = {name.lower(): i + 1 for i, name in enumerate(MONTHS)}
_MONTH_OF |= {name[:3].lower(): i + 1 for i, name in enumerate(MONTHS)} | {"sept": 9}
_MONTH_OF |= {
    "जनवरी": 1, "फरवरी": 2, "फ़रवरी": 2, "मार्च": 3, "अप्रैल": 4, "मई": 5, "जून": 6, "जुलाई": 7,
    "अगस्त": 8, "सितंबर": 9, "अक्टूबर": 10, "नवंबर": 11, "दिसंबर": 12,
}
_MONTH = "(?:" + "|".join(sorted(_MONTH_OF, key=len, reverse=True)) + r")\.?"

_DAY_OF = {name.lower(): i for i, name in enumerate(WEEKDAYS)}
_DAY_OF |= {
    "somvar": 0, "somwar": 0, "mangalvar": 1, "mangalwar": 1, "budhvar": 2, "budhwar": 2, "guruvar": 3, "guruwar": 3,
    "shukravar": 4, "shukrawar": 4, "shanivar": 5, "shaniwar": 5, "ravivar": 6, "raviwar": 6, "itvaar": 6, "itwar": 6,
    "सोमवार": 0, "मंगलवार": 1, "बुधवार": 2, "गुरुवार": 3, "शुक्रवार": 4, "शनिवार": 5, "रविवार": 6,
}
_WEEKDAY = "(?:" + "|".join(sorted(_DAY_OF, key=len, reverse=True)) + ")"

_LAST = r"(?:last|previous|prev|past|prior|pichle|pichhle|pichley|pichla|pichhla|pichli|pichhli|gaye|beete|पिछले|पिछला|पिछली|बीते|गए)"
_THIS = r"(?:this|the current|current|is|iss|isi|इस|इसी)"
_NEXT = r"(?:next|coming|upcoming|agle|agla|agli|अगले|अगला|अगली)"
_FULL = r"(?:(?:full|complete|completed|whole|entire|calendar|poore|pure|पूरे)\s+)?"
_SO_FAR = r"(?:\s+(?:so far|to date|till date|till now|until now|up to now|ab tak|abhi tak|aaj tak|अब तक|आज तक))"
_YEAR = r"(?:(?:19|20)\d\d)"
_ORDINAL = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4}
_ORD = "(?:" + "|".join(_ORDINAL) + ")"

_DATE = (
    rf"(?:{_YEAR}-\d\d-\d\d"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?(?:\s+|-)(?:of\s+)?{_MONTH}(?:(?:,?\s+|-){_YEAR}|\s*'\d\d)?"
    rf"|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?!\d|\s*[-\u2013]\s*\d|\s+(?:to|till)\s+\d)(?:,?\s+{_YEAR})?"
    r"|\d{1,2}[/.]\d{1,2}[/.](?:20)?\d\d)"
)
_NOW_WORD = r"(?:now|today|date|aaj|abhi|ab|yesterday|kal|आज|अब)"
_TO = r"(?:\s*(?:-|\u2013|\u2014|\bto\b|\btill\b|\buntil\b|\bthrough\b|\bthru\b|\bse\b|से)\s*)"

# What can stand around a period without changing it.
_FILLER = frozenset("""in for during over on the of from within at as ka ke ki ko mein me main mai में का के की को period month year week only
    sirf bas and upto time""".split()) - {"only", "and", "upto"}


def _fold(text: str) -> str:
    """Lower case with every character still in its place."""
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u00a0", " ")
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in text)


class _Blocked(Exception):
    """The words name a time, but not one that can be read safely."""


class Calendar:
    """The company's calendar. `now` can be given to every call, so a result can be repeated."""

    def __init__(self, timezone: str = "UTC", *, week_starts: str = "monday", year_starts: int = 1) -> None:
        try:
            self.zone = ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"'{timezone}' isn't a time zone. Use a name such as Asia/Kolkata or Europe/London.") from exc
        starts = [i for i, day in enumerate(WEEKDAYS) if day.lower().startswith(week_starts.lower()[:3])]
        if not starts:
            raise ValueError(f"'{week_starts}' isn't a day of the week.")
        if not 1 <= int(year_starts) <= 12:
            raise ValueError("The financial year has to start in a month from 1 to 12.")
        self.timezone, self.week_starts, self.year_starts = timezone, starts[0], int(year_starts)
        self._rules = [(re.compile(_B + pattern + _E), rule) for pattern, rule in self._patterns()]

    @classmethod
    def from_config(cls, config: Config) -> Calendar:
        return cls(config.timezone, week_starts=config.week_starts, year_starts=config.year_starts)

    # Moments ------------------------------------------------------------------------------------

    def now(self, now: dt.datetime | None = None) -> dt.datetime:
        if now is None:
            return dt.datetime.now(self.zone)
        return now.replace(tzinfo=self.zone) if now.tzinfo is None else now.astimezone(self.zone)

    def at(self, day: dt.date | dt.datetime) -> dt.datetime:
        """Local midnight, or that local time. A time that a clock change skips becomes the first moment after it."""
        naive = day if isinstance(day, dt.datetime) else dt.datetime(day.year, day.month, day.day)
        here = naive.replace(tzinfo=self.zone)
        real = here.astimezone(UTC).astimezone(self.zone)
        return here if real.replace(tzinfo=None) == naive else real

    def _span(
        self, first: dt.date, after: dt.date, now: dt.datetime, name: str = "", grain: str = "range", count: int = 1, doubt: str = "",
    ) -> Period:
        start, end, moment = self.at(first), self.at(after), _instant(now)
        return Period(start, end, name, grain, count, over=_instant(end) <= moment, future=_instant(start) > moment, doubt=doubt)

    # Building blocks ----------------------------------------------------------------------------

    def floor(self, day: dt.date, grain: str) -> dt.date:
        """The first day of the week, month, quarter or year that holds `day`."""
        if grain == "week":
            return day - DAY * ((day.weekday() - self.week_starts) % 7)
        if grain == "month":
            return day.replace(day=1)
        if grain == "quarter":
            return _months(day.replace(day=1), -((day.month - self.year_starts) % 3))
        if grain == "half":
            return _months(day.replace(day=1), -((day.month - self.year_starts) % 6))
        if grain == "fyear":
            return _months(day.replace(day=1), -((day.month - self.year_starts) % 12))
        if grain == "year":
            return dt.date(day.year, 1, 1)
        return day

    def step(self, day: dt.date, grain: str, count: int) -> dt.date:
        if grain == "week":
            return day + 7 * count * DAY
        months = {"month": 1, "quarter": 3, "half": 6, "year": 12, "fyear": 12}.get(grain)
        return _months(day, months * count) if months else day + count * DAY

    def unit(self, grain: str, back: int = 0, now: dt.datetime | None = None, *, count: int = 1, name: str = "") -> Period:
        """`back` steps before the running one: unit("week") is this week, unit("week", 1) is last week."""
        moment = self.now(now)
        first = self.step(self.floor(moment.date(), grain), grain, -back)
        return self._span(first, self.step(first, grain, count), moment, name, grain, count)

    def last(self, count: int, grain: str, now: dt.datetime | None = None, *, name: str = "") -> Period:
        """The last full days, weeks or months. The running one isn't in it."""
        return self.unit(grain, count, now, count=count, name=name or f"last {count} {grain}s")

    def so_far(self, period: Period, now: dt.datetime | None = None) -> Period:
        """The part that has happened. A period that is over comes back as it is."""
        moment = self.now(now)
        if _instant(period.end) <= _instant(moment) or _instant(period.start) >= _instant(moment):
            return period
        name = period.name if not period.name or "so far" in period.name else f"{period.name} so far"
        return replace(period, end=moment, cut=True, over=False, name=name)

    def split(self, period: Period, grain: str, now: dt.datetime | None = None) -> list[Period]:
        """The weeks, months and so on inside a period. The first and last can be shorter."""
        moment, out = self.now(now), []
        first = period.start.date()
        while first <= period.last_day and len(out) < 5000:
            after = self.step(self.floor(first, grain), grain, 1)
            piece = self._span(first, after, moment, "", grain)
            if _instant(piece.end) > _instant(period.end):
                piece = replace(piece, end=period.end, cut=True)
            out.append(piece)
            first = after
        return out

    # Comparisons --------------------------------------------------------------------------------

    def before(self, period: Period) -> Period:
        """The period to compare with: the same part of the one before, 1 to 23 November for 1 to 23 December."""
        first, last = period.start.date(), period.last_day
        grain = period.grain
        if grain == "range" and first.day == 1 and (first.year, first.month) == (last.year, last.month):
            grain = "month"
        if grain in ("hour", "range"):
            if grain == "range" and not period.cut:
                return self._like(period, first - period.days * DAY, first, "the same number of days before")
            length = _instant(period.end) - _instant(period.start)
            if grain == "hour":
                start = (_instant(period.start) - length).astimezone(self.zone)
                return replace(period, start=start, end=period.start, name="the hours before", over=True, cut=False)
            return self._part(period, first - period.days * DAY, "the same number of days before")
        shifted = self.step(first, grain, -period.count)
        word = {"fyear": "year", "half": "half year"}.get(grain, grain)
        name = f"the {word} before" if period.count == 1 else f"the {period.count} {word}s before"
        whole = self.step(first, grain, period.count) == last + DAY and not period.cut
        if whole:
            return self._like(period, shifted, first, name)
        part = self._part(period, shifted, f"the same part of {name}")
        if _instant(part.end) > _instant(period.start) or (grain == "month" and part.last_day >= first):
            # The month before is too short, so take as many days right before this one.
            part = self._part(period, first - period.days * DAY, f"the {period.days} days before")
        return part

    def last_year(self, period: Period) -> Period:
        """The same dates a year earlier. Weeks move by 52 weeks, so that Mondays meet Mondays."""
        first = period.start.date()
        shifted = first - 364 * DAY if period.grain == "week" else _months(first, -12)
        name = f"{period.name or 'the same dates'}, a year earlier"
        if period.cut:
            if period.grain == "week":
                return self._part(period, shifted, name)
            clock = period.end.replace(tzinfo=None)
            day = _months(clock.date(), -12)
            return replace(period, start=self.at(shifted), end=self.at(dt.datetime.combine(day, clock.time())), name=name, over=True)
        after = period.last_day + DAY
        ends = after - 364 * DAY if period.grain == "week" else _months(period.last_day, -12) + DAY
        if after.day == 1 and period.grain != "week":           # a period that ends a month still ends it, also in February
            ends = _months(after, -12)
        return self._like(period, shifted, ends, name)

    def _like(self, period: Period, first: dt.date, after: dt.date, name: str) -> Period:
        return replace(period, start=self.at(first), end=self.at(after), name=name, over=True, cut=False, future=False, doubt="")

    def _part(self, period: Period, first: dt.date, name: str) -> Period:
        """As long as `period` by the clock on the wall, so a clock change doesn't move the last hour."""
        length = period.end.replace(tzinfo=None) - period.start.replace(tzinfo=None)
        end = self.at(dt.datetime.combine(first, dt.time()) + length)
        return replace(period, start=self.at(first), end=end, name=name, over=True, cut=True, future=False, doubt="")

    # Reading ------------------------------------------------------------------------------------

    def read(self, text: str, now: dt.datetime | None = None, *, of: Period | None = None) -> Period | None:
        """The one period that the whole text names, or None. `of` is what "same period last year" points at."""
        found = self.find(text, now, of=of)
        if len(found) != 1:
            return None
        rest = _fold(text[:found[0].start] + " " + text[found[0].end:])
        if set(re.findall(r"[\w\u0900-\u097F]+", rest)) - _FILLER:
            return None
        return found[0].period

    def find(self, text: str, now: dt.datetime | None = None, *, of: Period | None = None) -> list[Found]:
        """Every period in the text, in order. Longer readings win over shorter ones inside them."""
        moment, folded = self.now(now), _fold(text)
        taken: list[tuple[int, int, Period | None, re.Match[str]]] = []
        hits = [(m, rule) for pattern, rule in self._rules for m in pattern.finditer(folded)]
        for match, rule in sorted(hits, key=lambda h: (h[0].start() - h[0].end(), h[0].start())):
            start, end = match.span()
            if any(start < b and end > a for a, b, _, _ in taken):
                continue
            try:
                period = rule(match, moment)
            except _Blocked:
                period = None
            except (ValueError, OverflowError):
                continue
            else:
                if period is None:
                    continue
            taken.append((start, end, period, match))
        taken.sort(key=lambda t: t[0])
        out: list[Found] = []
        for start, end, period, match in taken:
            if period is not None and period.grain == "same":
                base = of or (out[-1].period if out else None)
                if base is None and period.name:
                    base = self.unit(period.name, 0, moment, name=f"this {period.name}")
                period = self.last_year(base) if base else None
            if period is None or _TURNED.search(folded[:start]):
                continue
            if period.name and period.name.lower() == _clean(match.group(0)):       # keep the capitals it was written with
                period = replace(period, name=_clean(text[start:end]))
            out.append(Found(period, start, end))
        return out

    # Rules --------------------------------------------------------------------------------------

    def _patterns(self) -> list[tuple[str, Callable[[re.Match[str], dt.datetime], Period | None]]]:
        nth, to = r"(?:st|nd|rd|th)?", rf"(?:{_TO}|\s+and\s+)"
        year_words = r"(?:year|saal|fy|financial year)"
        month_year = (
            rf"(?:\s+(?:of|in)?\s*(?P<rel>last|this|previous|pichle|is)\s+{year_words}"
            rf"|(?:\s+(?:of\s+|in\s+)?|-)(?P<year>{_YEAR})|\s*'(?P<short>\d\d))"
        )
        fy = r"(?:(?P<a>(?:20)?\d\d)\s?[-/\u2013]\s?(?P<b>(?:20)?\d\d)|(?P<one>(?:20)?\d\d))"
        part_year = (
            rf"(?:\s+(?:of\s+)?(?P<fy>fy|fiscal|financial year)?\s*{fy}(?!\d))?"
            rf"(?:\s+(?:of\s+)?(?P<rel>last|this|previous)\s+{year_words})?"
        )
        any_period = rf"(?P<rest>(?:the\s+)?(?:{_THIS}\s+|{_LAST}\s+)?(?:{_UNIT}|{_MONTH})(?:\s+{_YEAR})?)"
        since = rf"(?P<rest>(?:(?:{_LAST}|{_THIS})\s+)?(?:{_WEEKDAY}|{_UNIT}|{_MONTH}(?:\s+{_YEAR})?)|yesterday|{_YEAR})"
        same = r"(?P<what>period|time|dates?|days?|week|month|quarter|part)"
        return [
            (rf"(?:(?:from|between|since)\s+)?(?P<a>{_DATE}){to}(?P<b>{_DATE}|{_NOW_WORD})(?:\s+(?:tak|तक))?", self._dates),
            (rf"(?:(?:from|between)\s+)?(?P<d1>\d{{1,2}}){nth}{to}(?P<d2>\d{{1,2}}){nth}\s+(?:of\s+)?(?P<m>{_MONTH})"
             rf"(?:,?\s+(?P<y>{_YEAR}))?", self._days_of),
            (rf"(?:from\s+)?(?P<m>{_MONTH})\s+(?P<d1>\d{{1,2}}){nth}{_TO}(?P<d2>\d{{1,2}}){nth}(?:,?\s+(?P<y>{_YEAR}))?", self._days_of),
            (rf"(?:from\s+)?(?P<m1>{_MONTH})(?:\s+(?P<y1>{_YEAR}))?{_TO}(?P<m2>{_MONTH})(?:\s+(?P<y2>{_YEAR}))?", self._months_to),
            (rf"(?:from\s+)?(?P<y1>{_YEAR}){_TO}(?P<y2>{_YEAR})", self._years_to),
            (rf"(?:since|starting|from)\s+(?P<rest>{_DATE}){_SO_FAR}?", self._since),
            (rf"since\s+{since}{_SO_FAR}?", self._since),
            (rf"(?P<rest>{_DATE}|{_MONTH}|{_WEEKDAY})\s+(?:se|से)(?:\s+(?:ab|aaj|abhi|अब|आज)\s+(?:tak|तक))?", self._since),
            (rf"(?P<date>{_DATE})", self._date),
            (rf"(?:the\s+)?{_LAST}\s+(?P<n>{_NUMBER})\s+{_FULL}(?P<unit>{_UNIT})(?P<today>\s+(?:including|with|incl)\s+today)?",
             self._rolling),
            (rf"(?P<n>{_NUMBER})\s+(?P<unit>{_UNIT})\s+(?:ago|back|pehle|pahle|पहले)", self._ago),
            (rf"(?:the\s+)?{_LAST}\s+{_FULL}(?P<unit>{_UNIT})", lambda m, now: self._back(m, now, 1)),
            (rf"(?:the\s+)?{_LAST}\s+to\s+last\s+(?P<unit>{_UNIT})", lambda m, now: self._back(m, now, 2)),
            (rf"(?:the\s+)?(?P<unit>{_UNIT})\s+before\s+last", lambda m, now: self._back(m, now, 2)),
            (rf"(?P<this>{_THIS})\s+(?P<unit>{_UNIT})(?!\s*\d)(?P<far>{_SO_FAR})?", self._this_unit),
            (rf"(?:the\s+)?(?P<unit>{_UNIT})(?P<far>{_SO_FAR})", self._this_unit),
            (r"(?P<td>wtd|mtd|qtd|ytd|fytd)", self._to_date),
            (rf"(?:the\s+)?{_NEXT}\s+(?:(?P<n>{_NUMBER})\s+)?(?P<unit>{_UNIT})", self._next),
            (rf"(?P<which>{_LAST}\s+|{_THIS}\s+)?(?P<m>{_MONTH})(?:\s+(?:month|mahine|महीने))?(?:{month_year})?(?P<far>{_SO_FAR})?",
             self._month),
            (rf"q(?P<n>[1-4]){part_year}", self._part_of_year),
            (rf"(?P<ord>{_ORD})\s+quarter{part_year}", self._part_of_year),
            (rf"(?P<h>h)(?P<n>[12]){part_year}", self._part_of_year),
            (rf"(?:fy|f\.y\.|fiscal|fiscal year|financial year)\s*{fy}(?!\d)", self._fyear),
            (r"(?P<a>20\d\d)[-/\u2013](?P<b>\d\d)(?![-/\u2013]?\d)", self._fyear),
            (rf"(?:(?P<lead>in|for|during|year|of|by)\s+)?(?P<y>{_YEAR})", self._year),
            (rf"(?:today|aaj|aj|आज)(?P<far>{_SO_FAR})?", lambda m, now: self._day_back(m, now, 0, "today")),
            (r"(?:yesterday|कल|kal)", self._yesterday),
            (r"(?:the\s+)?(?:day before yesterday|parson|parso|parsoon|परसों)",
             lambda m, now: self._day_back(m, now, 2, "the day before yesterday")),
            (r"(?:tomorrow|tmrw)", lambda m, now: self._day_back(m, now, -1, "tomorrow")),
            (rf"(?:(?P<which>{_LAST}|{_THIS}|on)\s+)?(?P<w>{_WEEKDAY})", self._weekday),
            (rf"(?:(?:the|on|over)\s+)*(?P<which>{_LAST}\s+|{_THIS}\s+)?weekend", self._weekend),
            (rf"(?P<edge>first|last|second|third|fourth|initial)\s+(?:(?P<n>{_NUMBER})\s+)?(?P<unit>days?|weeks?)\s+(?:of|in)\s+{any_period}",
             self._edge),
            (rf"(?P<edge>first|second)\s+half\s+(?:of|in)\s+{any_period}", self._half_of),
            (rf"(?:(?:start|beginning|end|middle|mid)\s+(?:of\s+)?|(?:rest|most|part)\s+of\s+){any_period}", _block),
            (rf"(?:the\s+)?same\s+{same}\s+(?:of\s+)?(?:last|previous|pichle)\s+(?:year|saal)", self._same),
            (r"(?:pichle|pichhle)\s+(?:saal|sal)\s+(?:isi|same)\s+(?P<what>time|samay|period|mahine|hafte)", self._same),
        ]

    def _dates(self, m: re.Match[str], now: dt.datetime) -> Period:
        first, exact_a = self._parse(m["a"], now)
        if re.fullmatch(_NOW_WORD, m["b"]):
            if m["b"] in ("yesterday", "kal"):
                return self._span(first, now.date(), now, m.group(0))
            return self._cut(first, now, m.group(0))
        last, exact_b = self._parse(m["b"], now)
        if not exact_a and exact_b:                      # "1 November to 15 December 2025"
            first = _on(last.year, first.month, first.day)
            if first > last:
                first = _on(last.year - 1, first.month, first.day)
        elif exact_a and not exact_b:
            last = _on(first.year, last.month, last.day)
            if last < first:
                last = _on(first.year + 1, last.month, last.day)
        elif not exact_a:
            last = _on(first.year, last.month, last.day)
            if last < first:
                last = _on(first.year + 1, last.month, last.day)
        if last < first:
            raise _Blocked
        return self._span(first, last + DAY, now, _clean(m.group(0)))

    def _days_of(self, m: re.Match[str], now: dt.datetime) -> Period:
        month, d1, d2 = _month_number(m["m"]), int(m["d1"]), int(m["d2"])
        if d2 < d1:
            raise _Blocked
        year = int(m["y"]) if m["y"] else self._recent(month, d1, now)
        return self._span(dt.date(year, month, d1), dt.date(year, month, d2) + DAY, now, _clean(m.group(0)))

    def _months_to(self, m: re.Match[str], now: dt.datetime) -> Period:
        one, two = _month_number(m["m1"]), _month_number(m["m2"])
        if m["y1"]:
            y1 = int(m["y1"])
            y2 = int(m["y2"]) if m["y2"] else y1 + (two < one)
        elif m["y2"]:
            y2 = int(m["y2"])
            y1 = y2 - (two < one)
        else:
            y1 = self._recent(one, 1, now)
            y2 = y1 + (two < one)
        first, after = dt.date(y1, one, 1), _months(dt.date(y2, two, 1), 1)
        if after <= first:
            raise _Blocked
        return self._span(first, after, now, _clean(m.group(0)), "month", (after.year - first.year) * 12 + after.month - first.month)

    def _years_to(self, m: re.Match[str], now: dt.datetime) -> Period:
        a, b = int(m["y1"]), int(m["y2"])
        if b < a:
            raise _Blocked
        return self._span(dt.date(a, 1, 1), dt.date(b + 1, 1, 1), now, m.group(0), "year", b - a + 1)

    def _since(self, m: re.Match[str], now: dt.datetime) -> Period:
        base = self.read(m["rest"], now)
        if base is None or base.future:
            raise _Blocked
        return self._cut(base.start.date(), now, _clean(m.group(0)))

    def _cut(self, first: dt.date, now: dt.datetime, name: str) -> Period:
        if first > now.date():
            raise _Blocked
        return Period(self.at(first), now, name, "range", over=False, cut=True)

    def _date(self, m: re.Match[str], now: dt.datetime) -> Period:
        day, _ = self._parse(m["date"], now)
        return self._span(day, day + DAY, now, _day(day), "day")

    def _parse(self, text: str, now: dt.datetime) -> tuple[dt.date, bool]:
        """A date, and whether its year was written."""
        if m := re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", text):
            return dt.date(*map(int, m.groups())), True
        if m := re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})", text):
            a, b, year = map(int, m.groups())
            year += 2000 if year < 100 else 0
            if a > 12:
                return dt.date(year, b, a), True
            if b > 12 or a == b:
                return dt.date(year, a, b), True
            raise _Blocked                               # 3/4/2026 is March in one country and April in another
        month = _month_number(re.search(_MONTH, text).group(0))       # type: ignore[union-attr]
        year_match = re.search(rf"{_YEAR}|'(\d\d)", text)
        rest = text[:year_match.start()] if year_match else text
        day = int(re.search(r"\d{1,2}", rest).group(0))               # type: ignore[union-attr]
        if year_match:
            return dt.date(2000 + int(year_match[1]) if year_match[1] else int(year_match[0]), month, day), True
        return dt.date(self._recent(month, day, now), month, day), False

    def _recent(self, month: int, day: int, now: dt.datetime) -> int:
        """The latest year in which that date has come."""
        for year in range(now.year, now.year - 9, -1):
            if day <= _cal.monthrange(year, month)[1] and dt.date(year, month, day) <= now.date():
                return year
        raise _Blocked

    def _rolling(self, m: re.Match[str], now: dt.datetime) -> Period:
        count, unit = _number(m["n"]), _unit(m["unit"])
        if not 1 <= count <= 4000:
            raise _Blocked
        name = _clean(m.group(0))
        if unit == "hour":
            return Period((_instant(now) - dt.timedelta(hours=count)).astimezone(self.zone), now, name, "hour", count, over=True, cut=True)
        if m["today"]:
            back = self.unit(unit, count - 1, now)
            return replace(back, end=now, name=name, count=count, cut=True, over=False)
        return self.last(count, unit, now, name=name)

    def _ago(self, m: re.Match[str], now: dt.datetime) -> Period:
        unit = _unit(m["unit"])
        if unit == "hour":
            raise _Blocked
        return self.unit(unit, _number(m["n"]), now, name=_clean(m.group(0)))

    def _back(self, m: re.Match[str], now: dt.datetime, back: int) -> Period:
        unit = _unit(m["unit"])
        if unit == "hour":
            return self._hour(now, back, _clean(m.group(0)))
        period = self.unit(unit, back, now, name="yesterday" if unit == "day" and back == 1 else _clean(m.group(0)))
        return replace(period, doubt=self._which_year(unit))

    def _hour(self, now: dt.datetime, back: int, name: str) -> Period:
        start = _instant(now).replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=back)
        end = start + dt.timedelta(hours=1)
        return Period(start.astimezone(self.zone), end.astimezone(self.zone), name, "hour", over=end <= _instant(now))

    def _this_unit(self, m: re.Match[str], now: dt.datetime) -> Period | None:
        unit = _unit(m["unit"])
        if unit == "hour":
            return self._hour(now, 0, _clean(m.group(0)))
        period = replace(self.unit(unit, 0, now, name=_clean(m.group(0))), doubt=self._which_year(unit))
        return replace(self.so_far(period, now), name=period.name) if m["far"] else period

    def _to_date(self, m: re.Match[str], now: dt.datetime) -> Period:
        unit = {"wtd": "week", "mtd": "month", "qtd": "quarter", "ytd": "year", "fytd": "fyear"}[m["td"]]
        name = {"fyear": "financial year"}.get(unit, unit)
        return replace(self.so_far(self.unit(unit, 0, now, name=f"this {name}"), now), doubt=self._which_year(unit))

    def _which_year(self, unit: str) -> str:
        if unit != "year" or self.year_starts == 1:
            return ""
        return f"Read as January to December. The company's financial year starts in {MONTHS[self.year_starts - 1]}."

    def _next(self, m: re.Match[str], now: dt.datetime) -> Period:
        unit, count = _unit(m["unit"]), _number(m["n"]) if m["n"] else 1
        if unit == "hour":
            raise _Blocked
        return self.unit(unit, -1, now, count=count, name=_clean(m.group(0)))

    def _month(self, m: re.Match[str], now: dt.datetime) -> Period | None:
        word, month = m["m"].rstrip("."), _month_number(m["m"])
        dated = m["which"] or m["year"] or m["short"] or m["rel"]
        if word in ("may", "mar", "sat", "march") and not dated:
            before = re.findall(r"[\w']+", m.string[:m.start()])
            if word in ("may", "march") and before and before[-1] not in _MONTH_LEADS:
                return None                               # "it may be", "march ahead"
            if word == "may" and not before and m.end() < len(m.string.rstrip(" ?.!")):
                return None
        if m["year"] or m["short"]:
            year = int(m["year"]) if m["year"] else 2000 + int(m["short"])
        elif m["rel"]:
            year = now.year - (m["rel"] not in ("this", "is"))
        else:
            year = self._recent(month, 1, now)
            if m["which"] and re.match(_LAST, m["which"].strip()) and (year, month) == (now.year, now.month):
                year -= 1
        first = dt.date(year, month, 1)
        period = self._span(first, _months(first, 1), now, f"{MONTHS[month - 1]} {year}", "month")
        return self.so_far(period, now) if m["far"] else period

    def _part_of_year(self, m: re.Match[str], now: dt.datetime) -> Period:
        groups = m.groupdict()
        grain = "half" if groups.get("h") else "quarter"
        number = int(groups["n"]) if groups.get("n") else _ORDINAL[groups["ord"]]
        size = 6 if grain == "half" else 3
        doubt = ""
        if groups["a"] or groups["one"]:
            start = self._fy_start(groups)
            if not groups["fy"] and not groups["a"] and self.year_starts != 1:
                doubt = f"Read as {'half' if grain == 'half' else 'quarter'} {number} of the financial year that ends in {start.year + 1}."
        else:
            start = self.floor(now.date(), "fyear")
            if groups["rel"]:
                start = _months(start, 0 if groups["rel"] == "this" else -12)
            elif _months(start, (number - 1) * size) > now.date():
                start = _months(start, -12)
        first = _months(start, (number - 1) * size)
        return self._span(first, _months(first, size), now, _clean(m.group(0)), grain, doubt=doubt)

    def _fy_start(self, groups: dict[str, Any]) -> dt.date:
        """FY 2026-27 starts in 2026. FY27 is named after the year it ends in, as is usual."""
        if groups.get("a"):
            a, b = _four(groups["a"]), _four(groups["b"])
            if b != a + 1:
                raise _Blocked
            return dt.date(a, self.year_starts, 1)
        year = _four(groups["one"])
        return dt.date(year if self.year_starts == 1 else year - 1, self.year_starts, 1)

    def _fyear(self, m: re.Match[str], now: dt.datetime) -> Period:
        groups = m.groupdict()
        first = self._fy_start(groups)
        doubt = "The settings say the financial year starts in January." if groups.get("a") and self.year_starts == 1 else ""
        name = f"FY {first.year}" if self.year_starts == 1 else f"FY {first.year}-{(first.year + 1) % 100:02d}"
        return self._span(first, _months(first, 12), now, name, "fyear", doubt=doubt)

    def _year(self, m: re.Match[str], now: dt.datetime) -> Period | None:
        if not m["lead"]:
            before = re.findall(r"[^\W\d_]+|#", m.string[:m.start()])
            after = m.string[m.end():].lstrip()
            if (before and before[-1] in _COUNTED) or m.string[max(0, m.start() - 1):m.start()] in ("#", "$", "₹", "€", "£", "-", ".", ","):
                return None                               # "order 2025", "top 2020"
            if after and not re.match(r"[?.!,;]|vs|versus|and|against|compared|to|ka|ke|ki|mein|me|by|or|for|in|so", after):
                return None                               # "2025 customers"
        elif m["lead"] == "by":
            raise _Blocked
        year = int(m["y"])
        if year > now.year + 5:
            return None
        doubt = self._which_year("year")
        return self._span(dt.date(year, 1, 1), dt.date(year + 1, 1, 1), now, str(year), "year", doubt=doubt)

    def _day_back(self, m: re.Match[str], now: dt.datetime, back: int, name: str) -> Period:
        period = self.unit("day", back, now, name=name)
        return self.so_far(period, now) if m.groupdict().get("far") else period

    def _yesterday(self, m: re.Match[str], now: dt.datetime) -> Period:
        """`kal` is yesterday or tomorrow. Data is about the past, unless the sentence is about the future."""
        ahead = m.group(0).startswith(("kal", "कल")) and _AHEAD.search(m.string)
        return self._day_back(m, now, -1 if ahead else 1, "tomorrow" if ahead else "yesterday")

    def _weekday(self, m: re.Match[str], now: dt.datetime) -> Period | None:
        if re.search(r"(?:every|each|per|by|har|on all|हर)\s+$", m.string[:m.start()]):
            return None
        want, today = _DAY_OF[m["w"]], now.date()
        back = (today.weekday() - want) % 7
        doubt = ""
        if m["which"] and re.match(_LAST, m["which"]):
            back = back or 7
            if today - back * DAY >= self.floor(today, "week"):
                doubt = f"Read as the latest {WEEKDAYS[want]}, {_day(today - back * DAY)}."
        day = today - back * DAY
        return self._span(day, day + DAY, now, WEEKDAYS[want], "day", doubt=doubt)

    def _weekend(self, m: re.Match[str], now: dt.datetime) -> Period:
        saturday = now.date() - DAY * ((now.weekday() - 5) % 7)
        running = now.weekday() >= 5
        if m["which"] and re.match(_THIS, m["which"].strip()):
            saturday = saturday if running else saturday + 7 * DAY
        elif running:
            saturday -= 7 * DAY if m["which"] else 0 * DAY
        return self._span(saturday, saturday + 2 * DAY, now, _clean(m.group(0)), "range")

    def _edge(self, m: re.Match[str], now: dt.datetime) -> Period:
        """First 10 days of December, second week of this month, last 3 days of November."""
        base = self.read(m["rest"], now)
        if base is None:
            raise _Blocked
        size = 7 if m["unit"].startswith("week") else 1
        first, after = base.start.date(), base.last_day + DAY
        order = {"first": 1, "initial": 1, "second": 2, "third": 3, "fourth": 4}
        if m["edge"] == "last":
            first = after - DAY * size * (_number(m["n"]) if m["n"] else 1)
        else:
            nth = order[m["edge"]]
            if nth > 1 and m["n"]:
                raise _Blocked
            count = _number(m["n"]) if m["n"] else 1
            first = first + DAY * size * (nth - 1)
            after = min(after, first + DAY * size * count)
        if first < base.start.date() or first >= after:
            raise _Blocked
        return self._span(first, after, now, _clean(m.group(0)))

    def _half_of(self, m: re.Match[str], now: dt.datetime) -> Period:
        base = self.read(m["rest"], now)
        if base is None or base.grain not in ("month", "year", "fyear"):
            raise _Blocked
        first, after = base.start.date(), base.last_day + DAY
        middle = first + 15 * DAY if base.grain == "month" else _months(first, 6)
        pair = (first, middle) if m["edge"] == "first" else (middle, after)
        return self._span(*pair, now, _clean(m.group(0)), doubt=base.doubt)

    def _same(self, m: re.Match[str], now: dt.datetime) -> Period:
        what = {"mahine": "month", "hafte": "week"}.get(m["what"], m["what"])
        return Period(now, now, what if what in ("week", "month", "quarter") else "", "same")


_MONTH_LEADS = frozenset("""in for during of since from last this previous next until till by vs versus and to between or is pichle
    early late mid""".split())
_COUNTED = frozenset("""order invoice id no number ticket sku product customer user top first last # room version code pin case po bill
    serial batch model""".split())
_AHEAD = re.compile(
    _B + r"(?:hoga|hogi|honge|hongi|karenge|karega|aayega|aayegi|aayenge|milega|forecast|expected|expect|will|होगा|होगी|होंगे)" + _E)
# "before November" isn't November.
_TURNED = re.compile(
    r"(?:^|\s)(?:before|after|until|till|up\s?to|excluding|exclude|except|without|not(?:\s+in)?|outside|other than|apart from|ignoring)"
    r"\s+(?:(?:in|the|of|for)\s+)*$")


def _block(m: re.Match[str], now: dt.datetime) -> Period:
    raise _Blocked


def _instant(moment: dt.datetime) -> dt.datetime:
    """Python compares two times of one zone by the clock on the wall. Around a clock change only UTC is right."""
    return moment.astimezone(UTC)


def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip().removesuffix("'s")
    return re.sub(r"^(?:from|between|the|on|over|in|for)\s+", "", text, flags=re.IGNORECASE)


def _months(day: dt.date, count: int) -> dt.date:
    """Move by months. The 31st becomes the last day of a shorter month."""
    total = day.year * 12 + day.month - 1 + count
    year, month = divmod(total, 12)
    return dt.date(year, month + 1, min(day.day, _cal.monthrange(year, month + 1)[1]))


def _on(year: int, month: int, day: int) -> dt.date:
    return dt.date(year, month, min(day, _cal.monthrange(year, month)[1]))


def _month_number(word: str) -> int:
    return _MONTH_OF[word.rstrip(".")]


def _number(word: str) -> int:
    return int(word) if word.isdigit() else _NUMBERS[word]


def _unit(word: str) -> str:
    word = re.sub(r"\s+", " ", word)
    for unit, words in _UNITS.items():
        if re.fullmatch(words, word):
            return unit
    raise _Blocked


def _four(year: str) -> int:
    return int(year) if len(year) == 4 else 2000 + int(year)
