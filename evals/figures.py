"""Finds the numbers in an answer and says whether one of them is the number we want.

This is written apart from Querion's own number check on purpose. A grader that shares
code with the thing it grades would share its mistakes.
"""

from __future__ import annotations

import datetime as dt
import decimal
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

SCALES = {
    "hundred": 1e2,
    "sau": 1e2,
    "k": 1e3,
    "thousand": 1e3,
    "thousands": 1e3,
    "hazar": 1e3,
    "hazaar": 1e3,
    "हज़ार": 1e3,
    "हजार": 1e3,
    "l": 1e5,
    "lakh": 1e5,
    "lakhs": 1e5,
    "lac": 1e5,
    "lacs": 1e5,
    "लाख": 1e5,
    "m": 1e6,
    "mn": 1e6,
    "million": 1e6,
    "millions": 1e6,
    "cr": 1e7,
    "crore": 1e7,
    "crores": 1e7,
    "karod": 1e7,
    "करोड़": 1e7,
    "करोड": 1e7,
    "bn": 1e9,
    "b": 1e9,
    "billion": 1e9,
}
PERCENTS = ("percent", "change", "rate")  # a rate may also be written as "2.4 in every 100"
_SCALE = "|".join(sorted((re.escape(s) for s in SCALES), key=len, reverse=True))
_FIGURE = re.compile(
    rf"(?<![\w.,#/])(?P<minus>[-\u2212]\s?)?(?P<money>(?:rs\.?|inr|₹|rupees?|usd|\$)\s?)?(?P<minus2>[-\u2212])?"
    rf"(?P<digits>\d{{1,3}}(?:,\d{{2,3}})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    rf"(?:\s?(?P<scale>{_SCALE})\b\.?)?"
    rf"(?P<percent>\s?%|\s?(?:-\s?)?(?:percent|per\s?cent|pct|percentage\s?points?|pp|pts|points?|pratishat|feesadi)\b)?"
    rf"(?P<times>\s?(?:x|times|guna)\b)?(?P<rupees>\s?(?:rupees?|rupaye?|rs\b))?(?!\w)",
    re.I,
)
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_JOIN = r"\s*(?:to|and|&|-|\u2013|\u2014|se)\s*"
# Dates, clock times, versions and list numbers: digits that aren't figures.
_NOT_FIGURES = [
    re.compile(p, re.I | re.M)
    for p in (
        r"https?://\S+",
        r"\b\d{4}-\d{2}(?:-\d{2})?(?:[t ]\d{2}:\d{2}(?::\d{2})?)?\b",
        r"\b\d{1,2}/\d{1,2}/\d{2,4}\b",
        r"\b\d{1,2}:\d{2}(?::\d{2})?(?:\s?[ap]\.?m\b)?",
        rf"\b{_DAY}(?:{_JOIN}{_DAY})?\s+(?:of\s+)?{_MONTH}\b(?:(?:,\s*|\s+|\s*'\s*)(?:20)?\d{{2}}\b(?![,.]?\d|\s*(?:%|lakh|crore)))?",
        rf"\b{_MONTH}\s+{_DAY}(?:{_JOIN}{_DAY})?\b(?!\s*(?:%|lakh|crore|orders|units))(?:,?\s+20\d{{2}}\b)?",
        rf"\b{_MONTH}[\s,'-]+(?:20)?\d{{2}}\b(?!,?\d|\s*(?:%|lakh|crore))",
        r"\bfy\s?'?\d{2,4}(?:\s?[-/\u2013]\s?\d{2,4})?\b",
        r"\b20\d{2}\s?[-\u2013/]\s?\d{2}\b",
        r"\bq[1-4]\b",
        r"^\s*\d{1,2}[.)]\s",
        r"\bex-\d+\b",
        r"\b\d{1,2}(?:st|nd|rd|th)\b",
        r"(?<!₹)(?<!₹\s)(?<!rs\s)(?<!rs\.)(?<!rs\.\s)(?<!inr\s)\b20[0-4]\d\b(?!\s*(?:orders?|customers?|units?|people|tickets?|pieces?))",
        r"\b\d{1,2}\s?[ap]\.?m\b",
    )
]
_WORDS = {
    w: i
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
}
_ABOUT = re.compile(
    r"(?:about|around|roughly|nearly|almost|over|under|close to|approximately|approx\.?|some|more than|just over|just under|kareeb|karib|lagbhag|~|≈)\s*(?:rs\.?|inr|₹|\$)?\s*$",
    re.I,
)
_DOWN = re.compile(
    r"\b(?:fell|fall(?:s|en|ing)?|drop(?:s|ped)?|down|decline[sd]?|declining|decrease[sd]?|lower|less|below|lost|loss|slid|shrank|shrunk|reduced|behind|short|fewer|worse|"
    r"slower|minus|under|missed|kam|gir\w*|ghat\w*|neeche|nuksan)\b",
    re.I,
)
_UP = re.compile(
    r"\b(?:rose|rise[sn]?|rising|up|grew|grow[sn]?|growth|growing|increase[sd]?|increasing|higher|more|above|gain(?:s|ed)?|jump(?:s|ed)?|climb(?:s|ed)?|ahead|beat|better|faster|"
    r"zyada|jyada|badh\w*|badha|upar|exceeded)\b",
    re.I,
)


@dataclass
class Figure:
    value: float
    step: float  # what one unit in the last written digit is worth
    unit: str = ""  # "money", "percent", "times" or nothing
    about: bool = False  # "about 3,100"
    start: int = 0
    end: int = 0
    text: str = ""


def clean(text: str) -> str:
    """The same words without Markdown signs, odd spaces or fancy quotes and dashes. The length may change."""
    text = unicodedata.normalize("NFKC", text or "").translate(
        {0x2019: "'", 0x2018: "'", 0x201C: '"', 0x201D: '"', 0x2010: "-", 0x2011: "-", 0x2013: "-", 0x2014: "-", 0x2212: "-"}
    )
    text = re.sub(r"\*\*|__|`|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)", "", text)
    return re.sub(r"[ \t\u00a0\u202f\u2009]+", " ", text)


def find(text: str, *, scale: float = 1.0, words: bool = False) -> list[Figure]:
    """Every figure in the text, in order. `scale` is what a table header says, such as "in lakh"."""
    text = clean(text)
    hidden = text
    for pattern in _NOT_FIGURES:
        hidden = pattern.sub(lambda m: " " * len(m.group()), hidden)
    out = []
    for m in _FIGURE.finditer(hidden):
        digits = m["digits"].replace(",", "")
        own = SCALES[m["scale"].lower()] if m["scale"] else 1.0
        by = own if m["scale"] or m["percent"] else scale
        unit = "percent" if m["percent"] else "money" if m["money"] or m["rupees"] else "times" if m["times"] else ""
        value = float(digits) * by * (-1 if m["minus"] or m["minus2"] else 1)
        out.append(
            Figure(
                value,
                by * 10.0 ** -len(digits.partition(".")[2]),
                unit,
                bool(_ABOUT.search(text[: m.start()])),
                m.start(),
                m.end(),
                text[m.start() : m.end()].strip(),
            )
        )
    if words:
        for m in re.finditer(r"\b(" + "|".join(_WORDS) + r")\b(?!\s+of\b)", hidden, re.I):
            out.append(Figure(float(_WORDS[m[1].lower()]), 1.0, "", False, m.start(), m.end(), m[1]))
        out.sort(key=lambda f: f.start)
    return out


def number_of(value: Any) -> float | None:
    """A plain value from a query result as a number."""
    if isinstance(value, bool) or value is None or isinstance(value, (dt.date, dt.datetime)):
        return None
    if isinstance(value, (int, float, decimal.Decimal)):
        return float(value)
    return None


def fits(figure: Figure, exact: float, unit: str, within: float | None = None) -> bool:
    """Is this figure the exact value, as somebody would write it?

    A figure may be rounded, but only so far that it still says the same thing: at most 1% for
    money (2.5% when it is a true rounding to a decimal, such as ₹2.0 lakh), half a point for a
    percentage, and never for a count unless the text says "about" or uses a scale such as 12.4k.
    """
    kind = unit.split()[0]
    if kind in PERCENTS:
        if figure.unit in ("money", "times"):
            return False
        allowed = 0.06 if within is None else within
        half = min(figure.step / 2, 0.5, max(0.05, abs(exact) * 0.05)) * 1.001
        return abs(abs(figure.value) - abs(exact)) <= max(allowed, half)
    if figure.unit == "percent":
        return False
    if kind == "times":
        return figure.unit != "money" and abs(figure.value - exact) <= max(
            (within or 0.0) * abs(exact), min(figure.step / 2, abs(exact) * 0.04) * 1.001
        )
    if figure.unit == "times":
        return False
    if kind == "count":
        if figure.unit == "money":
            return False
        if abs(figure.value - exact) < 1e-6:
            return True
        loose = abs(exact) * within if within is not None else abs(exact) * 0.01 if figure.about or figure.step > 1 else 0.0
        return abs(figure.value - exact) <= loose
    if kind == "money":
        share = 0.0005 if within is None else within
        return abs(abs(figure.value) - abs(exact)) <= max(
            abs(exact) * share, min(figure.step / 2, abs(exact) * (0.025 if "." in figure.text else 0.01)) * 1.001, 0.51 if figure.step >= 1 else 0.006
        )
    # "number": days, hours, a rating, orders a day
    if figure.unit == "money":
        return False
    return abs(figure.value - exact) <= max(abs(exact) * (within or 0.0), min(figure.step / 2, max(abs(exact) * 0.03, 0.05)) * 1.001)


def direction(text: str, figure: Figure) -> int:
    """1 when the words around a figure say up, -1 when they say down, 0 when they say neither."""
    if figure.text.startswith(("-", "\u2212")):
        return -1
    clause_start = max((text.rfind(mark, 0, figure.start) for mark in (". ", "; ", "\n", ", while ", ", but ", "|")), default=-1) + 1
    ends = [i for i in (text.find(mark, figure.end) for mark in (". ", "; ", "\n", ", while ", ", but ", ", and ", "|", ",")) if i >= 0]
    before, after = text[clause_start : figure.start], text[figure.end : min(ends, default=len(text))]
    if before.rstrip().endswith("+"):
        return 1
    nearest: tuple[int, int] | None = None
    for sign, pattern in ((-1, _DOWN), (1, _UP)):
        for m in pattern.finditer(before):
            away = len(before) - m.end()
            nearest = min(nearest or (away, sign), (away, sign))
        for m in pattern.finditer(after):
            away = m.start() + (4 if before else 0)
            nearest = min(nearest or (away, sign), (away, sign))
    return nearest[1] if nearest else 0
