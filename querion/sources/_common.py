"""Small things that every source needs: plain values, safe messages, a second look at SQL."""

from __future__ import annotations

import contextlib
import datetime as dt
import decimal
import enum
import json
import math
import re
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, quote_plus

from querion.sources.base import SourceError
from querion.types import Table

LONGEST_TEXT = 32_000      # an Excel cell holds 32,767 characters; more never helps an answer
MOST_COLUMNS = 2_000
LARGEST_RESULT = 50_000_000                 # letters
_SECRET = re.compile(r"pass|secret|token|key|auth|credential|header|dsn|private", re.I)
_URL_LOGIN = re.compile(r"(?<=://)[^/@\s]+@")


# --- values ---------------------------------------------------------------

def plain(value: Any) -> Any:
    """Turn what a driver returns into a type that JSON, Excel and people understand."""
    if value is None or isinstance(value, (bool, int, dt.date)):          # datetime is a date
        return value
    if isinstance(value, str):
        return value if len(value) <= LONGEST_TEXT else value[:LONGEST_TEXT] + " [cut]"
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, decimal.Decimal):
        return value if value.is_finite() else None
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return _bytes(bytes(value))
    if isinstance(value, dt.time):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return str(value)
    if isinstance(value, enum.Enum):
        return plain(value.value)
    if hasattr(value, "item") and hasattr(value, "dtype"):                # numpy
        return plain(value.item() if getattr(value, "ndim", 0) == 0 else value.tolist())
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [plain(v) for v in value]
    return plain(str(value))


def _bytes(value: bytes) -> str:
    try:
        text = value.decode()
        if text.isprintable():
            return plain(text)
    except UnicodeDecodeError:
        pass
    return "0x" + value[:64].hex() + (f"… ({len(value)} bytes)" if len(value) > 64 else "")


def unique(names: Iterable[str]) -> list[str]:
    """Give every column its own name, as records lose one of two columns called `id`."""
    out: list[str] = []
    taken: set[str] = set()
    counts: dict[str, int] = {}                                             # where to go on, as a million names may be the same one
    for position, name in enumerate(names, 1):
        base = str(name or "").strip() or f"column_{position}"
        new, count = base, counts.get(base.lower(), 1)
        while new.lower() in taken:
            count += 1
            new = f"{base}_{count}"
        counts[base.lower()] = count
        taken.add(new.lower())
        out.append(new)
    return out


def make_table(names: Sequence[str], rows: Iterable[Sequence[Any]], limit: int, *, source: str, query: str, seconds: float) -> Table:
    """Build a Table from up to `limit + 1` rows; the extra one only says that there is more."""
    kept = [[plain(v) for v in row] for row in rows]
    return Table(unique(names), kept[:limit], truncated=len(kept) > limit, source=source, query=query, seconds=round(seconds, 4))


def gather(part: Callable[[int], Sequence[Any]], most: int) -> list[Any]:
    """Rows from an engine in growing parts, so that a result of very long values ends before it fills the memory."""
    out: list[Any] = []
    size, wanted = 0, 20
    while len(out) < most:
        wanted = min(wanted, most - len(out))
        some = part(wanted)
        out += some
        size = weighed(some, size)
        if len(some) < wanted:
            break
        wanted *= 10
    return out


def weighed(rows: Iterable[Sequence[Any]], before: int = 0) -> int:
    """The letters in these rows on top of those before, or an error when that is too much to hold."""
    size = before + sum(_weight(v) for row in rows for v in row)
    if size > LARGEST_RESULT:
        raise SourceError(f"The result is larger than {LARGEST_RESULT // 1_000_000} MB. Choose fewer columns or rows, or take only the "
                          "start of long texts.")
    return size


def _weight(value: Any) -> int:
    if isinstance(value, (str, bytes)):
        return len(value)
    if isinstance(value, Mapping):
        return sum(8 + _weight(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return sum(8 + _weight(v) for v in value)
    return 0


def flat(record: Mapping[str, Any], *, depth: int = 3, before: str = "") -> dict[str, Any]:
    """One level of names for a nested record: {"customer": {"id": 1}} becomes {"customer_id": 1}. Lists stay as JSON text."""
    out: dict[str, Any] = {}
    for key, value in record.items():
        name = f"{before}{key}"
        if isinstance(value, Mapping) and value and depth > 1:
            out |= flat(value, depth=depth - 1, before=f"{name}_")
        elif isinstance(value, (Mapping, list, tuple)):
            out[name] = json.dumps(plain(value), ensure_ascii=False, default=str) if value else None
        else:
            out[name] = plain(value)
    return out


def table_of(records: Sequence[Mapping[str, Any]], limit: int, *, source: str, query: str, seconds: float, more: bool = False) -> Table:
    """Records with differing keys become one Table; a key that is missing is empty.

    Every key becomes a column of every row, so records that each bring keys of their own would take the memory of the server.
    """
    more = more or len(records) > limit
    records = records[:limit + 1]
    names = list(dict.fromkeys(key for record in records for key in record))
    if len(names) > MOST_COLUMNS:
        raise SourceError(f"The rows of this answer have {len(names):,} different fields, and Querion reads at most {MOST_COLUMNS:,}. "
                          "Ask for one part of it.")
    table = make_table(names, with_dates([[r.get(n) for n in names] for r in records]), limit, source=source, query=query, seconds=seconds)
    table.truncated = table.truncated or more
    return table


_DAY = re.compile(r"\d{4}-\d\d-\d\d")
_MOMENT = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d{1,6})?)?(Z|[+-]\d\d:?\d\d)?")


def with_dates(rows: Sequence[Sequence[Any]]) -> list[list[Any]]:
    """Turn a column into dates when all of its text is a date, for sources that have no type for them."""
    out = [list(row) for row in rows]
    for i in range(len(out[0]) if out else 0):
        texts = [row[i] for row in out if row[i] is not None]
        if not texts or not all(isinstance(t, str) for t in texts):
            continue
        read = dt.date.fromisoformat if all(_DAY.fullmatch(t) for t in texts) else (
            dt.datetime.fromisoformat if all(_MOMENT.fullmatch(t) for t in texts) else None)
        if read:
            try:
                done = [None if row[i] is None else read(row[i]) for row in out]
            except ValueError:                                              # such as 2026-02-31
                continue
            for row, value in zip(out, done):
                row[i] = value
    return out


# --- messages ---------------------------------------------------------------

def secrets_in(settings: Mapping[str, Any]) -> list[str]:
    """Every value in the settings that must never be shown."""
    found: set[str] = set()

    def walk(value: Any, hidden: bool) -> None:
        if isinstance(value, Mapping):
            for key, inner in value.items():
                if (
                    str(key).endswith(("_file", "_path"))
                    or key == "credentials"
                    and isinstance(inner, str)
                    and not inner.lstrip().startswith("{")
                ):
                    continue                                                # the place of a key isn't the key, and an error should name it
                if key == "credentials" and isinstance(inner, str):
                    with contextlib.suppress(ValueError):
                        walk(json.loads(inner), False)
                        continue
                walk(inner, hidden or bool(_SECRET.search(str(key))) or str(key) == "env")
        elif isinstance(value, (list, tuple)):
            for inner in value:
                walk(inner, hidden)
        elif isinstance(value, str) and value:
            login = _URL_LOGIN.search(value)
            if login and ":" in login.group():
                found.add(login.group()[:-1].partition(":")[2])
            if hidden:
                found.add(value)
                found.update(value.split())                                 # "Authorization: Bearer abc"

    walk({k: v for k, v in settings.items() if k not in ("about", "base_dir")}, False)
    return sorted((s for s in found if len(s) >= 6), key=len, reverse=True)


def mask(text: str, secrets: Iterable[str]) -> str:
    text = _URL_LOGIN.sub("", text)
    for secret in secrets:
        for form in {secret, quote(secret, safe=""), quote_plus(secret)}:
            text = text.replace(form, "•••")
    return text


def short(text: str, most: int = 600) -> str:
    text = "\n".join(line.rstrip() for line in str(text)[:20_000].splitlines() if line.strip()).strip()
    return text if len(text) <= most else text[:most].rstrip() + "…"


# --- a second look at SQL ----------------------------------------------------

@dataclass(frozen=True)
class Quoting:
    """How an engine writes strings and comments. A mistake here would hide words, so every engine says it exactly."""

    escapes: str = ""                       # the quotes in which a backslash escapes the next character
    comments: tuple[str, ...] = ()          # line comments besides --
    spaced_dashes: bool = False             # -- begins a comment only before a space
    nested: bool = False                    # /* /* */ */ is one comment
    brackets: bool = False                  # [a name]
    dollars: bool = False                   # $$text$$
    raw: bool = False                       # r'\' has no escapes


_LINE_END = re.compile("[\n\r\v\f\x85\u2028\u2029]")     # ending a comment too early only shows more words, which is the safe side


def words(sql: str, how: Quoting) -> Iterator[str]:
    """The bare words and signs of a statement, without quoted text, quoted names and comments.

    `querion.guard.sql` parses properly. This is the second lock, kept simple and apart from
    it, for engines that have no read-only session of their own.
    """
    i, end = 0, len(sql)
    while i < end:
        char = sql[i]
        if sql.startswith("--", i) and (not how.spaced_dashes or i + 2 >= end or sql[i + 2].isspace()) or sql.startswith(how.comments, i):
            stop = _LINE_END.search(sql, i)
            i = stop.end() if stop else end
        elif sql.startswith("/*", i):
            if sql.startswith(("/*!", "/*M!"), i):                          # MySQL and MariaDB run what is inside
                yield "/*!"
            depth, i = 1, i + 2
            while depth:
                if i >= end:
                    raise SourceError("A comment in the query isn't closed.")
                if sql.startswith("*/", i):
                    depth, i = depth - 1, i + 2
                elif how.nested and sql.startswith("/*", i):
                    depth, i = depth + 1, i + 2
                else:
                    i += 1
        elif char in "'\"`" or (how.brackets and char == "["):
            close = "]" if char == "[" else char
            is_raw = how.raw and i > 0 and sql[i - 1] in "rR" and (i < 2 or not (sql[i - 2].isalnum() or sql[i - 2] == "_"))
            escapes = char in how.escapes and not is_raw
            i += 1
            while True:
                if i >= end:
                    raise SourceError("A quote in the query isn't closed.")
                if escapes and sql[i] == "\\":
                    i += 2
                elif sql[i] == close:
                    if not sql.startswith(close, i + 1):
                        break
                    i += 2
                else:
                    i += 1
            i += 1
            yield "''"
        elif how.dollars and sql.startswith("$$", i):
            stop = sql.find("$$", i + 2)
            if stop < 0:
                raise SourceError("A quote in the query isn't closed.")
            i = stop + 2
            yield "''"
        elif char.isalpha() or char == "_":
            start = i
            while i < end and (sql[i].isalnum() or sql[i] in "_$"):
                i += 1
            yield sql[start:i].lower()
        else:
            if not char.isspace():
                yield char
            i += 1


def only_reads(sql: str, how: Quoting, *, starts: Iterable[str], never: Iterable[str] = (), signs: Iterable[str] = ()) -> None:
    """Refuse a statement that isn't one plain read, by its first word and by words that no read needs."""
    if "\0" in sql:
        raise SourceError("The query holds a character that isn't text.")
    found = list(words(sql, how))
    first = next((w for w in found if w != "("), "")
    if first not in set(starts):
        raise SourceError(f"Only reading is allowed here, and a statement that starts with '{first or 'nothing'}' isn't a read.")
    if ";" in found:
        raise SourceError("Only one statement at a time is allowed.")
    joined = "".join(found)
    bad = (set(never) & set(found)) | {s for s in signs if s in joined}
    if bad:
        raise SourceError(f"Only reading is allowed here, and this statement uses {', '.join(sorted(bad)).upper()}. "
                          "If that is the name of a column, write it in quotes.")
