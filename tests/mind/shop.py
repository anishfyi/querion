"""A small shop in a real DuckDB, behind the real library and guard. Times are kept in UTC, as most apps do."""

from __future__ import annotations

import copy
import datetime as dt
from collections.abc import Iterable
from typing import Any

import duckdb

from querion.config import Config
from querion.library import Library
from querion.mind.meaning import Meaning
from querion.mind.periods import Calendar
from querion.mind.store import Store
from querion.sources.base import Check, ColumnInfo, Link, Source, SourceError, TableInfo
from querion.types import Table

NOW = dt.datetime(2026, 12, 23, 14, 50)            # a Wednesday in India


class Duck(Source):
    """A source over DuckDB that tells what a real one would tell."""

    kind = "duckdb"
    dialect = "duckdb"

    def __init__(self, name: str, connection: duckdb.DuckDBPyConnection, *, links: dict[str, list[Link]] | None = None,
                 keys: dict[str, list[str]] | None = None) -> None:
        super().__init__(name, {})
        self.connection, self.links, self.keys = connection, links or {}, keys or {}
        self.ran: list[str] = []
        self.broken = ""

    async def check(self) -> Check:
        return Check(True)

    async def tables(self) -> list[TableInfo]:
        found: dict[str, list[ColumnInfo]] = {}
        for table, column, kind in self.connection.execute(
                "SELECT table_name, column_name, data_type FROM information_schema.columns ORDER BY table_name, ordinal_position").fetchall():
            found.setdefault(table, []).append(ColumnInfo(column, kind))
        return [TableInfo(name if name.isidentifier() else f'"{name}"', columns, self.keys.get(name, []), self.links.get(name, []),
                          self.connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]) for name, columns in found.items()]

    async def query(self, sql: str, *, limit: int, timeout: float) -> Table:  # noqa: ASYNC109
        self.ran.append(sql)
        if self.broken and self.broken in sql:
            raise SourceError("the database went away")
        try:
            cursor = self.connection.cursor().execute(sql)
        except duckdb.Error as exc:
            raise SourceError(str(exc)) from exc
        rows = [list(r) for r in cursor.fetchmany(limit + 1)]
        return Table([d[0] for d in cursor.description], rows[:limit], truncated=len(rows) > limit)


class App:
    """The parts of querion.app.Querion that the mind uses."""

    def __init__(self, config: Config, sources: list[Source], meaning: Meaning | None = None) -> None:
        self.config = config
        self.library = Library(config, sources)
        self.calendar = Calendar.from_config(config)
        self.meaning = meaning or Meaning(config.home / "meaning.yaml", self.calendar)
        self.store = Store.from_config(config)


def fill(connection: duckdb.DuckDBPyConnection, table: str, columns: str, rows: Iterable[Iterable[Any]]) -> None:
    connection.execute(f"CREATE TABLE {table} ({columns})")
    rows = [list(r) for r in rows]
    if rows:
        connection.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(rows[0]))})", rows)


def shop(days: int = 90) -> duckdb.DuckDBPyConnection:
    """Ten orders a day, one of them cancelled, up to yesterday, and five today. Order totals are 100 to 190."""
    connection = duckdb.connect()
    cities, first = ["Delhi", "Mumbai", "Pune", "Surat"], NOW.date() - dt.timedelta(days=days)
    names = ["Asha Rao", "Vikram Mehta", "Meera Nair", "Kabir Singh", "Anita Desai", "Rohan Gupta", "Farah Khan", "Dev Patel"]
    fill(connection, "customers", "id INTEGER, name TEXT, email TEXT, phone TEXT, city TEXT, segment TEXT, created_at TIMESTAMP", [
        [i, f"{names[i % 8]}", f"person{i}@example.com", f"+91 98765 4{i:04d}", cities[i % 4], ["retail", "wholesale"][i % 5 == 0],
         dt.datetime.combine(first, dt.time(6)) + dt.timedelta(days=i % days)] for i in range(200)])
    fill(connection, "products", "id INTEGER, name TEXT, category TEXT, price DECIMAL(10,2)", [
        [i, f"Saree {i}", ["Cotton", "Silk", "Linen"][i % 3], 100 + 10 * i] for i in range(12)])
    orders, items, payments = [], [], []
    number = 0
    for day in range(days + 1):
        for k in range(10 if day < days else 5):
            number += 1
            local = dt.datetime.combine(first + dt.timedelta(days=day), dt.time(0, 30)) + dt.timedelta(hours=2 * k)
            status = "cancelled" if k == 3 else "delivered" if day < days - 3 else "shipped"
            orders.append([number, number % 200, status, 100 + 10 * k, local - dt.timedelta(minutes=330), ["web", "app"][k % 2],
                           "NEW10" if k == 5 else None, number % 17 == 0 and "call before delivery" or None])
            for j in range(1 + k % 3):
                items.append([len(items) + 1, number, (number + j) % 12, 1 + j, 50 + 5 * j])
            payments.append([number, number, (100 + 10 * k) * 100, "failed" if k == 7 else "captured", local - dt.timedelta(minutes=325)])
    fill(connection, "orders", "id INTEGER, customer_id INTEGER, status TEXT, total DECIMAL(10,2), placed_at TIMESTAMP, channel TEXT, coupon TEXT, note TEXT",
         orders)
    fill(connection, "order_items", "id INTEGER, order_id INTEGER, product_id INTEGER, quantity INTEGER, line_total DECIMAL(10,2)", items)
    fill(connection, "payments", "id INTEGER, order_id INTEGER, amount BIGINT, status TEXT, paid_at TIMESTAMP", payments)
    fill(connection, "django_migrations", "id INTEGER, app TEXT, name TEXT, applied TIMESTAMP", [[1, "a", "0001", NOW]])
    fill(connection, "empty_table", "id INTEGER, status TEXT, created_at TIMESTAMP", [])
    return connection


MEANING = """\
# The words of the shop
metrics:
  - name: Revenue
    about: Orders that weren't cancelled
    source: shop
    sql: SELECT SUM(total) AS revenue FROM orders WHERE status <> 'cancelled'
    unit: "₹"
    time_column: placed_at
    dimensions: [channel, status]
    synonyms: [sales, bikri]
    good: up
    confirmed: true
  - name: Orders
    source: shop
    sql: SELECT COUNT(*) FROM orders WHERE placed_at >= {start} AND placed_at < {end} AND status <> 'cancelled'
    unit: orders
    good: up
    confirmed: true
  - name: Average order value
    source: shop
    sql: SELECT SUM(total) / COUNT(*) AS aov FROM orders WHERE status <> 'cancelled'
    unit: "₹"
    time_column: placed_at
    dimensions: [channel]
    synonyms: [AOV]
    good: up
    confirmed: true
  - name: Cancelled orders
    source: shop
    sql: SELECT COUNT(*) FROM orders WHERE status = 'cancelled'
    time_column: placed_at
    good: down
"""


def app(home: Any, connection: duckdb.DuckDBPyConnection | None = None, meaning: str = MEANING, **options: Any) -> App:
    options = copy.deepcopy(options)                 # a test may change a role without changing the next test
    config = Config(company="Example Textiles", timezone="Asia/Kolkata", year_starts=4, currency="₹", home=home, **options)
    (home / "meaning.yaml").write_text(meaning, encoding="utf-8")
    made = App(config, [Duck("shop", connection or shop())], Meaning.load(home / "meaning.yaml", Calendar.from_config(config)))
    return made
