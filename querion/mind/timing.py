"""From "every Monday at 9 in #sales, send last week's revenue" to a cron line, a place and a question.

Works without a model, in English and common Hinglish. What it reads is said back in plain
words (`when`), and where a person left something open (`note`), so that a wrong reading is
seen before the first report goes out. What it can't read is None, never a guess.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from croniter import croniter
from croniter.croniter import CroniterError

from querion.mind.periods import _B, _DAY_OF, _E, _WEEKDAY, MONTHS, UTC, WEEKDAYS

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
APPS = ["slack", "telegram", "whatsapp", "teams", "imessage", "discord"]
LEAST_MINUTES = 15


class TimingError(ValueError):
    """The words were understood, but Querion can't do that. The message says what it can do."""


@dataclass
class Plan:
    """What a sentence asks for. An alert has a metric, and a report has a question."""

    cron: str
    when: str                           # "every Monday at 9:00"
    ask: str = ""                       # "last week's revenue"
    to: str = ""                        # "#sales", or empty for the chat it was said in
    channel: str = ""                   # "slack", when the sentence names the app
    note: str = ""                      # how something open was read
    alert: Alert | None = None


@dataclass
class Alert:
    metric: str                         # as the person said it
    way: str = ""                       # "up", "down" or "" for both
    limit: float | None = None          # a fixed limit; None means out of the ordinary
    grain: str = "day"


@dataclass
class _Time:
    hours: list[int] = field(default_factory=list)
    minute: int = 0
    note: str = ""


_DAYS_AT_ONCE = {
    "weekday": "mon-fri", "working day": "mon-fri", "workday": "mon-fri", "business day": "mon-fri", "week day": "mon-fri", "weekend": "sat,sun",
}
_PARTS = {
    "morning": (9, "am"), "subah": (9, "am"), "सुबह": (9, "am"), "noon": (12, ""), "midday": (12, ""), "lunchtime": (13, "pm"), "dopahar": (14, "pm"),
    "दोपहर": (14, "pm"), "afternoon": (14, "pm"), "evening": (18, "pm"), "shaam": (18, "pm"), "sham": (18, "pm"), "शाम": (18, "pm"),
    "night": (21, "pm"), "raat": (21, "pm"), "रात": (21, "pm"), "midnight": (0, ""),
}
_PART = "(?:" + "|".join(sorted(_PARTS, key=len, reverse=True)) + ")"
_EVERY = r"(?:every|each|har|हर|once (?:a|every|each)|on every|on each)"
_DAY_WORD = rf"(?:{_WEEKDAY}s?|(?:mon|tues?|wed|thur?s?|fri|sat|sun)s?)"
_LIST = rf"{_DAY_WORD}(?:\s*(?:,|and|&|aur|और|\+|/)\s*(?:and\s+)?{_DAY_WORD})*"
_CLOCK = (
    rf"(?:(?P<pre>at|by|around|@|{_PART})\s+(?:at\s+)?)?(?P<h>\d{{1,2}})(?:[:.](?P<m>\d\d))?\s*"
    rf"(?P<half>a\.?m\.?|p\.?m\.?)?\s*(?P<post>baje|बजे|o'?clock|hrs|hours|h)?(?:\s+(?:in the|at)\s+(?P<part>{_PART}))?"
)

_ALERT = re.compile(
    r"^(?:please\s+|can you\s+|could you\s+)?(?:(?:tell|alert|notify|warn|ping|inform|message|text)\s+"
    r"(?P<who>me|us|everyone|the team|#[\w\-]+|[^,]{0,30}?)"
    r"|let\s+(?P<who2>me|us|the team|#[\w\-]+)\s+know|(?:send|post)\s+(?:me\s+|us\s+)?an?\s+(?:alert|message|warning))"
    r"\s*(?P<where>(?:in|on|to)\s+#?[\w\-]+\s+)?(?:when|if|as soon as|whenever|once|every time)\s+(?P<rest>.+)$", re.IGNORECASE)
_ALERT_HINDI = re.compile(
    r"^(?:jab|agar|जब|अगर)\s+(?:bhi\s+)?(?P<rest>.+?)\s*,?\s*(?:to|tab|तो|तब)\s+(?:(?:mujhe|hume|humein|mujhko|मुझे|हमें)\s+)?"
    r"(?P<where>#[\w\-]+\s+(?:me|mein|par|pe)\s+)?(?:batao|bata dena|batana|bata do|bataiye|alert karo|alert karna|बताओ|बता देना|बताना)\W*$",
    re.IGNORECASE)
_NORMAL = r"(?:normal|usual|average|ordinary|expected|the norm|aam|zyada normal se|सामान्य)"
_UP = r"(?:above|over|more than|higher than|greater than|exceeds?|cross(?:es)?|past|beyond|se zyada|se upar|se jyada)"
_DOWN = r"(?:below|under|less than|lower than|fewer than|beneath|se kam|se neeche|se niche)"
_MONEY = r"(?:₹|\$|€|£|rs\.?|inr|usd)?\s*(?P<n>\d[\d,]*(?:\.\d+)?)\s*(?P<scale>k|thousand|hazaa?r|lakhs?|lacs?|m|million|cr|crores?)?\s*%?"
_SCALE = {"k": 1e3, "thousand": 1e3, "hazar": 1e3, "hazaar": 1e3, "lakh": 1e5, "lac": 1e5, "m": 1e6, "million": 1e6, "cr": 1e7, "crore": 1e7}
_VERB = (
    r"(?:is|are|go(?:es)?|gets?|rises?|climbs?|jumps?|drops?|falls?|dips?|sinks?|becomes?|be|was|were|ho|ho jaye|ho jaaye|ho jayein|jaye|jaaye"
    r"|chala jaye|stays?)")
_RISES = (
    r"(?:spikes?|jumps?|surges?|shoots? up|rises?|goes? up|explodes?|badh jaye|badh jaaye|zyada ho|zyada ho jaye|zyada hon|jyada ho)")
_FALLS = r"(?:drops?|falls?|dips?|crash(?:es)?|goes? down|collapses?|gir jaye|gir jaaye|kam ho|kam ho jaye|kam hon)"
_ODD = rf"(?:un(?:usual|expected)|odd|strange|weird|out of (?:the )?ordinary|off|abnormal|not {_NORMAL})"
_TOO = r"(?:(?:is|are|gets?|goes?|go)\s+)?(?:unusually|too|very|suspiciously|abnormally)"
_ASKS = re.compile(
    r"^(?:why|what|what's|how|which|who|where|when|did|do|does|is|are|was|were|kya|kyu|kyun|kyon|kitna|kitni|kitne|क्या|क्यों)\b", re.IGNORECASE)


# Reading a sentence --------------------------------------------------------------------------------

def parse(text: str, *, week_starts: str = "monday", year_starts: int = 1) -> Plan | None:
    """The plan in a sentence, or None when it doesn't ask for something that repeats.

    Raises TimingError for a rhythm that Querion can't keep, such as every second week.
    """
    text = re.sub(r"\s+", " ", text.replace("\u2019", "'")).strip()
    if not text or len(text) > 600:
        return None
    alert = _alert(text)
    if alert:
        return alert
    if _ASKS.match(text):                                   # "why did daily orders fall" asks something now
        return None
    rest, to, channel = _place(text)
    found = _rhythm(rest, week_starts, year_starts)
    if found is None:
        return None
    cron_days, hourly, rest, note, part = found
    if hourly:
        ask = _question(rest)
        return Plan(hourly, words(hourly), ask, to, channel, note)
    clock, rest = _clock(rest, part)
    notes = [n for n in (note, clock.note) if n]
    cron = f"{clock.minute} {','.join(map(str, clock.hours))} {cron_days}"
    return Plan(cron, words(cron), _question(rest), to, channel, " ".join(notes))


def _rhythm(text: str, week_starts: str, year_starts: int) -> tuple[str, str, str, str, str] | None:
    """(day, month and weekday fields; a whole cron line for hourly ones; the text without it; a note; a part of the day)."""
    def cut(match: re.Match[str]) -> str:
        return f"{text[:match.start()]} {text[match.end():]}"

    def find(pattern: str) -> re.Match[str] | None:
        return re.search(rf"{_B}(?:{pattern}){_E}", text, re.IGNORECASE)

    if m := find(rf"{_EVERY}\s+(?:other|second|alternate|2nd|two|2)\s+(?:weeks?|months?|days?)|fortnightly|bi-?weekly|every fortnight"
                 r"|alternate (?:day|week|month)s?"):
        raise TimingError(f"I can send a report every day, week, month or quarter, but not \"{m.group(0)}\". Which of those would do?")
    if m := find(rf"{_EVERY}\s+(?:(?P<n>\d+|two|three|four|six)\s+)?(?P<u>hours?|ghante|minutes?|mins?)|hourly"):
        return _by_hour(m, cut(m))
    first_week = {"monday": "mon", "sunday": "sun", "saturday": "sat"}.get(week_starts.lower(), "mon")
    nth = r"(?P<nth>first|1st|second|2nd|third|3rd|fourth|4th|last)"
    of_month = rf"(?:\s+(?:of|in)\s+(?:the|every|each|a)\s+month|\s+{_EVERY}\s+month|\s+of\s+month)"
    if m := find(rf"(?:{_EVERY}\s+|on\s+)?(?:the\s+)?{nth}\s+(?P<d>{_DAY_WORD}){of_month}"):
        n = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4}.get(m["nth"].lower())
        day = DAYS[_weekday(m["d"])]
        return f"* * {day}#{n}" if n else f"* * L{(_weekday(m['d']) + 1) % 7}", "", cut(m), "", ""
    if m := find(rf"(?:{_EVERY}\s+month\s+)?(?:on\s+)?(?:the\s+)?(?P<e>last|first)\s+day(?:{of_month})?") or find(
            r"(?:at|by|on)\s+(?:the\s+)?month(?:'s)?[ -]end"):
        if "month" in m.group(0).lower() or re.search(rf"{_EVERY}\s+month|monthly", text, re.IGNORECASE):
            rest = re.sub(rf"{_B}(?:{_EVERY}\s+month|monthly){_E}", " ", cut(m), flags=re.IGNORECASE)
            return ("1 * *" if (m.groupdict().get("e") or "last").lower() == "first" else "L * *"), "", rest, "", ""
    dates = r"(?P<d>\d{1,2})(?:st|nd|rd|th)?(?:\s*(?:and|&|,|aur)\s*(?:the\s+)?(?P<d2>\d{1,2})(?:st|nd|rd|th)?)?"
    for pattern in (
        rf"(?:{_EVERY}\s+(?:month|mahine|महीने)|monthly)(?:\s+(?:ki|ke|की|के))?\s+(?:on\s+)?(?:the\s+)?{dates}"
        r"(?:\s+(?:tarikh|taarikh|तारीख))?(?:\s+ko)?(?!\s*(?:am|pm|baje|:))",
        rf"(?:on\s+)?(?:the\s+)?{dates}(?:\s+day)?{of_month}",
        r"(?:every|each)\s+(?P<d>\d{1,2})(?:st|nd|rd|th)(?:\s*(?:and|&|,)\s*(?:the\s+)?(?P<d2>\d{1,2})(?:st|nd|rd|th))?",
    ):
        if m := find(pattern):
            return _by_date([int(m["d"])] + ([int(m["d2"])] if m["d2"] else []), cut(m))
    if m := find(rf"(?P<a>{_DAY_WORD})\s*(?:to|-|\u2013|through|se)\s*(?P<b>{_DAY_WORD})"):
        a, b = _weekday(m["a"]), _weekday(m["b"])
        days = ",".join(DAYS[(a + i) % 7] for i in range((b - a) % 7 + 1))
        rest = re.sub(rf"{_B}(?:{_EVERY}\s*(?:day)?|daily)\s*,?\s*$", " ", text[:m.start()], flags=re.IGNORECASE) + text[m.end():]
        return f"* * {'mon-fri' if days == 'mon,tue,wed,thu,fri' else days}", "", rest, "", ""
    named = "|".join(_DAYS_AT_ONCE)
    if m := find(rf"(?:{_EVERY}\s+|on\s+)?(?P<w>{named})s?"):
        if m.group(0).lower() != m["w"].lower():            # "weekday" alone may belong to the question
            return f"* * {_DAYS_AT_ONCE[m['w'].lower()]}", "", cut(m), "", ""
    if m := find(rf"(?:{_EVERY}|weekly(?:\s+on)?|once a week on|hafte me|on)\s+(?P<l>{_LIST})(?:\s+(?:ko|को))?(?:\s+(?P<p>{_PART}))?") or find(
            rf"(?P<l>{_WEEKDAY}s)(?:\s+(?P<p>{_PART}))?"):
        plural = re.search(rf"(?:{_WEEKDAY})s{_E}", m["l"], re.IGNORECASE)
        if plural or not re.match(r"on\b", m.group(0), re.IGNORECASE):       # "on Monday" is once, "on Mondays" is every week
            days = sorted({_weekday(d) for d in re.findall(_DAY_WORD, m["l"], re.IGNORECASE)})
            return f"* * {','.join(DAYS[d] for d in days)}", "", cut(m), "", (m["p"] or "").lower()
    if m := find(rf"{_EVERY}\s+(?P<p>{_PART})|(?:rozana|roz|रोज़|रोज)\s+(?P<p2>{_PART})"):
        return "* * *", "", cut(m), "", (m["p"] or m["p2"]).lower()
    if m := find(rf"{_EVERY}\s+(?:single\s+)?(?:day|din|दिन)|daily|every ?day|roz|rozana|रोज़|रोज|once a day"):
        return "* * *", "", cut(m), "", ""
    if m := find(rf"{_EVERY}\s+(?:week|hafte|हफ्ते)|weekly|once a week"):
        return f"* * {first_week}", "", cut(m), f"You named no day, so I took {WEEKDAYS[DAYS.index(first_week)]}.", ""
    if m := find(rf"{_EVERY}\s+(?:month|mahine|महीने)|monthly|once a month"):
        return "1 * *", "", cut(m), "You named no day, so I took the 1st.", ""
    if m := find(rf"{_EVERY}\s+(?:quarter|timahi)|quarterly"):
        months = sorted((year_starts - 1 + 3 * i) % 12 + 1 for i in range(4))
        return f"1 {','.join(map(str, months))} *", "", cut(m), "You named no day, so I took the first day of each quarter.", ""
    return None


def _by_hour(m: re.Match[str], rest: str) -> tuple[str, str, str, str, str]:
    count = {"two": 2, "three": 3, "four": 4, "six": 6}.get((m.groupdict().get("n") or "1").lower()) or int(m.groupdict().get("n") or 1)
    unit = (m.groupdict().get("u") or "hour").lower()
    if unit.startswith("min"):
        if count < LEAST_MINUTES or 60 % count:
            raise TimingError(f"I can report every 15, 20 or 30 minutes at most, not every {count}. For something urgent, ask for an alert.")
        return "", f"*/{count} * * * *", rest, "", ""
    if count > 23 or 24 % count:
        raise TimingError(f"Every {count} hours doesn't fit into a day. I can do every 1, 2, 3, 4, 6, 8 or 12 hours.")
    hours, note = "*" if count == 1 else f"*/{count}", ""
    pattern = rf"{_B}(?:between|from)\s+(?P<a>\d{{1,2}})\s*(?P<x>am|pm)?\s*(?:and|to|-)\s*(?P<b>\d{{1,2}})\s*(?P<y>am|pm)?{_E}"
    if span := re.search(pattern, rest, re.IGNORECASE):
        first = _hour(int(span["a"]), span["x"] or "")
        last = _hour(int(span["b"]), span["y"] or ("pm" if int(span["b"]) <= first % 12 or int(span["b"]) < int(span["a"]) else ""))
        if first < last <= 23:
            hours = f"{first}-{last}" + (f"/{count}" if count > 1 else "")
            rest = f"{rest[:span.start()]} {rest[span.end():]}"
    return "", f"0 {hours} * * *", rest, note, ""


def _by_date(days: list[int], rest: str) -> tuple[str, str, str, str, str]:
    if not all(1 <= d <= 31 for d in days):
        raise TimingError("A month has the days 1 to 31. Which one do you mean?")
    if 31 in days:                                          # said by people who mean the end of the month
        fields = ",".join(["L" if d == 31 else str(d) for d in sorted(days)])
        return f"{fields} * *", "", rest, "In months without a 31st I take the last day.", ""
    note = f"Months without a {max(days)}th are left out." if max(days) > 28 else ""
    return f"{','.join(map(str, sorted(set(days))))} * *", "", rest, note, ""


def _clock(text: str, part: str) -> tuple[_Time, str]:
    """The time of day in what is left of the sentence."""
    hours: list[int] = []
    minutes: set[int] = set()
    notes: list[str] = []
    spans: list[tuple[int, int]] = []
    last_end = -1
    for m in re.finditer(rf"{_B}{_CLOCK}{_E}", text, re.IGNORECASE):
        joined = last_end >= 0 and re.fullmatch(r"\s*(?:and|&|,|aur|\+)\s*(?:at\s+)?", text[last_end:m.start()], re.IGNORECASE)
        if not (m["pre"] or m["m"] or m["half"] or m["post"] or m["part"] or joined):
            continue
        hour, minute = int(m["h"]), int(m["m"] or 0)
        if hour > 24 or minute > 59 or (m["post"] or "").lower() in ("h", "hours") and not (m["pre"] or m["m"]):
            continue
        said = next((p.lower() for p in (m["part"], m["pre"], part) if p and p.lower() in _PARTS), "")
        half = (m["half"] or "").replace(".", "").lower() or (_PARTS[said][1] if said else "")
        if said in ("raat", "night", "रात") and hour == 12:
            half = "am"
        exact = bool(half) or hour > 12 or hour == 0 or m["h"].startswith("0")
        read = _hour(hour % 24, half)
        if not exact and 1 <= hour <= 6:
            read = hour + 12
            notes.append(f"I read {hour}{f':{minute:02d}' if minute else ''} as {read}:{minute:02d}.")
        hours.append(read)
        minutes.add(minute)
        spans.append((last_end if joined else m.start(), m.end()))
        last_end = m.end()
    if not hours and (m := re.search(rf"{_B}(?:in the\s+|at\s+)?(?P<p>{_PART}){_E}", text, re.IGNORECASE)):
        hours, minutes = [_PARTS[m["p"].lower()][0]], {0}
        spans.append(m.span())
    if not hours:
        hours, minutes = [_PARTS[part][0] if part else 9], {0}
        if not part:
            notes.append("You named no time, so I took 9:00.")
    if len(minutes) > 1:
        raise TimingError("One report can go out at several hours only when the minutes are the same, such as 9:30 and 17:30. "
                          "Ask for two reports otherwise.")
    for start, end in reversed(spans):
        text = f"{text[:start]} {text[end:]}"
    return _Time(sorted(set(hours)), minutes.pop(), " ".join(notes)), text


def _hour(hour: int, half: str) -> int:
    if half == "pm" and hour < 12:
        return hour + 12
    return 0 if half == "am" and hour == 12 else hour


def _weekday(word: str) -> int:
    low = word.lower()
    if low in _DAY_OF:
        return _DAY_OF[low]
    if low.rstrip("s") in _DAY_OF:
        return _DAY_OF[low.rstrip("s")]
    return DAYS.index(low[:3])


def _place(text: str) -> tuple[str, str, str]:
    """(the text without the place, "#sales", "slack")."""
    to = channel = ""
    app = rf"{_B}(?:on|via|over|through|par|pe)\s+(?:our\s+|my\s+)?(?P<a>{'|'.join(APPS)}|microsoft teams|ms teams)(?:\s+(?:par|pe))?{_E}"
    if m := re.search(app, text, re.IGNORECASE):
        channel = m["a"].lower().split()[-1]
        text = f"{text[:m.start()]} {text[m.end():]}"
    marked = r"(?:\b(?:in|into|to|on)\s+)?(?:the\s+)?(?P<c>#[\w\-\u0900-\u097F]+)(?:\s+(?:channel|me|mein|par|pe)\b)?"
    called = r"\b(?:in|into|to)\s+(?:the\s+|our\s+)(?P<c>[\w\-]+)\s+channel\b"
    if m := re.search(marked, text, re.IGNORECASE) or re.search(called, text, re.IGNORECASE):
        to = "#" + m["c"].lstrip("#").lower()
        text = f"{text[:m.start()]} {text[m.end():]}"
    return text, to, channel


def _question(text: str) -> str:
    """What is left, without the words around it: "send me last week's revenue please" is about last week's revenue."""
    text = re.sub(r"\s+", " ", text).strip(" ,.;:!?-")
    ends = r"(?:please|pls|thanks|thank you|bhejo|bhej do|bhej dena|bhejna|dikhao|dena|chahiye|भेजो|भेज दो|भेजना)"
    starts = (r"(?:(?:please|can you|could you|and|then|also|i want|i'd like|i would like|we want|we need|i need|mujhe|hume|humein|मुझे|हमें)\s+)*"
              r"(?:(?:to\s+)?(?:send|post|share|give|show|message|mail|get|drop|report|remind|tell|run|do|write|make|prepare|schedule)\b\s*)?"
              r"(?:(?:me|us|the team|everyone|everybody|out)\b\s*)?(?:(?:with|of|about|on)\s+(?=\w))?"
              r"(?:(?:a|an)\s+(?:report|summary|update|brief|message)\s+(?:of|on|about|with|for)\s+)?")
    before = None
    while before != text:
        before = text
        text = re.sub(rf"^(?:{starts})", "", text, count=1, flags=re.IGNORECASE).strip(" ,.;:!?-")
        text = re.sub(rf"\s*,?\s*{_B}{ends}$", "", text, flags=re.IGNORECASE).strip(" ,.;:!?-")
    return re.sub(r"\s+([,.?])", r"\1", text)


# Alerts --------------------------------------------------------------------------------------------

def _alert(text: str) -> Plan | None:
    match = _ALERT.match(text) or _ALERT_HINDI.match(text)
    if not match:
        return None
    named = match.groupdict()
    around = " ".join(str(named.get(k) or "") for k in ("who", "who2", "where"))
    rest, to, channel = _place(match["rest"].strip(" .!?"))
    if not to and (m := re.search(r"#[\w\-]+", around)):
        to = m.group(0).lower()
    grain = "day"
    per = rf"{_B}(?:(?:a|per|each|every|this|in a|in one)\s+(?P<g>day|week|month)|(?P<t>today)|(?P<w>daily|weekly|monthly)){_E}"
    if m := re.search(per, rest, re.IGNORECASE):
        grain = (m["g"] or {"daily": "day", "weekly": "week", "monthly": "month"}.get((m["w"] or "").lower()) or "day").lower()
        rest = re.sub(r"\s+", " ", f"{rest[:m.start()]} {rest[m.end():]}").strip()
    found = _condition(rest)
    if found is None:
        return None
    metric, way, limit = found
    cron = "5 9 * * *" if way == "down" and limit is not None else "5 8-22 * * *"
    when = "once a day at 9:05, for the day before" if cron.startswith("5 9") else "every hour from 8:05 to 22:05"
    note = "" if way != "down" or limit is None else f"Below a limit can only be told once a {grain} is over."
    return Plan(cron, when, "", to, channel, note, Alert(metric, way, limit, grain))


def _condition(text: str) -> tuple[str, str, float | None] | None:
    """(metric, way, limit) of "refunds go above normal" or "orders drop below 50"."""
    text = re.sub(r"^(?:the|our|my|there (?:is|are))\s+", "", text.strip(), flags=re.IGNORECASE)
    tries: list[tuple[str, str]] = [
        (rf"^(?P<x>.+?)\s+(?:{_VERB}\s+)?{_UP}\s+(?:the\s+|our\s+)?{_NORMAL}(?:\s+\w+)?$", "up"),
        (rf"^(?P<x>.+?)\s+(?:{_VERB}\s+)?{_DOWN}\s+(?:the\s+|our\s+)?{_NORMAL}(?:\s+\w+)?$", "down"),
        (rf"^(?P<x>.+?)\s+(?:{_VERB}\s+)?{_UP}\s+{_MONEY}(?:\s+[a-z]+)?$", "up"),
        (rf"^(?P<x>.+?)\s+(?:{_VERB}\s+)?{_DOWN}\s+{_MONEY}(?:\s+[a-z]+)?$", "down"),
        (rf"^(?P<x>.+?)\s+{_MONEY}\s+{_UP}(?:\s+{_VERB})?$", "up"),
        (rf"^(?P<x>.+?)\s+{_MONEY}\s+{_DOWN}(?:\s+{_VERB})?$", "down"),
        (rf"^(?P<x>.+?)\s+{_TOO}\s+(?:high|many)$", "up"),
        (rf"^(?P<x>.+?)\s+{_TOO}\s+(?:low|few)$", "down"),
        (rf"^(?P<x>.+?)\s+(?:suddenly\s+)?{_RISES}(?:\s+suddenly|\s+sharply)?$", "up"),
        (rf"^(?P<x>.+?)\s+(?:suddenly\s+)?{_FALLS}(?:\s+suddenly|\s+sharply)?$", "down"),
        (rf"^(?P<x>.+?)\s+(?:is|are|looks?|gets?|go(?:es)?|seems?|behaves?)\s+{_ODD}$", ""),
        (r"^(?:something(?: is)?|anything(?: is)?)\s+(?:unusual|odd|strange|weird)\s+(?:happens\s+)?(?:with|to|in)\s+(?P<x>.+)$", ""),
    ]
    for pattern, way in tries:
        if m := re.match(pattern, text, re.IGNORECASE):
            metric = re.sub(r"^(?:the|our|my|number of|the number of)\s+(?=\w)", "", m["x"].strip(" ,"), flags=re.IGNORECASE)
            limit = None
            if m.groupdict().get("n"):
                scale = (m["scale"] or "").lower().removesuffix("s")
                limit = float(m["n"].replace(",", "")) * _SCALE.get(scale, 1)
            if metric and len(metric) <= 80:
                return metric, way, limit
    return None


# Cron lines ----------------------------------------------------------------------------------------

def check(cron: str) -> str:
    """A cron line of five fields that isn't too frequent, or a TimingError."""
    line = " ".join(cron.split())
    line = {"@daily": "0 0 * * *", "@midnight": "0 0 * * *", "@hourly": "0 * * * *", "@weekly": "0 0 * * 0", "@monthly": "0 0 1 * *"}.get(line, line)
    if len(line.split(" ")) != 5 or not croniter.is_valid(line):
        raise TimingError(f"\"{cron[:60]}\" isn't a cron line of five fields. Write it in words, such as: every Monday at 9:00.")
    base = dt.datetime(2026, 1, 1)
    turns = croniter(line, base)
    try:
        times = [turns.get_next(dt.datetime) for _ in range(6)]
    except CroniterError as exc:
        raise TimingError(f"\"{cron[:60]}\" never comes round. Check the day and the month.") from exc
    if any((b - a).total_seconds() < LEAST_MINUTES * 60 for a, b in zip(times, times[1:])):
        raise TimingError(f"That is more often than every {LEAST_MINUTES} minutes. For something urgent, ask for an alert.")
    return line


def next_time(cron: str, after: dt.datetime, zone: ZoneInfo) -> dt.datetime:
    """The next run after a moment, on the clock of the company.

    When clocks go forward, a time that doesn't exist that day runs an hour later. When they go back, a time that comes twice runs once.
    """
    local = after.astimezone(zone).replace(tzinfo=None)
    turns = croniter(cron, local)
    while True:
        there = turns.get_next(dt.datetime).replace(tzinfo=zone).astimezone(UTC)
        if there > after:
            return there.astimezone(zone)


def due_between(cron: str, after: dt.datetime, until: dt.datetime, zone: ZoneInfo, *, most: int = 500) -> list[dt.datetime]:
    """Every run after one moment and up to another. Only the last `most` are kept."""
    out: list[dt.datetime] = []
    at = after
    while (at := next_time(cron, at, zone)) <= until:
        out.append(at)
        if len(out) > 2 * most:
            del out[:most]
    return out[-most:]


def words(cron: str) -> str:
    """A cron line as people say it. An unusual one comes back as it is."""
    parts = cron.split()
    if len(parts) != 5:
        return cron
    minute, hour, day, month, weekday = parts
    if m := re.fullmatch(r"\*/(\d+)", minute):
        return f"every {m[1]} minutes" if hour == day == month == weekday == "*" else f"cron {cron}"
    if not minute.isdigit():
        return f"cron {cron}"
    if hour == "*" or (m := re.fullmatch(r"\*/(\d+)", hour)) or re.fullmatch(r"(\d+)-(\d+)(?:/(\d+))?", hour):
        if day != "*" or month != "*":
            return f"cron {cron}"
        step = re.search(r"/(\d+)$", hour)
        often = f"every {step[1]} hours" if step else "every hour"
        if span := re.match(r"(\d+)-(\d+)", hour):
            often += f" from {int(span[1])}:{int(minute):02d} to {int(span[2])}:{int(minute):02d}"
        return often if weekday == "*" else f"{often}, {_on(weekday) or f'cron {cron}'}"
    if not re.fullmatch(r"\d+(?:,\d+)*", hour):
        return f"cron {cron}"
    times = _and([f"{int(h)}:{int(minute):02d}" for h in hour.split(",")])
    if day == month == weekday == "*":
        return f"every day at {times}"
    if day == month == "*":
        on = _on(weekday)
        return f"{on} at {times}" if on else f"cron {cron}"
    if weekday == "*" and re.fullmatch(r"(?:L|\d+)(?:,(?:L|\d+))*", day):
        days = _and(["last day" if d.upper() == "L" else _nth(int(d)) for d in day.split(",")])
        if month == "*":
            return f"on the {days} of every month at {times}"
        if re.fullmatch(r"\d+(?:,\d+)*", month):
            return f"on the {days} of {_and([MONTHS[int(m) - 1] for m in month.split(',')])} at {times}"
    return f"cron {cron}"


def _on(weekday: str) -> str:
    low = weekday.lower()
    if low in ("mon-fri", "1-5"):
        return "every weekday"
    if m := re.fullmatch(r"([a-z]{3})#(\d)", low):
        return f"on the {['first', 'second', 'third', 'fourth', 'fifth'][int(m[2]) - 1]} {WEEKDAYS[DAYS.index(m[1])]} of every month"
    if m := re.fullmatch(r"l(\d)", low):
        return f"on the last {WEEKDAYS[(int(m[1]) - 1) % 7]} of every month"
    names = []
    for part in low.split(","):
        if part in DAYS:
            names.append(WEEKDAYS[DAYS.index(part)])
        elif part.isdigit() and int(part) <= 7:
            names.append(WEEKDAYS[(int(part) - 1) % 7])
        else:
            return ""
    if set(names) == {"Saturday", "Sunday"}:
        return "every Saturday and Sunday"
    return f"every {_and(names)}"


def _nth(day: int) -> str:
    return f"{day}{'th' if 10 < day % 100 < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th')}"


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
