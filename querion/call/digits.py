"""Digits as people say them, in English and in Hindi, in either script.

Speech to text writes a spoken code in many ways: "4812", "four eight one two", "forty eight twelve", "चार आठ एक दो",
"अड़तालीस बारह" or "char aath ek do". All of them are the same four digits here.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator

_ONES = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_TEENS = ("ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")

# Hindi has its own word for every number up to a hundred. Written without the dot below, as _plain leaves them.
_HINDI = """
शून्य एक दो तीन चार पांच छह सात आठ नौ
दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस
बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस
तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस
चालीस इकतालीस बयालीस तैंतालीस चौवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास
पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ
साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर
सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी
अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी
नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे
"""
_OTHER = {  # other spellings, and English words that speech to text writes in Devanagari
    "जीरो": "0", "सिफर": "0", "ज़ीरो": "0", "छः": "6", "छ": "6", "छे": "6", "छै": "6", "पाँच": "5", "पाच": "5", "नो": "9", "पन्द्रह": "15",
    "सत्तरह": "17", "अट्ठारह": "18", "उन्नतीस": "29", "चवालीस": "44", "छयालीस": "46", "तिरेपन": "53", "छाछठ": "66", "छयासठ": "66", "उन्यासी": "79",
    "उन्नासी": "79", "वन": "1", "टू": "2", "थ्री": "3", "फोर": "4", "फाइव": "5", "सिक्स": "6", "सेवन": "7", "एट": "8", "नाइन": "9", "टेन": "10",
    "shunya": "0", "sifar": "0", "ek": "1", "teen": "3", "char": "4", "chaar": "4", "panch": "5", "paanch": "5", "chhe": "6", "chhah": "6",
    "chah": "6", "cheh": "6", "saat": "7", "aath": "8", "ath": "8", "nau": "9", "das": "10", "dus": "10", "gyarah": "11", "barah": "12",
    "baarah": "12", "terah": "13", "chaudah": "14", "pandrah": "15", "solah": "16", "satrah": "17", "atharah": "18", "unnis": "19", "bees": "20",
}
# Words that are a digit only beside digits: "for" in "one for ate to" is a four, and in "for last week" it isn't.
_MAYBE = {"o": "0", "oh": "0", "won": "1", "to": "2", "too": "2", "tu": "2", "do": "2", "tree": "3", "for": "4", "fore": "4", "sex": "6", "ate": "8",
          "sat": "7", "che": "6", "ओ": "0"}
_TWICE = {"double": 2, "डबल": 2, "dabal": 2, "triple": 3, "ट्रिपल": 3, "tripal": 3}
_TIMES = {"hundred": 100, "सौ": 100, "sau": 100, "thousand": 1000, "हजार": 1000, "hazaar": 1000, "hazar": 1000}
_AND = {"and", "aur", "और", "dash", "hyphen", "डैश"}
_TOKEN = re.compile(r"\d+|[^\W\d_](?:[^\W\d_]|[\u0900-\u097f\u200c\u200d])*")


def _plain(text: str) -> str:
    """One way of writing: digits of any script as 0 to 9, small letters, no dot below."""
    text = "".join(str(unicodedata.digit(c)) if c.isdigit() and unicodedata.digit(c, None) is not None else c for c in text)
    return unicodedata.normalize("NFD", text.lower()).replace("\u093c", "").replace("\u200c", "").replace("\u200d", "")


def _words() -> dict[str, str]:
    found = {word: str(i) for i, word in enumerate((*_ONES, *_TEENS))}
    found |= {word: str(20 + 10 * i) for i, word in enumerate(_TENS)}
    found |= {_plain(word): str(i) for i, word in enumerate(_HINDI.split())}
    found |= {_plain(word): value for word, value in _OTHER.items()}
    return found


WORDS = _words()


def _tokens(text: str) -> list[tuple[str, int, int]]:
    return [(_plain(m.group()), m.start(), m.end()) for m in _TOKEN.finditer(text)]


def runs(text: str) -> Iterator[tuple[str, int, int]]:
    """Each row of digits in a text, with where it stands: ("4812", 13, 32)."""
    tokens = _tokens(text)
    written = any(word.isdigit() for word, _, _ in tokens)              # digits written as digits leave no doubt about "to" and "for"
    kinds = ["digit" if _sure(word) else "maybe" if word in _MAYBE and not written else "and" if word in _AND else "" for word, _, _ in tokens]
    at = 0
    while at < len(tokens):
        end = at
        while end < len(tokens) and kinds[end]:
            end += 1
        first = at
        at = max(end, at + 1)
        while end > first and kinds[end - 1] == "and":
            end -= 1
        while end > first and kinds[first] == "and":
            first += 1
        if "digit" not in kinds[first:end] and end - first < 3:
            continue
        if digits := _read([t[0] for t in tokens[first:end]]):
            yield digits, tokens[first][1], tokens[end - 1][2]


def spoken(text: str) -> str:
    """All the digits in what somebody said, in order."""
    return "".join(digits for digits, _, _ in runs(text))


def _sure(word: str) -> bool:
    return word.isdigit() or word in WORDS or word in _TWICE or word in _TIMES


def _read(words: list[str]) -> str:
    words = [w for w in words if w not in _AND]
    if any(w in _TIMES for w in words):
        return _amount(words)
    out, times, tens = "", 1, False
    for word in words:
        if word in _TWICE:
            times, tens = _TWICE[word], False
            continue
        value = word if word.isdigit() else WORDS.get(word) or _MAYBE[word]
        if tens and len(value) == 1 and value != "0" and not word.isdigit():        # "forty eight" is 48, not 40 and 8
            out = out[:-1] + value
        else:
            out += value * times
        tens = word in _TENS and times == 1
        times = 1
    return out


def _amount(words: list[str]) -> str:
    """ "four thousand eight hundred twelve" is 4812."""
    total = part = 0
    for word in words:
        if word in _TWICE:
            continue
        if word in _TIMES:
            if _TIMES[word] == 1000:
                total, part = total + (part or 1) * 1000, 0
            else:
                part = (part or 1) * 100
        else:
            part += int(word if word.isdigit() else WORDS.get(word) or _MAYBE[word])
    return str(total + part)
