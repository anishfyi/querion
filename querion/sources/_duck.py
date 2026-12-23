"""DuckDB, locked: no files, no network, no extensions, and settings that can't be changed back.

Used for a DuckDB file, for folders of files and Google Sheets (which become a DuckDB file
first), and for the workbench where results from different sources are joined.
"""

from __future__ import annotations

import datetime as dt
import decimal
import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb

from querion.sources._common import gather, unique
from querion.sources._pool import Sessions
from querion.sources._sql import Catalog, Rows, quoter
from querion.sources.base import SourceError, TableInfo

LOCKED = {
    "autoinstall_known_extensions": "false",
    "autoload_known_extensions": "false",
    "allow_community_extensions": "false",
    "allow_persistent_secrets": "false",
    "python_enable_replacements": "false",
    "enable_external_access": "false",
    "lock_configuration": "true",
}
# DuckDB's memory limit doesn't count the text that these make, so one short query could take all the memory of the server.
CAPPED = [
    f"{name}({given}) AS CASE WHEN n > 10000 THEN error('{name} makes at most 10,000 letters here.') "
    f"ELSE system.main.{name}({given.replace('n', 'least(n, 10000)::INTEGER')}) END"       # it is worked out before the CASE is looked at
    for name, given in (("repeat", "s, n"), ("lpad", "s, n, p"), ("rpad", "s, n, p"))
]
CHUNK = 50_000
IN_USE = "Another program has this database open for writing. Close it there, or point Querion at a copy."
_FOLDERS = re.compile(r"(?<=['\"])(?:/[^/'\"\n]+)*/(?=[^/'\"\n]+['\"])")            # of a path in quotes, only the file's name is said
quote = quoter('"', '"')


class Locked:
    """One DuckDB database that SQL from outside may read and nothing else."""

    def __init__(self, path: Path | None = None, *, size: int = 4, memory: str = "2GB", timezone: str = "UTC",
                 copies_from: Path | None = None) -> None:
        try:
            self.db = duckdb.connect(str(path) if path else ":memory:", read_only=path is not None,
                                     config={"memory_limit": memory, "temp_directory": "", "errors_as_json": "false"})
            self.db.execute(f"SET GLOBAL TimeZone = {_text(timezone)}")     # as a setting of connect, DuckDB would download 13 MB for it
            if copies_from:             # the one folder that Querion's own ATTACH may read; it holds nothing but tables on their way in
                self.db.execute(f"SET allowed_directories = [{_text(f'{copies_from}/')}]")
            for name, value in LOCKED.items():
                self.db.execute(f"SET {name} = {value}")
        except duckdb.Error as exc:
            raise SourceError(explain(exc)) from None
        self.pool = Sessions(self._cursor, size=size, stop=lambda c: c.interrupt(), close=lambda c: c.close())

    def _cursor(self) -> duckdb.DuckDBPyConnection:
        cursor = self.db.cursor()
        for macro in CAPPED:
            cursor.execute(f"CREATE TEMP MACRO {macro}")
        return cursor

    async def read(self, sql: str, most: int) -> tuple[Sequence[str], Rows]:
        return await self.pool.run(lambda cursor: read(cursor, sql, most))

    async def tables(self) -> list[TableInfo]:
        return await self.pool.run(describe)

    async def close(self) -> None:
        await self.pool.close()
        self.db.close()


def read(cursor: duckdb.DuckDBPyConnection, sql: str, most: int) -> tuple[Sequence[str], Rows]:
    """DuckDB's own parser says what a statement is, and the transaction can't write."""
    statements = cursor.extract_statements(sql)
    if len(statements) != 1:
        raise SourceError("Only one statement at a time is allowed.")
    if statements[0].type == duckdb.StatementType.MULTI:
        raise SourceError("Name the values of the PIVOT, as in PIVOT sales ON month IN ('Jan', 'Feb') USING sum(total).")
    if statements[0].type not in (duckdb.StatementType.SELECT, duckdb.StatementType.EXPLAIN):
        raise SourceError(f"Only reading is allowed here, and this is a {statements[0].type.name.replace('_', ' ')} statement.")
    cursor.execute("BEGIN TRANSACTION READ ONLY")
    try:
        cursor.execute(statements[0])
        return [d[0] for d in cursor.description or []], gather(cursor.fetchmany, most)
    finally:
        cursor.execute("ROLLBACK")


def explain(exc: Exception) -> str:
    if isinstance(exc, duckdb.OutOfMemoryException):
        return "This needs more memory than Querion allows. Choose fewer rows or columns, or group them first."
    text = re.sub(r"^\w[\w ]* Error: ", "", str(exc)).split("\n\nLINE ")[0]
    if isinstance(exc, duckdb.IOException) and "lock" in text.lower():
        return IN_USE
    return _FOLDERS.sub("", text)


def describe(cursor: duckdb.DuckDBPyConnection) -> list[TableInfo]:
    def ask(sql: str) -> list[Any]:
        return cursor.execute(sql).fetchall()

    def name(schema: str, table: str) -> str:
        return quote(table) if schema == "main" else f"{quote(schema)}.{quote(table)}"

    here = "database_name = current_database() AND NOT internal"
    catalog = Catalog()
    for schema, table, rows, about in ask(
        f"SELECT schema_name, table_name, estimated_size, comment FROM duckdb_tables() WHERE {here} ORDER BY 1, 2"
    ):
        catalog.table((schema, table), name(schema, table), rows=rows, about=about)
    for schema, table, about in ask(f"SELECT schema_name, view_name, comment FROM duckdb_views() WHERE {here} ORDER BY 1, 2"):
        catalog.table((schema, table), name(schema, table), about=about)
    for schema, table, column, type_, nullable, about in ask(
        f"SELECT schema_name, table_name, column_name, data_type, is_nullable, comment FROM duckdb_columns() WHERE {here} ORDER BY 1, "
        f"2, column_index"
    ):
        catalog.column((schema, table), column, type_, nullable=nullable, about=about)
    for schema, table, kind, columns, other, to in ask(
            "SELECT schema_name, table_name, constraint_type, constraint_column_names, referenced_table, referenced_column_names "
            "FROM duckdb_constraints() WHERE database_name = current_database() AND constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY')"):
        if kind == "PRIMARY KEY":
            catalog.key((schema, table), columns)
        else:
            catalog.link((schema, table), columns, (schema, other), to)
    return catalog.done()


# --- putting data in ------------------------------------------------------------

def table_name(text: str) -> str:
    """A name that can be written in SQL without quotes, from a file name or a sheet title."""
    name = re.sub(r"\W+", "_", text.strip()).strip("_").lower()
    if not name or name[0].isdigit():
        name = f"t_{name}" if name else "data"
    return name if quote(name) == name or not name.isascii() else f"{name}_table"


def load_rows(cursor: duckdb.DuckDBPyConnection, name: str, columns: Sequence[str], rows: Sequence[Sequence[Any]],
              *, types: Sequence[str] | None = None, about: str = "") -> None:
    """Make a table from Python rows. This works in a locked database, as the values are parameters and not a file."""
    names = unique(columns)
    if not names:
        raise SourceError(f"{name} has no columns.")
    by_column = [list(c) for c in zip(*rows, strict=True)] if rows else [[] for _ in names]
    if types is None:
        found = [_column(values) for values in by_column]
        types, by_column = [t for t, _ in found], [v for _, v in found]
    fields = ", ".join(f"{_always(n)} {t}" for n, t in zip(names, types))
    cursor.execute(f"CREATE OR REPLACE TABLE {_always(name)} ({fields})")
    insert = f"INSERT INTO {_always(name)} SELECT {', '.join(f'unnest(?::{t}[])' for t in types)}"
    for start in range(0, len(rows), CHUNK):
        cursor.execute(insert, [values[start:start + CHUNK] for values in by_column])
    if about:
        cursor.execute(f"COMMENT ON TABLE {_always(name)} IS {_text(about)}")


def _column(values: list[Any]) -> tuple[str, list[Any]]:
    """The type that holds every value of a column, and the values in that type."""
    kinds = {type(v) for v in values if v is not None}
    if not kinds:
        return "VARCHAR", values
    if kinds == {bool}:
        return "BOOLEAN", values
    if kinds <= {int, decimal.Decimal, float}:
        if kinds == {int}:
            return ("BIGINT" if all(v is None or -2**63 <= v < 2**63 for v in values) else "DOUBLE"), values
        if float in kinds:
            return "DOUBLE", [None if v is None else float(v) for v in values]
        scale = max((-v.as_tuple().exponent for v in values if isinstance(v, decimal.Decimal)), default=0)
        whole = max(len(str(abs(int(v)))) for v in values if v is not None)
        scale = max(0, scale)
        return (f"DECIMAL(38, {scale})" if whole + scale <= 38 else "DOUBLE"), values
    if kinds <= {dt.date, dt.datetime}:
        if kinds == {dt.date}:
            return "DATE", values
        aware = {v.tzinfo is not None for v in values if isinstance(v, dt.datetime)}
        if len(aware) == 1:
            zone = dt.UTC if aware == {True} else None
            return ("TIMESTAMPTZ" if zone else "TIMESTAMP"), [
                dt.datetime(v.year, v.month, v.day, tzinfo=zone) if type(v) is dt.date else v for v in values]
    if kinds == {dt.time}:
        return "TIME", values
    if kinds == {str}:
        return "VARCHAR", values
    return "VARCHAR", [
        v if v is None or isinstance(v, str) else json.dumps(v, default=str, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
        for v in values
    ]


def _always(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"
