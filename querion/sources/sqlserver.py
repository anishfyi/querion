"""Microsoft SQL Server and Azure SQL.

SQL Server has no read-only session, so the login is what protects the data here. Around it stand
two weaker walls: a statement may use none of the words that change something (all of them are
reserved in T-SQL, so no table or column can be called that without brackets), and it runs in a
transaction that is always rolled back.
"""

from __future__ import annotations

import asyncio
import os
import re
import selectors
import threading
import time
from collections.abc import Sequence
from typing import Any

import pymssql

from querion.sources._common import Quoting, gather, only_reads
from querion.sources._pool import Sessions
from querion.sources._sql import HELD, LOCK_WAIT, Catalog, Rows, SqlSource, address, quoter, text_list
from querion.sources.base import SourceError, TableInfo

QUOTING = Quoting(brackets=True, nested=True)
NEVER = frozenset(
    """insert update delete into create alter drop truncate exec execute grant revoke deny commit rollback save backup restore
shutdown kill dbcc reconfigure use set declare waitfor openrowset openquery opendatasource openxml bulk writetext updatetext readtext
checkpoint begin
updlock xlock tablock tablockx paglock rowlock holdlock serializable repeatableread readcommittedlock""".split()
)
TOO_LONG = "The query took too long, so Querion stopped it. Ask for a shorter period or fewer groups."
quote = quoter("[", "]", r"[A-Za-z_][A-Za-z0-9_]*")


class SQLServer(SqlSource):
    kind = "sqlserver"
    dialect = "tsql"
    proof = "Tested against SQL Server 2022 in Docker"
    read_only_login = """CREATE LOGIN querion WITH PASSWORD = 'choose-one';
CREATE USER querion FOR LOGIN querion;
ALTER ROLE db_datareader ADD MEMBER querion;
GRANT VIEW DEFINITION TO querion;"""

    async def _open(self) -> None:
        self.at = address(self.settings, port=1433, schemes=("sqlserver", "mssql"))
        self.pool = Sessions(self._connect, size=self.connections, stop=_Session.stop, close=_Session.close, lost=_lost)
        await self.pool.warm()

    async def _close(self) -> None:
        await self.pool.close()

    def _connect(self) -> _Session:
        at = self.at
        encrypt = self.settings.get("ssl", at["options"].get("encrypt"))
        mode = "require" if str(encrypt).lower() in ("true", "require", "yes", "1") else "request"
        session = _Session(pymssql.connect(
            server=at["host"], port=str(at["port"]), user=at["user"], password=at["password"], database=at["database"] or "master",
            login_timeout=10, appname="querion", autocommit=True, read_only=True, encryption=mode, tds_version="7.4", charset="UTF-8"))
        try:
            session.choose()
        except BaseException:
            session.close()
            raise
        return session

    def _guard(self, sql: str) -> None:
        only_reads(sql, QUOTING, starts=("select", "with"), never=NEVER, signs=("nextvaluefor",))

    async def _read(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        return await self.pool.run(lambda session: session.read(sql, most, seconds))

    def _explain(self, exc: Exception) -> str:
        if isinstance(exc, _Stopped):
            return TOO_LONG
        if isinstance(exc, pymssql.Error):
            said = exc.args[-1] if exc.args else str(exc)
            said = said[-1] if isinstance(said, tuple) else said
            said = said.decode("utf-8", "replace") if isinstance(said, bytes) else str(said)
            said = re.split(r"DB-Lib error message", said)[0].strip() or said.split(":\n", 1)[-1].strip()
            if "Lock request time out" in said:
                return HELD
            return TOO_LONG if "timed out" in said and "connect" not in said.lower() else said
        return super()._explain(exc)

    async def _facts(self) -> tuple[str, bool | None, str]:
        rows = await self._all("""SELECT CAST(SERVERPROPERTY('ProductVersion') AS varchar(40)), SUSER_SNAME(), IS_SRVROLEMEMBER('sysadmin'),
            (SELECT COUNT(*) FROM sys.objects WHERE type IN ('U', 'V') AND is_ms_shipped = 0),
            (SELECT COUNT(*) FROM sys.tables t WHERE HAS_PERMS_BY_NAME(QUOTENAME(SCHEMA_NAME(t.schema_id)) + '.' + QUOTENAME(t.name),
            'OBJECT', 'INSERT') = 1
                OR HAS_PERMS_BY_NAME(QUOTENAME(SCHEMA_NAME(t.schema_id)) + '.' + QUOTENAME(t.name), 'OBJECT', 'UPDATE') = 1
                OR HAS_PERMS_BY_NAME(QUOTENAME(SCHEMA_NAME(t.schema_id)) + '.' + QUOTENAME(t.name), 'OBJECT', 'DELETE') = 1),
            HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'CREATE TABLE'), HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'EXECUTE'),
            CAST(DATABASEPROPERTYEX(DB_NAME(), 'Updateability') AS varchar(20))""")
        version, user, boss, count, changes, creates, runs, state = rows[0]
        about = f"SQL Server {version}, {count} {'table' if count == 1 else 'tables'}, signed in as {user}."
        if boss:
            return about, True, "it is a sysadmin"
        if state == "READ_ONLY":
            return about + " The database is read-only.", False, ""
        writes = [f"it can change {changes} {'table' if changes == 1 else 'tables'}"] if changes else []
        writes += ["it can create tables"] if creates else []
        writes += ["it can run stored procedures"] if runs else []
        return about, bool(writes), " and ".join(writes)

    async def tables(self) -> list[TableInfo]:
        await self.open()
        only = "o.type IN ('U', 'V') AND o.is_ms_shipped = 0"
        only += f" AND SCHEMA_NAME(o.schema_id) IN ({text_list(self.schemas)})" if self.schemas else ""
        note = "(SELECT CAST(p.value AS nvarchar(1000)) FROM sys.extended_properties p WHERE p.class = 1 AND p.name = 'MS_Description'"
        found, columns, keys, links, indexes = await asyncio.gather(
            self._all(f"""SELECT o.object_id, SCHEMA_NAME(o.schema_id), o.name, SCHEMA_NAME(), {note} AND p.major_id = o.object_id
                AND p.minor_id = 0),
                (SELECT SUM(p.rows) FROM sys.partitions p WHERE p.object_id = o.object_id AND p.index_id IN (0, 1))
                FROM sys.objects o WHERE {only} ORDER BY 2, 3"""),
            self._all(f"""SELECT c.object_id, c.name, t.name, c.max_length, c.precision, c.scale, c.is_nullable,
                {note} AND p.major_id = c.object_id AND p.minor_id = c.column_id)
                FROM sys.columns c JOIN sys.objects o ON o.object_id = c.object_id JOIN sys.types t ON t.user_type_id = c.user_type_id
                WHERE {only} ORDER BY c.object_id, c.column_id"""),
            self._all(f"""SELECT i.object_id, c.name FROM sys.indexes i JOIN sys.objects o ON o.object_id = i.object_id
                JOIN sys.index_columns x ON x.object_id = i.object_id AND x.index_id = i.index_id AND x.key_ordinal > 0
                JOIN sys.columns c ON c.object_id = x.object_id AND c.column_id = x.column_id
                WHERE i.is_primary_key = 1 AND {only} ORDER BY i.object_id, x.key_ordinal"""),
            self._all(f"""SELECT f.constraint_object_id, f.parent_object_id, a.name, f.referenced_object_id, b.name
                FROM sys.foreign_key_columns f JOIN sys.objects o ON o.object_id = f.parent_object_id
                JOIN sys.columns a ON a.object_id = f.parent_object_id AND a.column_id = f.parent_column_id
                JOIN sys.columns b ON b.object_id = f.referenced_object_id AND b.column_id = f.referenced_column_id
                WHERE {only} ORDER BY f.constraint_object_id, f.constraint_column_id"""),
            self._all(f"""SELECT x.object_id, c.name FROM sys.index_columns x JOIN sys.objects o ON o.object_id = x.object_id
                JOIN sys.indexes i ON i.object_id = x.object_id AND i.index_id = x.index_id AND i.has_filter = 0 AND i.is_disabled = 0
                JOIN sys.columns c ON c.object_id = x.object_id AND c.column_id = x.column_id JOIN sys.types t ON t.user_type_id =
                c.user_type_id
                WHERE x.key_ordinal = 1 AND t.name IN ('date', 'datetime', 'datetime2', 'smalldatetime', 'datetimeoffset') AND {only}"""),
        )
        catalog = Catalog()
        for number, schema, name, own, about, rows in found:
            catalog.table(number, quote(name) if schema == own else f"{quote(schema)}.{quote(name)}", rows=rows, about=about)
        for number, name, type_, length, precision, scale, nullable, about in columns:
            catalog.column(number, name, _type(type_, length, precision, scale), nullable=nullable, about=about)
        primary: dict[Any, list[str]] = {}
        for number, column in keys:
            primary.setdefault(number, []).append(column)
        for number, names in primary.items():
            catalog.key(number, names)
        groups: dict[Any, list[Any]] = {}
        for constraint, number, column, other, to in links:
            groups.setdefault((constraint, number, other), []).append((column, to))
        for (_, number, other), pairs in groups.items():
            catalog.link(number, [p[0] for p in pairs], other, [p[1] for p in pairs])
        tables = catalog.done()
        await self._add_newest(tables, {catalog.name(n): c for n, c in reversed(indexes)}, quote)
        return tables


class _Stopped(Exception):
    pass


class _Session:
    """One connection that can be told to stop. pymssql calls `_wait` before it blocks, and there the thread waits for either the
    server or the word."""

    here = threading.local()

    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.ear, self.mouth = os.pipe()
        self.ends = 0.0
        self.level = "READ COMMITTED"

    def choose(self) -> None:
        """Where the database keeps old versions of its rows, reading neither waits for a writer nor holds one up."""
        self.ends = time.monotonic() + 10
        _Session.here.now = self
        try:
            cursor = self.conn.cursor()
            cursor.execute("SELECT snapshot_isolation_state FROM sys.databases WHERE database_id = DB_ID()")
            state = cursor.fetchone()
            self.level = "SNAPSHOT" if state and state[0] == 1 else self.level
        finally:
            _Session.here.now = None

    def read(self, sql: str, most: int, seconds: float) -> tuple[list[str], Rows]:
        self.ends = time.monotonic() + seconds
        self.conn._conn.query_timeout = int(seconds) + 2                    # for a server that goes quiet between rows
        _Session.here.now = self
        cursor = self.conn.cursor()
        try:
            cursor.execute(
                f"SET ROWCOUNT {most}; SET LOCK_TIMEOUT {int(min(seconds, LOCK_WAIT) * 1000)}; SET XACT_ABORT ON; "
                f"SET IMPLICIT_TRANSACTIONS OFF; SET TRANSACTION ISOLATION LEVEL {self.level}; BEGIN TRANSACTION"
            )
            try:
                cursor.execute(sql)
                if not cursor.description:
                    raise SourceError("Only reading is allowed here, and this statement returns no rows.")
                names, rows = [d[0] for d in cursor.description], gather(cursor.fetchmany, most)
            except _Stopped:
                self.conn._conn.cancel()
                raise
            finally:
                self.ends = time.monotonic() + 5
                cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK")
            return names, rows
        finally:
            _Session.here.now = None

    def stop(self) -> None:
        os.write(self.mouth, b"x")

    def close(self) -> None:
        try:
            self.conn.close()
        finally:
            os.close(self.ear)
            os.close(self.mouth)


def _wait(number: int) -> None:
    session = getattr(_Session.here, "now", None)
    if session is None:
        return
    with selectors.DefaultSelector() as either:
        either.register(number, selectors.EVENT_READ, "server")
        either.register(session.ear, selectors.EVENT_READ, "stop")
        ready = {key.data for key, _ in either.select(max(0.0, session.ends - time.monotonic()))}
        if "server" not in ready:
            if "stop" in ready:
                os.read(session.ear, 1)
            raise _Stopped


pymssql.set_wait_callback(_wait)


def _lost(exc: Exception) -> bool:
    if isinstance(exc, pymssql.InterfaceError):
        return True
    text = str(exc).lower()
    return isinstance(exc, pymssql.OperationalError) and any(
        w in text
        for w in (
            "connection is dead",
            "not connected",
            "write to the server failed",
            "read from the server failed",
            "unexpected eof",
            "connection reset",
        )
    )


def _type(name: str, length: int, precision: int, scale: int) -> str:
    if name in ("decimal", "numeric"):
        return f"{name}({precision},{scale})"
    if name in ("varchar", "char", "varbinary", "binary", "nvarchar", "nchar"):
        size = "max" if length < 0 else length // 2 if name.startswith("n") else length
        return f"{name}({size})"
    return name
