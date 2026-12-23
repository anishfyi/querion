"""The little Markdown that answers use, read once for pages, slides and spreadsheets.

Paragraphs, lists, bold, italics and code are kept. A link or a picture keeps its words and
loses its address: text in an answer can come from the data, and data can carry a planted link
that takes numbers out of the company when somebody opens it. `Span` has no place for an
address, so nothing that is made from it can hold a live one. HTML stays the letters it is.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape

from markdown_it import MarkdownIt
from markdown_it.token import Token

_BULLET = re.compile(r"(?m)^(\s{0,6})\u2022\s+")
_YEAR = re.compile(r"(?m)^(\s*\d{4,})([.)])")  # "2026. A good year" is a sentence and not item 2026 of a list
_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")
_READER = MarkdownIt("commonmark", {"html": False}).disable("code")  # four spaces in front are no code here
_READER.validateLink = lambda url: True  # read every link as one, whatever its address, so that only its words stay
_STYLES = {"strong_open": "bold", "em_open": "italic"}


@dataclass
class Span:
    text: str
    style: str = ""  # "", "bold", "italic" or "code"


@dataclass
class Block:
    kind: str  # "p", "li" or "ol"
    spans: list[Span]

    @property
    def text(self) -> str:
        return "".join(s.text for s in self.spans)


def clean(text: str) -> str:
    """Without the control characters that would break an XML or HTML file."""
    return _BAD.sub("", text)


def spans(tokens: list[Token], over: str = "") -> list[Span]:
    """The words of one line and how they look. `over` is the style of the whole line."""
    out: list[Span] = []
    styles: list[str] = []
    for token in tokens:
        if token.type in _STYLES:
            styles.append(_STYLES[token.type])
        elif token.type in ("strong_close", "em_close"):
            styles.pop()
        else:
            words = {"softbreak": " ", "hardbreak": " ", "image": _words(token)}.get(token.type, token.content)
            style = "code" if token.type == "code_inline" else over or ("bold" if "bold" in styles else styles[-1] if styles else "")
            if words and out and out[-1].style == style:
                out[-1].text += words
            elif words:
                out.append(Span(words, style))
    return [s for s in (Span(clean(s.text), s.style) for s in out) if s.text]


def _words(token: Token) -> str:
    return "".join(s.text for s in spans(token.children or []))


def blocks(text: str) -> list[Block]:
    out: list[Block] = []
    lists: list[str] = []
    fresh = heading = False
    text = _YEAR.sub(r"\1\\\2", _BULLET.sub(r"\1- ", clean(text or "").replace("\r\n", "\n")))
    for token in _READER.parse(text):
        match token.type:
            case "bullet_list_open" | "ordered_list_open":
                lists.append("ol" if token.type.startswith("o") else "li")
            case "bullet_list_close" | "ordered_list_close":
                lists.pop()
            case "list_item_open":
                fresh = True
            case "heading_open" | "heading_close":
                heading = token.type == "heading_open"
            case "inline" | "fence":
                if token.type == "fence":
                    line = [Span(words, "code")] if (words := " ".join(token.content.split("\n")).strip()) else []
                else:
                    line = spans(token.children or [], "bold" if heading else "")
                if not line:
                    continue
                if lists and not fresh and out:  # a second paragraph in the same item
                    out[-1].spans += [Span(" "), *line]
                else:
                    out.append(Block(lists[-1] if lists else "p", line))
                fresh = False
    return out


def plain(text: str) -> str:
    """The words alone."""
    return "\n".join(("\u2022 " if b.kind == "li" else "") + b.text for b in blocks(text))


def html(text: str) -> str:
    out: list[str] = []
    inside = ""
    for block in blocks(text):
        tag = {"li": "ul", "ol": "ol"}.get(block.kind, "")
        if tag != inside:
            if inside:
                out.append(f"</{inside}>")
            if tag:
                out.append(f"<{tag}>")
            inside = tag
        words = ""
        for span in block.spans:
            piece = escape(span.text)
            mark = {"bold": "strong", "italic": "em", "code": "code"}.get(span.style)
            if mark:
                piece = f"<{mark}>{piece}</{mark}>"
            words += piece
        out.append(f"<li>{words}</li>" if tag else f"<p>{words}</p>")
    if inside:
        out.append(f"</{inside}>")
    return "".join(out)
