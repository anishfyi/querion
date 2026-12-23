"""Snowflake, over its SQL API, so it needs no driver and no sign-in time before the first question.

Snowflake has no read-only session. The role of the user is what protects the data. Around it, each
request may hold one statement only, and that has to start as a read and use no word that writes.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

from querion.guard.http import HttpError, ReadOnlyHttp, Reply
from querion.sources._common import Quoting, only_reads, words
from querion.sources._errors import fault, one_line
from querion.sources._sql import Catalog, Rows, SqlSource, followed, quoter, text_list, too_slow
from querion.sources._tokens import Token, snowflake_key
from querion.sources.base import SourceError, TableInfo

QUOTING = Quoting(escapes="'", comments=("//",), dollars=True)
STARTS = ("select", "with", "show", "describe", "desc", "explain", "values")
NEVER = ("insert", "update", "delete", "merge", "into", "create", "drop", "undrop", "alter", "grant", "revoke", "call", "execute")
EPOCH = dt.datetime(1970, 1, 1)
_HEAD = re.compile(r"^SQL \w+ error:\s*(?:error line \d+ at position \d+\s*)?(?=\S)")       # the next line says what is wrong
_PLAIN = re.compile(r"[A-Z_][A-Z0-9_$]*")
always = quoter('"', '"', _PLAIN.pattern)


class Snowflake(SqlSource):
    kind = "snowflake"
    dialect = "snowflake"
    proof = "Tested against a stand-in built from Snowflake's documentation, not the real service"
    read_only_login = """CREATE ROLE querion;
GRANT USAGE ON WAREHOUSE compute TO ROLE querion;
GRANT USAGE ON DATABASE shop TO ROLE querion;
GRANT USAGE ON ALL SCHEMAS IN DATABASE shop TO ROLE querion;
GRANT SELECT ON ALL TABLES IN DATABASE shop TO ROLE querion;
GRANT SELECT ON FUTURE TABLES IN DATABASE shop TO ROLE querion;
CREATE USER querion TYPE = SERVICE DEFAULT_ROLE = querion DEFAULT_SECONDARY_ROLES = () RSA_PUBLIC_KEY = '...';
GRANT ROLE querion TO USER querion;"""

    async def _open(self) -> None:
        s = self.settings
        account = str(s.get("account") or "").removeprefix("https://").split(".snowflakecomputing.com")[0]
        if not account:
            raise SourceError("Set 'account' to your Snowflake account, for example myorg-myaccount.")
        if not s.get("database"):
            raise SourceError("Set 'database' to the Snowflake database that Querion should read.")
        self.http = ReadOnlyHttp(
            str(s.get("host") or f"{account.replace('_', '-').lower()}.snowflakecomputing.com"),
            secrets=self.secrets,
            headers=self._login(account).headers,
            allow=["/api/v2/statements/*"],
            post=["/api/v2/statements", "/api/v2/statements/*/cancel"],
            largest=100_000_000,
            at_once=self.connections * 2,
        )
        await self._ask("SELECT 1", 1, 20)

    def _login(self, account: str) -> Token:
        s = self.settings
        if s.get("private_key") or s.get("private_key_file"):
            key = str(s.get("private_key") or "")
            if not key:
                path = Path(s.get("base_dir") or ".") / Path(str(s["private_key_file"])).expanduser()
                if not path.is_file():
                    raise fault("There is no private key where 'private_key_file' points.", f"It points to {path}.")
                key = path.read_text()
            if not s.get("user"):
                raise SourceError("Set 'user' to the Snowflake user that the private key belongs to.")
            return snowflake_key(account, str(s["user"]), key, str(s.get("private_key_passphrase") or ""))
        if s.get("token"):
            async def given() -> tuple[str, float]:
                return str(s["token"]), 1e9
            kind = str(s.get("token_type") or "").upper()
            return Token(given, {"X-Snowflake-Authorization-Token-Type": kind} if kind else None)
        raise SourceError(
            "Snowflake needs a key pair (private_key_file and user) or a programmatic access token (token). Its SQL API takes no passwords."
        )

    async def _close(self) -> None:
        await self.http.close()

    def _guard(self, sql: str) -> None:
        only_reads(sql, QUOTING, starts=STARTS, never=NEVER, signs=("->>",))
        if any(w.startswith("system$") for w in words(sql, QUOTING)):
            raise SourceError("Functions that start with SYSTEM$ aren't allowed here, as some of them change things.")

    async def _read(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        names, rows = await self._ask(sql, most, seconds)
        return [_shown(n) for n in names], rows

    async def _ask(self, sql: str, most: int, seconds: float) -> tuple[list[str], Rows]:
        s = self.settings
        place = {
            "database": s["database"],
            "schema": self.schemas[0] if len(self.schemas) == 1 else "",
            "warehouse": s.get("warehouse"),
            "role": s.get("role"),
        }
        body = {"statement": sql, "timeout": max(1, round(seconds)), **{k: _stored(str(v)) for k, v in place.items() if v},
                "parameters": {"multi_statement_count": "1", "rows_per_resultset": most, "query_tag": "querion"}}
        try:
            begun = (await self.http.post("/api/v2/statements", body, params={"async": "true"}, timeout=seconds + 2)).json()
            handle = begun["statementHandle"]
            found = begun if "resultSetMetaData" in begun else await followed(handle, self._look, self._stop, seconds)
            types = found["resultSetMetaData"]["rowType"]
            data = list(found.get("data") or [])
            for number in range(1, len(found["resultSetMetaData"].get("partitionInfo") or [])):
                if len(data) >= most:
                    break
                data += (await self.http.get(f"/api/v2/statements/{handle}", {"partition": number}, timeout=seconds)).json()["data"]
        except HttpError as exc:
            raise _said(exc, seconds) from None
        return [t["name"] for t in types], [[_value(t, v) for t, v in zip(types, row)] for row in data[:most]]

    async def _look(self, handle: str) -> dict[str, Any] | None:
        reply: Reply = await self.http.get(f"/api/v2/statements/{handle}", timeout=60)
        return None if reply.status == 202 else reply.json()

    async def _stop(self, handle: str) -> None:
        await self.http.post(f"/api/v2/statements/{handle}/cancel", {}, timeout=5)

    async def _facts(self) -> tuple[str, bool | None, str]:
        row = (await self._all("SELECT CURRENT_VERSION(), CURRENT_USER(), CURRENT_ROLE(), CURRENT_SECONDARY_ROLES()"))[0]
        version, user, role, others = (str(v or "") for v in row)
        count = (await self._all(f"SELECT COUNT(*) FROM information_schema.tables WHERE {self._where('table_schema')}"))[0][0]
        about = f"Snowflake {version}, {count} {'table' if count == 1 else 'tables'}, signed in as {user} with the role {role}."
        try:
            more = [r for r in str(json.loads(others or "{}").get("roles") or "").split(",") if r]
        except ValueError:
            more = []
        found = []
        for one in dict.fromkeys([role, *more]):
            if one in ("ACCOUNTADMIN", "SYSADMIN", "SECURITYADMIN"):
                found.append(f"the role {one} is an administrator")
                continue
            names, rows = await self._ask(f"SHOW GRANTS TO ROLE {always(one)}", 10_000, 20)
            at = {n.lower(): i for i, n in enumerate(names)}
            powers = [(str(r[at["privilege"]]), str(r[at["granted_on"]]), str(r[at["name"]])) for r in rows]
            hits = [
                p for p in powers if p[0] in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "OWNERSHIP", "ALL") or p[0].startswith("CREATE ")
            ]
            if hits:
                found.append(f"the role {one} has {hits[0][0]} on {hits[0][2]}" + (f" and {len(hits) - 1} more" if len(hits) > 1 else ""))
        return about, bool(found), " and ".join(found[:3])

    def _where(self, column: str) -> str:
        return f"{column} IN ({text_list([_stored(s) for s in self.schemas])})" if self.schemas else f"{column} <> 'INFORMATION_SCHEMA'"

    def stored(self, column: str) -> str:
        return _stored(column)

    async def tables(self) -> list[TableInfo]:
        await self.open()
        database = always(_stored(str(self.settings["database"])))
        catalog = Catalog()
        for schema, name, rows, about in await self._all(
            f"SELECT table_schema, table_name, row_count, comment FROM information_schema.tables WHERE {self._where('table_schema')} "
            f"ORDER BY 1, 2"
        ):
            here = _name(name) if len(self.schemas) == 1 else f"{_name(schema)}.{_name(name)}"
            catalog.table((schema, name), here, rows=rows, about=about)
        for schema, table, name, type_, precision, scale, nullable, about in await self._all(
                "SELECT table_schema, table_name, column_name, data_type, numeric_precision, numeric_scale, is_nullable, comment "
                f"FROM information_schema.columns WHERE {self._where('table_schema')} ORDER BY table_schema, table_name, ordinal_position"):
            type_ = f"NUMBER({precision},{scale})" if type_ == "NUMBER" and precision else type_
            catalog.column((schema, table), _shown(name), type_, nullable=nullable == "YES", about=about)
        await self._keys(catalog, database)
        tables = catalog.done()
        await self._add_newest(tables, {}, lambda n: always(_stored(n)))
        return tables

    async def _keys(self, catalog: Catalog, database: str) -> None:
        """Keys come from SHOW commands. A role that may not run them still gets the tables."""
        try:
            names, rows = await self._ask(f"SHOW PRIMARY KEYS IN DATABASE {database}", 10_000, 20)
            at = {n.lower(): i for i, n in enumerate(names)}
            primary: dict[Any, list[tuple[int, str]]] = {}
            for r in rows:
                primary.setdefault((r[at["schema_name"]], r[at["table_name"]]), []).append(
                    (int(r[at["key_sequence"]]), _shown(r[at["column_name"]]))
                )
            for key, columns in primary.items():
                catalog.key(key, [name for _, name in sorted(columns)])
            names, rows = await self._ask(f"SHOW IMPORTED KEYS IN DATABASE {database}", 10_000, 20)
            at = {n.lower(): i for i, n in enumerate(names)}
            links: dict[Any, list[tuple[int, str, str]]] = {}
            for r in rows:
                key = (r[at["fk_schema_name"]], r[at["fk_table_name"]], r[at["pk_schema_name"]], r[at["pk_table_name"]], r[at["fk_name"]])
                links.setdefault(key, []).append(
                    (int(r[at["key_sequence"]]), _shown(r[at["fk_column_name"]]), _shown(r[at["pk_column_name"]]))
                )
            for (schema, table, to_schema, to_table, _), pairs in links.items():
                catalog.link((schema, table), [p[1] for p in sorted(pairs)], (to_schema, to_table), [p[2] for p in sorted(pairs)])
        except (SourceError, KeyError):
            pass


def _shown(name: str) -> str:
    """Snowflake keeps plain names in capitals and finds them in any case, so they are shown the way people write them."""
    return name.lower() if _PLAIN.fullmatch(name) else name


def _stored(name: str) -> str:
    return name.upper() if name == name.lower() and _PLAIN.fullmatch(name.upper()) else name


def _name(name: str) -> str:
    return name.lower() if always(name) == name else always(name)


def _said(exc: HttpError, seconds: float) -> SourceError:
    try:
        found = json.loads(exc.body)
    except ValueError:
        return exc
    if exc.status == 408 or found.get("code") in ("000604", "000630"):
        return too_slow(seconds)
    message = one_line(_HEAD.sub("", str(found.get("message") or "")))
    return SourceError(message) if exc.status == 422 and message else exc


def _value(column: dict[str, Any], value: Any) -> Any:
    """Every value arrives as text. Dates count days, and times count seconds, from 1970."""
    if value is None:
        return None
    kind = str(column.get("type", "")).lower()
    if kind == "fixed":
        number = Decimal(value)
        return number if column.get("scale") else int(number)
    if kind in ("real", "float"):
        return float(value)
    if kind == "boolean":
        return str(value).lower() in ("true", "1")
    if kind == "date":
        return (EPOCH + dt.timedelta(days=int(value))).date()
    if kind == "time":
        return (EPOCH + _seconds(value)).time()
    if kind == "timestamp_ntz":
        return EPOCH + _seconds(value)
    if kind == "timestamp_ltz":
        return (EPOCH + _seconds(value)).replace(tzinfo=dt.UTC)
    if kind == "timestamp_tz":
        moment, _, offset = str(value).partition(" ")
        zone = dt.timezone(dt.timedelta(minutes=int(offset or 1440) - 1440))
        return (EPOCH + _seconds(moment)).replace(tzinfo=dt.UTC).astimezone(zone)
    return value


def _seconds(value: str) -> dt.timedelta:
    return dt.timedelta(microseconds=int(Decimal(value) * 1_000_000))
