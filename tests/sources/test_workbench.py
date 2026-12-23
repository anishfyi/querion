import asyncio
import datetime as dt
import time
from decimal import Decimal

import openpyxl
import pytest

from querion.sources.base import SourceError
from querion.types import Table
from querion.workbench import Workbench

ORDERS = Table(["order_id", "total", "day", "at", "note", "open"], [
    [1, Decimal("10.50"), dt.date(2026, 1, 1), dt.datetime(2026, 1, 1, 9, tzinfo=dt.UTC), "it's \"fine\"", True],
    [2, Decimal("20.125"), dt.date(2026, 1, 2), None, None, False], [3, None, None, None, "नमस्ते", None]], source="shop")
REFUNDS = Table(["Order ID", "amount", "amount"], [[1, 5, 0.5], [3, 1, 2]], source="stripe", title="Refunds this year")


@pytest.fixture
async def bench():
    bench = Workbench()
    await bench.load(ORDERS, "orders")
    await bench.load(REFUNDS, "Refunds 2026")
    yield bench
    await bench.close()


async def test_results_from_two_sources_join(bench):
    table = await bench.query(
        'SELECT o.order_id, o.total - r.amount AS kept, r.amount_2 FROM orders o JOIN refunds_2026 r ON r."Order ID" = o.order_id '
        'ORDER BY 1;'
    )
    assert table.columns == ["order_id", "kept", "amount_2"] and table.rows == [[1, Decimal("5.500"), 0.5], [3, None, 2.0]]
    assert table.source == "workbench" and not table.truncated
    back = await bench.query("SELECT * FROM orders ORDER BY order_id")
    assert back.rows == ORDERS.rows and back.kinds == ORDERS.kinds
    assert (await bench.query("SELECT * FROM orders", limit=2)).truncated
    assert {t.name: t.about for t in await bench.tables()} == {"orders": "Read from shop", "refunds_2026": "Refunds this year"}


async def test_awkward_tables_load(bench):
    mixed = Table(["", "n", "n", "x"], [["a", 1, 2**70, [1, {"b": 2}]], ["b", 2.5, 1, "text"], ["c", Decimal("3.1"), None, None]])
    info = await bench.load(mixed, "2026 numbers, mixed!")
    assert info.name == "t_2026_numbers_mixed" and [c.name for c in info.columns] == ["column_1", "n", "n_2", "x"]
    table = await bench.query("SELECT sum(n), max(n_2), min(x) FROM t_2026_numbers_mixed")
    assert table.rows[0][0] == pytest.approx(6.6) and table.rows[0][2] == '[1, {"b": 2}]'
    await bench.load(Table(["a"], []), "order")
    assert (await bench.query("SELECT count(*) FROM order_table")).rows == [[0]]
    await bench.load(Table(["a"], [[1]]), "order")
    assert (await bench.query("SELECT count(*) FROM order_table")).rows == [[1]]
    with pytest.raises(SourceError, match="no columns"):
        await bench.load(Table([], []), "nothing")


async def test_many_rows_load_quickly(bench):
    rows = [[i, f"name {i % 100}", Decimal(i) / 4, dt.date(2026, 1, 1)] for i in range(120_000)]
    start = time.perf_counter()
    await bench.load(Table(["i", "name", "v", "d"], rows), "many")
    assert time.perf_counter() - start < 3
    assert (await bench.query("SELECT count(*), sum(i), count(DISTINCT name) FROM many")).rows == [[120_000, sum(range(120_000)), 100]]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM read_csv('/etc/hosts')",
        "SELECT * FROM read_text('/etc/hosts')",
        "SELECT * FROM '/etc/hosts'",
        "SELECT * FROM glob('/*')",
        "COPY orders TO '/tmp/querion-out.csv'",
        "SELECT * FROM 'https://example.com/x.parquet'",
        "INSTALL httpfs",
        "ATTACH '/tmp/querion-x.duckdb'",
        "SET enable_external_access = true",
        "SET lock_configuration = false",
        "DELETE FROM orders",
        "DROP TABLE orders",
        "SELECT 1; DROP TABLE orders",
        "WITH a AS (UPDATE orders SET total = 0 RETURNING *) SELECT * FROM a",
        "SELECT * FROM postgres_scan('host=x', 'a', 'b')",
        "COMMIT",
        "SELECT * FROM ORDERS_LIST",
    ],
)
async def test_sql_reaches_nothing_but_what_was_loaded(bench, sql):
    ORDERS_LIST = [1]  # noqa: F841, N806  a Python variable must not be visible as a table
    with pytest.raises(SourceError):
        await bench.query(sql)
    assert (await bench.query("SELECT sum(total) FROM orders")).rows == [[Decimal("30.625")]]


async def test_files_that_people_send(bench, tmp_path):
    (tmp_path / "Leads.csv").write_text("name,score,seen\nAsha,1.5,2026-01-01\nRavi,,\n")
    made = await bench.load_file(tmp_path / "Leads.csv")
    assert [t.name for t in made] == ["leads"] and [c.type for c in made[0].columns] == ["VARCHAR", "DOUBLE", "DATE"]
    assert (await bench.query("SELECT * FROM leads ORDER BY name")).rows == [["Asha", 1.5, dt.date(2026, 1, 1)], ["Ravi", None, None]]
    (tmp_path / "e.json").write_text('[{"a": {"b": [1, 2]}, "c": "x"}]')
    await bench.load_file(tmp_path / "e.json", "events")
    assert (await bench.query("SELECT a.b[2] FROM events")).rows == [[2]]
    book = openpyxl.Workbook()
    book.active.append(["a"])
    book.active.append([1])
    book.create_sheet("Second").append(["b"])
    book.save(tmp_path / "book.xlsx")
    assert [t.name for t in await bench.load_file(tmp_path / "book.xlsx")] == ["book_sheet", "book_second"]
    for name, says in (("notes.pdf", "isn't a file that holds a table"), ("gone.csv", "no file")):
        with pytest.raises(SourceError, match=says):
            await bench.load_file(tmp_path / name)


async def test_a_slow_join_is_stopped(bench):
    slow = "SELECT count(*) FROM range(10000000) a, range(1000000) b WHERE a.range % 7 = b.range % 5"
    start = time.perf_counter()
    with pytest.raises(SourceError, match="longer than"):
        await bench.query(slow, timeout=0.2)
    task = asyncio.create_task(bench.query(slow))
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.perf_counter() - start < 2
    results = await asyncio.gather(*(bench.query(f"SELECT {i}") for i in range(20)))
    assert [r.rows[0][0] for r in results] == list(range(20))


async def test_a_file_becomes_a_numbered_result_with_all_its_rows(bench, tmp_path):
    (tmp_path / "Big list.csv").write_text("n\n" + "\n".join(map(str, range(12_000))))
    info, = await bench.load_file(tmp_path / "Big list.csv")
    start = await bench.query(f"SELECT * FROM {info.name}", limit=100)
    assert len(start.rows) == 100 and start.truncated
    made = await bench.rename(info.name, "t7")
    assert made.name == "t7" and made.about == "From Big list.csv" and (await bench.rename("t7", "t7")).name == "t7"
    assert (await bench.query("SELECT count(*), max(n) FROM t7")).rows == [[12_000, 11_999]]
    assert info.name not in [t.name for t in await bench.tables()]
    with pytest.raises(SourceError, match="gone"):
        await bench.rename("gone", "t8")
