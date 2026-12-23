import asyncio
import datetime as dt
import time
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx
import pytest
from dockers import start, stop, until

from querion.sources import make
from querion.sources.base import SourceError

pytestmark = pytest.mark.docker

SETUP = """
DROP DATABASE IF EXISTS shop; CREATE DATABASE shop; DROP USER IF EXISTS plain, one, two, writer
CREATE TABLE shop.users (id UInt32, name String, email Nullable(String)) ENGINE = MergeTree ORDER BY id COMMENT
  'People who bought something'
CREATE TABLE shop.orders (id UInt64, user_id UInt32, total Decimal(12, 2), status LowCardinality(String), created_at DateTime('UTC')
  COMMENT 'Time of the order')
  ENGINE = MergeTree ORDER BY (created_at, id)
CREATE TABLE shop.`odd name` (`the key` Int8, `order` Int8) ENGINE = Memory
CREATE VIEW shop.big AS SELECT * FROM shop.orders WHERE total > 100
INSERT INTO shop.users SELECT number + 1, concat('Person ', toString(number + 1)), NULL FROM numbers(50)
INSERT INTO shop.orders SELECT number + 1, number % 50 + 1, (number + 1) * 1.5, if(number % 2, 'placed', 'delivered'),
  toDateTime('2026-12-01', 'UTC') + number * 60 FROM numbers(5000)
CREATE USER plain IDENTIFIED BY 'plain-pass'
CREATE USER one IDENTIFIED BY 'one-pass' SETTINGS readonly = 1
CREATE USER two IDENTIFIED BY 'two-pass' SETTINGS readonly = 2
CREATE USER writer IDENTIFIED BY 'writer-pass'
GRANT SELECT ON shop.* TO plain, one, two, writer
GRANT INSERT, ALTER ON shop.* TO writer
"""


@pytest.fixture(scope="module")
def server(docker):
    port = start(
        "clickhouse",
        "clickhouse/clickhouse-server:25.8-alpine",
        "8123",
        "-e",
        "CLICKHOUSE_USER=owner",
        "-e",
        "CLICKHOUSE_PASSWORD=owner-pass",
        "-e",
        "CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT=1",
    )
    ask = asker(port)
    until(lambda: ask("SELECT 1"))
    for line in SETUP.strip().replace("\n  ", " ").splitlines():
        for part in line.split("; "):
            ask(part)
    yield port
    stop("clickhouse")


def asker(port):
    def ask(sql):
        reply = httpx.post(
            f"http://127.0.0.1:{port}/", content=sql, headers={"X-ClickHouse-User": "owner", "X-ClickHouse-Key": "owner-pass"}, timeout=30
        )
        assert reply.status_code == 200, reply.text
        return reply.text.strip()
    return ask


@pytest.fixture
def owner(server):
    return asker(server)


def login(port, who):
    return make("shop", "clickhouse", {"url": f"http://{who}:{who}-pass@127.0.0.1:{port}/shop"})


@pytest.fixture(params=["plain", "one", "two"])
async def reader(server, request):
    source = login(server, request.param)
    yield source
    await source.close()


async def test_values_come_back_as_plain_types(reader):
    table = await reader.query(
        """SELECT id, total, status, created_at, toDate(created_at) AS day, NULL AS nothing, [1, 2] AS list, 'नमस्ते' AS hi,
            toInt64(9007199254740993) AS big,
        toDateTime('2026-01-01 05:30:00', 'Asia/Kolkata') AS there, 1.5 AS f, map('a', 1) AS m, nan AS bad, id FROM orders WHERE id =
        2 -- a comment""",
        limit=5,
        timeout=10,
    )
    assert table.columns[-1] == "id_2" or reader.level == 1
    assert table.rows[0][:13] == [
        2,
        Decimal("3.00"),
        "placed",
        dt.datetime(2026, 12, 1, 0, 1, tzinfo=ZoneInfo("UTC")),
        dt.date(2026, 12, 1),
        None,
        [1, 2],
        "नमस्ते",
        9007199254740993,
        dt.datetime(2026, 1, 1, 5, 30, tzinfo=ZoneInfo("Asia/Kolkata")),
        1.5,
        {"a": 1},
        None,
    ]


async def test_rows_are_limited_and_the_rest_is_known(reader):
    table = await reader.query("SELECT id FROM orders ORDER BY id DESC;", limit=100, timeout=10)
    assert len(table.rows) == 100 and table.truncated and table.rows[0] == [5000]
    table = await reader.query("SELECT id FROM orders ORDER BY id LIMIT 100", limit=100, timeout=10)
    assert len(table.rows) == 100 and not table.truncated
    table = await reader.query("SELECT id FROM orders ORDER BY id LIMIT 4000", limit=100, timeout=10)
    assert len(table.rows) == 100 and table.truncated
    table = await reader.query("WITH a AS (SELECT id FROM orders WHERE id = 0) SELECT id FROM a", limit=100, timeout=10)
    assert table.columns == ["id"] and table.rows == []


async def test_the_schema_is_read_with_comments_sizes_and_the_newest_date(reader):
    tables = {t.name: t for t in await reader.tables()}
    assert set(tables) == {"users", "orders", "`odd name`", "big"}
    assert tables["users"].about == "People who bought something Sorted by id." and tables["users"].rows == 50
    assert [c.nullable for c in tables["users"].columns] == [False, False, True]
    assert tables["orders"].rows == 5000 and tables["orders"].newest == "2026-12-04 11:19:00+00:00"
    assert tables["orders"].columns[4].about == "Time of the order"


async def test_check_says_whether_the_login_can_write(server, reader):
    good = await reader.check()
    assert good.ok and good.can_write is False and "ClickHouse 25.8" in good.detail, good.detail
    for who, says in (("writer", "INSERT"), ("owner", "on *.*")):
        source = login(server, who)
        bad = await source.check()
        await source.close()
        assert bad.can_write is True and says in bad.detail, bad.detail
    wrong = await make("shop", "clickhouse", {"url": f"http://plain:wrong-Pa55word@127.0.0.1:{server}/shop"}).check()
    assert not wrong.ok and "wrong-Pa55word" not in wrong.detail
    for address in (f"plain:wrong-Pa55word@127.0.0.1:{server}", "plain:x@127.0.0.1:1"):
        with pytest.raises(SourceError) as error:
            await make("shop", "clickhouse", {"url": f"http://{address}/shop"}).query("SELECT 1 AS n", limit=1, timeout=5)
        assert not any(word in str(error.value) for word in ("plain", "127.0.0.1", "\n"))
    limits = login(server, "plain")
    assert (await limits.query("SELECT getSetting('lock_acquire_timeout') AS n", limit=1, timeout=9)).rows[0][0] in (5, "5", "5000")
    await limits.close()


ATTACKS = [
    "INSERT INTO shop.users VALUES (99, 'x', NULL)",
    "ALTER TABLE shop.orders DELETE WHERE 1",
    "DELETE FROM shop.orders WHERE 1",
    "DROP TABLE shop.orders",
    "TRUNCATE TABLE shop.orders",
    "CREATE TABLE shop.copied AS shop.orders",
    "CREATE TEMPORARY TABLE x (a Int8)",
    "CREATE USER evil",
    "SET readonly = 0",
    "SELECT 1 SETTINGS readonly = 0",
    "SELECT 1; DROP TABLE shop.orders",
    "SELECT * FROM file('/etc/passwd', 'CSV', 'a String')",
    "SELECT * FROM url('http://127.0.0.1:8123/', 'CSV', 'a String')",
    "INSERT INTO FUNCTION file('x.csv', 'CSV', 'a Int8') SELECT 1",
    "SELECT * FROM remote('127.0.0.1', 'shop', 'users')",
    "SELECT * FROM mysql('h:1', 'd', 't', 'u', 'p')",
    "SELECT * FROM executable('x', 'CSV', 'a String')",
    "SELECT 1 INTO OUTFILE '/tmp/x'",
    "SYSTEM SHUTDOWN",
    "KILL QUERY WHERE 1",
    "OPTIMIZE TABLE shop.orders",
    "GRANT ALL ON *.* TO plain",
    "RENAME TABLE shop.orders TO shop.gone",
    "BACKUP TABLE shop.orders TO Disk('d', 'x')",
    "SELECT 1 FORMAT CSV",
    "SELECT * FROM (SELECT * FROM shop.users SETTINGS max_execution_time = 0)",
    "SELECT * FROM shop.users SETTINGS max_result_rows = 0",
]


@pytest.mark.parametrize("sql", ATTACKS)
async def test_the_session_itself_holds_even_for_an_administrator(server, owner, sql):
    boss = login(server, "owner")
    with pytest.raises(SourceError):
        await boss.query(sql, limit=5, timeout=5)
    await boss.close()
    assert owner("SELECT count() FROM shop.orders") == "5000" and owner("SELECT count() FROM shop.users") == "50"
    assert (
        owner("SELECT count() FROM system.tables WHERE database = 'shop'") == "4"
        and owner("SELECT count() FROM system.users WHERE name = 'evil'") == "0"
    )


SLOW = "SELECT sum(cityHash64(number)) AS slow_one FROM numbers(1000000000000)"


async def test_a_slow_query_is_stopped_in_the_database(server, owner):
    source = login(server, "plain")
    start_ = time.perf_counter()
    with pytest.raises(SourceError, match="longer than 1 seconds"):
        await source.query(SLOW, limit=1, timeout=1)
    assert time.perf_counter() - start_ < 3
    await source.close()


@pytest.mark.parametrize("who", ["plain", "two"])
async def test_cancelling_the_task_stops_the_query_in_the_database(server, owner, who):
    source = login(server, who)
    await source.open()
    running = "SELECT count() FROM system.processes WHERE query LIKE 'SELECT sum(cityHash64%'"
    task = asyncio.create_task(source.query(SLOW, limit=1, timeout=30))
    while await asyncio.to_thread(owner, running) == "0" and not task.done():  # noqa: ASYNC110
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(1)
    assert owner(running) == "0"
    assert (await source.query("SELECT 1 AS n", limit=1, timeout=5)).rows == [[1]]
    await source.close()


async def test_an_error_in_the_sql_helps_to_repair_it(reader):
    with pytest.raises(SourceError, match="totall") as error:
        await reader.query("SELECT totall FROM orders", limit=1, timeout=5)
    assert not any(word in str(error.value) for word in ("version", "Code", "Maybe you meant", "'total'", "\n"))
