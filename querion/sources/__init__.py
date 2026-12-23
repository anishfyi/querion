"""Data sources by kind. Each is loaded only when it is used, so its driver stays optional."""

from __future__ import annotations

import importlib
from typing import Any

from querion.sources.base import Action, Check, ColumnInfo, Link, Source, SourceError, TableInfo

KINDS: dict[str, str] = {
    "postgres": "querion.sources.postgres:Postgres",
    "redshift": "querion.sources.postgres:Redshift",
    "mysql": "querion.sources.mysql:MySQL",
    "mariadb": "querion.sources.mysql:MariaDB",
    "sqlserver": "querion.sources.sqlserver:SQLServer",
    "sqlite": "querion.sources.sqlite:SQLite",
    "duckdb": "querion.sources.duckdb:DuckDB",
    "clickhouse": "querion.sources.clickhouse:ClickHouse",
    "snowflake": "querion.sources.snowflake:Snowflake",
    "bigquery": "querion.sources.bigquery:BigQuery",
    "databricks": "querion.sources.databricks:Databricks",
    "files": "querion.sources.files:Files",
    "sheets": "querion.sources.sheets:Sheets",
    "stripe": "querion.sources.stripe:Stripe",
    "shopify": "querion.sources.shopify:Shopify",
    "razorpay": "querion.sources.razorpay:Razorpay",
    "hubspot": "querion.sources.hubspot:HubSpot",
    "ga4": "querion.sources.ga4:GA4",
    "http": "querion.sources.http:Http",
    "mcp": "querion.sources.mcp:MCP",
}


def make(name: str, kind: str, settings: dict[str, Any]) -> Source:
    target = KINDS.get(kind)
    if not target:
        raise SourceError(f"'{name}' has the unknown kind '{kind}'. Known kinds: {', '.join(sorted(KINDS))}")
    module, _, cls = target.partition(":")
    try:
        found = getattr(importlib.import_module(module), cls)
    except ImportError as exc:
        raise SourceError(f"'{name}' needs a driver that isn't installed ({exc.name}). Run: pip install 'querion[{kind}]'") from exc
    return found(name, settings)


__all__ = ["KINDS", "Action", "Check", "ColumnInfo", "Link", "Source", "SourceError", "TableInfo", "make"]
