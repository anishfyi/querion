"""What all SQL sources share: opening once, one way of timing and failing, and reading the schema."""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from abc import abstractmethod
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from querion.sources._common import make_table, mask, plain, short
from querion.sources._errors import Discreet, fault, for_owner, one_line
from querion.sources.base import Check, ColumnInfo, Link, Source, SourceError, TableInfo
from querion.types import Table

Rows = Sequence[Sequence[Any]]

GRACE = 3.0             # the engine's own time limit should end a query before ours does
SMALL = 200_000         # rows below which the newest date is read from a whole table
NEWEST_BUDGET = 6.0     # seconds for all newest dates together
LOCK_WAIT = 5           # seconds that a query waits for another program's lock
HELD = "Another program is changing this data and holds it. Try again in a moment."
_DATE = re.compile(r"date|time", re.I)
_BEST_DATE = (
    "created_at",
    "created",
    "order_date",
    "ordered_at",
    "date",
    "event_time",
    "occurred_at",
    "placed_at",
    "timestamp",
    "ts",
    "day",
)
# Words that every engine here wants in quotes when they name a table.
RESERVED = frozenset(
    """all and as asc between by case cast check column create cross current_date default delete desc distinct drop else end
except exists false from full group having in index inner insert intersect into is join key left like limit not null offset on or order
outer primary references right select set table then to true union unique update user using values view when where window with""".split()
)


class SqlSource(Source):
    proof: str = ""                     # one honest line: how this source was tested
    read_only_login: str = ""           # SQL that makes a login which can only read, for `querion check` and the docs

    def __init__(self, name: str, settings: dict[str, Any]) -> None:
        super().__init__(name, settings)
        self._said = Discreet(name, settings)
        self.secrets = self._said.secrets
        self.schemas = [str(s) for s in _listed(settings.get("schemas") or settings.get("schema"))]
        self.connections = max(1, int(settings.get("connections") or 4))
        self._opening = asyncio.Lock()
        self._opened = False

    # What an engine fills in.
    async def _open(self) -> None: ...
    async def _close(self) -> None: ...

    @abstractmethod
    async def _read(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        """Run one read in a session that can't write, and bring back at most `most` rows."""

    @abstractmethod
    async def _facts(self) -> tuple[str, bool | None, str]:
        """The engine and its version, whether the login can write, and what exactly it can write."""

    def _guard(self, sql: str) -> None:
        """The second lock, for engines without a read-only session."""

    def _explain(self, exc: Exception) -> str:
        """What went wrong. Of the engine's own words only one line is kept, by whoever calls this."""
        return str(exc) or type(exc).__name__

    def _failed(self, exc: Exception, before: str = "") -> SourceError:
        """Querion's own errors are passed on as they are. All else is somebody else's words."""
        if isinstance(exc, SourceError):
            return self._said(exc)
        text = self._explain(exc)
        return self._said(fault(f"{before}{one_line(text)}", f"In full: {text}" if one_line(text) != text else ""))

    # What the rest of Querion calls.
    async def open(self) -> None:
        async with self._opening:
            if self._opened:
                return
            try:
                async with asyncio.timeout(30):
                    await self._open()
            except TimeoutError:
                raise SourceError(
                    f"{self.name} didn't answer within 30 seconds. Check the address and that this computer may reach it."
                ) from None
            except Exception as exc:
                raise self._failed(exc, f"{self.name} can't be opened: ") from None
            self._opened = True

    async def close(self) -> None:
        async with self._opening:
            if self._opened:
                self._opened = False
                await self._close()

    async def query(self, sql: str, *, limit: int, timeout: float) -> Table:
        sql = sql.strip().rstrip(";").rstrip()
        if not sql:
            raise SourceError("The query is empty.")
        self._guard(sql)
        await self.open()
        start = time.perf_counter()
        names, rows = await self._run(sql, limit + 1, timeout)
        return make_table(names, rows, limit, source=self.name, query=sql, seconds=time.perf_counter() - start)

    async def check(self) -> Check:
        try:
            await self.open()
            async with asyncio.timeout(30):
                about, can_write, writes = await self._facts()
        except TimeoutError:
            return Check(False, f"{self.name} took longer than 30 seconds to answer.")
        except Exception as exc:
            return Check(False, for_owner(self._failed(exc)))
        if can_write:
            about += f" This login can also change data: {writes}. Give Querion a login that can only read."
        return Check(True, short(mask(about, self.secrets)), can_write)

    async def _run(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        try:
            async with asyncio.timeout(seconds + GRACE):
                return await self._read(sql, most, seconds)
        except TimeoutError:
            raise too_slow(seconds) from None
        except Exception as exc:
            raise self._failed(exc) from None

    async def _all(self, sql: str, seconds: float = 30.0) -> Rows:
        """For Querion's own questions about the schema."""
        return (await self._run(sql, 1_000_000, seconds))[1]

    async def _add_newest(self, tables: list[TableInfo], cheap: dict[str, str], quote: Any) -> None:
        """Fill in `newest` where it costs little: from an index (`cheap` names the column) or from a small table."""
        wanted = []
        for table in tables:
            column = cheap.get(table.name) or (date_column(table) if table.rows is not None and table.rows <= SMALL else "")
            if column:
                wanted.append((table, column))
        gate = asyncio.Semaphore(self.connections)

        async def one(table: TableInfo, column: str) -> None:
            async with gate:
                try:
                    _, rows = await self._read(f"SELECT MAX({quote(column)}) FROM {table.name}", 1, NEWEST_BUDGET)
                    if rows and rows[0][0] is not None:
                        table.newest = str(plain(rows[0][0]))
                except Exception:  # noqa: S110  a table without a newest date is still useful
                    pass

        tasks = [asyncio.ensure_future(one(t, c)) for t, c in wanted[:300]]
        if tasks:
            _, late = await asyncio.wait(tasks, timeout=NEWEST_BUDGET)
            for task in late:
                task.cancel()
            await asyncio.gather(*late, return_exceptions=True)


class Catalog:
    """Collects tables, columns, keys and links in whatever order an engine gives them."""

    def __init__(self) -> None:
        self._tables: dict[Any, TableInfo] = {}

    def table(self, key: Any, name: str, *, rows: Any = None, about: Any = "") -> None:
        known = rows is not None and int(rows) >= 0
        self._tables[key] = TableInfo(name, [], rows=int(rows) if known else None, about=(about or "").strip())

    def column(self, key: Any, name: str, type: str, *, nullable: Any = True, about: Any = "", samples: Any = None) -> None:
        if key in self._tables:
            self._tables[key].columns.append(ColumnInfo(name, type, bool(nullable), (about or "").strip(), list(samples or [])))

    def key(self, key: Any, columns: Sequence[str]) -> None:
        if key in self._tables:
            self._tables[key].keys = list(columns)

    def link(self, key: Any, columns: Sequence[str], to_key: Any, to: Sequence[str]) -> None:
        if key in self._tables and to_key in self._tables:
            self._tables[key].links.append(Link(list(columns), self._tables[to_key].name, list(to)))

    def name(self, key: Any) -> str:
        return self._tables[key].name if key in self._tables else ""

    def get(self, key: Any) -> TableInfo:
        return self._tables[key]

    def done(self) -> list[TableInfo]:
        return [t for t in self._tables.values() if t.columns]


async def followed(handle: str, look: Callable[[str], Awaitable[Any]], stop: Callable[[str], Awaitable[Any]], seconds: float) -> Any:
    """Wait for a statement that runs on a far server. `look` gives nothing while it runs. When nobody waits any more, it is stopped
    there."""
    ends = time.monotonic() + seconds
    pause = 0.05
    try:
        while time.monotonic() < ends:
            found = await look(handle)
            if found is not None:
                return found
            await asyncio.sleep(pause)
            pause = min(1.0, pause * 1.6)
    except asyncio.CancelledError:
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await asyncio.shield(asyncio.wait_for(stop(handle), 5))
        raise
    with contextlib.suppress(Exception):
        await asyncio.wait_for(stop(handle), 5)
    raise too_slow(seconds)


def too_slow(seconds: float) -> SourceError:
    return SourceError(f"The query took longer than {seconds:g} seconds, so Querion stopped it. Ask for a shorter period or fewer groups.")


def date_column(table: TableInfo) -> str:
    """The column that most likely says when a row happened."""
    dated = {
        c.name.lower(): c.name
        for c in table.columns
        if _DATE.search(c.type) and not c.type.lower().startswith(("time without", "time(", "interval"))
    }
    dated = {k: v for k, v in dated.items() if table_type(table, v) != "time"}
    return next((dated[b] for b in _BEST_DATE if b in dated), next(iter(dated.values()), ""))


def table_type(table: TableInfo, column: str) -> str:
    return next((c.type.lower() for c in table.columns if c.name == column), "")


def quoter(open: str, close: str, plain_name: str = r"[a-z_][a-z0-9_]*") -> Any:
    """Quote a name only when it needs it, so that names look the way people write them."""
    bare = re.compile(plain_name)

    def quote(name: str) -> str:
        if bare.fullmatch(name) and name.lower() not in RESERVED:
            return name
        return open + name.replace(close, close * 2) + close
    return quote


def _listed(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else [value] if value else []


def text_list(values: Sequence[str]) -> str:
    """Values for an IN list of Querion's own schema questions."""
    return ", ".join("'" + str(v).replace("'", "''") + "'" for v in values)


def address(settings: dict[str, Any], *, port: int, schemes: Sequence[str]) -> dict[str, Any]:
    """Host, port, user, password and database, from `url` or from settings of their own."""
    from urllib.parse import parse_qsl, unquote, urlsplit

    out: dict[str, Any] = {
        "host": settings.get("host") or "localhost",
        "port": int(settings.get("port") or port),
        "user": settings.get("user") or "",
        "password": str(settings.get("password") or ""),
        "database": settings.get("database") or "",
        "options": {},
    }
    if url := settings.get("url"):
        parts = urlsplit(str(url))
        if parts.scheme.split("+")[0] not in schemes or not parts.hostname:
            raise SourceError(f"The url should look like {schemes[0]}://user:password@host:{port}/database.")
        out |= {"host": parts.hostname, "port": parts.port or port, "options": dict(parse_qsl(parts.query))}
        out |= {
            k: unquote(v) for k, v in (("user", parts.username), ("password", parts.password), ("database", parts.path.strip("/"))) if v
        }
    return out
