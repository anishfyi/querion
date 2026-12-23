"""All data sources behind one door. Every read passes the guard and the person's role here."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import Any

from querion.config import Config
from querion.guard.access import Access, idle_rules
from querion.guard.sql import Refused, check, plain
from querion.sources import make
from querion.sources.base import Action, Source, SourceError, TableInfo
from querion.types import Table

_FRESH = 30.0            # seconds in which the same read isn't sent twice
_MAP_AGE = 900.0         # seconds before the list of tables is read again


@dataclass
class _Shelf:
    source: Source
    tables: list[TableInfo] = field(default_factory=list)
    read_at: float = 0.0
    fault: str = ""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class Library:
    def __init__(self, config: Config, sources: list[Source] | None = None) -> None:
        self.config = config
        made = sources if sources is not None else [make(s.name, s.kind, s.settings) for s in config.sources]
        self.shelves = {s.name: _Shelf(s) for s in made}
        self._recent: dict[tuple[str, str], tuple[float, Table]] = {}

    async def open(self) -> None:
        """Connect to everything at once. A source that is down is noted and tried again later."""
        await asyncio.gather(*(self._ready(s) for s in self.shelves.values()))

    async def close(self) -> None:
        await asyncio.gather(*(s.source.close() for s in self.shelves.values()), return_exceptions=True)

    async def idle_rules(self) -> list[str]:
        """Rules of roles that match nothing in the sources that can be reached now."""
        if not self.shelves or not any(r.tables or r.hide or r.sources for r in self.config.roles.values()):
            return []
        await self.open()
        found = {n: s for n, s in self.shelves.items() if not s.fault}
        return idle_rules(self.config, {n: s.tables for n, s in found.items()}, {n: [a.name for a in s.source.actions()] for n, s in found.items()})

    async def _ready(self, shelf: _Shelf) -> _Shelf:
        if shelf.read_at and time.monotonic() - shelf.read_at < (_MAP_AGE if not shelf.fault else 20):
            return shelf
        async with shelf.lock:
            if shelf.read_at and time.monotonic() - shelf.read_at < (_MAP_AGE if not shelf.fault else 20):
                return shelf
            try:
                async with asyncio.timeout(60):
                    if not shelf.read_at or shelf.fault:
                        await shelf.source.open()
                    shelf.tables = await shelf.source.tables()
                shelf.fault = ""
            except TimeoutError:
                shelf.fault = "it didn't answer within a minute"
            except Exception as exc:                    # one broken source must not stop the others
                shelf.fault = str(exc)[:300] if isinstance(exc, SourceError) else type(exc).__name__
            shelf.read_at = time.monotonic()
        return shelf

    async def _find(self, access: Access, name: str) -> _Shelf:
        shelf = self.shelves.get(name)
        if shelf is None or not access.source(name):
            offered = [n for n in self.shelves if access.source(n)]
            raise Refused(f"There is no source called {name}. There is: {', '.join(offered) or 'none'}.")
        await self._ready(shelf)
        if shelf.fault:
            raise SourceError(f"{name} can't be reached: {shelf.fault}")
        return shelf

    async def tables(self, access: Access, name: str) -> list[TableInfo]:
        return access.tables(name, (await self._find(access, name)).tables)

    def names(self, access: Access) -> list[str]:
        return [n for n in self.shelves if access.source(n)]

    def fault(self, name: str) -> str:
        return self.shelves[name].fault

    async def read(self, access: Access, name: str, sql: str, *, limit: int | None = None) -> Table:
        """Run one checked query. The guard sees only what this person may see."""
        shelf = await self._find(access, name)
        source = shelf.source
        if not source.dialect:
            raise Refused(f"{name} doesn't take SQL. Use fetch with one of its reads.")
        checked = check(sql, source.dialect, access.known(name, shelf.tables, source.stored), taken=[t.name for t in shelf.tables],
                        functions=source.settings.get("functions") or ())
        if not checked.tables:
            raise Refused("The query reads no table. Every figure has to come from data.")
        limit = min(limit or self.config.limits.rows, self.config.limits.rows)
        key = (name, f"{limit}:{checked.sql}")
        kept = self._recent.get(key)
        if kept and time.monotonic() - kept[0] < _FRESH:
            return _copy(kept[1])
        began = time.perf_counter()
        try:
            table = await self._timed(name, source.query(checked.sql, limit=limit, timeout=self.config.limits.query_seconds))
        except SourceError as exc:
            raise _discreet(exc, sql, access, name, shelf.tables) from None
        table.source, table.query, table.seconds = name, checked.sql, time.perf_counter() - began
        self._keep(key, table)
        return _copy(table)

    def actions(self, access: Access) -> dict[str, list[Action]]:
        return {n: s.source.actions() for n, s in self.shelves.items() if access.source(n) and s.source.actions()}

    async def fetch(self, access: Access, name: str, action: str, arguments: dict[str, Any], *, limit: int | None = None) -> Table:
        shelf = await self._find(access, name)
        if not access.table(name, action):
            raise Refused(f"This person may not read {action} from {name}.")
        if action not in {a.name for a in shelf.source.actions()}:
            raise Refused(f"{name} has no read called {action}. It has: {', '.join(a.name for a in shelf.source.actions()) or 'none'}.")
        limit = min(limit or self.config.limits.rows, self.config.limits.rows)
        began = time.perf_counter()
        table = await self._timed(
            name, shelf.source.fetch(action, arguments, limit=limit, timeout=self.config.limits.query_seconds))
        table = access.without(name, action, table)
        table.source, table.seconds = name, time.perf_counter() - began
        table.query = table.query or f"{action} {arguments}"
        return table

    async def _timed(self, name: str, work: Any) -> Table:
        seconds = self.config.limits.query_seconds
        try:
            async with asyncio.timeout(seconds + 5):        # the source has its own limit; this is the backstop
                return await work
        except TimeoutError as exc:
            raise SourceError(f"{name} took longer than {seconds:.0f} seconds. Read a shorter period or fewer rows.") from exc

    def _keep(self, key: tuple[str, str], table: Table) -> None:
        now = time.monotonic()
        self._recent = {k: v for k, v in self._recent.items() if now - v[0] < _FRESH}
        if len(self._recent) < 200:
            self._recent[key] = (now, table)


def _copy(table: Table) -> Table:
    return Table(list(table.columns), table.rows, list(table.kinds), table.truncated, table.source, table.query, table.seconds)


def _discreet(exc: SourceError, sql: str, access: Access, name: str, tables: list[TableInfo]) -> SourceError:
    """A database likes to help with a name that is close. A name that this person may not know stays out of it."""
    said, asked = str(exc).lower(), sql.lower()
    for table in tables:
        words = access.hidden(name, table) if access.open(name, table) else [plain(table.name).rsplit(".", 1)[-1]]
        for word in words:
            if word.lower() not in asked and re.search(rf"(?<!\w){re.escape(word.lower())}(?!\w)", said):
                return SourceError(f"{name} couldn't run this. Check the names of the columns against the list of tables.")
    return exc
