"""A DuckDB database file, opened read-only and locked.

While one program has the file open, even only to read, no other program can write to it. So
Querion lets the file go a moment after the last question, and opens it again for the next.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import duckdb

from querion.sources._duck import IN_USE, Locked, explain, quote
from querion.sources._errors import fault
from querion.sources._sql import LOCK_WAIT, Rows, SqlSource
from querion.sources.base import SourceError, TableInfo


class DuckDB(SqlSource):
    kind = "duckdb"
    dialect = "duckdb"
    proof = "Tested against real DuckDB files"

    rest = 1.0                          # seconds without a question after which the file is let go

    async def _open(self) -> None:
        self.path = local_path(self.settings, "path")
        self._turn = asyncio.Lock()
        self._engine: Locked | None = None
        self._users = 0
        self._timer: asyncio.TimerHandle | None = None
        self._letting_go: asyncio.Task[None] | None = None
        async with self._using():
            pass

    async def _close(self) -> None:
        if self._timer:
            self._timer.cancel()
        self._users = 0
        await self._let_go()

    @contextlib.asynccontextmanager
    async def _using(self) -> AsyncIterator[Locked]:
        async with self._turn:
            if self._timer:
                self._timer.cancel()
            ends = time.monotonic() + LOCK_WAIT
            while self._engine is None:
                try:
                    self._engine = await asyncio.to_thread(Locked, self.path, size=self.connections)
                except SourceError as exc:
                    if str(exc) != IN_USE or time.monotonic() > ends:
                        raise
                    await asyncio.sleep(0.1)
            self._users += 1
            engine = self._engine
        try:
            yield engine
        finally:
            self._users -= 1
            if not self._users:
                self._timer = asyncio.get_running_loop().call_later(self.rest, self._rested)

    def _rested(self) -> None:
        self._letting_go = asyncio.ensure_future(self._let_go())

    async def _let_go(self) -> None:
        async with self._turn:
            if self._engine and not self._users:
                engine, self._engine = self._engine, None
                await engine.close()

    async def _read(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        async with self._using() as engine:
            return await engine.read(sql, most)

    def _explain(self, exc: Exception) -> str:
        return explain(exc)

    async def _facts(self) -> tuple[str, bool | None, str]:
        async with self._using() as engine:
            count = len(await engine.tables())
        return f"DuckDB {duckdb.__version__}, {count} {'table' if count == 1 else 'tables'}, opened read-only.", False, ""

    async def tables(self) -> list[TableInfo]:
        await self.open()
        async with self._using() as engine:
            found = await engine.tables()
        tables = [t for t in found if not self.schemas or t.name.rpartition(".")[0].strip('"') in {*self.schemas}
                  or "main" in self.schemas and "." not in t.name]
        await self._add_newest(tables, {}, quote)
        return tables


def local_path(settings: dict[str, Any], key: str) -> Path:
    """A path from the settings; a relative one starts where the settings file is."""
    given = str(settings.get(key) or settings.get("url") or "").removeprefix("sqlite:///").removeprefix("duckdb:///")
    if not given:
        raise SourceError(f"Set '{key}' to the file.")
    path = (Path(settings.get("base_dir") or ".") / Path(given).expanduser()).resolve()
    if not path.exists():
        raise fault(f"There is no file '{path.name}' where '{key}' points.", f"It points to {path}.")
    return path
