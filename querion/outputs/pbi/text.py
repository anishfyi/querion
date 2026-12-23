"""Words inside TMDL, DAX and M. All of them can come from data, so all of them are quoted here.

TMDL tells objects apart by lines and tabs, so a name with a line break could add an object of
its own. Every name is therefore one line, and M and DAX texts are written with their escapes.
"""

from __future__ import annotations

import re
import uuid

from querion.outputs import prose

_SPACE = uuid.UUID("6f3a5ad2-6d0b-4b52-9a3a-0c1f7a1d9b55")  # ids stay the same when the same report is made again


def key(*parts: object) -> str:
    """A steady id made from where a thing is, so that a new version replaces the old one."""
    return str(uuid.uuid5(_SPACE, "\x1f".join(prose.clean(str(p)) for p in parts)))


def short_key(*parts: object) -> str:
    """The 20 letters that Power BI uses to name pages and visuals."""
    return uuid.UUID(key(*parts)).hex[:20]


def line(words: object, most: int = 0) -> str:
    """One line without control characters, cut between words when it is too long."""
    found = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", prose.clean(str(words))).split())
    if most and len(found) > most:
        cut = found[: most - 1]
        found = (cut.rsplit(" ", 1)[0] if " " in cut[most // 2 :] else cut).rstrip(" ,.;:-") + "\u2026"
    return found


def row(words: str) -> str:
    """One line of a file, with its tabs in front. Whatever would end the line becomes a space."""
    return re.sub(r"[\r\n\x0b\x0c\x1c-\x1e\x85\u2028\u2029]+", " ", prose.clean(words))


def unique(words: str, taken: set[str], most: int = 0) -> str:
    """A name that isn't taken. Power BI doesn't tell capitals apart, nor spaces at the end."""
    name, n = words, 1
    while name.casefold().rstrip() in taken:
        n += 1
        tail = f" ({n})"
        name = (words[: most - len(tail)].rstrip() if most else words) + tail
    taken.add(name.casefold().rstrip())
    return name


def name(words: str) -> str:
    """A name in TMDL. Quotes are needed for a space and for . = : ' and never hurt."""
    return words if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", words) else "'" + words.replace("'", "''") + "'"


def value(words: str) -> str:
    """A text property in TMDL. It takes quotes when the text starts or ends with one, or with a space.
    Three backticks would open a block of several lines, so those are quoted too."""
    if not words or words[0] in ' "`' or words[-1] in ' "':
        return '"' + words.replace('"', '""') + '"'
    return words


def about(words: str, tabs: int = 0) -> list[str]:
    """A description, which stands above the thing it describes."""
    rows = [line(row) for row in re.split(r"\r\n|[\n\r\x0b\x0c\x85\u2028\u2029]", prose.clean(words).strip())]
    return [f"{chr(9) * tabs}/// {row}".rstrip() for row in rows] if any(rows) else []


def dax(table: str, column: str = "") -> str:
    """'Orders'[Total]"""
    whole = "'" + table.replace("'", "''") + "'"
    return whole + (f"[{column.replace(']', ']]')}]" if column else "")


def dax_text(words: str) -> str:
    return '"' + words.replace('"', '""') + '"'


def m(words: str) -> str:
    """A text in M, on one line."""
    words = words.replace('"', '""').replace("#(", "#(#)(")
    words = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", lambda c: f"#({_M.get(c[0]) or format(ord(c[0]), '04X')})", words)
    return f'"{words}"'


_M = {"\n": "lf", "\r": "cr", "\t": "tab"}


def m_name(words: str) -> str:
    return f"#{m(words)}"
