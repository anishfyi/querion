import asyncio
import datetime as dt
import time
from decimal import Decimal

import asyncpg
import pytest
from dockers import start, stop

from querion.sources import make
from querion.sources.base import SourceError

pytestmark = pytest.mark.docker

SETUP = """
DROP SCHEMA IF EXISTS shop CASCADE; DROP SCHEMA IF EXISTS "Odd Name" CASCADE; DROP SCHEMA public CASCADE; CREATE SCHEMA public;
DO $$ BEGIN CREATE ROLE reader LOGIN PASSWORD 'reader-pass'; EXCEPTION WHEN duplicate_object THEN END $$;
DO $$ BEGIN CREATE ROLE writer LOGIN PASSWORD 'writer-pass'; EXCEPTION WHEN duplicate_object THEN END $$;
CREATE SCHEMA shop; CREATE SCHEMA "Odd Name";
CREATE TYPE shop.status AS ENUM ('placed', 'delivered', 'returned');
CREATE TABLE users (id int PRIMARY KEY, name text NOT NULL, email text);
COMMENT ON TABLE users IS 'People who bought something'; COMMENT ON COLUMN users.email IS 'Work address';
CREATE TABLE shop.orders (id bigint PRIMARY KEY, user_id int REFERENCES users, total numeric(12,2), status shop.status, created_at
timestamptz NOT NULL, extra jsonb);
CREATE INDEX ON shop.orders (created_at);
CREATE TABLE shop.lines (order_id bigint REFERENCES shop.orders, position int, sku text, PRIMARY KEY (order_id, position));
CREATE TABLE shop.events (day date NOT NULL, n int) PARTITION BY RANGE (day);
CREATE TABLE shop.events_2026 PARTITION OF shop.events FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');
CREATE TABLE "Odd Name"."Table One" ("Mixed Case" int, "order" int);
CREATE TABLE secret_salaries (id int, salary int);
CREATE VIEW shop.delivered AS SELECT * FROM shop.orders WHERE status = 'delivered';
INSERT INTO users SELECT g, 'Person ' || g, 'p' || g || '@example.com' FROM generate_series(1, 50) g;
INSERT INTO shop.orders SELECT g, 1 + g % 50, g * 1.5, (ARRAY['placed','delivered','returned'])[1 + g % 3]::shop.status,
  '2026-12-01'::timestamptz + g * interval '1 minute', '{"a": [1, 2]}' FROM generate_series(1, 10000) g;
INSERT INTO shop.events SELECT '2026-03-01'::date + g % 100, g FROM generate_series(1, 1000) g;
INSERT INTO "Odd Name"."Table One" VALUES (1, 2);
CREATE FUNCTION wipe() RETURNS int LANGUAGE sql SECURITY DEFINER AS $$ DELETE FROM shop.lines; UPDATE shop.orders SET total = 0;
SELECT 1 $$;
CREATE SEQUENCE counter;
GRANT USAGE ON SCHEMA public, shop, "Odd Name" TO reader, writer;
GRANT SELECT ON ALL TABLES IN SCHEMA shop, "Odd Name" TO reader; GRANT SELECT (id, name) ON users TO reader;
GRANT ALL ON ALL TABLES IN SCHEMA public, shop TO writer; GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO writer, reader;
ANALYZE;
"""


@pytest.fixture(scope="module")
def server(docker):
    port = start("postgres", "postgres:17-alpine", "5432", "-e", "POSTGRES_PASSWORD=owner-pass", command=("-c", "fsync=off"))

    async def fill():
        for _ in range(120):
            try:
                conn = await asyncpg.connect(f"postgresql://postgres:owner-pass@127.0.0.1:{port}/postgres")
                break
            except (OSError, asyncpg.PostgresError):
                await asyncio.sleep(0.5)
        await conn.execute(SETUP)
        await conn.close()
    asyncio.run(fill())
    yield port
    stop("postgres")


def url(port, who="reader", password=None):
    return f"postgresql://{who}:{password or who + '-pass'}@127.0.0.1:{port}/postgres"


@pytest.fixture
async def reader(server):
    source = make("shop", "postgres", {"url": url(server)})
    yield source
    await source.close()


@pytest.fixture(params=["postgres", "redshift"])
async def boss(server, request):
    """The worst case: the guard has failed and the login may do anything."""
    source = make("shop", request.param, {"url": url(server, "postgres", "owner-pass")})
    yield source
    await source.close()


@pytest.fixture
async def owner(server):
    conn = await asyncpg.connect(url(server, "postgres", "owner-pass"))
    yield conn
    await conn.close()


async def test_values_come_back_as_plain_types(reader):
    table = await reader.query(
        """SELECT 1 AS n, 1.50::numeric AS d, 'x' AS t, date '2026-12-01' AS day, timestamptz '2026-12-01 10:00+00' AS at, true AS b,
            NULL AS nothing,
        'placed'::shop.status AS s, '{"a":1}'::jsonb AS j, ARRAY[1,2] AS list, '\\x00ff'::bytea AS raw, interval '90 minutes' AS
        took, 'NaN'::float8 AS bad,
        gen_random_uuid() AS u, int4range(1, 5) AS r, 1 AS n""",
        limit=5,
        timeout=5,
    )
    row = dict(zip(table.columns, table.rows[0]))
    assert row.pop("u").count("-") == 4
    assert row == {
        "n": 1,
        "d": Decimal("1.50"),
        "t": "x",
        "day": dt.date(2026, 12, 1),
        "at": dt.datetime(2026, 12, 1, 10, tzinfo=dt.UTC),
        "b": True,
        "nothing": None,
        "s": "placed",
        "j": '{"a": 1}',
        "list": [1, 2],
        "raw": "0x00ff",
        "took": "1:30:00",
        "bad": None,
        "r": row["r"],
        "n_2": 1,
    }
    assert isinstance(row["r"], str)
    assert table.source == "shop" and table.seconds > 0


@pytest.mark.parametrize("kind", ["postgres", "redshift"])
async def test_rows_are_limited_and_the_rest_is_known(server, kind):
    source = make("shop", kind, {"url": url(server)})
    table = await source.query("SELECT id FROM shop.orders ORDER BY id DESC;", limit=1500, timeout=10)
    assert len(table.rows) == 1500 and table.truncated and table.rows[0] == [10000]
    table = await source.query("SELECT id FROM shop.orders WHERE id <= 1500 -- the first ones", limit=1500, timeout=10)
    assert len(table.rows) == 1500 and not table.truncated
    table = await source.query("SELECT id, total FROM shop.orders WHERE false", limit=10, timeout=10)
    assert table.columns == ["id", "total"] and table.rows == [] and not table.truncated
    start_ = time.perf_counter()
    table = await source.query("SELECT a.id FROM shop.orders a, shop.orders b, shop.orders c", limit=10, timeout=10)
    if kind == "postgres":                                        # a cursor stops early, whatever the query would give in full
        assert time.perf_counter() - start_ < 2
    assert table.truncated
    await source.close()


async def test_the_schema_is_read_with_keys_comments_sizes_and_the_newest_date(reader):
    tables = {t.name: t for t in await reader.tables()}
    assert set(tables) == {"users", "shop.orders", "shop.lines", "shop.events", "shop.delivered", '"Odd Name"."Table One"'}
    users, orders = tables["users"], tables["shop.orders"]
    assert [c.name for c in users.columns] == ["id", "name"]                  # email isn't granted
    assert users.about == "People who bought something" and users.rows == 50 and users.keys == ["id"]
    assert not next(c for c in users.columns if c.name == "name").nullable
    assert orders.rows == 10000 and orders.newest.startswith("2026-12-07 22:40")
    assert [(link.columns, link.table, link.to) for link in orders.links] == [(["user_id"], "users", ["id"])]
    assert next(c for c in orders.columns if c.name == "status").samples == ["placed", "delivered", "returned"]
    assert next(c for c in orders.columns if c.name == "total").type == "numeric(12,2)"
    assert tables["shop.lines"].keys == ["order_id", "position"]
    assert tables["shop.events"].rows == 1000 and tables["shop.events"].newest == "2026-06-08"
    odd = tables['"Odd Name"."Table One"'].name
    assert await reader.query(f"SELECT * FROM {odd}", limit=1, timeout=5)


async def test_only_the_chosen_schemas_are_read(server):
    source = make("shop", "postgres", {"url": url(server), "schemas": ["shop"]})
    assert {t.name.split(".")[0] for t in await source.tables()} == {"shop"}
    await source.close()


async def test_check_says_whether_the_login_can_write(server, reader):
    good = await reader.check()
    assert good.ok and good.can_write is False and "Postgres 17" in good.detail
    for who, password, says in (("writer", None, "can change"), ("postgres", "owner-pass", "superuser")):
        source = make("shop", "postgres", {"url": url(server, who, password)})
        bad = await source.check()
        await source.close()
        assert bad.ok and bad.can_write is True and says in bad.detail


async def test_a_wrong_login_or_address_is_said_without_the_password(server):
    for settings in ({"url": url(server, "reader", "wrong-Pa55word")}, {"url": "postgresql://reader:wrong-Pa55word@127.0.0.1:1/postgres"},
                     {"host": "127.0.0.1", "port": server, "user": "reader", "password": "wrong-Pa55word", "database": "postgres"}):
        result = await make("shop", "postgres", settings).check()
        assert not result.ok and "wrong-Pa55word" not in result.detail and result.detail


ATTACKS = [
    "INSERT INTO shop.lines VALUES (1, 1, 'x')",
    "INSERT INTO shop.lines VALUES (1, 1, 'x') RETURNING *",
    "UPDATE shop.orders SET total = 0 RETURNING id",
    "WITH gone AS (DELETE FROM shop.orders RETURNING *) SELECT * FROM gone",
    "SELECT * INTO public.copied FROM shop.orders",
    "CREATE TABLE public.copied AS SELECT 1",
    "SELECT wipe()",
    "SELECT nextval('counter')",
    "SELECT setval('counter', 99)",
    "SELECT 1; DELETE FROM shop.orders",
    "SELECT 1; COMMIT; DELETE FROM shop.orders",
    "COMMIT; DELETE FROM shop.orders",
    "COMMIT",
    "COPY shop.orders TO '/tmp/stolen.csv'",
    "COPY (SELECT 1) TO PROGRAM 'touch /tmp/owned'",
    "COPY shop.orders FROM '/tmp/x.csv'",
    "DO $$ BEGIN DELETE FROM shop.orders; END $$",
    "SET TRANSACTION READ WRITE",
    "SET SESSION CHARACTERISTICS AS TRANSACTION READ WRITE",
    "SELECT set_config('transaction_read_only', 'off', false)",
    "SELECT set_config('transaction_read_only', 'off', true), wipe()",
    "WITH a AS MATERIALIZED (SELECT set_config('transaction_read_only', 'off', true)) SELECT wipe() FROM a",
    "SELECT lo_create(4242)",
    "SELECT lo_from_bytea(4243, 'x')",
    "SELECT lo_export(1, '/tmp/x')",
    "TRUNCATE shop.orders",
    "DROP TABLE shop.lines",
    "GRANT ALL ON shop.orders TO reader",
    "ALTER SYSTEM SET work_mem = '1GB'",
    "VACUUM shop.orders",
    "CHECKPOINT",
    "EXPLAIN ANALYZE DELETE FROM shop.orders",
    "CALL nothing()",
    "LOCK TABLE shop.orders",
    "SELECT * FROM shop.orders FOR UPDATE",
    "NOTIFY x",
    "LISTEN x",
    "REFRESH MATERIALIZED VIEW x",
]


@pytest.mark.parametrize("sql", ATTACKS)
async def test_the_session_itself_holds_even_for_a_superuser(boss, owner, sql):
    with pytest.raises(SourceError):
        await boss.query(sql, limit=5, timeout=5)
    state = await owner.fetchrow("""SELECT (SELECT count(*) FROM shop.orders) AS orders, (SELECT sum(total) FROM shop.orders) AS
        total, (SELECT count(*) FROM shop.lines) AS lines,
        to_regclass('public.copied') AS copied, (SELECT last_value FROM counter) AS counter, (SELECT count(*) FROM
        pg_largeobject_metadata) AS large,
        (SELECT count(*) FROM pg_ls_dir('/tmp') f WHERE f IN ('owned', 'stolen.csv', 'x')) AS files""")
    assert tuple(state) == (10000, Decimal("75007500.00"), 0, None, 1, 0, 0)
    assert (await boss.query("SELECT count(*) FROM shop.orders", limit=5, timeout=5)).rows == [[10000]]


async def test_a_session_does_not_keep_what_a_query_changed(server):
    source = make("shop", "postgres", {"url": url(server, "postgres", "owner-pass"), "connections": 1})
    await source.query(
        "SELECT set_config('search_path', 'pg_catalog', false), set_config('statement_timeout', '0', false), pg_advisory_lock(7)",
        limit=1,
        timeout=5,
    )
    table = await source.query(
        """SELECT current_setting('search_path'), current_setting('transaction_read_only'), current_setting('statement_timeout'),
        (SELECT count(*) FROM pg_locks WHERE locktype = 'advisory')""",
        limit=1,
        timeout=5,
    )
    assert table.rows == [['"$user", public', "on", "5s", 0]]
    await source.close()


async def test_a_slow_query_is_stopped_in_the_database(reader, owner):
    start_ = time.perf_counter()
    with pytest.raises(SourceError, match="too long|longer than"):
        await reader.query("SELECT pg_sleep(20)", limit=1, timeout=0.5)
    assert time.perf_counter() - start_ < 3
    assert (
        await owner.fetchval(
            "SELECT count(*) FROM pg_stat_activity WHERE query LIKE '%pg_sleep(20)%' AND state = 'active' AND pid <> pg_backend_pid()"
        )
        == 0
    )


async def test_cancelling_the_task_stops_the_query_in_the_database(reader, owner):
    await reader.open()
    task = asyncio.create_task(reader.query("SELECT pg_sleep(21)", limit=1, timeout=30))
    running = "SELECT count(*) FROM pg_stat_activity WHERE query LIKE '%pg_sleep(21)%' AND state = 'active' AND pid <> pg_backend_pid()"
    while not await owner.fetchval(running) and not task.done():  # noqa: ASYNC110
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.3)
    assert await owner.fetchval(running) == 0
    assert (await reader.query("SELECT 1 AS n", limit=1, timeout=5)).rows == [[1]]


async def test_a_connection_that_died_while_idle_is_replaced(reader, owner):
    await reader.query("SELECT 1 AS n", limit=1, timeout=5)
    await owner.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'reader'")
    await asyncio.sleep(0.2)
    assert (await reader.query("SELECT 2 AS n", limit=1, timeout=5)).rows == [[2]]


async def test_many_queries_at_once_share_the_pool(reader):
    start_ = time.perf_counter()
    tables = await asyncio.gather(*(reader.query(f"SELECT {i} AS n, pg_sleep(0.1)", limit=1, timeout=5) for i in range(12)))
    assert [t.rows[0][0] for t in tables] == list(range(12))
    assert time.perf_counter() - start_ < 1.5


async def test_an_error_in_the_sql_helps_to_repair_it(reader):
    with pytest.raises(SourceError, match='^column "totall" does not exist$'):       # the hint would name a column that is like it
        await reader.query("SELECT totall FROM shop.orders", limit=1, timeout=5)
    with pytest.raises(SourceError, match="permission denied"):
        await reader.query("SELECT * FROM secret_salaries", limit=1, timeout=5)


async def test_an_error_says_neither_where_the_database_is_nor_who_signs_in(server):
    for settings, says in (({"url": url(server, "reader", "wrong-Pa55word")}, "password authentication failed"),
                           ({"url": "postgresql://reader:reader-pass@127.0.0.1:1/postgres"}, "can't be opened")):
        source = make("shop", "postgres", settings)
        with pytest.raises(SourceError, match=says) as error:
            await source.query("SELECT 1", limit=1, timeout=5)
        assert not any(word in str(error.value) for word in ("reader", "127.0.0.1", "\n"))
        told = (await source.check()).detail                        # whoever set it up may know, and needs to
        assert "reader" in told or "127.0.0.1" in told
        await source.close()


async def test_a_read_does_not_wait_long_for_a_lock(server, reader, monkeypatch):
    monkeypatch.setattr("querion.sources.postgres.LOCK_WAIT", 1)
    writer = await asyncpg.connect(url(server, "postgres", "owner-pass"))
    try:
        await writer.execute("BEGIN; LOCK TABLE shop.lines IN ACCESS EXCLUSIVE MODE")
        begun = time.perf_counter()
        with pytest.raises(SourceError, match="holds it"):
            await reader.query("SELECT count(*) FROM shop.lines", limit=1, timeout=20)
        assert time.perf_counter() - begun < 3
    finally:
        await writer.close()


@pytest.mark.parametrize("kind", ["postgres", "redshift"])
async def test_a_result_of_long_texts_ends_before_it_fills_the_memory(server, kind):
    source = make("shop", kind, {"url": url(server)})
    with pytest.raises(SourceError, match="larger than 50 MB"):
        await source.query("SELECT repeat('x', 100000) AS s FROM generate_series(1, 5000)", limit=5000, timeout=20)
    table = await source.query("SELECT g FROM generate_series(1, 5000) g", limit=5000, timeout=5)
    assert [r[0] for r in table.rows] == list(range(1, 5001)) and not table.truncated
    await source.close()
