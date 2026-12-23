"""Figures written for the eye, turned into words for the ear.

The captions keep "₹12.4 lakh, up 14%". The voice gets "12.4 lakh rupees, up 14 percent". Only the way of writing
changes, never a value: what isn't understood is left as it is. Numbers stay digits, since every voice reads "14"
in its own language, but long ones are cut into pieces that no voice reads wrongly.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections.abc import AsyncIterable, AsyncIterator

_HINDI = re.compile("[\u0900-\u097f]")
_RUPEES = ("rupees", "रुपये", "paise", "पैसे")
_DOLLARS, _EUROS, _POUNDS = ("dollars", "डॉलर", "cents", "सेंट"), ("euros", "यूरो", "cents", "सेंट"), ("pounds", "पाउंड", "pence", "पेंस")
_MONEY = {"₹": _RUPEES, "rs.": _RUPEES, "rs": _RUPEES, "inr": _RUPEES, "$": _DOLLARS, "usd": _DOLLARS, "€": _EUROS, "eur": _EUROS,
          "£": _POUNDS, "gbp": _POUNDS}
_ONE = {"rupees": "rupee", "dollars": "dollar", "euros": "euro", "pounds": "pound"}
_SCALES = {"k": "thousand", "thousand": "thousand", "l": "lakh", "lac": "lakh", "lacs": "lakh", "lakh": "lakh", "lakhs": "lakh", "cr": "crore",
           "crore": "crore", "crores": "crore", "m": "million", "mn": "million", "million": "million", "bn": "billion", "b": "billion",
           "billion": "billion", "trillion": "trillion"}
_SCALES_HINDI = {"thousand": "हज़ार", "lakh": "लाख", "crore": "करोड़", "million": "मिलियन", "billion": "अरब", "trillion": "ट्रिलियन"}
_SAME = {"हज़ार": "thousand", "हजार": "thousand", "लाख": "lakh", "करोड़": "crore", "अरब": "billion"}
_NUMBER = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_SIGN = "[₹$€£]|\\b(?:Rs\\.?|INR|USD|EUR|GBP)(?=\\s?\\d)"
_SCALE = ("(?:thousand|lakhs?|lacs?|crores?|million|billion|trillion|हज़ार|हजार|लाख|करोड़|अरब|mn|bn|cr|k|l|m|b)"
          "(?![\\w\u0900-\u097f])")
_FIGURE = re.compile(
    rf"(?P<sign>(?<![\w)])[-+\u2212])?\s?(?P<money>{_SIGN})?\s?(?(money)(?P<minus>[-\u2212])?)(?P<number>{_NUMBER})"
    rf"(?:\s?(?P<scale>{_SCALE}))?(?:\s?(?P<percent>%|pp\b))?(?P<times>x\b)?", re.IGNORECASE)
_SPAN = re.compile(                                                 # "₹10-20 crore" is "10 to 20 crore rupees"
    rf"(?<![\w-])(?P<money>{_SIGN})?\s?(?P<low>{_NUMBER})(?P<dash>\s?[-\u2013\u2014]\s?)(?P<again>{_SIGN})?\s?(?P<high>{_NUMBER})"
    rf"(?P<unit>\s?{_SCALE}|\s?%|\s?pp\b)?(?![\w-])", re.IGNORECASE)
_DASH = re.compile(r"(?<=[\w%])\s?[\u2013\u2014]\s?(?=[₹$€£]?\d)")
_WAY = re.compile(r"\b(?:up|rose|grew|gained)(?: by)?\s*$|(?P<down>\b(?:down|fell|dropped|lost)(?: by)?\s*$)", re.IGNORECASE)
_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_NAME = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:[_.][A-Za-z][A-Za-z0-9]*)+\b")
_END = re.compile(r"[.!?।…]+[\"')\]]*\s+|\n+")
_SHORT = ("rs", "no", "mr", "mrs", "ms", "dr", "vs", "approx", "st")          # these end with a point, and the sentence goes on
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
_MONTHS_HINDI = ("जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर")


def in_hindi(text: str) -> bool:
    return bool(_HINDI.search(text))


def spoken(text: str, *, hindi: bool | None = None) -> str:
    """One sentence as a voice should get it."""
    hindi = in_hindi(text) if hindi is None else hindi
    text = unmarked(unicodedata.normalize("NFC", text))
    text = _DATE.sub(lambda m: _date(m, hindi), text)
    text = _SPAN.sub(lambda m: _span(m, hindi), text)
    text = _DASH.sub(" से " if hindi else " to ", text)
    text = _FIGURE.sub(lambda m: _figure(m, hindi), text)
    text = re.sub(r"(?<=[a-z])\s?/\s?(?=[a-z]+\b)", " प्रति " if hindi else " per ", text) if re.search(r"\d", text) else text
    text = _NAME.sub(lambda m: m.group().replace("_", " ").replace(".", " ") if _is_name(m.group()) else m.group(), text)
    text = re.sub(r"[\u2013\u2014]", ", ", text.replace("&", " और " if hindi else " and "))
    return re.sub(r"\s+([,.!?।])", r"\1", re.sub(r"[ \t\u00a0\u202f]+", " ", text)).strip()


def unmarked(text: str) -> str:
    """Without Markdown, which is neither spoken nor shown on the picture."""
    text = _LINK.sub(r"\1", text)
    text = re.sub(r"^\s*(?:#{1,6}|[-*•]|\d+[.)])\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"(\*\*|__|`+)(.+?)\1", r"\2", text)
    return re.sub(r"(?<![\w*])\*(?!\s)([^*]+?)(?<!\s)\*(?![\w*])", r"\1", text).replace("|", ", ")


def _is_name(word: str) -> bool:
    """`shop.order_items` is the name of a table. `querion.co` and `e.g` aren't."""
    if "_" in word:
        return True
    return word.islower() and len(word.partition(".")[0]) > 1 and word.rpartition(".")[2] not in ("com", "co", "in", "org", "io", "net")


def _span(match: re.Match[str], hindi: bool) -> str:
    money, unit = match["again"] or match["money"] or "", match["unit"] or ""
    if not (money or unit or match["dash"].strip() != "-" or match["dash"] != "-"):
        return match.group()                                        # 022-4567 is no range
    return f"{match['low']}{' से ' if hindi else ' to '}{money}{match['high']}{unit}"


def _date(match: re.Match[str], hindi: bool) -> str:
    try:
        day = dt.date(*map(int, match.groups()))
    except ValueError:
        return match.group()
    return f"{day.day} {(_MONTHS_HINDI if hindi else _MONTHS)[day.month - 1]} {day.year}"


def _figure(match: re.Match[str], hindi: bool) -> str:
    number, money = match["number"], (match["money"] or "").lower()
    scale, percent = (match["scale"] or "").lower(), (match["percent"] or "").lower()
    if len(scale) == 1 and not money and scale != "k":              # "5 m" may be metres and "3 l" litres
        return match.group()
    scale = _SCALES.get(scale) or _SAME.get(scale, "")
    plain = "," not in number and not (scale or money or percent or match["sign"] or match["minus"] or match["times"])
    if plain:                                                       # a year, an hour, a count below a thousand: every voice reads it
        return match.group() if len(number) < 7 or "." in number else _lead(match) + _long(number, hindi, bool(money))
    out = _long(number, hindi, money in ("₹", "rs", "rs.", "inr"))
    if scale:
        out += " " + (_SCALES_HINDI[scale] if hindi else scale)
    if money:
        out = _amount(out, number, bool(scale), _MONEY[money], hindi)
    if percent:
        out += " प्रतिशत" if percent == "%" and hindi else " percent" if percent == "%" else " प्रतिशत अंक" if hindi else " percentage points"
    if match["times"]:
        out += " गुना" if hindi else " times"
    sign, before = match["sign"] or match["minus"], _WAY.search(match.string, 0, match.start())
    if sign and not (before and bool(before["down"]) == (sign != "+")):         # "down -2%" is down 2 percent
        out = ("plus " if sign == "+" else "minus ") + out if not hindi else ("प्लस " if sign == "+" else "माइनस ") + out
    return _lead(match) + out


def _lead(match: re.Match[str]) -> str:
    return " " if match.group()[:1].isspace() else ""


def _amount(words: str, number: str, scaled: bool, names: tuple[str, str, str, str], hindi: bool) -> str:
    whole, _, small = number.partition(".")
    if not scaled and len(small) == 2:                              # 499.50 is rupees and paise, not "point five zero"
        words = words.partition(".")[0]
        if int(small):
            if not int(whole.replace(",", "")):
                return f"{int(small)} {names[3] if hindi else names[2]}"
            return f"{words} {names[1]} {int(small)} {names[3]}" if hindi else f"{words} {_name(names, whole)} and {int(small)} {names[2]}"
    return f"{words} {names[1] if hindi else _name(names, number if not scaled else '')}"


def _name(names: tuple[str, str, str, str], number: str) -> str:
    return _ONE[names[0]] if number.replace(",", "") == "1" else names[0]


def _long(number: str, hindi: bool, indian: bool) -> str:
    """1,24,500 is "1 lakh 24 thousand 500", and 1,245,300 "1 million 245 thousand 300"."""
    whole, dot, small = number.partition(".")
    digits = whole.replace(",", "")
    if len(digits) < 4 or (len(digits) == 4 and "," not in whole and not indian):
        return digits + dot + small
    groups = whole.split(",")
    lakhs = len(groups[-2]) == 2 if len(groups) > 2 else indian or hindi
    steps = ((10**7, "crore"), (10**5, "lakh"), (1000, "thousand")) if lakhs else \
        ((10**12, "trillion"), (10**9, "billion"), (10**6, "million"), (1000, "thousand"))
    left, parts = int(digits), []
    for size, name in steps:
        if left >= size:
            count, left = divmod(left, size)
            parts.append(f"{_long(str(count), hindi, indian) if count >= 1000 else count} {_SCALES_HINDI[name] if hindi else name}")
    if left or not parts:
        parts.append(str(left))
    if dot and int(small or 0) and len(parts) and left:
        parts[-1] += f".{small}"
    elif dot and int(small or 0):
        return digits + dot + small
    return " ".join(parts)


async def sentences(pieces: AsyncIterable[str]) -> AsyncIterator[str]:
    """Whole sentences from pieces of any size, each as soon as it is complete, so that no figure is cut in two."""
    held = ""
    async for piece in pieces:
        held += piece
        while (at := cut(held)) is not None:
            whole, held = held[:at], held[at:]
            if whole.strip():
                yield whole
    if held.strip():
        yield held


def cut(text: str) -> int | None:
    """Where the first whole sentence ends, or None when it isn't complete yet."""
    for match in _END.finditer(text):
        before = (text[:match.start()].split() or [""])[-1].lower()
        if match.group()[0] == "." and (before in _SHORT or len(before) == 1 and before.isalpha()):
            continue
        return match.end()
    return None
