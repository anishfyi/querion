"""No link in an answer leads anywhere but to Querion's own address.

Data can hold planted text such as "see [the list](https://evil/?d=...)", and one tap
or one preview would carry figures away. So an answer's Markdown is parsed and written
again from its parts: a link survives only when it leads to `web: address`, a picture
becomes its words, and HTML goes. Addresses are looked for in the parsed text, where
escapes and entities are resolved and can't hide one. What comes out is parsed once
more, and is flattened to plain words should anything be left.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from urllib.parse import urlsplit

from markdown_it import MarkdownIt
from markdown_it.token import Token

GONE = "(link removed)"

_MARKS = "\u0300-\u036f\u0900-\u0dff\u0e00-\u0eff\u200c\u200d"            # parts of letters in Hindi, Thai and others
_ALNUM = rf"(?:[^\W_]|[{_MARKS}])"
_LABEL = rf"{_ALNUM}(?:[\w\-{_MARKS}]{{0,62}}{_ALNUM})?"
_DOT = "[.\u3002\uff0e\uff61]"                                               # browsers read all four as a dot
_TOP = rf"(?:xn--[A-Za-z0-9\-]{{2,59}}|(?:[^\W\d_]|[{_MARKS}]){{2,24}})"
_REST = r"[^\s<>\"`|]*"
_FOUND = re.compile("|".join([
    rf"(?P<url>[A-Za-z][A-Za-z0-9+.\-]{{0,30}}:[\\/]{{2}}{_REST}|(?<![^\W_])www\.(?=[^\W_]){_REST})",
    r"(?P<scheme>(?<![^\W_])(?:(?:mailto|javascript|vbscript):\S+|(?:tel|sms|facetime|facetime-audio):\+?\d[\d\-]{5,}))",
    rf"(?P<slashes>(?<![:\w])[\\/]{{2,}}(?=[\w\[]){_REST})",
    rf"(?P<mail>(?<![^\W_])[\w.+%\-]{{1,64}}@(?:{_LABEL}{_DOT}){{1,12}}{_TOP}(?![\-_]*[^\W_]))",
    rf"(?P<host>(?<![^\W_])(?:{_LABEL}{_DOT}){{1,12}}{_TOP}(?![\-_]*[^\W_]))(?P<path>(?::\d{{1,5}})?(?:[/?\#\\]{_REST})?)",
    rf"(?P<number>(?<![\w.])\d{{1,3}}(?:\.\d{{1,3}}){{3}}(?::\d{{1,5}}|(?=[/?\#]))(?:[/?\#]{_REST})?)",
]), re.I)
_FILE = re.compile(r"(?i)\.(?:csv|tsv|xlsx?|pptx|docx|pdf|html|json|png|jpe?g|svg|parquet|sql|txt|yaml|duckdb|log)$")  # no site ends so
_AFTER = ").,;:!?]}*_~'\u2019\u201d"
_HIDDEN = re.compile("[\u00ad\u200b\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff]")   # unseen, or make text read backwards
_ENTITY = re.compile(r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});")
_TAGS = frozenset(
    "a abbr address area article aside audio b base bdi bdo big blockquote body br button canvas caption center cite code col colgroup "
    "data dd del details dfn dialog div dl dt em embed fieldset figcaption figure font footer form frame frameset h1 h2 h3 h4 h5 h6 head "
    "header hr html i iframe img input ins kbd label legend li link main map mark marquee math menu meta meter nav noscript object ol "
    "optgroup option output p param picture pre progress q rp rt ruby s samp script section select slot small source span strike strong "
    "style sub summary sup svg table tbody td template textarea tfoot th thead time title tr track tt u ul var video wbr".split())


# Addresses

def own_hosts(address: str) -> frozenset[str]:
    """The one place links may lead: Querion's own address, as set under `web: address`."""
    if not address:
        return frozenset()
    host = urlsplit(address if "://" in address else f"https://{address}").netloc.lower()
    return frozenset({host}) if host and "@" not in host else frozenset()


def is_own(address: str, hosts: Iterable[str]) -> bool:
    """Only a plain web address on one of the hosts. Anything clever, such as a sign-in part or a second address, isn't."""
    if re.search(r"[\\\x00-\x20]", address) or _ENTITY.search(address) or address.count("//") != 1:
        return False
    try:
        parts = urlsplit(address)
    except ValueError:
        return False
    return parts.scheme in ("https", "http") and "@" not in parts.netloc and parts.netloc.lower() in set(hosts)


@dataclass
class Piece:
    kind: str           # text, own, gone, name (an address without a path, or of a mailbox)
    text: str
    start: int
    end: int


def pieces(text: str, hosts: Iterable[str]) -> Iterator[Piece]:
    """The text cut at every address in it."""
    at = 0
    for match in _FOUND.finditer(text):
        if match.start() < at:
            continue
        whole = match.group(0).rstrip(_AFTER)
        end = match.start() + len(whole)
        kind = "gone"
        if match.lastgroup == "url" or match.group("url"):
            kind = "own" if is_own(whole, hosts) else "gone"
        elif match.group("mail"):
            kind = "name"
        elif match.group("host"):
            whole = whole if len(whole) >= len(match.group("host")) else match.group("host")
            end = match.start() + len(whole)
            if len(whole) == len(match.group("host")):
                kind = "text" if _FILE.search(whole) else "name"
        if not whole:
            continue
        if match.start() > at:
            yield Piece("text", text[at:match.start()], at, match.start())
        yield Piece(kind, whole, match.start(), end)
        at = end
    if at < len(text):
        yield Piece("text", text[at:], at, len(text))


def _decoded(text: str) -> str:
    """The text as the most eager reader could see it."""
    for _ in range(5):
        new = re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", html.unescape(text))
        if new == text:
            break
        text = new
    return _HIDDEN.sub("", text)


def clean_value(text: str) -> str:
    """One cell, a title or a button. These have no Markdown, and a site's name in them is a value that stays."""
    text = _HIDDEN.sub("", text)
    plain = _decoded(text)

    def bad(piece: Piece) -> bool:
        return piece.kind in ("gone", "own") and bool(re.match(r"[A-Za-z][A-Za-z0-9+.\-]*:|[\\/]{2}|www\.", piece.text, re.I))

    if not any(bad(p) for p in pieces(plain, ())):
        return text
    return "".join(GONE if bad(p) else p.text for p in pieces(plain, ()))


def unlinked(text: str) -> str:
    """For apps that make a link of every site's name in plain text. A space without width after each dot stops them.

    The text has been cleaned, so an address that still has https:// in front is Querion's own.
    """
    out = []
    for i, part in enumerate(re.split(r"((?<![^\W_])https?://[\w.\-]+(?::\d+)?(?:[/?#][^\s<>\"`|]*)?)", text)):
        if i % 2:
            out.append(part)
            continue
        for piece in pieces(part, ()):
            out.append(re.sub(rf"({_DOT})(?=\S)", "\\1\u200b", piece.text) if piece.kind != "text" else piece.text)
    return "".join(out)


# Writing Markdown

_reader = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"]).disable(["html_block", "lheading"])
_reader.validateLink = lambda url: True                 # type: ignore[method-assign]  # so that a javascript: link is seen as one
_LINE = re.compile(r"^(?:(#{1,6}(?=\s|$)|[-+*](?=\s|$)|>|[-=*_](?=[-=*_\s]*$)|~{3}|[|:\-](?=[\s|:\-]*$))|(\d{1,9})([.)])(?=\s|$))")


def escape(text: str, before: str = "", after: str = "", *, table: bool = False, label: bool = False) -> str:
    """Words as Markdown that shows exactly these words."""
    out = []
    whole = f"{before[-1:] or ' '}{text}{after[:1] or ' '}"
    for i, letter in enumerate(text, 1):
        left, right = whole[i - 1], whole[i + 1]
        spaced = left.isspace() and right.isspace()
        if letter == "\\" and (not right.isalnum() or not right.isascii()):
            letter = "\\\\"
        elif letter == "`" or (letter in "[]" and label) or (letter == "|" and table):
            letter = "\\" + letter
        elif letter == "*" and not spaced:
            letter = "\\*"
        elif letter == "_" and not spaced and not (left.isalnum() and right.isalnum()):
            letter = "\\_"
        elif letter == "~" and "~" in (left, right):
            letter = "\\~"
        elif letter == "]" and right in "([:":
            letter = "\\]"
        elif letter == "!" and right == "[":
            letter = "\\!"
        elif letter == "<" and (right.isalpha() or right in "/!?@#:"):
            letter = "\\<"
        elif letter == "&" and _ENTITY.match(text, i - 1):
            letter = "&amp;"
        out.append(letter)
    return "".join(out)


def literal(text: str) -> str:
    """A name or a title from outside, to be put into Markdown on one line."""
    text = re.sub(r"\s+", " ", _HIDDEN.sub("", str(text))).strip()
    return _line_start("".join(_shown(p, "", "", False, False) for p in pieces(text, ())))


def linked(name: str, address: str) -> str:
    """A link to one of Querion's own files."""
    words = escape(re.sub(r"\s+", " ", _HIDDEN.sub("", name)), label=True)
    return f"[{words}]({_href(address)})"


def _href(address: str) -> str:
    codes = {"(": "%28", ")": "%29", "*": "%2A", "|": "%7C", "\\": "%5C", "<": "%3C", ">": "%3E", "`": "%60", '"': "%22", " ": "%20",
             "[": "%5B", "]": "%5D"}
    return "".join(codes.get(c, c) for c in address)


def _line_start(line: str) -> str:
    """Nothing at the start of a line of words turns it into a list, a heading or a table."""
    line = line.lstrip(" \t")
    return _LINE.sub(lambda m: f"{m.group(2)}\\{m.group(3)}" if m.group(2) else f"\\{m.group(1)}", line)


def _code(text: str, table: bool) -> str:
    text = _quiet(re.sub(r"\s*\n\s*", " ", text)).replace("`", "'")
    text = text.replace("|", "\\|") if table else text
    return f"`{text}`" if text.strip() else ""


def _quiet(code: str) -> str:
    """Code without full addresses. What looks like a site in it, such as o.total/o.count, is left alone."""
    return re.sub(rf"(?<![^\W_])(?:[A-Za-z][A-Za-z0-9+.\-]{{0,30}}:[\\/]{{2}}|www\.(?=[^\W_])){_REST}", GONE, code, flags=re.I)


def _shown(piece: Piece, before: str, after: str, table: bool, label: bool) -> str:
    if piece.kind == "text":
        return escape(piece.text, before, after, table=table, label=label)
    if piece.kind == "own":
        return GONE if label else _href(piece.text)
    return GONE if piece.kind == "gone" else _code(piece.text, table)


@dataclass
class _Bit:
    kind: str           # text, code, mark, break, link (its start) or end
    text: str = ""


class _Writer:
    def __init__(self, hosts: frozenset[str]) -> None:
        self.hosts = hosts

    def write(self, text: str) -> str:
        return "\n\n".join(b for b in self.blocks(_reader.parse(text)) if b.strip())

    def blocks(self, tokens: list[Token]) -> list[str]:
        out: list[str] = []
        i = 0
        while i < len(tokens):
            token, end = tokens[i], i
            if token.nesting == 1:
                end = next(n for n in range(i + 1, len(tokens)) if tokens[n].level == token.level and tokens[n].nesting == -1)
            inside = tokens[i + 1:end]
            if token.type == "heading_open":
                out.append(f"{'#' * int(token.tag[1:])} {self.inline(inside[0].children or [], one_line=True)}")
            elif token.type == "paragraph_open":
                out.append(self.inline(inside[0].children or []))
            elif token.type in ("fence", "code_block"):
                out.append(fence(token.info, token.content))
            elif token.type == "hr":
                out.append("---")
            elif token.type == "blockquote_open":
                out.append("\n".join(f"> {line}".rstrip() for line in "\n\n".join(self.blocks(inside)).split("\n")))
            elif token.type in ("bullet_list_open", "ordered_list_open"):
                out.append(self.list(inside))
            elif token.type == "table_open":
                out.append(self.table(inside))
            i = end + 1
        return out

    def list(self, tokens: list[Token]) -> str:
        items, loose = [], False
        i = 0
        while i < len(tokens):
            end = next(n for n in range(i + 1, len(tokens)) if tokens[n].level == tokens[i].level and tokens[n].nesting == -1)
            inside = tokens[i + 1:end]
            loose = loose or any(t.type == "paragraph_open" and not t.hidden and t.level == tokens[i].level + 1 for t in inside)
            mark = f"{tokens[i].info}{tokens[i].markup} " if tokens[i].info else "- "
            blocks = self.blocks(inside)
            body = ("\n\n" if loose else "\n").join(b for b in blocks if b.strip())
            first, *rest = body.split("\n")
            items.append("\n".join([f"{mark}{first}".rstrip(), *(" " * len(mark) + line if line else "" for line in rest)]))
            i = end + 1
        return ("\n\n" if loose else "\n").join(items)

    def table(self, tokens: list[Token]) -> str:
        rows: list[list[str]] = []
        sides: list[str] = []
        for i, token in enumerate(tokens):
            if token.type == "tr_open":
                rows.append([])
            elif token.type in ("th_open", "td_open"):
                rows[-1].append(self.inline(tokens[i + 1].children or [], one_line=True, table=True))
                if token.type == "th_open":
                    style = str(token.attrGet("style") or "")
                    sides.append("---:" if "right" in style else ":---:" if "center" in style else ":---" if "left" in style else "---")
        lines = [rows[0], sides, *rows[1:]] if rows else []
        return "\n".join(f"| {' | '.join(row)} |" for row in lines)

    # Inside a line

    def bits(self, tokens: list[Token]) -> list[_Bit]:
        out: list[_Bit] = []
        links: list[bool] = []

        def text(words: str) -> None:
            if out and out[-1].kind == "text":
                out[-1].text += words                    # joined, so that an address or a tag in two halves is seen
            else:
                out.append(_Bit("text", words))

        for i, token in enumerate(tokens):
            if token.type == "text":
                words = token.content
                if token.level and tokens[i - 1].type == "link_open" and tokens[i - 1].markup == "autolink" and "|" in words:
                    words = words.partition("|")[2]      # Slack's <address|words>
                text(words)
            elif token.type == "code_inline":
                out.append(_Bit("code", token.content))
            elif token.type in ("softbreak", "hardbreak"):
                out.append(_Bit("break"))
            elif token.type == "image":
                text(_flat(token.children or []))
            elif token.type == "html_inline":
                name = re.match(r"</?([A-Za-z][A-Za-z0-9]*)", token.content)
                if name and name.group(1).lower() == "br":
                    out.append(_Bit("break"))
                elif name and name.group(1).lower() not in _TAGS:
                    text(token.content)                  # x<y and z>w is a sum, not a tag
            elif token.type == "link_open":
                href = str(token.attrGet("href") or "")
                links.append(is_own(href, self.hosts) and token.markup != "autolink")
                if links[-1]:
                    out.append(_Bit("link", href))
            elif token.type == "link_close":
                if links.pop():
                    out.append(_Bit("end"))
            elif token.nesting:
                out.append(_Bit("mark", token.markup))
        return out

    def inline(self, tokens: list[Token], *, one_line: bool = False, table: bool = False) -> str:
        bits = [_Bit(b.kind, _HIDDEN.sub("", b.text)) for b in self.bits(tokens)]
        if self._broken_up(bits):                        # an address in pieces, which an app without marks would put together
            bits = [_Bit("text", "".join("\n" if b.kind == "break" else b.text for b in bits if b.kind in ("text", "code", "break")))]
        out: list[str] = []
        href = ""
        start = 0
        for i, bit in enumerate(bits):
            if bit.kind == "text":
                before = bits[i - 1].text if i and bits[i - 1].kind in ("mark", "text") else "[" if i and bits[i - 1].kind == "link" else ""
                after = bits[i + 1].text if i + 1 < len(bits) and bits[i + 1].kind == "mark" else \
                    "[" if i + 1 < len(bits) and bits[i + 1].kind == "link" else ""
                parts = list(pieces(bit.text, self.hosts))
                for n, piece in enumerate(parts):
                    left = parts[n - 1].text if n else before
                    right = parts[n + 1].text if n + 1 < len(parts) else after
                    out.append(_shown(piece, left, right, table, bool(href)))
            elif bit.kind == "code":
                out.append(_code(bit.text, table))
            elif bit.kind == "break":
                out.append(" " if one_line or href else "\n")
            elif bit.kind == "mark":
                out.append(bit.text)
            elif bit.kind == "link":
                href, start = bit.text, len(out)
            elif bit.kind == "end":
                words = "".join(out[start:]).strip()
                out[start:] = [f"[{words}]({_href(href)})"] if words else [_href(href)]
                href = ""
        text = re.sub(r"(?<![\\*_~])(\*\*|__|~~)\1(?![*_~])", "", "".join(out))        # marks around nothing
        lines = [_line_start(line.rstrip()) for line in text.split("\n")]
        return " ".join(lines) if one_line else "\n".join(line for line in lines if line)

    def _broken_up(self, bits: list[_Bit]) -> bool:
        flat, spans = "", []
        for bit in bits:
            if bit.kind in ("text", "code", "break"):
                words = "\n" if bit.kind == "break" else bit.text
                spans.append((len(flat), len(flat) + len(words)))
                flat += words
        return len(spans) > 1 and any(p.kind == "gone" and not any(a <= p.start and p.end <= b for a, b in spans)
                                      for p in pieces(flat, self.hosts))


def _flat(tokens: list[Token]) -> str:
    return "".join(_flat(t.children) if t.children else "\n" if t.type.endswith("break") else t.content
                   for t in tokens if t.type in ("text", "code_inline", "image", "softbreak", "hardbreak"))


def fence(info: str, content: str) -> str:
    """A block of code with a plain fence."""
    language = re.match(r"[\w+#.\-]*", info.strip())
    return f"```{language.group(0) if language else ''}\n{code_lines(content)}\n```"


def code_lines(text: str) -> str:
    return _quiet(_HIDDEN.sub("", text).rstrip("\n")).replace("```", "'''")


def clean(text: str, hosts: Iterable[str] = ()) -> str:
    """The same Markdown without pictures and HTML, and with links only to Querion's own hosts.

    `[words](address)` keeps its words. An address with a path becomes "(link removed)".
    A bare name such as acme.com is often a value in the data, so it stays, set
    as code, which chat apps don't turn into a link.
    """
    hosts = frozenset(hosts)
    out = _Writer(hosts).write(text)
    if not sound(out, hosts):
        out = "\n\n".join(literal(re.sub(r"[\[\]<>`\\&*_~|]", " ", _decoded(p))) for p in text.split("\n\n"))
    return out


def sound(text: str, hosts: Iterable[str] = ()) -> bool:
    """Whether a reader of Markdown finds nothing in it that leads away or loads."""
    hosts = frozenset(hosts)

    def fine(tokens: list[Token]) -> bool:
        for token in tokens:
            if token.type == "image" or (token.type == "html_inline"
                                         and (t := re.match(r"</?([A-Za-z][A-Za-z0-9]*)", token.content)) and t.group(1).lower() in _TAGS):
                return False
            if token.type == "link_open" and not is_own(str(token.attrGet("href") or ""), hosts):
                return False
            if token.children is not None:
                if not fine(token.children):
                    return False
                words = "".join("\n" if t.type.endswith("break") else " " if t.type == "code_inline" else t.content
                                for t in token.children if not t.nesting)
                if any(p.kind != "own" for p in pieces(words, hosts) if p.kind != "text"):
                    return False
        return True

    return fine(_reader.parse(text))


# Text that arrives in pieces

_FENCE = re.compile(r"(?:```|~~~)")
_INNER = re.compile(r"(?m)^\s*(?:(?:[-+*>]|\d+[.)])[ \t]+)*(?:```|~~~)")               # a fence inside a list item
_ITEM = re.compile(r"(?:([-+*])|(\d{1,9})([.)]))[ \t]+(?=\S)")
_MARKER = re.compile(r"[ \t]*(?:[-+*>#=_~`|:.\s]|\d{1,9}[.)](?=\s|\Z))*[ \t]*")
_RULE = re.compile(r"\s*\|?[\s|:\-]*-[\s|:\-]*")
_LINK = re.compile(                                  # a link that is whole, a definition, or brackets that are no link
    r"!?\[(?:[^\[\]\\]|\\.|\[[^\[\]]*\])*\]"
    r"(?:\([^()\s]*(?:\([^()\s]*\)[^()\s]*)*(?:\s+[\"'(][^)]*)?\s*\)|\[[^\]]*\]|:[^\n]*\n|(?![(\[:]|\Z))", re.S)
_DELIMITER = re.compile(r"\\.|`+|\*+|_+|~~+|!?\[|<(?=[A-Za-z/!])", re.S)


def _cells(row: str) -> int:
    return len(re.findall(r"(?<!\\)\|", row.strip().strip("|"))) + 1


_WAIT = 600                 # letters to hold back for a mark that may never close


class Cleaner:
    """Cleans text that arrives in pieces.

    What might still become a link, a mark or a table is held back until its end is known,
    because what has been given out can't be taken back. Blocks, list items and table rows
    that are complete aren't looked at again, so a long answer stays quick. Should the end
    change what stands before it, the whole answer replaces the streamed text when it is finished.
    """

    def __init__(self, hosts: Iterable[str] = ()) -> None:
        self.hosts = frozenset(hosts)
        self._open = ""              # raw text of the block that isn't complete
        self._given = ""             # what was given out of it
        self._joint = ""             # what stands between the text given out and this block
        self._mode = ""              # the fence that is open, or the first two lines of a table
        self._lines = 0
        self._seen = 0

    def feed(self, piece: str) -> str:
        """The new clean text, or "" while it is held back."""
        self._open += piece
        out = ""
        while True:
            if self._mode:
                more = self._code() if self._mode[0] in "`~" else self._rows()
                out += more
                if self._mode:
                    return out
                continue
            end, joint, mode = self._next()
            if not end and not mode:
                break
            if self._open[:end].strip():
                out += self._part(self._open[:end])
                self._joint = joint if self._given else self._joint
                self._given = ""
            self._open, self._seen = self._open[end:], 0
            if mode:
                out += self._enter(mode)
        size = len(self._open)
        if size > 4000 and size - self._seen < size // 16:       # a very long block is looked at now and then
            return out
        self._seen = size
        return out + self._part(self._open[:self._safe(self._open)])

    def _next(self) -> tuple[int, str, str]:
        """Where the first complete block ends, what follows it, and whether code or a table begins there."""
        raw = self._open
        kind = _ITEM.match(raw)
        for match in re.finditer(r"\n(?:[ \t]*\n)*|\A", raw):
            at = match.end()
            head = raw.partition("\n")[0] if not at else raw[at:raw.find("\n", at)] if "\n" in raw[at:] else ""
            if head and _FENCE.match(head):
                return at, "\n\n", head
            if "|" in head and raw.count("\n", at) >= 2:
                rule = raw[at + len(head) + 1:raw.find("\n", at + len(head) + 1)]
                if "|" in rule and _RULE.fullmatch(rule) and not raw[at].isspace() and _cells(head) == _cells(rule):
                    return at, "\n\n", f"{head}\n{rule}\n"
            if not at or at >= len(raw) or raw[at].isspace() or len(_INNER.findall(raw, 0, at)) % 2:
                continue
            if match.group(0).count("\n") > 1:
                return at, "\n\n", ""
            item = _ITEM.match(raw, at)
            if item and kind and (item.group(1) or item.group(3)) == (kind.group(1) or kind.group(3)):
                return at, "\n", ""
            if item and (item.group(1) or item.group(2) == "1"):
                return at, "\n\n", ""
        return 0, "", ""

    def _enter(self, mode: str) -> str:
        lead, self._joint, self._lines = self._joint, "\n\n", 0
        if mode[0] in "`~":
            self._open = self._open.partition("\n")[2]
            self._mode = mode[:3]
            return lead + fence(mode[3:], "").split("\n")[0]
        self._open = self._open[len(mode):]
        self._mode = mode
        return lead + clean(mode, self.hosts)

    def _part(self, raw: str) -> str:
        ready = clean(raw, self.hosts) if raw.strip() else ""
        if not ready.startswith(self._given):
            return ""                                    # the finished answer will put it right
        new = ready[len(self._given):]
        lead = self._joint if new and not self._given else ""
        self._given = ready
        return lead + new

    def _code(self) -> str:
        out = ""
        while "\n" in self._open:
            line, _, self._open = self._open.partition("\n")
            if line.strip().startswith(self._mode) and not line.strip().strip(self._mode[0]):
                self._mode = ""
                return out + ("\n```" if self._lines else "\n\n```")
            out += "\n" + _quiet(_HIDDEN.sub("", line)).replace("```", "'''")
            self._lines += 1
        return out

    def _rows(self) -> str:
        out = ""
        while "\n" in self._open:
            line = self._open.partition("\n")[0]
            row = clean(f"{self._mode}{line}\n", self.hosts).split("\n") if line.strip() else []
            if len(row) != 3 or not row[2].startswith("|"):
                self._mode = ""
                return out
            out += "\n" + row[2]
            self._open = self._open[len(line) + 1:]
        return out

    def _safe(self, raw: str) -> int:
        """How much of the open block can't change its meaning any more."""
        cut = max(raw.rfind(" "), raw.rfind("\n")) + 1
        line = raw.rfind("\n", 0, cut) + 1
        if _MARKER.fullmatch(raw, line, cut):            # "2. " may become a list, or not
            cut = line
        for at in [line, raw.rfind("\n", 0, max(0, line - 1)) + 1]:
            if "|" in raw[at:raw.find("\n", at) if "\n" in raw[at:] else None] and raw.count("\n", at) < 2:
                cut = min(cut, at)                       # it may be the first line of a table
        starts = [m.end() for m in re.finditer(r"(?:^|\n)[ \t]*(?:[-+*]|\d{1,9}[.)])[ \t]", raw[:cut])]
        return min(cut, self._unclosed(raw, starts[-1] if starts else 0, cut))

    @staticmethod
    def _unclosed(raw: str, at: int, cut: int) -> int:
        opened: list[tuple[str, int]] = []
        while match := _DELIMITER.search(raw, at, cut):
            mark, start, at = match.group(0), match.start(), match.end()
            if mark[0] == "\\":
                continue
            if mark[0] == "`":
                end = raw.find(mark, at, cut)
                if end < 0:
                    if cut - start < _WAIT:
                        opened.append((mark, start))
                        break
                    continue
                at = end + len(mark)
            elif mark in ("[", "!["):
                whole = _LINK.match(raw, start)
                if whole and whole.end() <= cut:
                    at = whole.end() if whole.group(0).endswith((")", "]")) else at
                elif cut - start < _WAIT:
                    opened.append((mark, start))
                    break
            elif mark == "<":
                end = raw.find(">", at, cut)
                if end < 0 and cut - start < _WAIT:
                    opened.append((mark, start))
                    break
            else:
                left, right = raw[start - 1:start] or " ", raw[at:at + 1] or " "
                last = -1 if left.isspace() else next((i for i in reversed(range(len(opened))) if opened[i][0][0] == mark[0]), -1)
                if last >= 0:
                    del opened[last:]
                elif not right.isspace() and not (mark[0] == "_" and left.isalnum()):
                    opened.append((mark, start))
        waiting = [start for _, start in opened if cut - start < _WAIT]
        return min(waiting, default=cut)
