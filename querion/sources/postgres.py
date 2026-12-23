"""Postgres, and Redshift, which speaks an older dialect of it.

Every query runs in a READ ONLY transaction that is always rolled back. It goes over the
extended protocol, which takes one statement only, and a statement that returns no columns
(COPY, SET, DO, VACUUM) is refused by looking at Postgres' own description before it runs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote as escape

import asyncpg

from querion.sources._common import weighed
from querion.sources._sql import HELD, LOCK_WAIT, Catalog, Rows, SqlSource, quoter, text_list
from querion.sources.base import SourceError, TableInfo

NO_ROWS = "Only reading is allowed here, and this statement returns no rows."
LOST = (asyncpg.PostgresConnectionError, asyncpg.InterfaceError, ConnectionError, asyncpg.AdminShutdownError)


class Postgres(SqlSource):
    kind = "postgres"
    dialect = "postgres"
    proof = "Tested against Postgres 17 in Docker"
    scheme = "postgresql"
    port = 5432
    read_only_login = """CREATE ROLE querion LOGIN PASSWORD 'choose-one';
GRANT USAGE ON SCHEMA public TO querion;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO querion;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO querion;"""
    _begin = ("BEGIN READ ONLY; SET LOCAL statement_timeout = {ms}; SET LOCAL lock_timeout = {lock}; "
              "SET LOCAL idle_in_transaction_session_timeout = 60000")
    _end = "ROLLBACK; SELECT pg_advisory_unlock_all(); CLOSE ALL; UNLISTEN *; RESET ALL"

    async def _open(self) -> None:
        self.pool = await asyncpg.create_pool(
            self._dsn(), min_size=1, max_size=self.connections, statement_cache_size=0, max_inactive_connection_lifetime=0,
            timeout=15, command_timeout=None, reset=_nothing, server_settings=self._session(),
        )

    def _session(self) -> dict[str, str] | None:
        return {"application_name": "querion"}

    def _dsn(self) -> str:
        if url := self.settings.get("url"):
            if not str(url).startswith(("postgres://", "postgresql://", "redshift://")):
                raise SourceError(f"The url should look like {self.scheme}://user:password@host:{self.port}/database.")
            return "postgresql://" + str(url).split("://", 1)[1]
        s = self.settings
        login = escape(str(s.get("user") or ""), safe="") + (f":{escape(str(s['password']), safe='')}" if s.get("password") else "")
        ssl = f"?sslmode={s['ssl']}" if isinstance(s.get("ssl"), str) else "?sslmode=require" if s.get("ssl") else ""
        database = escape(str(s.get("database") or ""), safe="")
        return f"postgresql://{login}@{s.get('host') or 'localhost'}:{s.get('port') or self.port}/{database}{ssl}"

    async def _close(self) -> None:
        try:
            await asyncio.wait_for(self.pool.close(), 5)
        except TimeoutError:
            self.pool.terminate()

    async def _read(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        for attempt in (1, 2):
            async with self.pool.acquire() as conn:
                begun = False
                try:
                    await conn.execute(self._begin.format(ms=int(seconds * 1000), lock=int(min(seconds, LOCK_WAIT) * 1000)))
                    begun = True
                    return await self._fetch(conn, sql, most)
                except LOST:
                    if begun or attempt == 2:
                        raise
                    conn.terminate()                                        # it had gone stale while idle
                finally:
                    if not conn.is_closed():
                        await asyncio.shield(conn.execute(self._end))
        raise SourceError("The connection was lost.")

    async def _fetch(self, conn: asyncpg.Connection, sql: str, most: int) -> tuple[Sequence[str], Rows]:
        statement = await conn.prepare(sql, name="")
        names = [a.name for a in statement.get_attributes()]
        if not names:
            raise SourceError(NO_ROWS)
        rows: list[Any] = []
        cursor = await statement.cursor()
        size, wanted = 0, 100
        while len(rows) < most:
            wanted = min(wanted, most - len(rows))
            part = [tuple(row) for row in await cursor.fetch(wanted)]
            rows += part
            size = weighed(part, size)
            if len(part) < wanted:
                break
            wanted *= 10
        return names, rows

    def _explain(self, exc: Exception) -> str:
        if isinstance(exc, asyncpg.QueryCanceledError):
            return "The query took too long, so the database stopped it. Ask for a shorter period or fewer groups."
        if isinstance(exc, asyncpg.LockNotAvailableError):
            return HELD
        if isinstance(exc, asyncpg.PostgresError) and exc.args:
            return str(exc.args[0])                                         # without the hint, which guesses at names
        return super()._explain(exc)

    async def _facts(self) -> tuple[str, bool | None, str]:
        rows = await self._all(f"""
            SELECT current_user::text, split_part(version(), ' ', 2), rolsuper, pg_is_in_recovery(),
              (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE {_READABLE}),
              ARRAY(SELECT c.oid::regclass::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE c.relkind IN ('r', 'p', 'v', 'f') AND {_OWN} AND has_schema_privilege(n.oid, 'USAGE')
                      AND has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE') ORDER BY 1),
              ARRAY(SELECT nspname::text FROM pg_namespace n WHERE {_OWN} AND has_schema_privilege(oid, 'CREATE') ORDER BY 1),
              ARRAY(SELECT rolname::text FROM pg_roles WHERE rolname IN ('pg_write_server_files', 'pg_execute_server_program',
              'pg_read_server_files')
                    AND pg_has_role(oid, 'MEMBER') ORDER BY 1)
            FROM pg_roles WHERE rolname = current_user""")
        user, version, boss, replica, count, tables, schemas, powers = rows[0]
        about = f"Postgres {version}, {count} {'table' if count == 1 else 'tables'}, signed in as {user}."
        writes = []
        if boss:
            writes.append("it is a superuser")
        elif powers:
            writes.append("it is a member of " + ", ".join(powers))
        if tables and not boss:
            writes.append(f"it can change {len(tables)} {'table' if len(tables) == 1 else 'tables'}, such as {', '.join(tables[:3])}")
        if schemas and not boss:
            writes.append(f"it can create tables in {', '.join(schemas[:3])}")
        if replica and not boss and not powers:
            return about + " This is a read-only copy of the database.", False, ""
        return about, bool(writes), " and ".join(writes)

    async def tables(self) -> list[TableInfo]:
        await self.open()
        only = f"AND n.nspname IN ({text_list(self.schemas)})" if self.schemas else ""
        found, columns, keys, indexes = await asyncio.gather(
            *(
                self._all(q)
                for q in (
                    f"""SELECT c.oid::bigint, c.oid::regclass::text, obj_description(c.oid, 'pg_class'),
                  CASE WHEN c.relkind = 'p' THEN (SELECT sum(greatest(p.reltuples, 0)) FROM pg_partition_tree(c.oid) t JOIN pg_class
                  p ON p.oid = t.relid
                                                  WHERE t.isleaf)
                       WHEN c.relkind IN ('v', 'f') OR c.reltuples < 0 THEN NULL ELSE c.reltuples END::bigint
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE {_READABLE} {only} ORDER BY n.nspname, c.relname""",
                    f"""SELECT a.attrelid::bigint, a.attname::text, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
                        col_description(a.attrelid, a.attnum),
                  CASE WHEN t.typtype = 'e' THEN ARRAY(SELECT enumlabel::text FROM pg_enum e WHERE e.enumtypid = t.oid ORDER BY
                  enumsortorder LIMIT 50) END
                FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_type
                t ON t.oid = a.atttypid
                WHERE a.attnum > 0 AND NOT a.attisdropped AND has_column_privilege(c.oid, a.attnum, 'SELECT') AND {_READABLE} {only}
                ORDER BY a.attrelid, a.attnum""",
                    f"""SELECT k.contype::text, k.conrelid::bigint, k.confrelid::bigint,
                  ARRAY(SELECT a.attname::text FROM unnest(k.conkey) WITH ORDINALITY u(num, pos) JOIN pg_attribute a ON a.attrelid =
                  k.conrelid AND a.attnum = u.num
                        ORDER BY pos),
                  ARRAY(SELECT a.attname::text FROM unnest(k.confkey) WITH ORDINALITY u(num, pos) JOIN pg_attribute a ON a.attrelid =
                  k.confrelid AND a.attnum = u.num
                        ORDER BY pos)
                FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE k.contype IN ('p', 'f') AND {_READABLE} {only}""",
                    f"""SELECT i.indrelid::bigint, a.attname::text FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid JOIN
                        pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0] JOIN pg_type t ON t.oid = a.atttypid
                JOIN pg_class x ON x.oid = i.indexrelid JOIN pg_am m ON m.oid = x.relam
                WHERE i.indisvalid AND i.indpred IS NULL AND m.amname = 'btree' AND t.typname IN ('date', 'timestamp', 'timestamptz')
                AND {_READABLE} {only}""",
                )
            )
        )
        catalog = Catalog()
        for oid, name, about, rows in found:
            catalog.table(oid, name, rows=rows, about=about)
        for oid, name, type_, nullable, about, labels in columns:
            catalog.column(oid, name, type_, nullable=nullable, about=about, samples=labels)
        for kind, oid, other, names, to in keys:
            if kind == "p":
                catalog.key(oid, names)
            else:
                catalog.link(oid, names, other, to)
        tables = catalog.done()
        cheap = {catalog.name(oid): column for oid, column in reversed(indexes)}
        await self._add_newest(tables, cheap, quoter('"', '"'))
        return tables


_OWN = "n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg\\_%'"
_READABLE = f"""c.relkind IN ('r', 'p', 'v', 'm', 'f') AND NOT c.relispartition AND {_OWN}
  AND has_schema_privilege(n.oid, 'USAGE') AND has_any_column_privilege(c.oid, 'SELECT')"""


async def _nothing(conn: Any) -> None:
    """The pool's own clean-up is part of the last message of each read."""


class Redshift(Postgres):
    """Redshift knows neither portals with a row limit nor most of Postgres' catalogue functions, so both have their own way here."""

    kind = "redshift"
    dialect = "redshift"
    proof = "Its way of reading rows is tested against Postgres 17, not against a real Redshift"
    scheme = "redshift"
    port = 5439
    _begin = "BEGIN READ ONLY; SET statement_timeout TO {ms}"
    _end = "ROLLBACK; RESET ALL"

    def _session(self) -> dict[str, str] | None:
        return None

    async def _fetch(self, conn: asyncpg.Connection, sql: str, most: int) -> tuple[Sequence[str], Rows]:
        """A cursor takes nothing but a SELECT, and brings back no more rows than asked for."""
        await conn.fetch(f"DECLARE querion_read CURSOR FOR {sql}")
        names: list[str] = []
        rows: list[Any] = []
        size = 0
        while len(rows) < most:
            wanted = min(1000, most - len(rows))                            # a single node gives at most 1,000 at a time
            statement = await conn.prepare(f"FETCH FORWARD {wanted} FROM querion_read", name="")
            names = names or [a.name for a in statement.get_attributes()]
            part = [tuple(r) for r in await statement.fetch()]
            rows += part
            size = weighed(part, size)
            if len(part) < wanted:
                break
        return names, rows

    async def _facts(self) -> tuple[str, bool | None, str]:
        rows = await self._all(f"""SELECT current_user::text, version(), (SELECT usesuper FROM pg_user WHERE usename = current_user),
            (SELECT count(*) FROM svv_all_tables WHERE {_REDSHIFT})""")
        user, version, boss, count = rows[0]
        changes = await self._all("""SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind = 'r' AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_internal', 'pg_automv') AND
            has_schema_privilege(n.nspname, 'USAGE')
              AND (has_table_privilege(c.oid, 'INSERT') OR has_table_privilege(c.oid, 'UPDATE') OR has_table_privilege(c.oid,
              'DELETE')) LIMIT 100""")
        about = f"Redshift {version.rsplit(' ', 1)[-1]}, {count} tables, signed in as {user}."
        if boss:
            return about, True, "it is a superuser"
        return about, bool(changes), f"it can change tables such as {', '.join(r[0] for r in changes[:3])}"

    async def tables(self) -> list[TableInfo]:
        await self.open()
        only = f"AND schema_name IN ({text_list(self.schemas)})" if self.schemas else ""
        found, columns, keys = await asyncio.gather(
            self._all(f"SELECT schema_name, table_name, remarks FROM svv_all_tables WHERE {_REDSHIFT} {only} ORDER BY 1, 2"),
            self._all(f"""SELECT schema_name, table_name, column_name, data_type, is_nullable, remarks FROM svv_all_columns
                          WHERE {_REDSHIFT} {only} ORDER BY schema_name, table_name, ordinal_position"""),
            self._all("""SELECT k.table_schema, k.table_name, c.constraint_type, c.constraint_name, k.column_name, r.table_schema,
                r.table_name, r.column_name
                         FROM information_schema.table_constraints c
                         JOIN information_schema.key_column_usage k ON k.constraint_name = c.constraint_name AND k.table_schema =
                         c.table_schema AND k.table_name = c.table_name
                         LEFT JOIN information_schema.constraint_column_usage r ON r.constraint_name = c.constraint_name AND
                         c.constraint_type = 'FOREIGN KEY'
                         WHERE c.constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY') ORDER BY c.constraint_name, k.ordinal_position"""),
        )
        try:                                                                # only for logins that were allowed to see it
            sizes = {(s, t): n for s, t, n in await self._all('SELECT "schema", "table", tbl_rows FROM svv_table_info')}
        except SourceError:
            sizes = {}
        quote = quoter('"', '"')
        catalog = Catalog()
        for schema, name, about in found:
            catalog.table(
                (schema, name),
                quote(name) if schema == "public" else f"{quote(schema)}.{quote(name)}",
                rows=sizes.get((schema, name)),
                about=about,
            )
        for schema, table, name, type_, nullable, about in columns:
            catalog.column((schema, table), name, type_, nullable=str(nullable).upper() != "NO", about=about)
        primary: dict[Any, list[str]] = {}
        for schema, table, kind, _, column, to_schema, to_table, to_column in keys:
            if kind == "PRIMARY KEY":
                primary.setdefault((schema, table), []).append(column)
            elif to_table:
                catalog.link((schema, table), [column], (to_schema, to_table), [to_column])
        for key, names in primary.items():
            catalog.key(key, names)
        tables = catalog.done()
        await self._add_newest(tables, {}, quote)
        return tables


_REDSHIFT = (
    "database_name = current_database() AND schema_name NOT IN ('pg_catalog', 'information_schema', 'pg_internal', 'pg_automv', "
    "'pg_auto_copy')"
)
