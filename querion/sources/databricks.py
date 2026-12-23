"""Databricks SQL, over its Statement Execution API, so it needs no driver.

With a service principal, Querion asks for a token with the scope `sql:restricted-query`, and
Databricks then runs every statement in a read-only session. Such a token can't stop a statement that
it began, so each one carries its own time limit. A personal access token should be made
with the same scope (called BI Tools). Without it, the rights of the user are what protects the data.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from querion.guard.http import HttpError, ReadOnlyHttp
from querion.sources._common import Quoting, only_reads
from querion.sources._errors import one_line
from querion.sources._sql import Catalog, Rows, SqlSource, followed, quoter, text_list, too_slow
from querion.sources._tokens import Token, exchange
from querion.sources.base import SourceError, TableInfo

QUOTING = Quoting(escapes="'\"", nested=True, raw=True)
STARTS = ("select", "with", "show", "describe", "desc", "explain", "values", "table")
NEVER = (
    "insert",
    "update",
    "delete",
    "merge",
    "overwrite",
    "create",
    "drop",
    "alter",
    "truncate",
    "copy",
    "call",
    "execute",
    "grant",
    "revoke",
)
PATH = "/api/2.0/sql/statements"
STARTING = "If the Databricks warehouse was asleep, it is starting now. Ask again in a minute or two."
quote = quoter("`", "`", r"[A-Za-z_][A-Za-z0-9_]*")


class Databricks(SqlSource):
    kind = "databricks"
    dialect = "databricks"
    proof = "Tested against a stand-in built from Databricks' documentation, not the real service"
    read_only_login = """GRANT USE CATALOG ON CATALOG shop TO `querion`;
GRANT USE SCHEMA, SELECT ON CATALOG shop TO `querion`;"""

    async def _open(self) -> None:
        s = self.settings
        host = str(s.get("host") or "").strip("/")
        self.warehouse = str(s.get("warehouse") or s.get("http_path") or "").rstrip("/").rsplit("/", 1)[-1]
        if not host or not self.warehouse:
            raise SourceError("Set 'host' to your Databricks workspace and 'warehouse' to the id of a SQL warehouse.")
        address = host if "://" in host else f"https://{host}"
        self.restricted = bool(s.get("client_id") and s.get("client_secret"))
        if self.restricted:
            login = base64.b64encode(f"{s['client_id']}:{s['client_secret']}".encode()).decode()

            async def fetch() -> tuple[str, float]:
                return await exchange(f"{address}/oidc/v1/token", {"grant_type": "client_credentials", "scope": "sql:restricted-query"},
                                      headers={"Authorization": f"Basic {login}"})
        elif s.get("token"):
            async def fetch() -> tuple[str, float]:
                return str(s["token"]), 1e9
        else:
            raise SourceError("Databricks needs a token, or the client_id and client_secret of a service principal.")
        self.http = ReadOnlyHttp(
            address,
            secrets=self.secrets,
            headers=Token(fetch).headers,
            allow=[f"{PATH}/*", f"{PATH}/*/result/chunks/*"],
            post=[PATH, f"{PATH}/*/cancel"],
            largest=100_000_000,
            at_once=self.connections * 2,
        )
        self.catalog = str(s.get("catalog") or "")
        self.waits = True
        _, rows = await self._read("SELECT current_catalog()", 1, 25)
        self.catalog = self.catalog or str(rows[0][0])
        if not self.restricted:
            try:  # a token for reading only may start a statement, but not ask about it later
                await self.http.get(f"{PATH}/{self.last}", timeout=20)
                self.waits = False
            except HttpError as exc:
                if exc.status != 403:
                    raise

    async def _close(self) -> None:
        await self.http.close()

    def _guard(self, sql: str) -> None:
        only_reads(sql, QUOTING, starts=STARTS, never=NEVER)

    async def _read(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        body: dict[str, Any] = {
            "statement": sql,
            "warehouse_id": self.warehouse,
            "row_limit": most,
            "format": "JSON_ARRAY",
            "disposition": "INLINE",
        }
        if self.catalog:
            body["catalog"] = self.catalog
        if len(self.schemas) == 1:
            body["schema"] = self.schemas[0]
        if self.waits:
            body |= {"wait_timeout": f"{min(50, max(5, round(seconds)))}s", "on_wait_timeout": "CANCEL"}
        else:
            body |= {"wait_timeout": "0s"}
        found = (await self.http.post(PATH, body, timeout=seconds + 2)).json()
        self.last = handle = found["statement_id"]
        if self._state(found) in ("PENDING", "RUNNING"):
            last = {"state": self._state(found)}

            async def look(handle: str) -> dict[str, Any] | None:
                found = (await self.http.get(f"{PATH}/{handle}", timeout=60)).json()
                last["state"] = self._state(found)
                return None if last["state"] in ("PENDING", "RUNNING") else found

            async def stop(handle: str) -> None:
                await self.http.post(f"{PATH}/{handle}/cancel", {}, timeout=5)

            try:
                found = await followed(handle, look, stop, seconds)
            except SourceError:
                raise (SourceError(STARTING) if last["state"] == "PENDING" else too_slow(seconds)) from None
        if self._state(found) != "SUCCEEDED":
            said = (found["status"].get("error") or {}).get("message")
            raise SourceError(one_line(said)) if said else SourceError(f"{too_slow(seconds)} {STARTING}")
        columns = found["manifest"]["schema"].get("columns") or []
        part = found.get("result") or {}
        data = list(part.get("data_array") or [])
        while part.get("next_chunk_index") is not None and len(data) < most:
            part = (await self.http.get(f"{PATH}/{handle}/result/chunks/{int(part['next_chunk_index'])}", timeout=seconds)).json()
            data += part.get("data_array") or []
        rows = [[_value(c["type_name"], v) for c, v in zip(columns, row)] for row in data[:most]]
        return [c["name"] for c in columns], rows

    @staticmethod
    def _state(found: dict[str, Any]) -> str:
        return str(found["status"]["state"])

    async def _facts(self) -> tuple[str, bool | None, str]:
        user, version = (await self._all("SELECT current_user(), current_version().dbsql_version"))[0]
        count = (await self._all(f"SELECT COUNT(*) FROM information_schema.tables WHERE {self._where('table_schema')}"))[0][0]
        about = f"Databricks SQL {version or ''}, {count} {'table' if count == 1 else 'tables'} in {self.catalog}, signed in as {user}."
        if self.restricted:
            return f"{about} The token is limited to reading.", False, ""
        if self.waits:
            return f"{about} The token seems to be limited to reading.", None, ""
        found = await self._all("SELECT DISTINCT table_schema, table_name, privilege_type FROM information_schema.table_privileges "
                                f"WHERE privilege_type IN ('MODIFY', 'ALL PRIVILEGES') AND grantee IN (current_user(), 'account users') "
                                f"AND {self._where('table_schema')} LIMIT 20")
        if found:
            return about, True, f"it has {found[0][2]} on {found[0][0]}.{found[0][1]}"
        return (
            f"{about} Make its token with the scope BI Tools (sql:restricted-query), so that Databricks itself refuses every write.",
            None,
            "",
        )

    def _where(self, column: str) -> str:
        return f"{column} IN ({text_list(self.schemas)})" if self.schemas else f"{column} <> 'information_schema'"

    async def tables(self) -> list[TableInfo]:
        await self.open()
        catalog = Catalog()
        for schema, name, about in await self._all(
            f"SELECT table_schema, table_name, comment FROM information_schema.tables WHERE {self._where('table_schema')} ORDER BY 1, 2"
        ):
            catalog.table((schema, name), quote(name) if len(self.schemas) == 1 else f"{quote(schema)}.{quote(name)}", about=about)
        for schema, table, name, type_, nullable, about in await self._all(
                "SELECT table_schema, table_name, column_name, full_data_type, is_nullable, comment FROM information_schema.columns "
                f"WHERE {self._where('table_schema')} ORDER BY table_schema, table_name, ordinal_position"):
            catalog.column((schema, table), name, type_, nullable=nullable == "YES", about=about)
        try:
            keys = await self._all(
                "SELECT k.table_schema, k.table_name, k.constraint_name, k.column_name, p.table_schema, p.table_name, p.column_name "
                "FROM information_schema.key_column_usage k LEFT JOIN information_schema.referential_constraints r "
                "ON r.constraint_schema = k.constraint_schema AND r.constraint_name = k.constraint_name "
                "LEFT JOIN information_schema.key_column_usage p ON p.constraint_schema = r.unique_constraint_schema "
                "AND p.constraint_name = r.unique_constraint_name AND p.ordinal_position = k.position_in_unique_constraint "
                f"WHERE {self._where('k.table_schema')} ORDER BY k.constraint_name, k.ordinal_position")
        except SourceError:
            keys = []
        groups: dict[Any, list[tuple[str, str]]] = {}
        for schema, table, constraint, column, to_schema, to_table, to_column in keys:
            groups.setdefault((schema, table, constraint, to_schema, to_table), []).append((column, to_column))
        for (schema, table, _, to_schema, to_table), pairs in groups.items():
            if to_table:
                catalog.link((schema, table), [p[0] for p in pairs], (to_schema, to_table), [p[1] for p in pairs])
            else:
                catalog.key((schema, table), [p[0] for p in pairs])
        return catalog.done()


def _value(kind: str, value: Any) -> Any:
    """In this format every value is text."""
    if value is None:
        return None
    if kind in ("BYTE", "SHORT", "INT", "LONG"):
        return int(value)
    if kind == "DECIMAL":
        return Decimal(value)
    if kind in ("FLOAT", "DOUBLE"):
        return float(value)
    if kind == "BOOLEAN":
        return value == "true"
    if kind == "DATE":
        return dt.date.fromisoformat(value)
    if kind == "TIMESTAMP":
        return dt.datetime.fromisoformat(value)
    if kind in ("ARRAY", "STRUCT", "MAP"):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value
