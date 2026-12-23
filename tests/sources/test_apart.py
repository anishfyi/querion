"""Files that were made to do harm. Each of these took the whole server with it, or a good part of it, before there were limits."""

import asyncio
import os
import subprocess
import sys
import zipfile

import duckdb
import openpyxl
import pytest

from querion.sources._apart import Job, Limits, read_apart
from querion.sources._reading import Room, tidy_rows
from querion.sources.base import SourceError
from querion.sources.files import Files
from querion.workbench import Workbench, check_file
from tests.sources import hostile

TIGHT = Limits(seconds=20, memory=300_000_000, disk=50_000_000)


async def one(path, folder, limits=TIGHT):
    return (await read_apart([Job([path], "t", "From a test")], folder, limits))[0]


def readers():
    """The processes that this test started to read files."""
    said = subprocess.run(["ps", "-A", "-ww", "-o", "ppid=", "-o", "command="], capture_output=True, text=True, check=True).stdout
    return [line for line in said.splitlines() if line.split()[0] == str(os.getpid()) and "_apart" in line]


async def test_a_sheet_that_claims_to_be_full_is_read_for_what_it_holds(tmp_path):
    path = hostile.false_size(tmp_path / "false.xlsx")
    assert path.stat().st_size < 2_000
    made = await one(path, tmp_path)
    assert not made.fault and [(t.name, t.title, t.rows) for t in made.tables] == [("t", "s1", 1)]


async def test_a_sheet_that_claims_to_be_empty_is_read_in_full(tmp_path):
    rows = "".join(f'<row r="{i}"><c r="A{i}"><v>{i}</v></c><c r="B{i}"><v>{i}</v></c></row>' for i in range(1, 51))
    made = await one(hostile.book(tmp_path / "small.xlsx", f'<dimension ref="A1"/><sheetData>{rows}</sheetData>'), tmp_path)
    assert made.tables[0].rows == 49
    db = duckdb.connect(str(made.file), read_only=True)
    assert db.execute("SELECT count(*), sum(\"1_2\") FROM t").fetchall() == [(49, 1274)]
    db.close()


async def test_one_cell_far_away_costs_nothing(tmp_path):
    book = openpyxl.Workbook()
    for i in range(3000):
        book.active.append(["name" if not i else f"n{i}", "score" if not i else i])
    book.active["XFD1048576"] = "stray"
    book.save(tmp_path / "stray.xlsx")
    made = await one(tmp_path / "stray.xlsx", tmp_path)
    assert not made.fault and made.tables[0].rows == 3000


@pytest.mark.parametrize(("make", "says"), [
    (lambda p: hostile.far_right(p, 20_000), "million cells|too much memory"),
    (lambda p: hostile.stairs(p, 9_000), "million cells|too much memory"),
    (lambda p: hostile.stairs(p, 2_500), "has 2,500 columns"),
    (lambda p: hostile.long_text(p, letters=9_000_000, times=30_000), "million letters|too much memory"),
    (lambda p: hostile.spaces(p, 60_000_000), "too large once it is unpacked"),
    (lambda p: hostile.false_header(p, 60_000_000), "isn't a readable Excel file"),
    (hostile.laughs, "isn't a readable Excel file"),
    (lambda p: hostile.book(p, f'<sheetData><row r="{10**12}"><c r="A{10**12}"><v>1</v></c></row></sheetData>'), "more rows than Excel allows"),
], ids=["far_right", "stairs", "columns", "long_text", "spaces", "false_header", "laughs", "row_number"])
async def test_a_small_book_that_unpacks_to_something_huge_is_refused(tmp_path, make, says):
    path = await asyncio.to_thread(make, tmp_path / "bad.xlsx")
    assert path.stat().st_size < 400_000
    made = await one(path, tmp_path)
    with pytest.raises(SourceError, match=says):
        raise SourceError(made.fault)
    assert not made.tables and str(tmp_path) not in made.fault


async def test_a_parquet_file_of_one_value_does_not_fill_the_memory(tmp_path):
    path = await asyncio.to_thread(hostile.same_values, tmp_path / "values.parquet", rows=2_000_000, columns=60)
    assert path.stat().st_size < 50_000
    bench = Workbench(memory="200MB")
    (tmp_path / "good.csv").write_text("a\n1\n")
    with pytest.raises(SourceError, match="holds too much for one conversation"):
        await bench.load_file(path)
    await bench.load_file(tmp_path / "good.csv")
    assert (await bench.query("SELECT a FROM good")).rows == [[1]] and [t.name for t in await bench.tables()] == ["good"]
    await bench.close()


async def test_a_file_that_is_too_much_does_not_stop_the_others(tmp_path):
    (tmp_path / "a.csv").write_text("x\n1\n")
    (tmp_path / "z.csv").write_text("x\n2\n")
    await asyncio.to_thread(hostile.same_text, tmp_path / "m.parquet", rows=2_000, letters=1_000_000)
    jobs = [Job([tmp_path / n], n[0], n) for n in ("a.csv", "m.parquet", "z.csv")]
    made = await read_apart(jobs, tmp_path, TIGHT)
    assert [len(m.tables) for m in made] == [1, 0, 1]
    assert made[1].fault == "m.parquet takes too much memory to read. Read a part of it, or put it in a database."


async def test_a_file_may_not_fill_the_disk(tmp_path):
    (tmp_path / "wide.csv").write_text("a,b\n" + "\n".join(f"{i * 0.37},{i * 1.91}" for i in range(200_000)))
    made = await one(tmp_path / "wide.csv", tmp_path, Limits(seconds=20, disk=1_000_000))
    assert made.fault == "wide.csv takes too much room on the disk. Read a part of it, or put it in a database."


async def test_a_file_that_never_ends_is_left_and_its_reader_is_stopped(tmp_path):
    os.mkfifo(tmp_path / "stuck.csv")                               # opening it waits for a writer that never comes
    made = await one(tmp_path / "stuck.csv", tmp_path, Limits(seconds=1))
    assert made.fault.startswith("stuck.csv took longer than 1 seconds") and not readers()
    task = asyncio.create_task(one(tmp_path / "stuck.csv", tmp_path))
    async with asyncio.timeout(10):
        while not readers():  # noqa: ASYNC110
            await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not readers()


async def test_a_hostile_file_in_a_folder_does_not_hide_the_others(tmp_path):
    (tmp_path / "orders.csv").write_text("id,total\n1,10\n")
    await asyncio.to_thread(hostile.spaces, tmp_path / "bad.xlsx", 60_000_000)
    source = Files("exports", {"path": str(tmp_path)})
    assert (await source.query("SELECT total FROM orders", limit=5, timeout=5)).rows == [[10]]
    check = await source.check()
    assert check.ok and "bad.xlsx is too large once it is unpacked" in check.detail
    assert sorted(p.name for p in source.folder.iterdir()) == ["1.duckdb"]
    await source.close()


def test_the_quick_look_needs_no_reading(tmp_path):
    check_file(hostile.false_size(tmp_path / "false.xlsx"))         # small in truth, so there is nothing to refuse
    with zipfile.ZipFile(tmp_path / "many.xlsx", "w") as packed:
        for i in range(60_000):
            packed.writestr(f"xl/worksheets/{i}.xml", "")
    (tmp_path / "old.xlsx").write_bytes(b"\xd0\xcf\x11\xe0" + b"\0" * 600)
    (tmp_path / "text.xlsx").write_text("a,b\n1,2\n")
    with zipfile.ZipFile(tmp_path / "word.xlsx", "w") as packed:
        packed.writestr("word/document.xml", "<a/>")
    with zipfile.ZipFile(tmp_path / "bz.xlsx", "w", zipfile.ZIP_BZIP2) as packed:
        packed.writestr("xl/workbook.xml", "<a/>")
    hostile.spaces(tmp_path / "spaces.xlsx", 60_000_000)
    for name, says in (("many", "too many parts"), ("old", "has a password"), ("text", "isn't a readable Excel"),
                       ("word", "isn't an Excel workbook"), ("bz", "isn't a readable"), ("spaces", "Budget.xlsx is too large once")):
        with pytest.raises(SourceError, match=says):
            check_file(tmp_path / f"{name}.xlsx", "Budget.xlsx" if name == "spaces" else "")
    (tmp_path / "x.exe").write_text("")
    with pytest.raises(SourceError, match="isn't a file that holds a table"):
        check_file(tmp_path / "x.exe")


def test_cells_and_letters_are_counted_while_they_are_read(monkeypatch):
    read = []

    def rows(row):
        for number in range(1000):
            read.append(number)
            yield row

    with pytest.raises(SourceError, match="million cells"):
        tidy_rows(rows([None] * 99 + [1]), Room(cells=1000))
    assert len(read) == 11
    with pytest.raises(SourceError, match="million letters"):
        tidy_rows(rows(["x" * 100]), Room(letters=1000))
    assert len(read) == 22
    monkeypatch.setattr("querion.sources._reading.MOST_CELLS", 100)
    with pytest.raises(SourceError, match="million cells"):         # few cells, but the table that they make isn't small
        tidy_rows([[None] * i + [i] for i in range(20)])
    names, body = tidy_rows([["a"], ["b", None, "c", "  "], [1, None, 2], [None, None, 3]])
    assert names == ["b", "c"] and body == [[1, 2], [None, 3]]


def test_nothing_is_downloaded_to_open_a_database(tmp_path):
    """DuckDB fetches its part for time zones from the internet when the zone is a setting of connect."""
    code = ("from querion.sources._duck import Locked; d = Locked(timezone='Asia/Kolkata');"
            "print(d.db.cursor().execute(\"SELECT current_setting('TimeZone')\").fetchone()[0])")
    done = subprocess.run([sys.executable, "-c", code], env={**os.environ, "HOME": str(tmp_path)}, capture_output=True, text=True,
                          timeout=60, check=True)
    assert done.stdout.strip() == "Asia/Kolkata" and not list(tmp_path.rglob("*.duckdb_extension*"))
