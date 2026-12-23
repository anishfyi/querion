"""Tables from CSV, Excel, JSON and Parquet files.

A file says what it holds, and it may lie: a thousand bytes can claim a sheet of seventeen
billion cells. So nothing here goes by what a file says of itself. What is really there is
counted while it is read, and reading stops at a limit. `_apart` runs this in a process of
its own, which holds the limits that can't be counted: memory, time and disk.
"""

from __future__ import annotations

import datetime as dt
import re
import shutil
import tempfile
import zipfile
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import duckdb

from querion.sources._common import MOST_COLUMNS, unique
from querion.sources._duck import _always, _text, explain, load_rows, table_name
from querion.sources.base import SourceError

READABLE = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".json", ".jsonl", ".ndjson", ".parquet"}
BOOKS = {".xlsx", ".xlsm"}
LARGEST_FILE = 2_000_000_000
LARGEST_BOOK = 100_000_000          # an Excel file has to be read in Python, and grows about tenfold when unpacked

# An Excel file is a zip of XML files.
MOST_PARTS = 10_000
LARGEST_LIST = 3_000_000            # bytes of the list of parts, which stands at the end of a zip
LARGEST_PARTS = {"sheet": 1_000_000_000, "sharedstrings": 300_000_000, "": 30_000_000}
MOST_UNPACKED = 1_500_000_000
MOST_RATIO = 200                    # a real sheet packs to a tenth, a very dull one to a fiftieth
RATIO_FROM = 10_000_000
MOST_SHEETS = 200
SHEET_ROWS = 1_048_576              # Excel's own limit
MOST_CELLS = 10_000_000
MOST_LETTERS = 300_000_000
IN_A_CELL = 32_767                  # Excel's own limit

_FAULTS = {"#N/A", "#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#NUM!", "#NULL!", "#ERROR!", "#SPILL!", "Loading..."}
_SAVE = "Save it as CSV, or put it in a database."


def load_file(cursor: duckdb.DuckDBPyConnection, path: Path, name: str, *, about: str = "",
              also: Iterable[Path] = ()) -> list[tuple[str, str]]:
    """Read a file into one table, or one for each sheet, and give each table's name and the sheet's title.

    Several files go into one table. The cursor belongs to a loader that runs only Querion's own SQL.
    """
    paths = [path, *also]
    for one in paths:
        size = one.stat().st_size
        if size > (LARGEST_BOOK if one.suffix.lower() in BOOKS else LARGEST_FILE):
            raise SourceError(f"{one.name} is too large to read ({size // 1_000_000} MB). {_SAVE}")
    if len({one.suffix.lower() for one in paths}) > 1:
        raise SourceError(f"{path.name} and the other files for {name} should all be of one kind.")
    if path.suffix.lower() in BOOKS:
        if len(paths) > 1:
            raise SourceError(f"Several Excel files can't make one table. Save the files for {name} as CSV.")
        return _load_book(cursor, path, name, about)
    with tempfile.TemporaryDirectory(prefix="querion-") as spare:
        safe = []
        for number, one in enumerate(paths):
            if re.search(r"[*?\[\]{}]", str(one)):                           # DuckDB would read these as a pattern
                copy = Path(spare) / f"{number}{one.suffix}"
                shutil.copyfile(one, copy)
                one = copy
            safe.append(str(one))
        _load_plain(cursor, safe, path.suffix.lower(), name, path.name)
    wide = len(cursor.execute(f"SELECT * FROM {_always(name)} LIMIT 0").description or [])
    if wide > MOST_COLUMNS:
        raise SourceError(f"{path.name} has {wide:,} columns. Querion reads tables of at most {MOST_COLUMNS:,}.")
    if about:
        cursor.execute(f"COMMENT ON TABLE {_always(name)} IS {_text(about)}")
    return [(name, "")]


def _load_plain(cursor: duckdb.DuckDBPyConnection, paths: list[str], suffix: str, name: str, said: str) -> None:
    files = "[" + ", ".join(_text(p) for p in paths) + "]"
    several = ", union_by_name = true" if len(paths) > 1 else ""
    if suffix == ".parquet":
        ways = [f"read_parquet({files}{several})"]
    elif suffix in (".json", ".jsonl", ".ndjson"):
        ways = [f"read_json({files}, maximum_object_size = 100000000{several})"]
    else:
        ways = [
            f"read_csv({files}{several}{more})"
            for more in (
                "",
                ", sample_size = -1",
                ", sample_size = -1, encoding = 'latin-1'",
                ", sample_size = -1, all_varchar = true, null_padding = true",
            )
        ]
    first: Exception | None = None
    for way in ways:
        try:
            cursor.execute(f"CREATE OR REPLACE TABLE {_always(name)} AS SELECT * FROM {way}")
            return
        except duckdb.OutOfMemoryException:
            raise
        except duckdb.IOException as exc:
            if disk_full(exc):
                raise
            first = first or exc
        except duckdb.Error as exc:
            first = first or exc
    assert first
    raise SourceError(f"{said} can't be read: {explain(first).splitlines()[0]}")


def disk_full(exc: Exception) -> bool:
    return isinstance(exc, duckdb.IOException) and any(w in str(exc) for w in ("File too large", "No space left"))


# --- Excel ------------------------------------------------------------------------

def _load_book(cursor: duckdb.DuckDBPyConnection, path: Path, name: str, about: str) -> list[tuple[str, str]]:
    made: list[tuple[str, str]] = []
    sheets = book_sheets(path)
    names = unique([name if len(sheets) == 1 else f"{name}_{table_name(title)}" for title, _, _ in sheets])
    for table, (title, columns, rows) in zip(names, sheets):
        load_rows(cursor, table, columns, rows, about=f"{about}, sheet {title}" if about else "")
        made.append((table, title))
    if not made:
        raise SourceError(f"{path.name} has no rows.")
    return made


def check_book(path: Path, name: str = "") -> None:
    """Refuse an Excel file that unpacks to something huge, before any of it is unpacked.

    The sizes in a zip are what it says of itself, but Python never unpacks more of a part than it said.
    """
    name = name or path.name
    try:
        with path.open("rb") as file:
            end = zipfile._EndRecData(file)                                 # type: ignore[attr-defined]
        if end and end[5] > LARGEST_LIST:                                   # reading the list itself would take the memory
            raise SourceError(f"{name} holds too many parts for an Excel file. {_SAVE}")
        with zipfile.ZipFile(path) as packed:
            parts = packed.infolist()
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError) as exc:
        with path.open("rb") as file:
            old = file.read(4) == b"\xd0\xcf\x11\xe0"
        raise SourceError(f"{name} is an old Excel file or has a password. Save it as .xlsx without one." if old else
                          f"{name} isn't a readable Excel file. Save it again as .xlsx.") from exc
    if len(parts) > MOST_PARTS:
        raise SourceError(f"{name} holds too many parts for an Excel file. {_SAVE}")
    unpacked = 0
    for part in parts:
        if not part.filename.lower().endswith((".xml", ".rels")):            # a picture is never opened
            continue
        if part.flag_bits & 1 or part.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise SourceError(f"{name} isn't a readable Excel file. Save it again as .xlsx.")
        kind = next(k for k in LARGEST_PARTS if k in part.filename.lower())
        unpacked += part.file_size
        dense = part.file_size > RATIO_FROM and part.file_size > MOST_RATIO * max(1, part.compress_size)
        if dense or part.file_size > LARGEST_PARTS[kind] or unpacked > MOST_UNPACKED:
            raise SourceError(f"{name} is too large once it is unpacked. {_SAVE}")
    if "xl/workbook.xml" not in {p.filename.lstrip("/") for p in parts}:
        raise SourceError(f"{name} isn't an Excel workbook.")


class Room:
    """How much one file may still hold. Empty places in a row count too, as they take the same memory."""

    def __init__(self, cells: int = MOST_CELLS, letters: int = MOST_LETTERS) -> None:
        self.cells, self.letters = cells, letters

    def take(self, row: Sequence[Any]) -> None:
        self.cells -= len(row)
        self.letters -= sum(len(v) for v in row if type(v) is str)
        if self.cells < 0:
            raise SourceError(f"This holds more than {MOST_CELLS // 1_000_000} million cells. {_SAVE}")
        if self.letters < 0:
            raise SourceError(f"This holds more than {MOST_LETTERS // 1_000_000} million letters. {_SAVE}")


def book_sheets(path: Path) -> list[tuple[str, list[str], list[list[Any]]]]:
    """Title, columns and rows of every visible sheet that isn't empty."""
    import openpyxl

    check_book(path)
    room = Room()
    out = []
    try:
        book = openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False)
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                continue
            sheet.reset_dimensions()            # the size that the file claims; with it, missing cells would be made up to that size
            table = tidy_rows(_rows(sheet), room)
            if table:
                out.append((sheet.title, table[0], _days(table[1])))
            if len(out) > MOST_SHEETS:
                raise SourceError(f"{path.name} has more than {MOST_SHEETS} sheets with rows.")
        book.close()
    except (SourceError, MemoryError):
        raise
    except Exception as exc:                    # a damaged file fails in as many ways as there are places in it
        raise SourceError(f"{path.name} isn't a readable Excel file. Save it again as .xlsx.") from exc
    return out


def _rows(sheet: Any) -> Iterable[Sequence[Any]]:
    for number, row in enumerate(sheet.iter_rows(values_only=True), 1):
        if number > SHEET_ROWS:
            raise SourceError(f"The sheet {sheet.title} has more rows than Excel allows. Save it again as .xlsx.")
        yield row


def _days(rows: list[list[Any]]) -> list[list[Any]]:
    """Excel knows only moments. A column where every moment is midnight holds days."""
    for i in range(len(rows[0]) if rows else 0):
        found = [row[i] for row in rows if row[i] is not None]
        if found and all(type(v) is dt.datetime and v.time() == dt.time() for v in found):
            for row in rows:
                row[i] = row[i] and row[i].date()
    return rows


def tidy_rows(rows: Iterable[Sequence[Any]], room: Room | None = None) -> tuple[list[str], list[list[Any]]] | None:
    """Find the header of a sheet, which may stand below a title, and drop empty rows and columns.

    One cell far to the right makes every row wide, so rows are filled up only in the columns that hold something.
    """
    room = room or Room()
    kept: list[list[Any]] = []
    for row in rows:
        line = [None if isinstance(v, str) and (not v.strip() or v in _FAULTS) else v for v in row]
        while line and line[-1] is None:
            line.pop()
        if line:
            line = [v[:IN_A_CELL] if type(v) is str and len(v) > IN_A_CELL else v for v in line]
            room.take(line)
            kept.append(line)
    if not kept:
        return None
    filled = [sum(v is not None for v in row) for row in kept[:25]]
    top = next(i for i, count in enumerate(filled) if count >= max(filled) * 0.6)
    header, body = kept[top], kept[top + 1:]
    holds: set[int] = set()
    for row in kept[top:]:
        holds.update(i for i, v in enumerate(row) if v is not None)
    use = sorted(holds)
    if len(use) > MOST_COLUMNS:
        raise SourceError(f"This has {len(use):,} columns. Querion reads tables of at most {MOST_COLUMNS:,}.")
    if len(use) * len(body) > MOST_CELLS:
        raise SourceError(f"This holds more than {MOST_CELLS // 1_000_000} million cells. {_SAVE}")
    names = unique(str(header[i]) if i < len(header) and header[i] is not None else "" for i in use)
    return names, [[row[i] if i < len(row) else None for i in use] for row in body]
