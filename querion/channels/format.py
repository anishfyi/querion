"""Turn an answer into what each chat app can show.

Answers are written in Markdown. Every app reads another dialect, has another
size limit, and turns bare addresses into links. Text in an answer can come from
the data, and data can carry a planted link, so `clean` removes every link that
doesn't lead to Querion's own address before anything is sent.
"""

from __future__ import annotations

import datetime as dt
import decimal
import html
import re
from collections.abc import Callable, Iterable
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.token import Token

from querion.channels.links import GONE, Cleaner, clean, clean_value, is_own, linked, literal, own_hosts, unlinked
from querion.types import Answer, Query, Table

__all__ = ["GONE", "Cleaner", "clean", "clean_value", "is_own", "linked", "literal", "own_hosts", "unlinked"]      # from links.py

_RULE = re.compile(r"\s*\|?[\s|:\-]+\|?\s*")                # the line below a table's header
_AMOUNT = re.compile(r"[^\w]*[\d,.]+\s*%?|-?")


def clean_answer(answer: Answer, hosts: Iterable[str]) -> Answer:
    """A copy that is safe to show. The answer that Querion remembers stays as it was."""
    from dataclasses import replace

    def table(t: Table) -> Table:
        rows = [[clean_value(v) if isinstance(v, str) else v for v in row] for row in t.rows]
        return replace(t, columns=[clean_value(str(c)) for c in t.columns], rows=rows, kinds=list(t.kinds), title=clean_value(t.title))

    def chart(c: Any) -> Any:
        return replace(c, title=clean_value(c.title), note=clean_value(c.note),
                       x=[clean_value(v) if isinstance(v, str) else v for v in c.x],
                       series=[replace(s, name=clean_value(s.name)) for s in c.series])

    return replace(
        answer, text=clean(answer.text, hosts), headline=clean_value(answer.headline),
        files=[replace(f, name=clean_value(f.name)) for f in answer.files], tables=[table(t) for t in answer.tables],
        charts=[chart(c) for c in answer.charts], next=[clean_value(n) for n in answer.next], notes=[clean(n, hosts) for n in answer.notes])


# Values and tables

def show(value: Any, unit: str = "") -> str:
    """One value as people write it: 1,234.5, 26 Oct 2026, yes."""
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float, decimal.Decimal)):
        if value != value or value in (float("inf"), float("-inf")):
            return "-"
        text = f"{value:,.2f}".rstrip("0").rstrip(".") if value != int(value) else f"{int(value):,}"
        if unit == "%":
            return f"{text}%"
        if unit and len(unit) <= 3 and not unit.isalpha():
            return f"-{unit}{text[1:]}" if text.startswith("-") else f"{unit}{text}"
        return f"{text} {unit}" if unit else text
    if isinstance(value, dt.datetime):
        day = f"{value.day} {value:%b %Y}"
        return day if (value.hour, value.minute, value.second) == (0, 0, 0) else f"{day}, {value:%H:%M}"
    if isinstance(value, dt.date):
        return f"{value.day} {value:%b %Y}"
    if isinstance(value, dt.time):
        return f"{value:%H:%M}"
    return re.sub(r"\s+", " ", str(value)).strip() or "-"


def cut(text: str, limit: int) -> str:
    """At most `limit` characters, ending at a word."""
    text = text.strip()
    if len(text) <= limit:
        return text
    short = text[:limit - 1]
    space = short.rfind(" ")
    return (short[:space] if space > limit * 0.6 else short).rstrip(" ,;:.") + "…"


def heading(name: str) -> str:
    """order_value reads better as Order value."""
    name = re.sub(r"[_\s]+", " ", str(name)).strip()
    return name[:1].upper() + name[1:] if name else "-"


def has_table(text: str) -> bool:
    return bool(re.search(r"(?m)^\s*\|?.*\|.*\n\s*\|?\s*:?-{2,}:?\s*(?:\||$)", text))


def tables_to_show(answer: Answer, *, limit: int = 1, beside_charts: bool = True) -> list[Table]:
    """The tables worth sending: not one the text already holds, not a single number, not twice."""
    if has_table(answer.text):
        return []
    drawn = {chart.table for chart in answer.charts if chart.table}
    wanted = [t for t in answer.tables if len(t.rows) > 1 and (beside_charts or not t.id or t.id not in drawn)]
    return wanted[-limit:] if limit else []


def narrow(table: Table, *, columns: int, rows: int) -> tuple[Table, str]:
    """The part of a table that fits, and a line that says what is left out."""
    keep = list(range(len(table.columns)))
    if len(keep) > columns:
        numbers = [i for i in keep if table.kinds[i] == "number"]
        others = [i for i in keep if i not in numbers]
        chosen = others[:max(1, columns - min(len(numbers), columns - 1))]
        chosen += numbers[:columns - len(chosen)]
        chosen += [i for i in others if i not in chosen][:columns - len(chosen)]
        keep = sorted(chosen)
    small = Table([table.columns[i] for i in keep], [[row[i] if i < len(row) else None for i in keep] for row in table.rows[:rows]],
                  [table.kinds[i] for i in keep], table.truncated, table.source, table.query, table.seconds, table.id, table.title)
    left = []
    if len(table.rows) > rows:
        left.append(f"{len(table.rows) - rows:,} more rows")
    if len(table.columns) > len(keep):
        left.append(f"{len(table.columns) - len(keep)} more columns")
    note = " and ".join(left) + ". Ask for a spreadsheet to get them all." if left else ""
    return small, note


def grid(table: Table, width: int = 40) -> str:
    """A table in letters of equal width, for apps that have no tables."""
    head = [heading(c) for c in table.columns]
    body = [[show(row[i] if i < len(row) else None) for i in range(len(head))] for row in table.rows]
    sizes = [max([len(head[i]), *(len(row[i]) for row in body)]) for i in range(len(head))]
    room = width - 2 * (len(head) - 1)
    while sum(sizes) > room and max(sizes) > 6:
        widest = sizes.index(max(sizes))
        sizes[widest] -= 1
    right = [kind == "number" for kind in table.kinds]

    def line(cells: list[str]) -> str:
        shown = [cut(c, s) if len(c) > s else c for c, s in zip(cells, sizes)]
        return "  ".join(c.rjust(s) if r else c.ljust(s) for c, s, r in zip(shown, sizes, right)).rstrip()

    return "\n".join([line(head), "  ".join("-" * s for s in sizes), *(line(row) for row in body)])


def rows_as_lines(table: Table) -> str:
    """A table as sentences, for apps without letters of equal width."""
    lines = []
    for row in table.rows:
        cells = [show(v) for v in row]
        if len(cells) == 1:
            lines.append(cells[0])
        elif len(cells) == 2:
            lines.append(f"{cells[0]}: {cells[1]}")
        else:
            lines.append(f"{cells[0]}: " + ", ".join(f"{heading(c).lower()} {v}" for c, v in zip(table.columns[1:], cells[1:])))
    return "\n".join(lines)


def read_from(queries: list[Query]) -> str:
    """Where the numbers came from, in one line."""
    if not queries:
        return ""
    names = list(dict.fromkeys(q.source for q in queries if q.source))
    count = f"{len(queries)} {'query' if len(queries) == 1 else 'queries'}"
    return f"{count} on {', '.join(names)}" if names else count


def label(question: str, limit: int) -> str:
    """The words on a button. An approval drops its code, which the message above already shows."""
    match = re.fullmatch(r"(?i)(approve|refuse) [A-Z0-9]{6,10}(?: as (.+))?", question.strip())
    if match:
        question = match.group(1).capitalize() + (f" as {match.group(2)}" if match.group(2) else "")
    return cut(question, limit)


# Splitting

def split(text: str, limit: int) -> list[str]:
    """Parts of at most `limit` characters, broken between paragraphs, then lines, then sentences, then words.

    A fence that is cut is closed and opened again, and a table that is cut repeats its first two lines.
    """
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    parts: list[str] = []
    now = ""
    for block in _blocks(text):
        if len(now) + len(block) + 2 <= limit:
            now = f"{now}\n\n{block}" if now else block
            continue
        if now:
            parts.append(now)
            now = ""
        if len(block) <= limit:
            now = block
            continue
        *full, now = _break(block, limit)
        parts += full
    if now:
        parts.append(now)
    return parts


def _blocks(text: str) -> list[str]:
    blocks: list[str] = []
    lines: list[str] = []
    fenced = False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if not line.strip() and not fenced:
            if lines:
                blocks.append("\n".join(lines))
            lines = []
        else:
            lines.append(line)
    if lines:
        blocks.append("\n".join(lines))
    return blocks


def _break(block: str, limit: int) -> list[str]:
    lines = block.split("\n")
    first, last = "", ""
    if lines[0].lstrip().startswith("```"):
        first, last = lines[0], "```"
        lines = lines[1:-1] if lines[-1].strip() == "```" else lines[1:]
    elif len(lines) > 2 and re.fullmatch(r"[\s|:\-]+", lines[1]) and "|" in lines[0]:
        first, lines = "\n".join(lines[:2]), lines[2:]
    room = max(20, limit - len(first) - len(last) - 2)
    pieces: list[str] = []
    now = ""
    for line in lines:
        for bit in ([line] if len(line) <= room else _sentences(line, room)):
            if now and len(now) + 1 + len(bit) > room:
                pieces.append(now)
                now = bit
            else:
                now = f"{now}\n{bit}" if now else bit
    pieces.append(now)
    return ["\n".join(p for p in (first, piece, last) if p) for piece in pieces if piece]


def _sentences(line: str, room: int) -> list[str]:
    out = []
    while len(line) > room:
        ends = [m.end() for m in re.finditer(r"[.!?।;:]\s", line[:room])]
        at = ends[-1] if ends and ends[-1] > room * 0.4 else line.rfind(" ", 0, room) + 1
        at = at if at > 0 else room
        out.append(line[:at].rstrip())
        line = line[at:].lstrip()
    return [*out, line] if line else out


def parts(text: str, limit: int, render: Callable[[str], str]) -> list[str]:
    """Split, then render, then check: marks and escapes can make a part longer than it was."""
    def fit(text: str, size: int) -> list[str]:
        out = []
        for part in split(text, size):
            shown = render(part)
            if len(shown) > limit and len(part) > 40:
                out += fit(part, min(len(part) - 1, max(40, int(len(part) * limit / len(shown) * 0.95))))
            elif shown:
                out.append(shown[:limit])
        return out

    whole = len(render(text))
    return fit(text, limit if whole <= limit else max(40, min(limit, int(limit * len(text) / whole * 0.95))))


# Dialects

_CODE = r"(```.*?(?:```|\Z)|(?<!\\)`[^`\n]+`)"
_ADDRESS = re.compile(r"(?<![\w(<\[])(https?://[^\s<>|()\[\]\"`\\]*[^\s<>|()\[\]\"`\\.,;:!?])")
_parser = MarkdownIt("commonmark", {"html": False, "breaks": True}).enable(["table", "strikethrough"])


def slack(text: str) -> str:
    """Slack reads standard Markdown in streams and markdown blocks. Only its own codes, such as <!channel>, are defused."""
    pieces = re.split(_CODE, text, flags=re.S)
    return re.sub(r"<(?=[!@#])", "&lt;", "".join(p if i % 2 else p.replace("\\<", "&lt;") for i, p in enumerate(pieces)))


def discord(text: str) -> str:
    """Discord reads Markdown, but it has no tables and doesn't read entities."""
    pieces = re.split(_CODE, _tables_as_grids(text, 56), flags=re.S)
    return "".join(p if i % 2 else p.replace("&amp;", "&") for i, p in enumerate(pieces))


def teams(text: str) -> str:
    """Teams' extended Markdown turns $...$ into a formula, so amounts in dollars are escaped."""
    pieces = re.split(_CODE, text, flags=re.S)
    return "".join(p if i % 2 else re.sub(r"(?<!\\)\$", r"\\$", p) for i, p in enumerate(pieces))


def telegram(text: str) -> str:
    """The HTML of Telegram's rich messages, with only the tags that it lists."""
    pieces = re.split(_CODE, text, flags=re.S)
    marked = "".join(p if i % 2 else _ADDRESS.sub(r"<\1>", p) for i, p in enumerate(pieces))
    return _html.render(marked).strip()


def whatsapp(text: str) -> str:
    """WhatsApp's own marks: *bold*, _italic_, ~struck~ and ``` for equal width."""
    return unlinked(_Writer("*", "_", "~", "```", 34).write(text))


def plain(text: str) -> str:
    """No marks at all, for iMessage and notifications."""
    return unlinked(_Writer("", "", "", "", 0).write(text))


def _tables_as_grids(text: str, width: int) -> str:
    out: list[str] = []
    lines = text.split("\n")
    i, fenced = 0, False
    while i < len(lines):
        if lines[i].lstrip().startswith("```"):
            fenced = not fenced
        below = lines[i + 1] if i + 1 < len(lines) else ""
        if not fenced and "|" in lines[i] and "-" in below and _RULE.fullmatch(below):
            j = i + 2
            while j < len(lines) and "|" in lines[j]:
                j += 1
            table = _markdown_table(lines[i:j])
            out.append("```\n" + grid(table, width).replace("```", "'''") + "\n```")
            i = j
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def _markdown_table(lines: list[str]) -> Table:
    rows = [[re.sub(r"\\([!-/:-@\[-`{-~])|[*`]", r"\1", c).strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))] for line in lines]
    width = len(rows[0])
    body = [(row + [""] * width)[:width] for row in rows[2:]]
    rule = (rows[1] + [""] * width)[:width]
    right = [mark.endswith(":") or all(_AMOUNT.fullmatch(row[i]) for row in body) for i, mark in enumerate(rule)]
    return Table(rows[0], body, ["number" if r else "text" for r in right])


class _Html:
    """markdown-it's own HTML, cut down to Telegram's list of tags."""

    def __init__(self) -> None:
        self.parser = MarkdownIt("commonmark", {"html": False, "breaks": True, "xhtmlOut": False}).enable(["table", "strikethrough"])
        rules = self.parser.renderer.rules
        for name in ("thead_open", "thead_close", "tbody_open", "tbody_close"):
            rules[name] = lambda *_: ""
        rules["table_open"] = lambda *_: "<table bordered striped compact>"
        rules["image"] = lambda tokens, i, *_: html.escape(tokens[i].content)
        for name in ("th_open", "td_open"):
            rules[name] = self._cell

    @staticmethod
    def _cell(tokens: list[Token], index: int, *_: Any) -> str:
        token = tokens[index]
        style = str(token.attrGet("style") or "")
        side = style.partition(":")[2] if "text-align" in style else ""
        return f'<{token.tag} align="{side}">' if side in ("left", "center", "right") else f"<{token.tag}>"

    def render(self, text: str) -> str:
        return self.parser.render(text)


_html = _Html()


class _Writer:
    """Walks the parsed Markdown and writes it with one app's marks."""

    def __init__(self, bold: str, italic: str, struck: str, fence: str, table_width: int) -> None:
        self.bold, self.italic, self.struck, self.fence, self.table_width = bold, italic, struck, fence, table_width

    def write(self, text: str) -> str:
        tokens = _parser.parse(text)
        blocks = self._walk(tokens)
        return re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocks if b.strip())).strip()

    def _walk(self, tokens: list[Token]) -> list[str]:
        blocks: list[str] = []
        i = 0
        while i < len(tokens):
            token = tokens[i]
            if token.type in ("bullet_list_open", "ordered_list_open", "blockquote_open", "table_open"):
                end = self._end(tokens, i)
                inside = tokens[i + 1:end]
                if token.type == "blockquote_open":
                    text = "\n".join(self._walk(inside))
                    blocks.append("\n".join(f"> {line}" for line in text.split("\n")) if self.fence else text)
                elif token.type == "table_open":
                    blocks.append(self._table(inside))
                else:
                    first = int(token.attrGet("start") or 1) if token.type.startswith("ordered") else None
                    blocks.append(self._list(inside, first))
                i = end + 1
                continue
            if token.type == "heading_open":
                words = self._inline(tokens[i + 1].children or [], bold=False)
                blocks.append(f"{self.bold}{words}{self.bold}")
                i += 3
                continue
            if token.type == "paragraph_open":
                blocks.append(self._inline(tokens[i + 1].children or []))
                i += 3
                continue
            if token.type in ("fence", "code_block"):
                body = token.content.rstrip("\n")
                blocks.append(f"{self.fence}\n{body}\n{self.fence}" if self.fence else body)
            i += 1
        return blocks

    @staticmethod
    def _end(tokens: list[Token], start: int) -> int:
        level = tokens[start].level
        kind = tokens[start].type.replace("_open", "_close")
        return next(i for i in range(start + 1, len(tokens)) if tokens[i].type == kind and tokens[i].level == level)

    def _list(self, tokens: list[Token], number: int | None) -> str:
        lines = []
        i = 0
        while i < len(tokens):
            end = self._end(tokens, i)
            body = "\n".join(self._walk(tokens[i + 1:end]))
            mark = f"{number}. " if number is not None else "- "
            first, *rest = body.split("\n") if body else [""]
            lines.append(mark + first)
            lines += ["  " + line for line in rest]
            if number is not None:
                number += 1
            i = end + 1
        return "\n".join(lines)

    def _table(self, tokens: list[Token]) -> str:
        rows: list[list[str]] = []
        for i, token in enumerate(tokens):
            if token.type == "tr_open":
                rows.append([])
            elif token.type in ("th_open", "td_open"):
                rows[-1].append(self._inline(tokens[i + 1].children or [], marks=False))
        if not rows:
            return ""
        body = [[*row, *[""] * (len(rows[0]) - len(row))] for row in rows[1:]]
        right = [bool(body) and all(_AMOUNT.fullmatch(row[i]) for row in body) for i in range(len(rows[0]))]
        table = Table(rows[0], body, ["number" if r else "text" for r in right])
        if self.fence and len(rows[0]) <= 3:
            return f"{self.fence}\n{grid(table, self.table_width)}\n{self.fence}"
        return rows_as_lines(table)

    def _inline(self, tokens: list[Token], *, bold: bool = True, marks: bool = True) -> str:
        out: list[str] = []
        target = ""
        for token in tokens:
            if token.type == "text":
                out.append(token.content)
            elif token.type in ("softbreak", "hardbreak"):
                out.append("\n")
            elif token.type == "code_inline":
                mark = "`" if self.fence and marks else ""
                out.append(f"{mark}{token.content}{mark}")
            elif token.type in ("strong_open", "strong_close") and marks and bold:
                out.append(self.bold)
            elif token.type in ("em_open", "em_close") and marks:
                out.append(self.italic)
            elif token.type in ("s_open", "s_close") and marks:
                out.append(self.struck)
            elif token.type == "link_open":
                target = str(token.attrGet("href") or "")
                out.append("\0")
            elif token.type == "link_close":
                start = len(out) - 1 - out[::-1].index("\0")
                words = "".join(out[start + 1:])
                out[start:] = [target if words == target else f"{words}: {target}"]
            elif token.type == "image":
                out.append(token.content)
        return "".join(out)
