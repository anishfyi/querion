"""Sources that aren't databases but should answer SQL: their tables are copied into a private DuckDB file.

The copy is made by a loader that runs only Querion's own statements. Then it is opened again,
read-only and locked, for the queries. When the source changes, a new copy takes the place of
the old one, and tables that stayed the same are taken over from it.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import tempfile
import time
from abc import abstractmethod
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import duckdb

from querion.sources._duck import Locked, explain, quote
from querion.sources._sql import Rows, SqlSource
from querion.sources.base import SourceError, TableInfo


class Loader:
    """Writes the next copy. `keep` takes a table over from the copy before."""

    def __init__(self, path: Path, before: Path | None) -> None:
        self.db = duckdb.connect(str(path), config={
            "autoinstall_known_extensions": "false", "autoload_known_extensions": "false", "allow_community_extensions": "false",
            "python_enable_replacements": "false", "preserve_insertion_order": "true"})
        self.before = before is not None
        if before:
            self.db.execute(f"ATTACH '{before}' AS before (READ_ONLY)")

    def keep(self, name: str) -> None:
        self.db.execute(f'CREATE TABLE "{name}" AS SELECT * FROM before.main."{name}"')
        about = self.db.execute("SELECT comment FROM duckdb_tables() WHERE database_name = 'before' AND table_name = ?", [name]).fetchone()
        if about and about[0]:
            self.db.execute(f"COMMENT ON TABLE \"{name}\" IS '{about[0].replace(chr(39), chr(39) * 2)}'")

    def close(self) -> None:
        self.db.close()


class Snapshot(SqlSource):
    dialect = "duckdb"
    every = 2.0                         # seconds between two looks at whether the source has changed

    def __init__(self, name: str, settings: dict[str, Any]) -> None:
        super().__init__(name, settings)
        self._turn = asyncio.Lock()
        self._engine: Locked | None = None
        self._file: Path | None = None
        self._users: dict[Locked, int] = {}
        self._looked = 0.0
        self._number = 0

    @abstractmethod
    async def _changed(self) -> bool:
        """Whether a new copy is needed."""

    @abstractmethod
    async def _fill(self, loader: Loader) -> None:
        """Put all tables in the new copy."""

    async def _open(self) -> None:
        self.folder = Path(tempfile.mkdtemp(prefix="querion-"))             # only this user may read it
        try:
            await self._refresh()
        except BaseException:
            shutil.rmtree(self.folder, ignore_errors=True)
            raise

    async def _close(self) -> None:
        if self._engine:
            await self._engine.close()
            self._engine = self._file = None
        shutil.rmtree(self.folder, ignore_errors=True)

    async def _refresh(self) -> None:
        async with self._turn:
            if self._engine and time.monotonic() - self._looked < self.every:
                return
            if self._engine and not await self._changed():
                self._looked = time.monotonic()
                return
            self._number += 1
            path = self.folder / f"{self._number}.duckdb"
            loader = await asyncio.to_thread(Loader, path, self._file)
            try:
                await self._fill(loader)
            finally:
                await asyncio.to_thread(loader.close)
            old, old_file = self._engine, self._file
            self._engine, self._file = await asyncio.to_thread(Locked, path, size=self.connections), path
            self._looked = time.monotonic()
            if old:
                while self._users.get(old):  # noqa: ASYNC110  let running queries finish on the copy they began with
                    await asyncio.sleep(0.02)
                await old.close()
                old_file.unlink(missing_ok=True)

    @contextlib.asynccontextmanager
    async def _using(self) -> AsyncIterator[Locked]:
        await self._refresh()
        engine = self._engine
        if engine is None:
            raise SourceError(f"{self.name} is closed.")
        self._users[engine] = self._users.get(engine, 0) + 1
        try:
            yield engine
        finally:
            self._users[engine] -= 1
            if not self._users[engine]:
                del self._users[engine]

    async def _read(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        async with self._using() as engine:
            return await engine.read(sql, most)

    def _explain(self, exc: Exception) -> str:
        return explain(exc) if isinstance(exc, duckdb.Error) else super()._explain(exc)

    async def tables(self) -> list[TableInfo]:
        await self.open()
        async with self._using() as engine:
            tables = await engine.tables()
        await self._add_newest(tables, {}, quote)
        return tables
