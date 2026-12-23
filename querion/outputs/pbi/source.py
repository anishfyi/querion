"""Where Power BI can read the data itself: the connector, the address and the query, never a sign-in.

The address becomes parameters that people can change. Power BI asks for the sign-in when the
data is loaded and keeps it outside the file. Only databases whose connector takes a query are
here (Power Query documentation, December 2026). For anything else the rows go into the file.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit

from querion.outputs.pbi import text

PORTS = {"postgres": 5432, "redshift": 5439, "mysql": 3306, "sqlserver": 1433}
KINDS = (*PORTS, "snowflake", "bigquery", "databricks")


@dataclass(frozen=True)
class Connection:
    """The address of one source. There is no field for a user or a password, on purpose."""

    kind: str
    server: str = ""
    database: str = ""
    warehouse: str = ""  # Snowflake: its name. Databricks: the HTTP path
    role: str = ""  # Snowflake

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"Power BI can't run a query on '{self.kind}'. It can on: {', '.join(KINDS)}.")

    def parameters(self, name: str) -> dict[str, str]:
        """What people may have to change, for example when the database moves."""
        words = {
            "snowflake": ("server", "warehouse", "database"),
            "bigquery": ("project",),
            "databricks": ("server", "path", "catalog"),
        }.get(self.kind, ("server", "database"))
        held = {"warehouse": self.warehouse, "path": self.warehouse, "server": self.server}
        return {f"{text.line(name, 100) or 'Source'} {word}": text.line(held.get(word, self.database)) for word in words}

    def reads(self, name: str, sql: str) -> str:
        """The M expression that runs the query at the source."""
        at = [text.m_name(p) for p in self.parameters(name)]
        query = text.m(sql.strip().rstrip(";").rstrip())
        folds = "null, [EnableFolding = true]"
        match self.kind:
            case "postgres":
                return f"PostgreSQL.Database({at[0]}, {at[1]}, [Query = {query}])"
            case "sqlserver":
                return f"Sql.Database({at[0]}, {at[1]}, [Query = {query}])"
            case "mysql":
                return f"MySQL.Database({at[0]}, {at[1]}, [ReturnSingleDatabase = true, Query = {query}])"
            case "redshift":
                return f"Value.NativeQuery(AmazonRedshift.Database({at[0]}, {at[1]}), {query}, {folds})"
            case "snowflake":
                role = f", Role = {text.m(self.role)}" if self.role else ""
                target = f'Snowflake.Databases({at[0]}, {at[1]}, [Implementation = "2.0"{role}]){{[Name = {at[2]}]}}[Data]'
            case "bigquery":
                target = f"GoogleBigQuery.Database([BillingProject = {at[0]}]){{[Name = {at[0]}]}}[Data]"
            case _:
                options = "[Catalog = null, Database = null, EnableAutomaticProxyDiscovery = null]"
                target = f'Databricks.Catalogs({at[0]}, {at[1]}, {options}){{[Name = {at[2]}, Kind = "Database"]}}[Data]'
        return f"Value.NativeQuery({target}, {query}, {folds})"


def connection(kind: str, settings: Mapping[str, Any]) -> Connection | None:
    """The address from a source's settings. Users, passwords, tokens and keys are left behind."""

    def of(*names: str) -> str:
        return next((str(settings[n]).strip() for n in names if settings.get(n)), "")

    if kind in PORTS:
        try:
            url = urlsplit(of("url", "dsn"))
            host, port, path = url.hostname or "", url.port, unquote(url.path.strip("/"))
        except ValueError:
            return None
        if "@" in url.path + url.query + url.fragment:
            return None  # a password with a slash in it was cut in two, and a part of it would stand in the file
        host, path = of("host", "server") or host, of("database", "dbname", "db") or path
        port = int(of("port") or port or PORTS[kind])
        if not host or not path or "/" in path:
            return None
        colon = "," if kind == "sqlserver" else ":"
        return Connection(kind, host if port == PORTS[kind] else f"{host}{colon}{port}", path)
    if kind == "snowflake":
        account = of("host", "account").removeprefix("https://").strip("/")
        if not account or not of("warehouse") or not of("database"):
            return None
        server = account if account.endswith(".snowflakecomputing.com") else f"{account}.snowflakecomputing.com"
        name = of("database")  # Snowflake keeps a plain name in capitals, and the connector looks for it as it is kept
        name = name.upper() if re.fullmatch(r"[a-z_][a-z0-9_$]*", name) else name.strip('"')
        return Connection(kind, server, name, of("warehouse"), of("role"))
    if kind == "bigquery":
        return Connection(kind, "", of("project")) if of("project") else None
    if kind == "databricks":
        host, warehouse = of("host").removeprefix("https://").strip("/"), of("warehouse", "http_path")
        if not host or not warehouse or not of("catalog", "database"):
            return None
        return Connection(kind, host, of("catalog", "database"), warehouse if "/" in warehouse else f"/sql/1.0/warehouses/{warehouse}")
    return None


def connections(sources: Iterable[Any]) -> dict[str, Connection]:
    """The sources from Querion's settings that Power BI can read by itself."""
    found = {s.name: connection(s.kind, s.settings) for s in sources}
    return {name: one for name, one in found.items() if one}
