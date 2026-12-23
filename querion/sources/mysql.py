"""MySQL and MariaDB.

The session itself is made read-only before every query. `START TRANSACTION READ ONLY` would not
be enough: DROP and TRUNCATE end that transaction and then run. The connection takes one statement
at a time. A read-only session still lets SELECT write a file on the server and lets an administrator
change global settings, so a statement must also start as a read and may not use INTO OUTFILE.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

import pymysql
import pymysql.cursors
from pymysql.constants import CR, ER

from querion.sources._common import Quoting, gather, only_reads
from querion.sources._pool import Sessions
from querion.sources._sql import HELD, LOCK_WAIT, Catalog, Rows, SqlSource, address, quoter, text_list
from querion.sources.base import SourceError, TableInfo

QUOTING = Quoting(escapes="'\"", comments=("#",), spaced_dashes=True)
STARTS = ("select", "with", "show", "describe", "desc", "explain", "table", "values")
HOLDS = ("forupdate", "forshare", "lockinsharemode")          # a read that keeps writers waiting
SYSTEM = ("mysql", "information_schema", "performance_schema", "sys")
LOST = {CR.CR_SERVER_GONE_ERROR, CR.CR_SERVER_LOST, CR.CR_SERVER_LOST_EXTENDED, 4031}      # 4031: closed after being idle
TOO_LONG = {ER.QUERY_INTERRUPTED, 1969, 3024}
WRITES = ("ALL PRIVILEGES", "INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "FILE", "SUPER", "TRIGGER", "INDEX", "GRANT OPTION")
quote = quoter("`", "`", r"[A-Za-z_][A-Za-z0-9_]*")


class MySQL(SqlSource):
    kind = "mysql"
    dialect = "mysql"
    proof = "Tested against MySQL 8.4 in Docker"
    product = "MySQL"
    read_only_login = """CREATE USER 'querion'@'%' IDENTIFIED BY 'choose-one';
GRANT SELECT, SHOW VIEW ON shop.* TO 'querion'@'%';"""

    async def _open(self) -> None:
        self.at = address(self.settings, port=3306, schemes=("mysql", "mariadb"))
        self.pool = Sessions(
            self._connect, size=self.connections, stop=self._stop, close=lambda c: c.close(), lost=_lost, spent=lambda c: not c.open
        )
        await self.pool.warm()

    async def _close(self) -> None:
        await self.pool.close()

    def _connect(self) -> pymysql.connections.Connection:
        at, options = self.at, self.at["options"]
        ssl = self.settings.get("ssl", options.get("ssl-mode") or options.get("ssl"))
        extra: dict[str, Any] = {}
        if isinstance(ssl, str) and ssl.lower().endswith((".pem", ".crt", ".cer")):
            extra = {"ssl_ca": ssl, "ssl_verify_cert": True, "ssl_verify_identity": True}
        elif str(ssl).lower() in ("true", "required", "require", "1"):
            extra = {"ssl": {"check_hostname": False}}
        elif str(ssl).lower() in ("verify", "verify_identity", "verify_ca"):
            extra = {"ssl_verify_cert": True, "ssl_verify_identity": True}
        elif str(ssl).lower() in ("false", "disabled", "0"):
            extra = {"ssl_disabled": True}
        conn = pymysql.connect(
            host=at["host"], port=at["port"], user=at["user"], password=at["password"], database=at["database"] or None, charset="utf8mb4",
            connect_timeout=10, autocommit=True, local_infile=False, program_name="querion", cursorclass=pymysql.cursors.SSCursor, **extra)
        return conn

    def _stop(self, conn: pymysql.connections.Connection) -> None:
        """The query runs on in the server when a client goes away, so it is ended from a second connection."""
        helper = self._connect()
        try:
            with helper.cursor() as cursor:
                cursor.execute(f"KILL QUERY {int(conn.thread_id())}")
        finally:
            helper.close()

    @staticmethod
    def _session(maria: bool, most: int, seconds: float) -> str:
        """Set afresh each time, as a query could have changed it. The mode decides how quotes are read, so it has to match QUOTING."""
        read_only, time = ("tx_read_only", f"max_statement_time = {seconds:.3f}") if maria else (
            "transaction_read_only", f"max_execution_time = {int(seconds * 1000)}")
        wait = max(1, int(min(seconds, LOCK_WAIT)))
        return (f"SET SESSION autocommit = 1, {read_only} = 1, sql_select_limit = {most}, {time}, lock_wait_timeout = {wait}, "
                f"innodb_lock_wait_timeout = {wait}, "
                "sql_mode = REPLACE(REPLACE(@@sql_mode, 'NO_BACKSLASH_ESCAPES', ''), 'ANSI_QUOTES', '')")

    def _guard(self, sql: str) -> None:
        only_reads(sql, QUOTING, starts=STARTS, never=("outfile", "dumpfile", "get_lock"), signs=("/*!", *HOLDS))

    async def _read(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        def work(conn: pymysql.connections.Connection) -> tuple[Sequence[str], Rows]:
            cursor = conn.cursor()
            cursor.execute(self._session("mariadb" in conn.get_server_info().lower(), most, seconds))
            cursor.execute(sql)
            if not cursor.description:
                raise SourceError("Only reading is allowed here, and this statement returns no rows.")
            names, rows = [c[0] for c in cursor.description], gather(cursor.fetchmany, most)
            if len(rows) == most and cursor.fetchone() is not None:         # a LIMIT above ours: hang up instead of reading the rest
                _hang_up(conn, cursor)
            return names, rows
        return await self.pool.run(work)

    def _explain(self, exc: Exception) -> str:
        if isinstance(exc, pymysql.MySQLError) and exc.args:
            if exc.args[0] in TOO_LONG:
                return "The query took too long, so the database stopped it. Ask for a shorter period or fewer groups."
            return HELD if exc.args[0] == ER.LOCK_WAIT_TIMEOUT else str(exc.args[-1])
        return super()._explain(exc)

    async def _facts(self) -> tuple[str, bool | None, str]:
        (version, user), = await self._all("SELECT VERSION(), CURRENT_USER()")
        grants = [str(row[0]) for row in await self._all("SHOW GRANTS")]
        count = len(await self._all(f"SELECT 1 FROM information_schema.tables WHERE {self._where('table_schema')}"))
        found = []
        for grant in grants:
            what, _, where = grant.partition(" ON ")
            if where and not where.startswith(("`information_schema`", "`performance_schema`")):
                powers = {p.strip().split("(")[0].strip() for p in what.removeprefix("GRANT ").upper().split(",")}
                if "GRANT OPTION" in where.upper():
                    powers.add("GRANT OPTION")
                hits = [p for p in WRITES if p in powers or p == "CREATE" and any(x.startswith("CREATE") for x in powers)]
                if hits:
                    found.append(f"{', '.join(hits[:3])} on {where.split(' TO ')[0].replace('`', '')}")
        about = f"{self.product} {str(version).split('-')[0]}, {count} {'table' if count == 1 else 'tables'}, signed in as {user}."
        return about, bool(found), " and ".join(found[:3])

    def _where(self, column: str) -> str:
        wanted = self.schemas or ([self.at["database"]] if self.at["database"] else [])
        return f"{column} IN ({text_list(wanted)})" if wanted else f"{column} NOT IN ({text_list(SYSTEM)})"

    async def tables(self) -> list[TableInfo]:
        await self.open()
        found, columns, keys, indexes = await asyncio.gather(
            self._all(
                f"SELECT table_schema, table_name, table_type, table_rows, table_comment FROM information_schema.tables "
                f"WHERE {self._where('table_schema')} ORDER BY 1, 2"
            ),
            self._all(
                f"SELECT table_schema, table_name, column_name, column_type, is_nullable, column_comment FROM information_schema.columns "
                f"WHERE {self._where('table_schema')} ORDER BY table_schema, table_name, ordinal_position"
            ),
            self._all(
                f"SELECT table_schema, table_name, constraint_name, column_name, referenced_table_schema, referenced_table_name, "
                f"referenced_column_name "
                f"FROM information_schema.key_column_usage WHERE {self._where('table_schema')} "
                f"AND (constraint_name = 'PRIMARY' OR referenced_table_name IS NOT NULL) ORDER BY 1, 2, 3, ordinal_position"
            ),
            self._all(
                f"SELECT s.table_schema, s.table_name, s.column_name FROM information_schema.statistics s JOIN "
                f"information_schema.columns c "
                f"ON c.table_schema = s.table_schema AND c.table_name = s.table_name AND c.column_name = s.column_name "
                f"WHERE s.seq_in_index = 1 AND s.index_type = 'BTREE' AND c.data_type IN ('date', 'datetime', 'timestamp') AND "
                f"{self._where('s.table_schema')}"
            ),
        )
        catalog = Catalog()
        for schema, name, type_, rows, about in found:
            view = type_ != "BASE TABLE"
            here = quote(name) if schema == self.at["database"] else f"{quote(schema)}.{quote(name)}"
            catalog.table((schema, name), here, rows=None if view else rows, about="" if view and about == "VIEW" else about)
        for schema, table, name, type_, nullable, about in columns:
            catalog.column((schema, table), name, _text(type_), nullable=nullable == "YES", about=about)
        groups: dict[tuple[Any, ...], list[tuple[str, str]]] = {}
        for schema, table, constraint, column, to_schema, to_table, to_column in keys:
            groups.setdefault((schema, table, constraint, to_schema, to_table), []).append((column, to_column))
        for (schema, table, _, to_schema, to_table), pairs in groups.items():
            if to_table:
                catalog.link((schema, table), [p[0] for p in pairs], (to_schema, to_table), [p[1] for p in pairs])
            else:
                catalog.key((schema, table), [p[0] for p in pairs])
        tables = catalog.done()
        await self._add_newest(tables, {catalog.name((s, t)): c for s, t, c in reversed(indexes)}, quote)
        return tables


class MariaDB(MySQL):
    kind = "mariadb"
    proof = "Tested against MariaDB 11.8 in Docker"
    product = "MariaDB"


def _hang_up(conn: pymysql.connections.Connection, cursor: pymysql.cursors.SSCursor) -> None:
    """Close at once. PyMySQL would otherwise first read every row that is left."""
    if conn._result:
        conn._result.unbuffered_active = False
        conn._result.connection = None
    conn._result = cursor._result = None
    conn._force_close()


def _lost(exc: Exception) -> bool:
    if isinstance(exc, pymysql.InterfaceError):
        return True
    return isinstance(exc, pymysql.MySQLError) and bool(exc.args) and exc.args[0] in LOST


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


