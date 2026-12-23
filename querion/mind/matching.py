"""Finds the metric or the approved question that a person means, without a model.

A wrong match is worse than none: the person gets a confident answer to a question they
didn't ask. So this works by leftovers. The words that name the period, the metric and the
plain asking ("how much ... did we make") are taken away, and whatever remains is something
the entry doesn't explain. Only when nothing remains can a match be sure.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING, Any

from querion.mind.metricsql import adds_up

if TYPE_CHECKING:
    import datetime as dt

    from querion.mind.meaning import Approved, Metric
    from querion.mind.periods import Calendar, Period

_WORD = re.compile(r"[\w\u0900-\u097F]+|[%<>=+&]")

# Words of asking. Left out on purpose, because they change the question: my, not, new, all, by, per, from, to, and, also, about, average, why.
_ASKING = frozenset("""
    what whats s which how much was were is are be been the a an our we ours did do does have had has get got gotten make made making earn earned
    show me tell give please can could would you i d want see for in of on at over during doing going look looking looks like hi hello hey querion
    it kya kitna kitni hai hain tha thi hua hui hue huye ka ke ki ko mein mai batao bata bataiye bataye dikhao dikha dikhaiye zara bhai yaar
    hamara hamari hamare humara humari apna apni apne rahi raha rahe aaya aayi aaye mila mili mile gaya gayi kar karo do de dena
    क्या कितना कितनी कितने है हैं था थी थे हुआ हुई हुए का के की को में बताओ बताइए बता दिखाओ हमारा हमारी हमारे रही रहा रहे दो
""".split())
_PHRASES = [
    ("want", "to", "know"), ("like", "to", "know"), ("like", "to", "see"), ("want", "to", "see"), ("let", "me", "know"), ("have", "a", "look", "at"),
]
_COUNTING = frozenset({"many", "number", "count", "quantity", "kitne"})
_SUMMING = frozenset({"total", "overall", "kul", "कुल"})
_MONEY = re.compile(r"[₹$€£¥%]|^(inr|usd|eur|gbp|aed|rs|rupees?|dollars?|euros?|pounds?|percent|points?|lakhs?|crores?)$", re.IGNORECASE)


def _root(word: str) -> str:
    """Orders and order are one word."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and re.search(r"(ss|sh|ch|x)es$", word):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


_ASKED = _ASKING | {_root(w) for w in _ASKING}


def tokens(text: str) -> list[str]:
    """Lower case and singular. An abbreviation that looks like a plain word keeps its capitals: revenue in the US isn't revenue for us."""
    shouting = text.upper() == text
    out = []
    for word in _WORD.findall(text.replace("\u2019", "'")):
        low = word.lower()
        if not shouting and len(word) > 1 and word.isupper() and low in _ASKING | {"us", "or", "and"}:
            out.append(word)
        else:
            out.append(_root(low))
    return out


class Matcher:
    def __init__(self, metrics: Sequence[Metric], approved: Sequence[Approved], calendar: Calendar) -> None:
        self.calendar = calendar
        self.phrases: dict[tuple[str, ...], list[Metric]] = defaultdict(list)
        for metric in metrics:
            for name in dict.fromkeys(tuple(tokens(n)) for n in (metric.name, *metric.synonyms)):
                if name:
                    self.phrases[name].append(metric)
        self.longest = max((len(p) for p in self.phrases), default=0)
        self.sums = {id(m): adds_up(m) for m in metrics}
        self.known = [(a, self._shape(a.question, None)[0]) for a in approved]
        self.weight = Counter(w for _, shape in self.known for w in set(shape))

    def _shape(self, text: str, now: dt.datetime | None) -> tuple[list[str], list[tuple[tuple[str, ...], list[Metric]]], list[Period], list[str]]:
        """The question without its period and its words of asking, with metrics under one name each."""
        found = self.calendar.find(text, now)
        bare, last = [], 0
        for f in found:
            bare.append(text[last:f.start])
            last = f.end
        words = tokens(" ; ".join([*bare, text[last:]]))
        for phrase in _PHRASES:
            for i in range(len(words) - len(phrase), -1, -1):
                if tuple(words[i:i + len(phrase)]) == phrase:
                    del words[i:i + len(phrase)]
        out: list[str] = []
        named: list[tuple[tuple[str, ...], list[Metric]]] = []
        extra: list[str] = []                               # words that are fine for some metrics only
        i = 0
        while i < len(words):
            for size in range(min(self.longest, len(words) - i), 0, -1):
                metrics = self.phrases.get(tuple(words[i:i + size]))
                if metrics:
                    named.append((tuple(words[i:i + size]), metrics))
                    out.append("\x00" + "|".join(sorted({m.name.lower() for m in metrics})))
                    i += size
                    break
            else:
                if words[i] in _COUNTING or words[i] in _SUMMING:
                    extra.append(words[i])
                    out.append("many" if words[i] in _COUNTING else "total")
                elif words[i] not in _ASKED:
                    out.append({"per": "by", "each": "by", "every": "by", "versus": "vs", "against": "vs"}.get(words[i], words[i]))
                i += 1
        return out, named, [f.period for f in found], extra

    def find(self, question: str, now: dt.datetime) -> Iterator[tuple[str, Any, float, list[str], list[Period], str]]:
        """Yields (kind, entry, score, words left over, periods, reason it can't be sure)."""
        if len(question) > 500:                             # nobody asks for one number in that many words
            return
        shape, named, periods, extra = self._shape(question, now)
        if not shape:
            return
        yield from self._approved(shape, periods)
        spare = [w for w in shape if not w.startswith("\x00") and w not in ("many", "total")]
        seen: set[int] = set()
        for _, metrics in named:
            for metric in metrics:
                if id(metric) in seen:
                    continue
                seen.add(id(metric))
                left = list(spare)
                if any(w in _SUMMING for w in extra) and not self.sums[id(metric)]:
                    left.append("total")
                reason = ""
                if any(w in _COUNTING for w in extra) and _MONEY.search(metric.unit.strip()):
                    reason = "the question asks how many, and this metric is an amount"
                if len(named) > 1:
                    reason = "the question names more than one metric"
                yield "metric", metric, 1 / (1 + 0.6 * len(left) + (0.5 if len(named) > 1 else 0)), left, periods, reason

    def _approved(self, shape: list[str], periods: list[Period]) -> Iterator[tuple[str, Any, float, list[str], list[Period], str]]:
        asked = Counter(shape)
        for item, known in self.known:
            if known == shape:
                yield "approved", item, 1.0, [], periods, ""
                continue
            have = Counter(known)
            both = asked & have
            if not both:
                continue

            def heavy(words: Counter[str]) -> float:
                return sum(n / (1 + 0.3 * self.weight[w]) for w, n in words.items())
            score = heavy(both) / heavy(asked | have)
            if score >= 0.6:
                left = [_said(w) for w in (asked - have) + (have - asked)]
                reason = "" if left else "the same words in another order"
                yield "approved", item, min(0.95, score), left, periods, reason


def _said(word: str) -> str:
    return word.removeprefix("\x00")
