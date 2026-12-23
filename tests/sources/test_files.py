import asyncio
import datetime as dt
import os

import duckdb
import openpyxl
import pytest

from querion.sources import make
from querion.sources.base import SourceError


@pytest.fixture
def folder(tmp_path):
    home = tmp_path / "exports"
    (home / "north").mkdir(parents=True)
    (home / "orders_01.csv").write_text("id,total,day,city\n1,10.5,2026-01-01,Pune\n2,20,2026-01-02,\n")
    (home / "orders_02.csv").write_text("id,total,day,city,late\n3,30,2026-02-01,Delhi,true\n")
    (home / "Stock List.tsv").write_text("sku\tleft\nA\t1\nB\t2\n")
    (home / "north" / "Stock List.tsv").write_text("sku\tleft\nC\t3\n")
    (home / "latin.csv").write_bytes("name;n\nJosé;1\n".encode("latin-1"))
    (home / "events.jsonl").write_text(
        '{"kind": "view", "at": "2026-01-01T10:00:00", "who": {"id": 1}}\n{"kind": "buy", "at": "2026-01-02T10:00:00"}\n'
    )
    (home / "[2026] sales*.csv").write_text("a\n1\n") if os.name != "nt" else None
    duckdb.sql(f"COPY (SELECT range AS n FROM range(10)) TO '{home}/numbers.parquet'")
    book = openpyxl.Workbook()
    book.active.title = "January"
    for row in (
        ["Sales report"],
        [],
        ["Region", "Amount", None, "Closed on"],
        ["North", 1200.5, None, dt.date(2026, 1, 31)],
        ["South", 900, None, None],
    ):
        book.active.append(row)
    book.create_sheet("Feb 2026").append(["Region", "Amount"])
    book["Feb 2026"].append(["North", 5])
    book.create_sheet("Hidden").append(["x"])
    book["Hidden"].sheet_state = "hidden"
    book.save(home / "regions.xlsx")
    (tmp_path / "private.csv").write_text("salary\n1\n")
    (home / "link.csv").symlink_to(tmp_path / "private.csv")
    (home / ".hidden.csv").write_text("a\n1\n")
    (home / "~$regions.xlsx").write_text("lock")
    (home / "notes.md").write_text("# hi")
    return home


@pytest.fixture
async def files(folder):
    source = make("exports", "files", {"path": "exports", "base_dir": str(folder.parent), "tables": {"orders": "orders_*.csv"}})
    yield source
    await source.close()


async def test_every_kind_of_file_becomes_a_table(files):
    tables = {t.name: t for t in await files.tables()}
    assert set(tables) == {
        "orders",
        "stock_list",
        "north_stock_list",
        "latin",
        "events",
        "t_2026_sales",
        "numbers",
        "regions_january",
        "regions_feb_2026",
    }
    assert tables["orders"].rows == 3 and tables["orders"].newest == "2026-02-01" and "2 files" in tables["orders"].about
    assert "north/Stock List.tsv" in tables["north_stock_list"].about and "sheet January" in tables["regions_january"].about
    table = await files.query("SELECT * FROM regions_january ORDER BY 1", limit=10, timeout=5)
    assert table.columns == ["Region", "Amount", "Closed on"]
    assert table.rows == [["North", 1200.5, dt.date(2026, 1, 31)], ["South", 900.0, None]]
    table = await files.query("SELECT o.id, o.city, o.late FROM orders o ORDER BY id", limit=2, timeout=5)
    assert table.rows == [[1, "Pune", None], [2, None, None]] and table.truncated
    assert (await files.query("SELECT name FROM latin", limit=2, timeout=5)).rows == [["José"]]
    assert (await files.query("SELECT who.id FROM events WHERE kind = 'view'", limit=2, timeout=5)).rows == [[1]]
    check = await files.check()
    assert check.ok and check.can_write is False and "9 tables from 9 files" in check.detail


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM read_csv('{dir}/private.csv')",
        "SELECT * FROM '{dir}/exports/orders_01.csv'",
        "SELECT * FROM link",
        "COPY orders TO '{dir}/exports/orders_01.csv'",
        "COPY (SELECT 1) TO '{dir}/exports/new.csv'",
        "DELETE FROM orders",
        "SET enable_external_access = true",
        "SELECT * FROM read_text('/etc/hosts')",
        "ATTACH '{dir}/x.duckdb'",
        "SELECT * FROM read_blob('{dir}/*')",
    ],
)
async def test_only_the_tables_can_be_read(files, folder, sql):
    before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    with pytest.raises(SourceError):
        await files.query(sql.format(dir=folder.parent), limit=5, timeout=5)
    assert {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()} == before


async def test_a_changed_file_is_read_again(files, folder):
    files.every = 0
    count = "SELECT (SELECT count(*) FROM orders), (SELECT count(*) FROM numbers), (SELECT count(*) FROM regions_january)"
    assert (await files.query(count, limit=1, timeout=5)).rows == [[3, 10, 2]]
    (folder / "orders_03.csv").write_text("id,total,day,city\n4,1,2026-03-01,Agra\n")
    (folder / "numbers.parquet").unlink()
    reads = await asyncio.gather(*(files.query("SELECT count(*) FROM orders", limit=1, timeout=5) for _ in range(8)))
    assert all(r.rows == [[4]] for r in reads)
    tables = {t.name: t for t in await files.tables()}
    assert "numbers" not in tables and "sheet January" in tables["regions_january"].about
    assert len(list(files.folder.iterdir())) == 1
    home = files.folder
    await files.close()
    assert not home.exists()


async def test_one_broken_file_does_not_hide_the_others(tmp_path):
    (tmp_path / "good.csv").write_text("a\n1\n")
    (tmp_path / "bad.xlsx").write_text("not a book")
    source = make("exports", "files", {"path": str(tmp_path)})
    assert [t.name for t in await source.tables()] == ["good"]
    check = await source.check()
    await source.close()
    assert check.ok and "bad.xlsx isn't a readable Excel file" in check.detail


@pytest.mark.parametrize(("settings", "says"), [
    ({}, "Set 'path'"), ({"path": "nothing"}, "no file or folder"), ({"path": "https://example.com/x.csv"}, "from this computer only"),
    ({"path": "exports", "tables": {"x": "y_*.csv"}}, "No file fits"), ({"path": "empty"}, "There are no CSV"),
])
async def test_wrong_settings_are_said(folder, settings, says):
    (folder.parent / "empty").mkdir()
    check = await make("exports", "files", {"base_dir": str(folder.parent), **settings}).check()
    assert not check.ok and says in check.detail


async def test_patterns_and_single_files(folder):
    base = {"base_dir": str(folder.parent)}
    for path, names in (
        ("exports/orders_*.csv", {"orders_01", "orders_02"}),
        ("exports/latin.csv", {"latin"}),
        (["exports/latin.csv", "exports/north"], {"latin", "stock_list"}),
    ):
        source = make("exports", "files", {**base, "path": path})
        assert {t.name for t in await source.tables()} == names
        await source.close()
