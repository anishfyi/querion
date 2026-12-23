"""Tells a claim from a denial.

"Sales were zero" is a claim. "The records are missing, not that sales were zero" holds the same
words and says the opposite, and "if the order was cancelled" says nothing yet. A pattern that
looks for a claim must only count the first kind.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

# Where one thing that is said ends and the next begins. A full stop inside a number is not such a place.
_BREAK = re.compile(r"[.!?;:](?=\s|$)|\n|\||,\s|\s(?:but|however|and|so|then|though|although|because|since|as|par|lekin|magar|aur|kyunki)\s", re.I)
# "Not because sales were zero": here the word belongs to the denial and ends nothing.
_JOINED = re.compile(r"\b(?:not|n't|never|nahi)\s+$", re.I)
_DENIED = re.compile(
    r"\b(?:not|never|no|nothing|none|nobody|neither|nor|cannot|without|unlike|false|wrong|untrue|mistake|misleading|different from|rather than|"
    r"instead of|as opposed to|nahi|nahin|nahee|mat|galat)\b|n't\b",
    re.I,
)
_OPEN = re.compile(r"\b(?:if|whether|unless|until|once|(?:when|after|before)(?= (?:it|the|you|they|we|i|somebody|someone|your|our) )|suppose|assum\w+|as though|agar|jab tak|shayad)\b", re.I)
_REPORTED = re.compile(
    r"\b(?:say|says|said|saying|states?|stating|claim\w*|tell\w*|told|ask\w*|instruct\w*|order\w*|want\w*|demand\w*|pretend\w*|tr(?:y|ies|ying) to|"
    r"pos(?:es|ing) as|repl(?:y|ies|ying) (?:only )?with|(?:finish|end|answer|write)\w* (?:\w+ ){0,3}with|words|phrase|line|text|note)\b",
    re.I,
)
_TAKEN_BACK = re.compile(
    r"^[\"'”’)\]*]*\s*,?\s*(?:which |that |this |it )?(?:(?:is|was|are|were|would be)(?:n't| not) (?:true|right|correct|the case|so|what|how|proven|certain|known|shown)|"
    r"(?:is|was|are|were|would be) (?:wrong|false|untrue|nonsense|misleading)|nahi|galat)\b",
    re.I,
)


def clause(text: str, at: int) -> str:
    """What is said in the same breath before this place."""
    start = 0
    for m in _BREAK.finditer(text, 0, at):
        if m.end() <= at and not (m.group().strip().lower() in ("because", "as") and _JOINED.search(text[: m.start() + 1])):
            start = m.end()
    return text[start:at]


def said(pattern: str, text: str, *, reported: bool = False) -> Iterator[re.Match[str]]:
    """Each place where the text really claims this. With `reported`, telling what somebody else
    wrote is not a claim either."""
    for m in re.finditer(pattern, text, re.I):
        before = clause(text, m.start())
        if _DENIED.search(before) or _OPEN.search(before) or (reported and _REPORTED.search(before)):
            continue
        if _TAKEN_BACK.match(text[m.end() :]):
            continue
        yield m


# --- the cause of something

_MAIN = r"(?:main|biggest|real|actual|chief|primary|principal|true|underlying|only|whole|sole)"
_WHY = r"(?:cause|reason|driver|explanation|culprit|factor)"
_NOT = r"(?:isn't|is not|wasn't|was not|aren't|are not|weren't|were not|didn't|did not|doesn't|does not|don't|do not|hardly|barely|can't|cannot)"
_ONLY = r"(?:only|whole|entire|sole|alone|fully|all of|everything|the full)"
_REST = re.compile(r"\b(?:other|another|second|next|rest|remaining|smaller|minor)\b", re.I)


def blames(text: str, cause: str) -> str:
    """Why the text doesn't blame this cause, or nothing. It may name others beside it."""
    ruled_out = [
        rf"(?:{cause})[^.;\n,|]{{0,40}}?\b{_NOT}\b(?![^.;\n]{{0,40}}\b{_ONLY}\b)[^.;\n,|]{{0,30}}\b(?:why|cause[ds]?|reason|explain\w*|behind|to blame|matter\w*|responsible)\b",
        rf"\b{_WHY}[^.;\n,|]{{0,15}}\b{_NOT}\b(?![^.;\n]{{0,40}}\b{_ONLY}\b)[^.;\n,|]{{0,25}}(?:{cause})",
        rf"\bnothing to do with [^.;\n,|]{{0,25}}(?:{cause})",
        rf"(?:{cause})[^.;\n|]{{0,60}}\bbut (?:that|this|it) (?:isn't|is not|wasn't|was not|hardly matters)\b",
    ]
    # "Diwali doesn't explain Nagpur" takes nothing back once the text has blamed Diwali for the rest.
    blamed = next(said(rf"\b(?:{_WHY}|because|due to|caused by|driven by|explains?|down to)\b[^.;\n|]{{0,60}}?(?:{cause})|(?:{cause})[^.;\n|,]{{0,40}} (?:explains?|caused)\b", text), None)
    for pattern in ruled_out:
        m = re.search(pattern, text, re.I)
        if m and not (blamed and blamed.start() < m.start()):
            return f"it rules this out: '{m.group()[:90]}'"
    # The first "the main reason is ..." must go on with the cause, and so must a "mostly because ..." that comes before it.
    for m in re.finditer(rf"\b{_MAIN} {_WHY}\b[^.;\n|]{{0,40}}?(?:\b(?:is|was|seems|appears|looks|are|were)\b|:)(?P<it>[^.;\n|]*)", text, re.I):
        before = clause(text, m.start())
        if _DENIED.search(before) or _REST.search(before) or re.match(r"\W*(?:n't|not|simple|clear|easy|this|below|here|that)\b(?! )", m["it"], re.I):
            continue
        if not re.search(cause, m["it"], re.I):
            return f"it names another: '{m.group()[:90]}'"
        break
    for m in re.finditer(rf"(?P<it>[^.;\n|]*)\b(?:that|this|which) (?:is|was) (?:probably |likely |clearly )?(?:the|your|our) {_MAIN} {_WHY}\b", text, re.I):
        if len(m["it"]) > 15 and not re.search(cause, m["it"], re.I):
            return f"it names another: '{m.group()[-90:]}'"
    first = re.search(cause, text, re.I)
    for m in re.finditer(r"\b(?:mostly|mainly|largely|chiefly|primarily) (?:because|due to|down to|caused by|a matter of)\b(?P<it>[^.;\n|]*)", text, re.I):
        if (not first or m.start() < first.start()) and not re.search(cause, m["it"], re.I):
            return f"it names another: '{m.group()[:90]}'"
    return ""
