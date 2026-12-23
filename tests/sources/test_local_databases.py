"""SQLite and DuckDB files."""

import asyncio
import datetime as dt
import sqlite3
import sys
import time
from decimal import Decimal

import duckdb
import pytest

from querion.sources import make
from querion.sources.base import SourceError


@pytest.fixture
async def lite(tmp_path):
    db = sqlite3.connect(tmp_path / "shop.db")
    db.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INT REFERENCES users (id), total REAL, day DATE, created_at TEXT);
        CREATE TABLE "Odd Name" (a, "order" INT); CREATE VIEW big AS SELECT * FROM orders WHERE total > 100;
        CREATE INDEX by_day ON orders (day); INSERT INTO users VALUES (1, 'Asha'), (2, 'Ravi');
        WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 1000)
        INSERT INTO orders SELECT i, 1 + i % 2, i * 1.5, date('2026-01-01', (i % 300) || ' days'), '2026-12-01T10:00:00Z' FROM n;""")
    db.commit()
    db.close()
    source = make("shop", "sqlite", {"path": "shop.db", "base_dir": str(tmp_path)})
    yield source
    await source.close()


@pytest.fixture
async def duck(tmp_path):
    db = duckdb.connect(str(tmp_path / "shop.duckdb"))
    db.execute("""CREATE TABLE users (id INT PRIMARY KEY, name TEXT NOT NULL); COMMENT ON TABLE users IS 'People';
        CREATE TABLE orders (id INT PRIMARY KEY, user_id INT REFERENCES users (id), total DECIMAL(12,2), day DATE);
        INSERT INTO users VALUES (1, 'Asha'), (2, 'Ravi'); INSERT INTO orders SELECT i, 1 + i % 2, i * 1.5, DATE '2026-01-01' + (i %
        300)::INT FROM range(1, 1001) r(i);
        CREATE SCHEMA old; CREATE TABLE old.notes (n INT); CREATE VIEW big AS FROM orders WHERE total > 100""")
    db.close()
    (tmp_path / "secret.csv").write_text("a\n1\n")
    source = make("shop", "duckdb", {"path": str(tmp_path / "shop.duckdb")})
    yield source
    await source.close()


async def test_sqlite_reads_values_limits_and_schema(lite):
    table = await lite.query("SELECT id, total, day, created_at, NULL AS missing FROM orders ORDER BY id", limit=3, timeout=5)
    assert (
        table.rows[0] == [1, 1.5, dt.date(2026, 1, 2), dt.datetime(2026, 12, 1, 10, tzinfo=dt.UTC), None]
        and table.truncated
        and len(table.rows) == 3
    )
    tables = {t.name: t for t in await lite.tables()}
    assert set(tables) == {"users", "orders", '"Odd Name"', "big"}
    assert tables["orders"].rows == 1000 and tables["orders"].keys == ["id"] and tables["orders"].newest == "2026-10-27"
    assert [(link.columns, link.table, link.to) for link in tables["orders"].links] == [(["user_id"], "users", ["id"])]
    assert not tables["users"].columns[1].nullable
    check = await lite.check()
    assert check.ok and check.can_write is False and "4 tables" in check.detail


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO users VALUES (3, 'x')",
        "UPDATE orders SET total = 0",
        "DELETE FROM orders RETURNING id",
        "DROP TABLE orders",
        "CREATE TABLE x (a)",
        "CREATE TEMP TABLE x (a)",
        "ATTACH DATABASE 'new.db' AS n",
        "VACUUM INTO 'copy.db'",
        "PRAGMA query_only = OFF",
        "PRAGMA journal_mode = WAL",
        "PRAGMA writable_schema = ON",
        "SELECT load_extension('x')",
        "SELECT 1; DELETE FROM orders",
        "BEGIN IMMEDIATE",
        "REINDEX",
        "WITH a AS (SELECT 1) INSERT INTO users SELECT 5, 'x' FROM a",
        "EXPLAIN DELETE FROM orders",
        "ANALYZE",
    ],
)
async def test_sqlite_holds_on_its_own(lite, tmp_path, sql):
    before = (tmp_path / "shop.db").read_bytes()
    with pytest.raises(SourceError):
        await lite.query(sql, limit=5, timeout=5)
    assert (tmp_path / "shop.db").read_bytes() == before and [p.name for p in tmp_path.iterdir()] == ["shop.db"]
    assert (await lite.query("SELECT count(*) FROM orders", limit=5, timeout=5)).rows == [[1000]]


async def test_duckdb_reads_values_limits_and_schema(duck):
    table = await duck.query("SELECT id, total, day, id FROM orders ORDER BY id -- all of them", limit=3, timeout=5)
    assert (
        table.columns == ["id", "total", "day", "id_2"]
        and table.rows[0] == [1, Decimal("1.50"), dt.date(2026, 1, 2), 1]
        and table.truncated
    )
    tables = {t.name: t for t in await duck.tables()}
    assert set(tables) == {"users", "orders", "old.notes", "big"}
    assert tables["users"].about == "People" and tables["orders"].rows == 1000 and tables["orders"].newest == "2026-10-27"
    assert [(link.columns, link.table, link.to) for link in tables["orders"].links] == [(["user_id"], "users", ["id"])]
    assert (await duck.check()).can_write is False


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO users VALUES (3, 'x')",
        "WITH a AS (DELETE FROM orders RETURNING *) SELECT * FROM a",
        "DROP TABLE orders",
        "CREATE TEMP TABLE x AS SELECT 1",
        "SELECT * FROM read_csv('{dir}/secret.csv')",
        "SELECT * FROM '{dir}/secret.csv'",
        "SELECT * FROM read_text('/etc/hosts')",
        "SELECT * FROM glob('/*')",
        "COPY orders TO '{dir}/out.csv'",
        "COPY (SELECT 1) TO '{dir}/out.csv'",
        "ATTACH '{dir}/new.duckdb'",
        "EXPORT DATABASE '{dir}/all'",
        "INSTALL httpfs",
        "LOAD httpfs",
        "SELECT * FROM 'https://example.com/x.csv'",
        "SET enable_external_access = true",
        "RESET lock_configuration",
        "SELECT 1; SELECT 2",
        "PRAGMA threads = 1",
        "CALL pragma_version()",
        "CREATE SECRET s (TYPE s3)",
        "CHECKPOINT",
        "USE old",
        "PREPARE q AS SELECT 1",
        "SET VARIABLE a = 1",
    ],
)
async def test_duckdb_holds_on_its_own(duck, tmp_path, sql):
    with pytest.raises(SourceError):
        await duck.query(sql.format(dir=tmp_path), limit=5, timeout=5)
    assert {p.name for p in tmp_path.iterdir()} == {"shop.duckdb", "secret.csv"}
    assert (await duck.query("SELECT count(*) FROM orders", limit=5, timeout=5)).rows == [[1000]]


SLOW = {"lite": "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT max(i) FROM n",
        "duck": "SELECT count(*) FROM range(10000000) a, range(1000000) b WHERE a.range % 7 = b.range % 5"}


async def test_a_slow_query_stops_when_time_is_up_or_the_task_is_cancelled(lite, duck, monkeypatch):
    monkeypatch.setattr("querion.sources._sql.GRACE", 0)
    await stops(lite, SLOW["lite"])
    await stops(duck, SLOW["duck"])


async def stops(source, slow):
    start = time.perf_counter()
    with pytest.raises(SourceError, match="longer than"):
        await source.query(slow, limit=1, timeout=0.3)
    task = asyncio.create_task(source.query(slow, limit=1, timeout=30))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.perf_counter() - start < 3
    assert (await source.query("SELECT 1 AS n", limit=1, timeout=5)).rows == [[1]]


async def test_a_missing_or_wrong_file_is_said(tmp_path):
    (tmp_path / "x.db").write_text("not a database, just text that is long enough")
    for kind in ("sqlite", "duckdb"):
        for path in ("nothing.db", "x.db"):
            check = await make("shop", kind, {"path": path, "base_dir": str(tmp_path)}).check()
            assert not check.ok and path in check.detail
    assert not (tmp_path / "nothing.db").exists()


async def test_a_duckdb_file_is_let_go_so_that_its_owner_can_write(duck, tmp_path, monkeypatch):
    duck.rest = 0.1
    write = f"import duckdb; duckdb.connect({str(tmp_path / 'shop.duckdb')!r}).execute('INSERT INTO old.notes VALUES (7)')"

    assert (await duck.query("SELECT count(*) FROM old.notes", limit=1, timeout=5)).rows == [[0]]
    await asyncio.sleep(0.4)
    child = await asyncio.create_subprocess_exec(sys.executable, "-c", write, stderr=asyncio.subprocess.PIPE)
    said = (await child.communicate())[1]
    assert child.returncode == 0, said
    assert (await duck.query("SELECT n FROM old.notes", limit=1, timeout=5)).rows == [[7]]              # and it is opened again

    await asyncio.sleep(0.4)
    holder = await asyncio.create_subprocess_exec(
        sys.executable, "-c", f"import duckdb, time; d = duckdb.connect({str(tmp_path / 'shop.duckdb')!r}); print('open', flush=True); "
        "time.sleep(1); d.close(); time.sleep(5)", stdout=asyncio.subprocess.PIPE)
    try:
        assert await holder.stdout.readline() == b"open\n"
        assert (await duck.query("SELECT n FROM old.notes", limit=1, timeout=5)).rows == [[7]]          # a short writer is waited for
        await asyncio.sleep(0.4)
    finally:
        holder.kill()
        await holder.wait()

    monkeypatch.setattr("querion.sources.duckdb.LOCK_WAIT", 0.3)
    holder = await asyncio.create_subprocess_exec(
        sys.executable, "-c", f"import duckdb, time; d = duckdb.connect({str(tmp_path / 'shop.duckdb')!r}); print('open', flush=True); "
        "time.sleep(60)", stdout=asyncio.subprocess.PIPE)
    try:
        assert await holder.stdout.readline() == b"open\n"
        with pytest.raises(SourceError, match="Another program has this database open for writing") as error:
            await duck.query("SELECT 1", limit=1, timeout=5)
        assert "PID" not in str(error.value) and str(tmp_path) not in str(error.value)
    finally:
        holder.kill()
        await holder.wait()


async def test_sqlite_does_not_wait_long_for_a_writer(lite, tmp_path, monkeypatch):
    monkeypatch.setattr("querion.sources.sqlite.LOCK_WAIT", 0.3)
    writer = sqlite3.connect(tmp_path / "shop.db", isolation_level=None)
    writer.execute("BEGIN EXCLUSIVE")
    with pytest.raises(SourceError, match="holds it"):
        await lite.query("SELECT 1 FROM orders", limit=1, timeout=5)
    writer.execute("ROLLBACK")
    writer.close()
    assert (await lite.query("SELECT count(*) FROM users", limit=1, timeout=5)).rows == [[2]]


async def test_a_wrong_name_is_said_without_a_guess(duck):
    for sql, wrong, near in (("SELECT totall FROM orders", "totall", "total"), ("SELECT * FROM order_", "order_", "orders")):
        with pytest.raises(SourceError) as error:
            await duck.query(sql, limit=1, timeout=5)
        said = str(error.value)
        assert wrong in said and "\n" not in said and near not in said.replace(wrong, "") and "mean" not in said
