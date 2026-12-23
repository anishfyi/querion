"""The workbench: results from different sources, side by side in DuckDB, in memory.

    bench = Workbench()
    await bench.load(orders, "orders")          # a Table from Postgres
    await bench.load(refunds, "refunds")        # a Table from Stripe
    table = await bench.query("SELECT ... FROM orders JOIN refunds USING (order_id)")
    await bench.close()

SQL that runs here can't reach a file, the network or an extension, and can't change what was loaded.
"""

from __future__ import annotations

import asyncio
import re
import tempfile
import time
from pathlib import Path

import duckdb

from querion.sources._apart import Job, Limits, read_apart, take
from querion.sources._common import make_table, short
from querion.sources._duck import Locked, _always, explain, load_rows, table_name
from querion.sources._reading import BOOKS, READABLE, check_book
from querion.sources._sql import too_slow
from querion.sources.base import SourceError, TableInfo
from querion.types import Table

LARGEST = 200_000_000       # a file that a person sends; larger ones belong in a `files` source
LIMITS = Limits(seconds=60)
MOST_ROWS = 3_000_000


def check_file(path: Path, name: str = "") -> None:
    """A quick look at a file before it is kept. Raises SourceError with words for the person.

    It opens nothing: it looks at the size, and for an Excel file at the list of its parts. `load_file` does the reading,
    and holds the limits.
    """
    name = name or path.name
    if path.suffix.lower() not in READABLE:
        raise SourceError(f"{name} isn't a file that holds a table. Send CSV, Excel, JSON or Parquet.")
    if path.stat().st_size > LARGEST:
        raise SourceError(f"{name} is larger than {LARGEST // 1_000_000} MB. Add its folder as a source of the kind 'files'.")
    if path.suffix.lower() in BOOKS:
        check_book(path, name)


class Workbench:
    """One for each conversation. Safe for several tasks at once."""

    def __init__(self, *, memory: str = "1GB", timezone: str = "UTC") -> None:
        self._spare = tempfile.TemporaryDirectory(prefix="querion-")        # files that were just read, on their way in
        self._engine = Locked(memory=memory, timezone=timezone, copies_from=Path(self._spare.name))

    async def load(self, table: Table, name: str) -> TableInfo:
        """Put a Table in, under a name that SQL can use. A table with the same name is replaced."""
        name = table_name(name)
        about = short(table.title or (f"Read from {table.source}" if table.source else ""), 200)
        await self._run(lambda cursor: load_rows(cursor, name, table.columns, table.rows, about=about))
        return (await self._named([name]))[0]

    async def load_file(self, path: Path | str, name: str = "") -> list[TableInfo]:
        """Put in a CSV, Excel, JSON or Parquet file that a person sent. An Excel file gives a table for each sheet.

        The file is read by another process with limits on memory and time, so one that was made to do harm only fails.
        """
        path = Path(path)
        if path.suffix.lower() in READABLE and not path.is_file():
            raise SourceError(f"There is no file '{path.name}'.")
        await asyncio.to_thread(check_file, path)
        wanted = table_name(name or re.sub(r"^\d+[-_]", "", path.stem))
        made = (await read_apart([Job([path], wanted, f"From {path.name}")], Path(self._spare.name), LIMITS))[0]
        try:
            if made.fault:
                raise SourceError(made.fault)
            if any(part.rows > MOST_ROWS for part in made.tables):
                raise SourceError(f"{path.name} has more than {MOST_ROWS:,} rows. Add its folder as a source of the kind 'files'.")
            await self._engine.pool.run(lambda cursor: take(cursor, made))
        except duckdb.Error:
            raise SourceError(f"{path.name} holds too much for one conversation. Add its folder as a source of the kind 'files'.") from None
        finally:
            made.clear()
        return await self._named([part.name for part in made.tables])

    async def rename(self, old: str, new: str) -> TableInfo:
        """Give a table that `load_file` made another name, with all its rows. A table that had the name is replaced."""
        before, after = (_always(n.strip('"')) for n in (old, table_name(new)))

        def work(cursor: duckdb.DuckDBPyConnection) -> None:
            if before != after:
                cursor.execute(f"DROP TABLE IF EXISTS {after}")
                cursor.execute(f"ALTER TABLE {before} RENAME TO {after}")
        await self._run(work)
        return (await self._named([table_name(new)]))[0]

    async def query(self, sql: str, limit: int = 5000, *, timeout: float = 30.0) -> Table:  # noqa: ASYNC109
        start = time.perf_counter()
        sql = sql.strip().rstrip(";").rstrip()
        try:
            async with asyncio.timeout(timeout):
                names, rows = await self._engine.read(sql, limit + 1)
        except TimeoutError:
            raise too_slow(timeout) from None
        except duckdb.Error as exc:
            raise SourceError(short(explain(exc))) from None
        return make_table(names, rows, limit, source="workbench", query=sql, seconds=time.perf_counter() - start)

    async def tables(self) -> list[TableInfo]:
        return await self._engine.tables()

    async def close(self) -> None:
        await self._engine.close()
        self._spare.cleanup()

    async def _run(self, work) -> None:
        try:
            await self._engine.pool.run(work)
        except duckdb.Error as exc:
            raise SourceError(short(explain(exc))) from None

    async def _named(self, names: list[str]) -> list[TableInfo]:
        found = {t.name.strip('"'): t for t in await self.tables()}
        return [found[n] for n in names]
