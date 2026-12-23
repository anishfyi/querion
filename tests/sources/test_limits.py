"""Answers and results that are small on the way and huge in memory, and texts that take forever to look at."""

import asyncio
import gzip
import json
import resource
import sqlite3
import sys
import time
import zlib

import duckdb
import pytest

from querion.guard.http import HttpError, ReadOnlyHttp
from querion.sources import make
from querion.sources._common import short, table_of, unique
from querion.sources._errors import Discreet, one_line
from querion.sources.base import SourceError
from querion.types import Table
from querion.workbench import Workbench
from tests.sources.api_standin import Standin


def peak():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


@pytest.fixture
async def quick():
    """Nothing here may keep the event loop, and with it everybody else, waiting."""
    begun = time.perf_counter()
    yield
    assert time.perf_counter() - begun < 5


@pytest.fixture(params=["duckdb", "sqlite", "workbench"])
async def engine(request, tmp_path):
    rows = [[i] for i in range(5000)]
    if request.param == "workbench":
        source = Workbench()
        await source.load(Table(["i"], rows), "t")
    elif request.param == "duckdb":
        with duckdb.connect(str(tmp_path / "a.duckdb")) as db:
            db.execute("CREATE TABLE t AS SELECT range AS i FROM range(5000)")
        source = make("shop", "duckdb", {"path": str(tmp_path / "a.duckdb")})
    else:
        db = sqlite3.connect(tmp_path / "a.db")
        db.execute("CREATE TABLE t (i)")
        db.executemany("INSERT INTO t VALUES (?)", rows)
        db.commit()
        db.close()
        source = make("shop", "sqlite", {"path": str(tmp_path / "a.db")})
    yield request.param, source
    await source.close()


async def test_a_result_of_long_texts_ends_before_it_fills_the_memory(engine):
    kind, source = engine
    wide = "hex(zeroblob(50000))" if kind == "sqlite" else "concat(repeat('x', 9999), i, repeat('x', 9999), repeat('y', 9999))"
    before = peak()
    with pytest.raises(SourceError, match="larger than 50 MB"):
        await source.query(f"SELECT {wide} AS s FROM t", limit=5000, timeout=20)
    assert peak() - before < 400_000_000                # DuckDB's threads keep buffers of their own, more on a busy machine
    assert len((await source.query("SELECT i FROM t", limit=5000, timeout=5)).rows) == 5000


async def test_one_value_can_not_fill_the_memory(engine):
    kind, source = engine
    before = peak()
    for sql in ["SELECT hex(zeroblob(400000000)) AS s"] if kind == "sqlite" else [
            "SELECT repeat('x', 400000000) AS s", "SELECT lpad('x', 400000000, ' ') AS s", "SELECT length('x'.rpad(400000000, ' ')) AS s"]:
        with pytest.raises(SourceError, match="larger than 10 MB|at most 10,000 letters"):
            await source.query(sql, limit=5, timeout=20)
    assert peak() - before < 200_000_000
    if kind != "sqlite":
        assert (await source.query("SELECT repeat('ab', 2) AS a, lpad('7', 3, '0') AS b, rpad('x', i, '.') AS c FROM t WHERE i = 2",
                                   limit=5, timeout=5)).rows == [["abab", "007", "x."]]


@pytest.mark.usefixtures("quick")
async def test_a_packed_answer_is_counted_while_it_is_unpacked():
    bomb = zlib.compressobj(9, wbits=zlib.MAX_WBITS | 16)
    body = b"".join(bomb.compress(b" " * 1_000_000) for _ in range(300)) + bomb.flush()
    answers = {
        "/good": (200, gzip.compress(b'{"a": [1, 2]}'), {"content-encoding": "gzip"}),
        "/bomb": (200, body, {"content-encoding": "gzip"}),
        "/half": (200, gzip.compress(json.dumps(list(range(5000))).encode())[:400], {"content-encoding": "gzip"}),
        "/zstd": (200, b"\x28\xb5\x2f\xfd", {"content-encoding": "zstd"}),
        "/junk": (200, b"no gzip at all", {"content-encoding": "gzip"}),
    }
    assert len(body) < 400_000
    async with Standin(lambda a: answers[a.path]) as server:
        http = ReadOnlyHttp(server.url, allow=["/*"], largest=5_000_000)
        assert (await http.get("/good")).json() == {"a": [1, 2]} and server.asked[0].headers["accept-encoding"] == "gzip"
        before = peak()
        for path, says in (("/bomb", "larger than 5 MB"), ("/half", "broke off"), ("/zstd", "didn't ask for"), ("/junk", "can't be unpacked")):
            with pytest.raises(HttpError, match=says):
                await http.get(path)
        assert peak() - before < 60_000_000
        await http.close()


@pytest.mark.usefixtures("quick")
async def test_rows_that_each_bring_their_own_fields():
    """A megabyte of these would become a table of billions of empty places."""
    records = [{f"k{i}": 1} for i in range(20_000)]
    async with Standin(lambda a: (200, records)) as server:
        source = make("api", "http", {"base_url": server.url, "allow": ["/rows"]})
        with pytest.raises(SourceError, match="5,001 different fields"):
            await source.fetch("get", {"path": "/rows"}, limit=5000, timeout=5)
        await source.close()
    table = table_of(records, 10, source="x", query="y", seconds=0)
    assert len(table.columns) == 11 and len(table.rows) == 10 and table.truncated


@pytest.mark.usefixtures("quick")
async def test_strange_csv_and_json_answers():
    answers = {
        "/wide": (200, ",".join("a" * 100_000) + "\n1\n", {"content-type": "text/csv"}),
        "/long": (200, "a\n" + "1\n" * 500_000, {"content-type": "text/csv"}),
        "/field": (200, 'a\n"' + "x" * 200_000 + '"\n', {"content-type": "text/csv"}),
        "/deep": (200, "[" * 200_000 + "]" * 200_000, {"content-type": "application/json"}),
        "/less": (200, '{"a":' * 5000 + "1" + "}" * 5000, {"content-type": "application/json"}),
        "/fault": (400, '{"error":' * 100_000 + "1" + "}" * 100_000, {"content-type": "application/json"}),
    }
    async with Standin(lambda a: answers[a.path]) as server:
        source = make("api", "http", {"base_url": server.url, "allow": ["/*"]})
        for path, says in (("/wide", "100,000 columns"), ("/field", "isn't a readable CSV"), ("/deep", "JSON"), ("/fault", "didn't accept")):
            with pytest.raises(SourceError, match=says):
                await source.fetch("get", {"path": path}, limit=100, timeout=5)
        table = await source.fetch("get", {"path": "/long"}, limit=100, timeout=5)
        assert len(table.rows) == 100 and table.truncated
        with pytest.raises(SourceError):
            await source.fetch("get", {"path": "/less"}, limit=100, timeout=5)
        await source.close()


async def test_pages_are_counted_together(monkeypatch):
    monkeypatch.setattr("querion.sources.http.MOST_READ", 1_000_000)
    page = {"data": [{"id": 1}], "junk": "x" * 300_000, "next": ""}

    def answer(asked):
        return 200, page | {"next": f"/rows?page={int(asked.query.get('page', 1)) + 1}"}

    async with Standin(answer) as server:
        source = make("api", "http", {"base_url": server.url, "allow": ["/rows"]})
        table = await source.fetch("get", {"path": "/rows"}, limit=1000, timeout=5)
        assert table.truncated and "larger than 1 MB together" in table.query and len(server.asked) == 4
        await source.close()


@pytest.mark.usefixtures("quick")
async def test_an_mcp_server_can_not_answer_without_end():
    sent = []

    async def endless(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ntransfer-encoding: chunked\r\n\r\n")
        try:
            while len(sent) < 400:                                  # 400 MB, had it been read
                writer.write(b"f4240\r\n" + b" " * 1_000_000 + b"\r\n")
                await writer.drain()
                sent.append(1)
        except ConnectionError:
            pass
        writer.close()

    server = await asyncio.start_server(endless, "127.0.0.1", 0)
    source = make("t", "mcp", {"url": f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/mcp", "tools": ["a"]})
    before = peak()
    with pytest.raises(SourceError):
        await source.open()
    assert len(sent) < 60 and peak() - before < 150_000_000
    await source.close()
    server.close()


@pytest.mark.usefixtures("quick")
async def test_long_texts_and_many_names_take_no_time():
    assert unique(["a"] * 200_000)[-1] == "a_200000" and unique(["a", "A", "a_2", "a"]) == ["a", "A_2", "a_2_2", "a_3"]
    said = Discreet("shop", {"host": "db.example.com", "user": "reader"})
    for text in (" " * 2_000_000 + "x", "a." * 1_000_000, "1:" * 1_000_000, "\n" * 2_000_000, "a@" * 1_000_000, "x " * 1_000_000):
        assert len(short(text)) <= 601
        assert len(one_line(text)) <= 2_000
        assert len(str(said(one_line(text)))) <= 601


def test_only_the_line_that_says_what_is_wrong():
    for text, line in (
        ('column "phon" does not exist\nHINT:  Perhaps you meant to reference the column "customers.phone".', 'column "phon" does not exist'),
        ("Unknown expression identifier `phon` in scope SELECT phon FROM t. Maybe you meant: ['phone']",
         "Unknown expression identifier `phon` in scope SELECT phon FROM t"),
        ("Unrecognized name: phon; Did you mean phone? at [1:8]", "Unrecognized name: phon"),
        ("[UNRESOLVED_COLUMN.WITH_SUGGESTION] A column `phon` cannot be resolved. Did you mean one of the following? [`phone`]",
         "[UNRESOLVED_COLUMN.WITH_SUGGESTION] A column `phon` cannot be resolved"),
        ("could not connect to server at db.internal.example:5432, see https://db.internal.example/help",
         "could not connect to server at [address], see [address]"),
        ("Something failed:\n  the disk is full\n  /var/lib/x", "the disk is full"),
    ):
        assert one_line(text) == line


def test_an_error_names_neither_the_address_nor_the_login():
    said = Discreet("shop", {"url": "postgresql://reader:Pa55word-1@db.corp.example:5432/shop", "endpoint": "https://10.1.2.3:9"})
    for text, shown in (
        ('password authentication failed for user "reader"', 'password authentication failed for user "[login]"'),
        ("Access denied for user 'reader'@'172.17.0.1' (using password: YES)", "Access denied for user '[login]'@'[address]' (using password: YES)"),
        ("reader: Authentication failed", "[login]: Authentication failed"),
        ("db.corp.example:5432 didn't answer", "shop didn't answer"),
        ("https://10.1.2.3:9 refused", "shop refused"),
        ("Connect call failed ('::1', 5432, 0, 0), ('192.168.1.9', 5432)", "Connect call failed ('[address]', 5432, 0, 0), ('[address]', 5432)"),
        ("Pa55word-1 is wrong for bot@corp.example", "••• is wrong for [login]"),
        ("at 10:30:00, x::int, version 8.0.40, the readers of the_reader", "at 10:30:00, x::int, version 8.0.40, the readers of the_reader"),
    ):
        assert str(said(text)) == shown
