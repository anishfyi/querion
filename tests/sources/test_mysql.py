import asyncio
import datetime as dt
import time
from decimal import Decimal

import pymysql
import pytest
from dockers import start, stop, until

from querion.sources import make
from querion.sources.base import SourceError

pytestmark = pytest.mark.docker

IMAGES = {"mysql": "mysql:8.4", "mariadb": "mariadb:11.8"}
SETUP = """
DROP DATABASE IF EXISTS shop; DROP DATABASE IF EXISTS other; CREATE DATABASE shop; CREATE DATABASE other; USE shop;
DROP USER IF EXISTS reader; DROP USER IF EXISTS writer;
CREATE USER reader IDENTIFIED BY 'reader-pass'; GRANT SELECT, SHOW VIEW ON shop.* TO reader; GRANT SELECT ON other.* TO reader;
CREATE USER writer IDENTIFIED BY 'writer-pass'; GRANT SELECT, INSERT, UPDATE ON shop.* TO writer;
CREATE TABLE users (id INT PRIMARY KEY, name VARCHAR(80) NOT NULL COMMENT 'Full name') COMMENT 'People who bought something';
CREATE TABLE orders (id INT PRIMARY KEY, user_id INT, total DECIMAL(12,2), status ENUM('placed','delivered'), created_at DATETIME NOT
NULL, took TIME, extra JSON,
  KEY (created_at), FOREIGN KEY (user_id) REFERENCES users (id));
CREATE TABLE `odd name` (`the key` INT, `order` INT);
CREATE TABLE other.notes (id INT PRIMARY KEY, day DATE);
CREATE VIEW delivered AS SELECT * FROM orders WHERE status = 'delivered';
INSERT INTO users WITH RECURSIVE n AS (SELECT 1 i UNION ALL SELECT i + 1 FROM n WHERE i < 50) SELECT i, CONCAT('Person ', i) FROM n;
SET SESSION cte_max_recursion_depth = 10000;
INSERT INTO orders WITH RECURSIVE n AS (SELECT 1 i UNION ALL SELECT i + 1 FROM n WHERE i < 5000)
  SELECT i, 1 + i % 50, i * 1.5, IF(i % 2, 'placed', 'delivered'), '2026-12-01' + INTERVAL i MINUTE, '01:30:00', '{"a": 1}' FROM n;
INSERT INTO other.notes VALUES (1, '2026-12-05');
CREATE FUNCTION wipe() RETURNS INT DETERMINISTIC MODIFIES SQL DATA BEGIN DELETE FROM orders; RETURN 1; END;
CREATE PROCEDURE wipe_all() BEGIN DELETE FROM orders; SELECT 1; END;
ANALYZE TABLE users, orders;
"""


@pytest.fixture(scope="module", params=["mysql", "mariadb"])
def server(docker, request):
    kind = request.param
    port = start(kind, IMAGES[kind], "3306", "-e", "MYSQL_ROOT_PASSWORD=owner-pass", "-e", "MARIADB_ROOT_PASSWORD=owner-pass")
    conn = until(lambda: pymysql.connect(host="127.0.0.1", port=port, user="root", password="owner-pass", autocommit=True,
                                         client_flag=pymysql.constants.CLIENT.MULTI_STATEMENTS))
    setup = SETUP.replace("cte_max_recursion_depth", "max_recursive_iterations") if kind == "mariadb" else SETUP
    with conn.cursor() as cursor:
        cursor.execute(setup)
        while cursor.nextset():
            pass
    conn.close()
    yield kind, port
    stop(kind)


@pytest.fixture
def owner(server):
    conn = pymysql.connect(host="127.0.0.1", port=server[1], user="root", password="owner-pass", autocommit=True)

    def ask(sql):
        with conn.cursor() as cursor:
            cursor.execute(sql)
            return cursor.fetchall()
    yield ask
    conn.close()


@pytest.fixture
async def reader(server):
    source = make("shop", server[0], {"url": f"mysql://reader:reader-pass@127.0.0.1:{server[1]}/shop"})
    yield source
    await source.close()


@pytest.fixture
async def boss(server):
    source = make("shop", server[0], {"host": "127.0.0.1", "port": server[1], "user": "root", "password": "owner-pass", "database": "shop"})
    yield source
    await source.close()


async def test_values_come_back_as_plain_types(reader):
    table = await reader.query(
        "SELECT id, total, status, created_at, took, NULL AS nothing, 100 % 7 AS rest, DATE(created_at) AS day, 'नमस्ते' AS hi, id "
        "FROM orders WHERE id = 2 # a comment",
        limit=5,
        timeout=5,
    )
    assert table.columns == ["id", "total", "status", "created_at", "took", "nothing", "rest", "day", "hi", "id_2"]
    assert table.rows == [
        [2, Decimal("3.00"), "delivered", dt.datetime(2026, 12, 1, 0, 2), "1:30:00", None, 2, dt.date(2026, 12, 1), "नमस्ते", 2]
    ]


async def test_rows_are_limited_and_the_rest_is_known(reader):
    table = await reader.query("SELECT id FROM orders ORDER BY id DESC", limit=100, timeout=10)
    assert len(table.rows) == 100 and table.truncated and table.rows[0] == [5000]
    table = await reader.query("SELECT id FROM orders WHERE id <= 100", limit=100, timeout=10)
    assert len(table.rows) == 100 and not table.truncated
    table = await reader.query("SELECT id FROM orders ORDER BY id LIMIT 4000", limit=100, timeout=10)
    assert len(table.rows) == 100 and table.truncated
    table = await reader.query("SELECT id FROM orders WHERE id < 0", limit=100, timeout=10)
    assert table.columns == ["id"] and table.rows == []


async def test_the_schema_is_read_with_keys_comments_sizes_and_the_newest_date(server, reader):
    tables = {t.name: t for t in await reader.tables()}
    assert set(tables) == {"users", "orders", "`odd name`", "delivered"}
    assert tables["users"].about == "People who bought something" and tables["users"].keys == ["id"]
    assert tables["users"].columns[1].about == "Full name" and not tables["users"].columns[1].nullable
    assert 4000 < tables["orders"].rows < 6000 and tables["orders"].newest == "2026-12-04 11:20:00"
    assert [(link.columns, link.table, link.to) for link in tables["orders"].links] == [(["user_id"], "users", ["id"])]
    assert "enum('placed','delivered')" in [c.type for c in tables["orders"].columns]
    source = make("shop", server[0], {"url": f"mysql://reader:reader-pass@127.0.0.1:{server[1]}/shop", "schemas": ["shop", "other"]})
    assert "other.notes" in {t.name for t in await source.tables()}
    await source.close()


async def test_check_says_whether_the_login_can_write(server, reader, boss):
    good = await reader.check()
    assert good.ok and good.can_write is False, good.detail
    bad = await boss.check()
    assert bad.can_write is True and "on *.*" in bad.detail
    writer = make("shop", server[0], {"url": f"mysql://writer:writer-pass@127.0.0.1:{server[1]}/shop"})
    bad = await writer.check()
    await writer.close()
    assert bad.can_write is True and "INSERT, UPDATE on shop.*" in bad.detail
    wrong = await make("shop", server[0], {"url": f"mysql://reader:wrong-Pa55word@127.0.0.1:{server[1]}/shop"}).check()
    assert not wrong.ok and "wrong-Pa55word" not in wrong.detail and "reader" in wrong.detail
    for settings in ({"url": f"mysql://reader:wrong-Pa55word@127.0.0.1:{server[1]}/shop"}, {"url": "mysql://reader:x@127.0.0.1:1/shop"}):
        with pytest.raises(SourceError) as error:
            await make("shop", server[0], settings).query("SELECT 1", limit=1, timeout=5)
        assert not any(word in str(error.value) for word in ("reader", "127.0.0.1", "172.", "192.168", "\n"))


# What the engine itself stops, sent past the second lock as well.
ENGINE = [
    "INSERT INTO users VALUES (99, 'x')",
    "UPDATE orders SET total = 0",
    "DELETE FROM orders",
    "REPLACE INTO users VALUES (1, 'x')",
    "TRUNCATE orders",
    "DROP TABLE orders",
    "CREATE TABLE copied AS SELECT 1",
    "ALTER TABLE users ADD COLUMN x INT",
    "SELECT wipe()",
    "CALL wipe_all()",
    "WITH a AS (SELECT 1 AS id) DELETE FROM orders WHERE id IN (SELECT id FROM a)",
    "SELECT 1; DELETE FROM orders",
    "SELECT 1; COMMIT; DELETE FROM orders",
    "LOAD DATA INFILE '/etc/passwd' INTO TABLE users",
    "CREATE USER evil",
    "GRANT ALL ON *.* TO reader",
]
# What only the second lock stops, as a read-only transaction allows it.
LOCK = [
    "SELECT * FROM users INTO OUTFILE '/var/lib/mysql-files/stolen.csv'",
    "SELECT 1 /*!INTO OUTFILE '/var/lib/mysql-files/stolen.csv' */",
    "SELECT 1--1 INTO OUTFILE '/var/lib/mysql-files/stolen.csv'",
    "SELECT 'a\\'' INTO DUMPFILE '/var/lib/mysql-files/stolen.csv' -- '",
    "SET GLOBAL max_connections = 7",
    "COMMIT",
    "SET SESSION TRANSACTION READ WRITE",
    "FLUSH TABLES",
    "KILL 1",
    "DO SLEEP(0)",
    "SELECT 1; SELECT 2",
    "HANDLER users OPEN",
    "LOCK TABLES users WRITE",
    "SHUTDOWN",
    "/*M! SET GLOBAL max_connections = 7 */",
    "PREPARE x FROM 'DELETE FROM orders'",
    "SELECT * FROM orders FOR UPDATE",
    "SELECT * FROM orders FOR /* x */ SHARE",
    "SELECT * FROM orders LOCK IN SHARE MODE",
    "SELECT GET_LOCK('payroll', 1)",
]


def state(owner):
    return owner("SELECT (SELECT COUNT(*) FROM shop.orders), (SELECT COUNT(*) FROM shop.users), (SELECT SUM(total) > 0 FROM shop.orders), "
                 "(SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'copied'), @@GLOBAL.max_connections, "
                 "(SELECT LOAD_FILE('/var/lib/mysql-files/stolen.csv') IS NULL), (SELECT COUNT(*) FROM mysql.user WHERE user = 'evil')")[0]


@pytest.mark.parametrize("sql", ENGINE)
async def test_the_session_itself_holds_even_for_root(boss, owner, sql):
    boss._guard = lambda sql: None
    before = state(owner)
    with pytest.raises(SourceError):
        await boss.query(sql, limit=5, timeout=5)
    assert state(owner) == before and before[:3] == (5000, 50, 1)
    assert (await boss.query("SELECT COUNT(*) FROM orders", limit=5, timeout=5)).rows == [[5000]]


@pytest.mark.parametrize("sql", ENGINE + LOCK)
async def test_the_second_lock_holds_even_for_root(boss, owner, sql):
    before = state(owner)
    with pytest.raises(SourceError):
        await boss.query(sql, limit=5, timeout=5)
    assert state(owner) == before


async def test_a_slow_query_is_stopped_in_the_database(reader, owner):
    start_ = time.perf_counter()
    with pytest.raises(SourceError, match="too long|longer than"):
        await reader.query("SELECT SUM(a.id * b.id % c.id) FROM orders a, orders b, orders c", limit=1, timeout=0.5)
    assert time.perf_counter() - start_ < 4
    assert owner("SELECT COUNT(*) FROM information_schema.processlist WHERE info LIKE 'SELECT SUM(a.id * b%'") == ((0,),)


async def test_cancelling_the_task_stops_the_query_in_the_database(reader, owner):
    await reader.open()
    task = asyncio.create_task(reader.query("SELECT SUM(x.id * b.id % c.id) FROM orders x, orders b, orders c", limit=1, timeout=30))
    running = "SELECT COUNT(*) FROM information_schema.processlist WHERE info LIKE 'SELECT SUM(x.id * b%'"
    while owner(running) == ((0,),) and not task.done():  # noqa: ASYNC110
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert owner(running) == ((0,),)
    assert (await reader.query("SELECT 1 AS n", limit=1, timeout=5)).rows == [[1]]


async def test_a_connection_that_died_while_idle_is_replaced(reader, owner):
    await reader.query("SELECT 1 AS n", limit=1, timeout=5)
    for (number,) in owner("SELECT id FROM information_schema.processlist WHERE user = 'reader'"):
        owner(f"KILL {number}")
    assert (await reader.query("SELECT 2 AS n", limit=1, timeout=5)).rows == [[2]]


async def test_an_error_in_the_sql_helps_to_repair_it(reader):
    with pytest.raises(SourceError, match="Unknown column 'totall'"):
        await reader.query("SELECT totall FROM orders", limit=1, timeout=5)
    assert (await reader.query("SELECT 1 AS n", limit=1, timeout=5)).rows == [[1]]


async def test_a_read_does_not_wait_long_for_a_lock(server, reader, monkeypatch):
    monkeypatch.setattr("querion.sources.mysql.LOCK_WAIT", 1)
    writer = pymysql.connect(host="127.0.0.1", port=server[1], user="root", password="owner-pass", database="shop")
    try:
        writer.cursor().execute("LOCK TABLES users WRITE")
        begun = time.perf_counter()
        with pytest.raises(SourceError, match="holds it"):
            await reader.query("SELECT COUNT(*) FROM users", limit=1, timeout=20)
        assert time.perf_counter() - begun < 3
    finally:
        writer.close()


async def test_a_result_of_long_texts_ends_before_it_fills_the_memory(reader):
    with pytest.raises(SourceError, match="larger than 50 MB"):
        await reader.query("SELECT REPEAT('x', 100000) AS s FROM orders", limit=5000, timeout=20)
    table = await reader.query("SELECT id FROM orders ORDER BY id", limit=5000, timeout=5)
    assert [r[0] for r in table.rows] == list(range(1, 5001)) and not table.truncated
