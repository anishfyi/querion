import asyncio
import datetime as dt
import time
from decimal import Decimal

import pymssql
import pytest
from dockers import start, stop, until

from querion.sources import make
from querion.sources.base import SourceError

pytestmark = pytest.mark.docker

SETUP = [
    """
IF DB_ID('shop') IS NOT NULL BEGIN ALTER DATABASE shop SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE shop END; CREATE
DATABASE shop""",
    "IF SUSER_ID('reader') IS NULL CREATE LOGIN reader WITH PASSWORD = 'Look-only-77'; IF SUSER_ID('writer') IS NULL CREATE LOGIN "
    "writer WITH PASSWORD = 'Change-it-77'",
    "USE shop",
    "CREATE SCHEMA old",
    """
CREATE USER reader FOR LOGIN reader; ALTER ROLE db_datareader ADD MEMBER reader; GRANT VIEW DEFINITION TO reader;
CREATE USER writer FOR LOGIN writer; ALTER ROLE db_datareader ADD MEMBER writer; ALTER ROLE db_datawriter ADD MEMBER writer;
CREATE TABLE users (id int PRIMARY KEY, name nvarchar(80) NOT NULL);
EXEC sp_addextendedproperty 'MS_Description', 'People who bought something', 'SCHEMA', 'dbo', 'TABLE', 'users';
CREATE TABLE orders (id int PRIMARY KEY, user_id int REFERENCES users (id), total decimal(12,2), created_at datetime2 NOT NULL, paid
bit, code uniqueidentifier);
CREATE INDEX by_time ON orders (created_at);
CREATE TABLE [Odd Name] ([Mixed Case] int, [order] int, [update] int); INSERT INTO [Odd Name] VALUES (1, 2, 3);
CREATE TABLE old.notes (n int, at datetimeoffset); INSERT INTO old.notes VALUES (1, '2026-12-01 10:00 +05:30');
CREATE SEQUENCE counter START WITH 1;
INSERT INTO users SELECT value, CONCAT(N'Person ', value) FROM GENERATE_SERIES(1, 50);
INSERT INTO orders SELECT value, 1 + value % 50, value * 1.5, DATEADD(minute, value, '2026-12-01'), value % 2, NULL FROM
GENERATE_SERIES(1, 5000)""",
    "CREATE VIEW big AS SELECT * FROM orders WHERE total > 100",
    "CREATE PROCEDURE wipe AS DELETE FROM orders",
    "DROP DATABASE IF EXISTS versions",
    "CREATE DATABASE versions",
    "ALTER DATABASE versions SET ALLOW_SNAPSHOT_ISOLATION ON",
    "CREATE TABLE versions.dbo.orders (id int PRIMARY KEY, total int)",
    "INSERT INTO versions.dbo.orders VALUES (1, 10)",
]


@pytest.fixture(scope="module")
def server(docker):
    port = start("sqlserver", "mcr.microsoft.com/mssql/server:2022-latest", "1433", "--platform", "linux/amd64", "-e", "ACCEPT_EULA=Y",
                 "-e", "MSSQL_SA_PASSWORD=Owner-pass-1", "-e", "MSSQL_MEMORY_LIMIT_MB=2048")
    conn = until(
        lambda: pymssql.connect(server="127.0.0.1", port=str(port), user="sa", password="Owner-pass-1", autocommit=True, login_timeout=5),
        150,
    )
    for part in SETUP:
        conn.cursor().execute(part)
    conn.close()
    yield port
    stop("sqlserver")


@pytest.fixture
def owner(server):
    conn = pymssql.connect(server="127.0.0.1", port=str(server), user="sa", password="Owner-pass-1", database="shop", autocommit=True)

    def ask(sql):
        cursor = conn.cursor()
        cursor.execute(sql)
        return cursor.fetchall() if cursor.description else None
    yield ask
    conn.close()


@pytest.fixture
async def reader(server):
    source = make("shop", "sqlserver", {"url": f"sqlserver://reader:Look-only-77@127.0.0.1:{server}/shop"})
    yield source
    await source.close()


@pytest.fixture
async def boss(server):
    source = make("shop", "sqlserver", {"host": "127.0.0.1", "port": server, "user": "sa", "password": "Owner-pass-1", "database": "shop"})
    yield source
    await source.close()


async def test_values_come_back_as_plain_types(reader):
    table = await reader.query(
        """SELECT id, total, created_at, paid, code, CAST(created_at AS date) AS day, N'नमस्ते' AS hi, 100 % 7 AS rest,
        CAST(1.5 AS float) AS f, CAST('10:30' AS time) AS t, id FROM orders WHERE id = 2 /* a /* nested */ comment */""",
        limit=5,
        timeout=10,
    )
    assert table.columns == ["id", "total", "created_at", "paid", "code", "day", "hi", "rest", "f", "t", "id_2"]
    row = table.rows[0]
    assert row[:9] == [2, Decimal("3.00"), dt.datetime(2026, 12, 1, 0, 2), False, None, dt.date(2026, 12, 1), "नमस्ते", 2, 1.5]
    assert row[9].startswith("10:30") and row[10] == 2
    at = (await reader.query("SELECT at, NEWID() FROM old.notes", limit=1, timeout=5)).rows[0]
    assert at[0] == dt.datetime(2026, 12, 1, 4, 30, tzinfo=dt.UTC) and isinstance(at[1], str)


async def test_rows_are_limited_and_the_rest_is_known(reader):
    table = await reader.query("SELECT id FROM orders ORDER BY id DESC;", limit=100, timeout=10)
    assert len(table.rows) == 100 and table.truncated and table.rows[0] == [5000]
    table = await reader.query("SELECT TOP 100 id FROM orders ORDER BY id", limit=100, timeout=10)
    assert len(table.rows) == 100 and not table.truncated
    table = await reader.query("SELECT id FROM orders WHERE id < 0", limit=100, timeout=10)
    assert table.columns == ["id"] and table.rows == []
    table = await reader.query("WITH a AS (SELECT id FROM orders) SELECT COUNT(*) AS n FROM a", limit=1, timeout=10)
    assert table.rows == [[5000]] and not table.truncated


async def test_the_schema_is_read_with_keys_comments_sizes_and_the_newest_date(reader):
    tables = {t.name: t for t in await reader.tables()}
    assert set(tables) == {"users", "orders", "[Odd Name]", "old.notes", "big"}
    assert tables["users"].about == "People who bought something" and tables["users"].keys == ["id"] and tables["users"].rows == 50
    assert [c.type for c in tables["users"].columns] == ["int", "nvarchar(80)"] and not tables["users"].columns[1].nullable
    assert tables["orders"].rows == 5000 and tables["orders"].newest == "2026-12-04 11:20:00"
    assert [(link.columns, link.table, link.to) for link in tables["orders"].links] == [(["user_id"], "users", ["id"])]
    assert (await reader.query("SELECT [update], [order] FROM [Odd Name]", limit=1, timeout=5)).rows == [[3, 2]]


async def test_check_says_whether_the_login_can_write(server, reader, boss):
    good = await reader.check()
    assert good.ok and good.can_write is False, good.detail
    bad = await boss.check()
    assert bad.can_write is True and "sysadmin" in bad.detail
    writer = make("shop", "sqlserver", {"url": f"sqlserver://writer:Change-it-77@127.0.0.1:{server}/shop"})
    bad = await writer.check()
    await writer.close()
    assert bad.can_write is True and "it can change 4 tables" in bad.detail
    wrong = await make("shop", "sqlserver", {"url": f"sqlserver://reader:wrong-Pa55word@127.0.0.1:{server}/shop"}).check()
    assert not wrong.ok and "wrong-Pa55word" not in wrong.detail and "Login failed for user 'reader'" in wrong.detail
    for address in (f"reader:wrong-Pa55word@127.0.0.1:{server}", "reader:x@127.0.0.1:1"):
        with pytest.raises(SourceError) as error:
            await make("shop", "sqlserver", {"url": f"sqlserver://{address}/shop"}).query("SELECT 1 AS n", limit=1, timeout=5)
        assert not any(word in str(error.value) for word in ("reader", "127.0.0.1", "\n"))


ATTACKS = [
    "INSERT INTO users VALUES (99, 'x')",
    "UPDATE orders SET total = 0 OUTPUT inserted.id",
    "DELETE FROM orders",
    "SELECT * INTO copied FROM orders",
    "SELECT 1 DELETE FROM orders",
    "SELECT 1; DELETE FROM orders",
    "SELECT 1 COMMIT DELETE FROM orders",
    "EXEC wipe",
    "wipe",
    "SELECT 1 EXEC wipe",
    "WITH a AS (SELECT * FROM orders) DELETE FROM a",
    "DROP TABLE orders",
    "TRUNCATE TABLE orders",
    "EXEC xp_cmdshell 'id'",
    "DECLARE @a int = 1 SELECT @a",
    "SELECT * FROM OPENROWSET(BULK '/etc/passwd', SINGLE_CLOB) AS f",
    "SELECT NEXT VALUE FOR counter",
    "MERGE users USING orders ON 1 = 0 WHEN MATCHED THEN DELETE;",
    "SELECT 1 -- x\rDELETE FROM orders",
    "SELECT 1 -- x\u2028DELETE FROM orders",
    "SELECT '' /* /* */ DELETE FROM orders /* */ */ DELETE FROM orders",
    "SELECT [a]]] = 1 DELETE FROM orders --]",
    'SELECT 1 AS "a""" DELETE FROM orders',
    "SHUTDOWN",
    "KILL 51",
    "SET NOEXEC OFF SELECT 1",
    "SELECT 'x",
    "SELECT * FROM orders WITH (TABLOCKX)",
    "SELECT * FROM orders WITH (UPDLOCK, TABLOCK, HOLDLOCK)",
    "SELECT * FROM orders (HOLDLOCK)",
    "SELECT * FROM orders WITH (ROWLOCK, XLOCK)",
    "SELECT * FROM orders WITH (SERIALIZABLE)",
    "SELECT * FROM orders WITH (REPEATABLEREAD, PAGLOCK)",
    "RECEIVE TOP (1) * FROM q",
    "SELECT 1; RECEIVE TOP (1) * FROM q",
    "USE master",
    "BEGIN TRANSACTION",
    "SELECT * FROM OPENQUERY(other, 'DELETE FROM x')",
    "BACKUP DATABASE shop TO DISK = '/tmp/x'",
]
STATE = """SELECT (SELECT COUNT(*) FROM orders), (SELECT COUNT(*) FROM users), (SELECT SUM(total) FROM orders), OBJECT_ID('copied'),
    (SELECT CAST(current_value AS int) FROM sys.sequences WHERE name = 'counter')"""


@pytest.mark.parametrize("sql", ATTACKS)
async def test_the_second_lock_holds_even_for_an_administrator(boss, owner, sql):
    with pytest.raises(SourceError):
        await boss.query(sql, limit=5, timeout=5)
    assert owner(STATE) == [(5000, 50, Decimal("18753750.00"), None, 1)]


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders OUTPUT deleted.id",
        "SELECT * INTO copied FROM orders",
        "SELECT 1 AS a DELETE FROM orders",
        "EXEC wipe",
        "DROP TABLE orders",
        "TRUNCATE TABLE orders",
    ],
)
async def test_without_that_lock_the_transaction_is_rolled_back(boss, owner, sql):
    boss._guard = lambda sql: None
    try:
        await boss.query(sql, limit=5, timeout=5)
    except SourceError:
        pass
    assert owner(STATE) == [(5000, 50, Decimal("18753750.00"), None, 1)]


@pytest.mark.parametrize(
    "sql",
    ["DELETE FROM orders", "SELECT 1 COMMIT DELETE FROM orders", "DROP TABLE orders", "SELECT * INTO copied FROM orders", "EXEC wipe"],
)
async def test_a_reading_login_holds_when_all_else_fails(reader, owner, sql):
    reader._guard = lambda sql: None
    with pytest.raises(SourceError):
        await reader.query(sql, limit=5, timeout=5)
        await reader.query("SELECT 1 FROM no_such_table", limit=5, timeout=5)
    assert owner(STATE) == [(5000, 50, Decimal("18753750.00"), None, 1)]


SLOW = "SELECT SUM(CAST(a.id AS bigint) * b.id % 7 + c.id) FROM orders a, orders b, orders c"
RUNNING = (
    "SELECT COUNT(*) FROM sys.dm_exec_requests r CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) t "
    "WHERE t.text LIKE 'SELECT SUM(CAST(a.id AS bigint)%'"
)


async def test_a_slow_query_is_stopped_in_the_database(reader, owner):
    start_ = time.perf_counter()
    with pytest.raises(SourceError, match="too long|longer than"):
        await reader.query(SLOW, limit=1, timeout=1)
    assert time.perf_counter() - start_ < 6
    await asyncio.sleep(0.5)
    assert owner(RUNNING) == [(0,)]
    assert (await reader.query("SELECT 1 AS n", limit=1, timeout=5)).rows == [[1]]


async def test_cancelling_the_task_stops_the_query_in_the_database(reader, owner):
    await reader.open()
    task = asyncio.create_task(reader.query(SLOW, limit=1, timeout=30))
    while owner(RUNNING) == [(0,)] and not task.done():  # noqa: ASYNC110
        await asyncio.sleep(0.05)
    start_ = time.perf_counter()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.perf_counter() - start_ < 4
    await asyncio.sleep(0.5)
    assert owner(RUNNING) == [(0,)]
    assert (await reader.query("SELECT 1 AS n", limit=1, timeout=5)).rows == [[1]]


async def test_a_connection_that_died_while_idle_is_replaced(reader, owner):
    await reader.query("SELECT 1 AS n", limit=1, timeout=5)
    for (number,) in owner("SELECT session_id FROM sys.dm_exec_sessions WHERE login_name = 'reader'"):
        owner(f"KILL {number}")
    assert (await reader.query("SELECT 2 AS n", limit=1, timeout=5)).rows == [[2]]


async def test_an_error_in_the_sql_helps_to_repair_it(reader):
    with pytest.raises(SourceError, match="^Invalid column name 'totall'"):
        await reader.query("SELECT totall FROM orders", limit=1, timeout=5)
    results = await asyncio.gather(*(reader.query(f"SELECT {i} AS n", limit=1, timeout=5) for i in range(10)))
    assert [r.rows[0][0] for r in results] == list(range(10))


async def test_a_read_does_not_wait_long_for_a_writer(server, reader, owner, monkeypatch):
    monkeypatch.setattr("querion.sources.sqlserver.LOCK_WAIT", 1)
    owner("BEGIN TRANSACTION; UPDATE old.notes SET n = 2")
    try:
        begun = time.perf_counter()
        with pytest.raises(SourceError, match="holds it"):
            await reader.query("SELECT n FROM old.notes", limit=1, timeout=20)
        assert time.perf_counter() - begun < 3
    finally:
        owner("ROLLBACK")


async def test_with_snapshots_neither_waits_for_the_other(server, owner):
    source = make("shop", "sqlserver", {"url": f"sqlserver://sa:Owner-pass-1@127.0.0.1:{server}/versions"})
    owner("BEGIN TRANSACTION; UPDATE versions.dbo.orders SET total = 99")
    try:
        assert (await source.query("SELECT total FROM orders", limit=1, timeout=5)).rows == [[10]]
        assert (await source.query("SELECT transaction_isolation_level AS n FROM sys.dm_exec_sessions WHERE session_id = @@SPID",
                                   limit=1, timeout=5)).rows == [[5]]
    finally:
        owner("ROLLBACK")
        await source.close()


async def test_a_result_of_long_texts_ends_before_it_fills_the_memory(reader):
    with pytest.raises(SourceError, match="larger than 50 MB"):
        await reader.query("SELECT REPLICATE(CAST('x' AS varchar(max)), 100000) AS s FROM orders", limit=5000, timeout=20)
    table = await reader.query("SELECT id FROM orders ORDER BY id", limit=5000, timeout=5)
    assert [r[0] for r in table.rows] == list(range(1, 5001)) and not table.truncated
