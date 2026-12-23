"""ClickHouse, over its HTTP interface, so it needs no driver.

Each request carries `readonly=1`. ClickHouse then refuses every write and also the table
functions that reach files, addresses and other databases, whatever the login may do. The one
thing it still allows is ending running queries, so a statement must also start as a read.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from querion.guard.http import HttpError, ReadOnlyHttp
from querion.sources._common import Quoting, only_reads
from querion.sources._errors import one_line
from querion.sources._sql import LOCK_WAIT, Catalog, Rows, SqlSource, address, date_column, quoter, text_list, too_slow
from querion.sources.base import SourceError, TableInfo

SYSTEM = ("system", "INFORMATION_SCHEMA", "information_schema")
CHEAP = 50_000_000                      # rows that ClickHouse reads one column of in well under a second
QUOTING = Quoting(escapes="'\"`", comments=("#!", "# "))
STARTS = ("select", "with", "show", "describe", "desc", "explain", "exists")
quote = quoter("`", "`", r"[A-Za-z_][A-Za-z0-9_]*")


class ClickHouse(SqlSource):
    kind = "clickhouse"
    dialect = "clickhouse"
    proof = "Tested against ClickHouse 25.8 in Docker"
    read_only_login = """CREATE USER querion IDENTIFIED BY 'choose-one' SETTINGS readonly = 2;
GRANT SELECT ON shop.* TO querion;"""

    async def _open(self) -> None:
        url = str(self.settings.get("url") or "")
        self.at = address(self.settings, port=8123, schemes=("https", "http", "clickhouse"))
        scheme = urlsplit(url).scheme
        secure = self.settings.get(
            "ssl", scheme == "https" or scheme != "http" and (self.at["port"] in (443, 8443) or ".clickhouse.cloud" in self.at["host"])
        )
        if secure and self.at["port"] == 8123:
            self.at["port"] = 8443
        self.http = ReadOnlyHttp(
            f"{'https' if secure else 'http'}://{self.at['host']}:{self.at['port']}",
            post=["/"],
            tries=1,
            at_once=self.connections,
            largest=100_000_000,
            headers={"X-ClickHouse-User": self.at["user"] or "default", "X-ClickHouse-Key": self.at["password"]},
            secrets=self.secrets,
        )
        # A login may already be limited, and then it may not name some settings again.
        self.level = 1
        row = (await self._ask("SELECT version(), currentUser(), toUInt8(getSetting('readonly'))", {}, 15))[1][0]
        self.version, self.user, self.level = str(row[0]), str(row[1]), int(row[2])

    async def _close(self) -> None:
        await self.http.close()

    def _guard(self, sql: str) -> None:
        only_reads(sql, QUOTING, starts=STARTS, never=("settings", "outfile"))

    async def _read(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        if re.search(r"\bformat\s+\w+\s*$", sql, re.I):
            raise SourceError("Leave out FORMAT at the end of the query.")
        if self.level == 1:  # such a login can't set a limit, so the query gets one
            return await self._ask(
                f"SELECT * FROM (\n{sql}\n) LIMIT {most}" if re.match(r"\s*(select|with)\b", sql, re.I) else sql, {}, seconds
            )
        settings = {"max_execution_time": max(1, round(seconds)), "timeout_overflow_mode": "throw", "limit": most, "wait_end_of_query": 1,
                    "lock_acquire_timeout": LOCK_WAIT,
                    "cancel_http_readonly_queries_on_client_close": 1, "output_format_json_quote_decimals": 1,
                    "output_format_json_quote_64bit_integers": 0, "output_format_json_quote_denormals": 0}
        if self.level == 0:
            settings["readonly"] = 1
        return await self._ask(sql, settings, seconds)

    async def _ask(self, sql: str, settings: dict[str, Any], seconds: float) -> tuple[list[str], Rows]:
        params = {"default_format": "JSONCompact", **({"database": self.at["database"]} if self.at["database"] else {}), **settings}
        try:
            found = (await self.http.post("/", sql, params=params, timeout=seconds + 2)).json()
        except HttpError as exc:
            raise (SourceError(one_line(_said(exc.body))) if _said(exc.body) else exc) from None
        if "exception" in found:
            raise SourceError(one_line(_said(str(found["exception"]).encode())))
        types = [column["type"] for column in found["meta"]]
        return [column["name"] for column in found["meta"]], [[_value(t, v) for t, v in zip(types, row)] for row in found["data"]]

    async def _facts(self) -> tuple[str, bool | None, str]:
        count = (await self._all(f"SELECT count() FROM system.tables WHERE {self._where('database')}"))[0][0]
        about = f"ClickHouse {self.version}, {count} {'table' if count == 1 else 'tables'}, signed in as {self.user}."
        if self.level:
            return about, False, ""
        try:
            grants = await self._all("SHOW GRANTS FINAL")
        except SourceError:
            grants = await self._all("SHOW GRANTS")
        found = []
        for (grant,) in grants:
            what, _, where = str(grant).removeprefix("GRANT ").partition(" ON ")
            powers = [p.strip() for p in re.sub(r"\([^)]*\)", "", what).split(",")]
            powers = [
                p
                for p in powers
                if p.split(" ")[0] not in ("SELECT", "SHOW", "dictGet", "READ", "CHECK", "USAGE", "displaySecretsInShowAndSelect")
            ]
            if powers and where:
                found.append(f"{', '.join(powers[:3])} on {where.split(' TO ')[0]}")
        return about, bool(found), " and ".join(found[:3])

    def _where(self, column: str) -> str:
        wanted = self.schemas or ([self.at["database"]] if self.at["database"] else [])
        return f"{column} IN ({text_list(wanted)})" if wanted else f"{column} NOT IN ({text_list(SYSTEM)})"

    async def tables(self) -> list[TableInfo]:
        await self.open()
        found, columns = await asyncio.gather(
            self._all(
                f"SELECT database, name, total_rows, comment, sorting_key FROM system.tables WHERE {self._where('database')} "
                "AND NOT is_temporary AND name NOT LIKE '.inner%' ORDER BY database, name"
            ),
            self._all(
                f"SELECT database, table, name, type, comment FROM system.columns WHERE {self._where('database')} ORDER BY database, "
                f"table, position"
            ),
        )
        catalog = Catalog()
        for database, name, rows, about, order in found:
            here = quote(name) if database == (self.at["database"] or "default") else f"{quote(database)}.{quote(name)}"
            catalog.table((database, name), here, rows=rows, about=" ".join(filter(None, [about, f"Sorted by {order}." if order else ""])))
        for database, table, name, type_, about in columns:
            catalog.column(
                (database, table), name, type_, nullable=type_.startswith(("Nullable(", "LowCardinality(Nullable(")), about=about
            )
        tables = catalog.done()
        await self._add_newest(tables, {t.name: date_column(t) for t in tables if t.rows and t.rows < CHEAP and date_column(t)}, quote)
        return tables


def _said(body: bytes) -> str:
    """ClickHouse's own words, without its error number and version."""
    text = body[:20_000].decode("utf-8", "replace")
    found = re.search(r"DB::Exception: (.*)", text, re.S)
    if not found:
        return ""
    text = re.sub(r"\s*\((?:version [^)]*(?:\([^)]*\))?)\)\s*(\"\s*}\s*)?$", "", found.group(1)).replace("\\/", "/").replace("\\'", "'")
    if "TIMEOUT_EXCEEDED" in text:
        return str(too_slow(float(m.group(1)) / 1000 if (m := re.search(r"maximum: ([\d.]+) ms", text)) else 0))
    return re.sub(r"\s*\([A-Z_]{4,}\)$", "", text)


def _value(type_: str, value: Any) -> Any:
    """JSON has no dates and no exact decimals, so the column type says what a text means."""
    if value is None:
        return None
    if type_.startswith(("Nullable(", "LowCardinality(")):
        return _value(type_.split("(", 1)[1][:-1], value)
    if type_.startswith("Decimal"):
        return Decimal(str(value))
    if type_ in ("Date", "Date32"):
        return dt.date.fromisoformat(value)
    if type_.startswith("DateTime"):
        zone = re.search(r"'([^']+)'", type_)
        when = dt.datetime.fromisoformat(value[:26])
        return when.replace(tzinfo=ZoneInfo(zone.group(1))) if zone else when
    if type_.startswith("Array(") and isinstance(value, list):
        return [_value(type_[6:-1], v) for v in value]
    return value
