"""SQLite. The file is opened read-only, and SQLite asks Querion before each thing a statement does."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote as escape

from querion.sources._common import gather, with_dates
from querion.sources._pool import Sessions
from querion.sources._sql import HELD, LOCK_WAIT, Catalog, Rows, SqlSource, quoter
from querion.sources.base import SourceError, TableInfo
from querion.sources.duckdb import local_path

SMALL_FILE = 200_000_000
LONGEST = 10_000_000                    # bytes in one value; SQLite works inside Querion's own memory
READS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_RECURSIVE}
PRAGMAS = {"table_info", "table_xinfo", "table_list", "index_list", "index_info", "foreign_key_list"}
quote = quoter('"', '"', r"[A-Za-z_][A-Za-z0-9_]*")


class SQLite(SqlSource):
    kind = "sqlite"
    dialect = "sqlite"
    proof = "Tested against real SQLite files"

    async def _open(self) -> None:
        self.path = local_path(self.settings, "path")
        self.pool = Sessions(self._connect, size=self.connections, stop=lambda c: c.interrupt(), close=lambda c: c.close())
        await self.pool.warm()
        await self.pool.run(lambda c: c.execute("SELECT count(*) FROM sqlite_master").fetchone())

    async def _close(self) -> None:
        await self.pool.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"file:{escape(str(self.path))}?mode=ro", uri=True, check_same_thread=False, isolation_level=None,
                               timeout=LOCK_WAIT)
        conn.execute("PRAGMA query_only = ON")
        conn.text_factory = lambda raw: raw.decode("utf-8", "replace")
        conn.set_authorizer(_allowed)
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, LONGEST)
        return conn

    async def _read(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        def work(conn: sqlite3.Connection) -> tuple[Sequence[str], Rows]:
            cursor = conn.execute(sql)
            try:
                if not cursor.description:
                    raise SourceError("Only reading is allowed here, and this statement returns no rows.")
                return [d[0] for d in cursor.description], with_dates(gather(cursor.fetchmany, most))
            finally:
                cursor.close()
        return await self.pool.run(work)

    def _explain(self, exc: Exception) -> str:
        if "not authorized" in str(exc) or "prohibited" in str(exc):
            return "Only reading is allowed here, and this statement does something else."
        if "too big" in str(exc):
            return f"A value is larger than {LONGEST // 1_000_000} MB. Leave that column out, or take the start of it with substr."
        if "is locked" in str(exc):
            return HELD
        if "file is not a database" in str(exc):
            return f"{self.path.name} isn't an SQLite database."
        return super()._explain(exc)

    async def _facts(self) -> tuple[str, bool | None, str]:
        count = (await self._all("SELECT count(*) FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%'"))[0][0]
        return f"SQLite {sqlite3.sqlite_version}, {count} {'table' if count == 1 else 'tables'}, opened read-only.", False, ""

    async def tables(self) -> list[TableInfo]:
        await self.open()
        small = self.path.stat().st_size < SMALL_FILE

        def work(conn: sqlite3.Connection) -> tuple[list[TableInfo], dict[str, str]]:
            catalog, cheap = Catalog(), {}
            found = conn.execute(
                "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            for name, type_ in found:
                rows = None
                if type_ == "table":
                    try:                                                    # the highest rowid is close, and needs no scan
                        rows = conn.execute(f"SELECT {'count(*)' if small else 'max(rowid)'} FROM {quote(name)}").fetchone()[0]
                    except sqlite3.Error:
                        rows = None
                catalog.table(name, quote(name), rows=rows)
            for name, _ in found:
                try:
                    columns = conn.execute(
                        'SELECT name, type, "notnull", pk FROM pragma_table_xinfo(?) WHERE hidden <> 1', (name,)
                    ).fetchall()
                except sqlite3.Error:                                       # a view on a table that is gone
                    continue
                for column, kind, required, _ in columns:
                    if not kind and re.search(r"(_at|_on|date|time)$", column, re.I):
                        kind = "TEXT (date)"
                    catalog.column(name, column, kind or "ANY", nullable=not required)
                catalog.key(name, [c[0] for c in sorted((c for c in columns if c[3]), key=lambda c: c[3])])
                links: dict[int, list[Any]] = {}
                for number, other, column, to in conn.execute(
                    'SELECT id, "table", "from", "to" FROM pragma_foreign_key_list(?) ORDER BY id, seq', (name,)
                ):
                    links.setdefault(number, []).append((other, column, to))
                for parts in links.values():
                    to = [p[2] or "id" for p in parts]
                    catalog.link(name, [p[1] for p in parts], parts[0][0], to)
                for index, in conn.execute("SELECT name FROM pragma_index_list(?) WHERE partial = 0", (name,)).fetchall():
                    first = conn.execute("SELECT name FROM pragma_index_info(?) WHERE seqno = 0", (index,)).fetchone()
                    kind = next((c[1] for c in columns if first and c[0] == first[0]), "") or ""
                    if re.search(r"date|time", kind, re.I):
                        cheap[quote(name)] = first[0]
            return catalog.done(), cheap
        tables, cheap = await self.pool.run(work)
        await self._add_newest(tables, cheap, quote)
        return tables


def _allowed(action: int, first: str | None, second: str | None, *_: Any) -> int:
    if action in READS or action == sqlite3.SQLITE_FUNCTION and (second or "").lower() not in ("load_extension", "fts3_tokenizer"):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA and (first or "").lower() in PRAGMAS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY
