"""`querion demo`: a company to try Querion on, with nothing to set up.

`create` writes the data, a settings file and a `meaning.yaml` into a folder. The company
is invented (see `company.py`), and its data ends today, so "last month" always works.
"""

from __future__ import annotations

import csv
import datetime as dt
import decimal
import importlib.resources
import os
import sqlite3
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb

from querion.demo.company import KEYS, LINKS, OFFICE, TABLES, Plan, build

SHOP, OFFICE_FILE, COPY, SETTINGS, MEANING = "shop.duckdb", "office.sqlite", "copy.sqlite", "querion.yaml", "meaning.yaml"

Rows = dict[str, list[tuple[Any, ...]]]


def today_in_india() -> dt.date:
    return dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()


def create(folder: str | Path, today: dt.date | None = None) -> Path:
    """Write the company into `folder` and return the path of its settings file.

    shop.duckdb      the shop: orders, customers, products, payments and so on
    office.sqlite    what the office keeps: marketing spend, targets, staff
    copy.sqlite      all of it in one SQLite file, for tests and for tools without DuckDB
    querion.yaml, meaning.yaml    left alone when they are already there, so edits stay
    """
    folder = Path(folder).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    rows = build(today or today_in_india())
    shop = [name for name in TABLES if name not in OFFICE]
    _replace(folder / SHOP, lambda path: _write_duckdb(path, rows, shop))
    _replace(folder / OFFICE_FILE, lambda path: _write_sqlite(path, rows, list(OFFICE)))
    _replace(folder / COPY, lambda path: _write_sqlite(path, rows, list(TABLES)))
    for name in (SETTINGS, MEANING):
        if not (folder / name).exists():
            (folder / name).write_text(importlib.resources.files("querion.demo").joinpath(name).read_text())
    return folder / SETTINGS


def sql_dump(path: str | Path, today: dt.date | None = None) -> Path:
    """Write the whole company as SQL that Postgres takes, in one database."""
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = build(today or today_in_india())
    with path.open("w") as out:
        out.write("BEGIN;\n")
        for name, columns in TABLES.items():
            out.write(_create(name, columns, "postgres") + ";\n")
            for start in range(0, len(rows[name]), 500):
                values = ",\n".join("(" + ", ".join(_literal(v) for v in row) + ")" for row in rows[name][start : start + 500])
                out.write(f"INSERT INTO {name} VALUES\n{values};\n")
        for name, column, to in LINKS:
            out.write(f"ALTER TABLE {name} ADD FOREIGN KEY ({column}) REFERENCES {to} (id);\n")
            out.write(f"CREATE INDEX ON {name} ({column});\n")
        out.write("COMMIT;\nANALYZE;\n")
    return path


def _replace(path: Path, write: Any) -> None:
    """Write beside the old file and swap, so nobody ever reads half a file."""
    fresh = path.with_name(path.name + ".new")
    fresh.unlink(missing_ok=True)
    write(fresh)
    os.replace(fresh, path)


def _create(name: str, columns: Iterable[tuple[str, str]], dialect: str) -> str:
    kinds = {"sqlite": {"TIMESTAMP": "DATETIME"}, "duckdb": {}, "postgres": {}}[dialect]
    parts = [f"{column} {kinds.get(kind, kind)}" for column, kind in columns]
    parts.append(f"PRIMARY KEY ({', '.join(KEYS[name])})")
    if dialect != "postgres":  # Postgres gets its links after the rows, which is quicker
        parts += [f"FOREIGN KEY ({column}) REFERENCES {to} (id)" for table, column, to in LINKS if table == name]
    return f"CREATE TABLE {name} (\n  " + ",\n  ".join(parts) + "\n)"


def _write_duckdb(path: Path, rows: Rows, names: list[str]) -> None:
    with duckdb.connect(str(path)) as db, tempfile.TemporaryDirectory() as temporary:
        for name in names:
            db.execute(_create(name, TABLES[name], "duckdb"))
            file = Path(temporary) / f"{name}.csv"
            with file.open("w", newline="") as out:
                csv.writer(out).writerows([r"\N" if v is None else v for v in row] for row in rows[name])
            db.execute(f"COPY {name} FROM '{file}' (HEADER false, NULLSTR '\\N')")


def _write_sqlite(path: Path, rows: Rows, names: list[str]) -> None:
    db = sqlite3.connect(path)
    try:
        for name in names:
            db.execute(_create(name, TABLES[name], "sqlite"))
            marks = ", ".join("?" * len(TABLES[name]))
            db.executemany(f"INSERT INTO {name} VALUES ({marks})", ([_plain(v) for v in row] for row in rows[name]))
        for name, column, _ in LINKS:
            if name in names:
                db.execute(f"CREATE INDEX {name}_{column} ON {name} ({column})")
        db.commit()
    finally:
        db.close()


def _plain(value: Any) -> Any:
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return value.isoformat() if isinstance(value, dt.date) else value


def _literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float, decimal.Decimal)):
        return str(value)
    return "'" + str(_plain(value)).replace("'", "''") + "'"


__all__ = ["COPY", "MEANING", "OFFICE_FILE", "SETTINGS", "SHOP", "Plan", "create", "sql_dump", "today_in_india"]
