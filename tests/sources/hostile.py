"""Files made to do harm: small on disk, huge once they are read."""

from __future__ import annotations

import struct
import zipfile
from collections.abc import Iterable
from pathlib import Path

import duckdb

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACK = "http://schemas.openxmlformats.org/package/2006"
KIND = "application/vnd.openxmlformats-officedocument.spreadsheetml"


def book(path: Path, sheet: str | Iterable[str], *, strings: str | Iterable[str] = "", sheets: int = 1, head: str = "") -> Path:
    """An Excel file with this XML as its sheet. All sheets may be the same part."""
    names = "".join(f'<sheet name="s{i}" sheetId="{i}" r:id="r1"/>' for i in range(1, sheets + 1))
    more = f'<Override PartName="/xl/sharedStrings.xml" ContentType="{KIND}.sharedStrings+xml"/>' if strings else ""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as packed:
        packed.writestr("[Content_Types].xml", f'<Types xmlns="{PACK}/content-types">'
                        f'<Override PartName="/xl/workbook.xml" ContentType="{KIND}.sheet.main+xml"/>'
                        f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{KIND}.worksheet+xml"/>{more}</Types>')
        packed.writestr("_rels/.rels", f'<Relationships xmlns="{PACK}/relationships">'
                        f'<Relationship Id="r1" Type="{RELS}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        packed.writestr("xl/workbook.xml", f'<workbook xmlns="{MAIN}" xmlns:r="{RELS}"><sheets>{names}</sheets></workbook>')
        packed.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{PACK}/relationships">'
                        f'<Relationship Id="r1" Type="{RELS}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        _write(packed, "xl/worksheets/sheet1.xml", [head, f'<worksheet xmlns="{MAIN}">', *_parts(sheet), "</worksheet>"])
        if strings:
            _write(packed, "xl/sharedStrings.xml", [f'<sst xmlns="{MAIN}">', *_parts(strings), "</sst>"])
    return path


def _parts(text: str | Iterable[str]) -> Iterable[str]:
    return [text] if isinstance(text, str) else text


def _write(packed: zipfile.ZipFile, name: str, parts: Iterable[str]) -> None:
    with packed.open(name, "w", force_zip64=True) as out:
        for part in parts:
            out.write(part.encode())


def false_size(path: Path, *, rows: int = 1_048_576) -> Path:
    """One cell, and a claim that the sheet is full."""
    return book(path, f'<dimension ref="A1:XFD{rows}"/><sheetData><row r="1"><c r="A1" t="str"><v>n</v></c></row>'
                      f'<row r="{rows}"><c r="A{rows}"><v>1</v></c></row></sheetData>')


def far_right(path: Path, rows: int) -> Path:
    """Every row holds one cell, in the last column that Excel has."""
    return book(path, ["<sheetData>", *(f'<row r="{i}"><c r="XFD{i}"><v>{i}</v></c></row>' for i in range(1, rows + 1)), "</sheetData>"])


def stairs(path: Path, rows: int) -> Path:
    """Every row holds one cell, each in a column of its own."""
    from openpyxl.utils import get_column_letter
    return book(path, ["<sheetData>", *(f'<row r="{i}"><c r="{get_column_letter(i)}{i}"><v>{i}</v></c></row>' for i in range(1, rows + 1)),
                       "</sheetData>"])


def long_text(path: Path, *, letters: int, times: int) -> Path:
    """One long shared text that many cells point to."""
    return book(path, ["<sheetData>", *(f'<row r="{i}"><c r="A{i}" t="s"><v>0</v></c></row>' for i in range(1, times + 1)), "</sheetData>"],
                strings=["<si><t>", *("x" * 100_000 for _ in range(letters // 100_000)), "</t></si>"])


def spaces(path: Path, size: int) -> Path:
    """Megabytes of nothing between two tags."""
    return book(path, ["<sheetData>", *(" " * 1_000_000 for _ in range(size // 1_000_000)), "</sheetData>"])


def false_header(path: Path, size: int) -> Path:
    """A part that says it is small, and isn't."""
    spaces(path, size)
    data = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as packed:
        real = packed.getinfo("xl/worksheets/sheet1.xml").file_size
    old, new = struct.pack("<I", real), struct.pack("<I", 500)
    assert data.count(old) >= 1
    path.write_bytes(bytes(data).replace(old, new))
    return path


def laughs(path: Path) -> Path:
    """Entities that stand for ten of the ones before."""
    lines = ['<!DOCTYPE worksheet [<!ENTITY a0 "ha">', *(f'<!ENTITY a{i} "{f"&a{i - 1};" * 10}">' for i in range(1, 10)), "]>"]
    return book(path, '<sheetData><row r="1"><c r="A1" t="str"><v>&a9;</v></c></row></sheetData>', head="".join(lines))


def same_values(path: Path, *, rows: int, columns: int) -> Path:
    """A Parquet file of one value, which packs to almost nothing."""
    duckdb.sql(f"COPY (SELECT {', '.join(f'1 AS c{i}' for i in range(columns))} FROM range({rows})) TO '{path}' "
               "(FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 10000000)")
    return path


def same_text(path: Path, *, rows: int, letters: int) -> Path:
    with duckdb.connect() as db:
        db.execute(f"COPY (SELECT repeat('x', {letters}) AS s FROM range({rows})) TO '{path}' "
                   "(FORMAT parquet, COMPRESSION zstd, DICTIONARY_SIZE_LIMIT 10000, STRING_DICTIONARY_PAGE_SIZE_LIMIT 10000000)")
    return path
