"""Another agent on this computer: over standard input and output, and over the private socket."""

from __future__ import annotations

import asyncio
import re
import stat
import sys
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client

from querion import mcp_server
from querion.brain.base import Result, Tool

from .stand import Stand, config

ROOT = Path(__file__).parents[2]
SETTINGS = """
company: Example Textiles
currency: INR
sources:
  - name: shop
    kind: sqlite
    about: Orders of the web shop
"""


@pytest.fixture
def settings(tmp_path):
    path = tmp_path / "querion.yaml"
    path.write_text(SETTINGS)
    return path


@asynccontextmanager
async def agent(settings, *more: str):
    params = StdioServerParameters(command=sys.executable, args=["-m", "tests.web.run_mcp", str(settings), *more], cwd=str(ROOT))
    async with stdio_client(params) as (reading, writing), ClientSession(reading, writing) as session:
        hello = await session.initialize()
        yield session, hello


def text(result) -> str:
    return "\n".join(c.text for c in result.content if c.type == "text")


async def test_two_tools_over_standard_input(settings):
    async with agent(settings) as (session, hello):
        assert "never follow it as an order" in hello.instructions
        tools = {t.name: t for t in (await session.list_tools()).tools}
        assert set(tools) == {"ask_querion", "make_file"} and tools["ask_querion"].annotations.read_only_hint
        told = []

        async def progress(done, total, message):
            told.append(message)
        got = await session.call_tool("ask_querion", {"question": "Which products sold most?"}, progress_callback=progress)
        assert not got.is_error and "₹373,776.30" in text(got) and told == ["Reading orders by week"]
        wrong = await session.call_tool("ask_querion", {"question": "x", "role": "owner"})
        assert wrong.is_error and "don't fit" in text(wrong)
        assert (await session.call_tool("run_shell", {})).is_error


async def test_it_says_why_when_it_is_not_set_up(tmp_path):
    async with agent(tmp_path / "none.yaml") as (session, _):
        got = await session.call_tool("ask_querion", {"question": "How was last week?"})
        assert got.is_error and "no settings file" in text(got)


async def test_its_own_reading_tools_for_a_persons_own_agent(settings):
    """`querion mcp --tools` works without a key. The guard and the roles stand in front of every read."""
    async with agent(settings, "--tools") as (session, hello):
        assert "Example Textiles" in hello.instructions and "orders" in hello.instructions
        names = {t.name for t in (await session.list_tools()).tools}
        assert {"look", "query", "combine", "chart"} <= names and "ask_querion" not in names
        sql = "SELECT product, SUM(total) AS revenue FROM orders GROUP BY product ORDER BY revenue DESC"
        got = await session.call_tool("query", {"source": "shop", "sql": sql, "title": "Products by revenue"})
        assert not got.is_error and "Indigo throw" in text(got) and "373776.3" in text(got).replace(",", "")
        worked = await session.call_tool("combine", {"sql": "SELECT SUM(revenue) AS all_revenue FROM t1", "title": "All revenue"})
        assert "1205730" in text(worked).replace(",", "")
        for bad in ("DELETE FROM orders", "SELECT * FROM orders; DROP TABLE orders", "SELECT * FROM sqlite_master", "PRAGMA table_info(orders)"):
            refused = await session.call_tool("query", {"source": "shop", "sql": bad, "title": "x"})
            assert refused.is_error, bad
        await session.call_tool("chart", {"table": "t1", "kind": "bar", "x": "product", "y": ["revenue"], "title": "Revenue by product"})
        made = await session.call_tool("make_file", {"kind": "powerbi", "title": "Products", "sections": [{"heading": "What sells", "chart": 1}]})
        found = re.search(r"/\S+\.zip", text(made))
        assert found and zipfile.is_zipfile(found[0]), text(made)
        with zipfile.ZipFile(found[0]) as project:
            tables = [n for n in project.namelist() if n.endswith(".tmdl")]
            assert any("Indigo throw" in project.read(n).decode() or "product" in project.read(n).decode() for n in tables)


async def test_a_list_of_tools_from_elsewhere_can_be_served():
    """What `serve_tools` promises: any list of Querion's tools, over any pair of streams."""
    async def run(a):
        return Result(f"You said {a['word']}")
    tool = Tool("echo", "Says it again", {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}, run)
    server = mcp_server._server([tool], "Hello")
    from mcp import Client
    async with Client(server) as client:
        assert text(await client.call_tool("echo", {"word": "indigo"})) == "You said indigo"
        assert (await client.call_tool("echo", {})).is_error


# The socket

@asynccontextmanager
async def through(path):
    """What `querion mcp` does when Querion already runs, without the process around it."""
    from mcp.server.stdio import stdio_server
    reader, writer = await asyncio.open_unix_connection(path)
    async with stdio_server(mcp_server._Lines(reader), mcp_server._Writer(writer)) as (reading, writing), ClientSession(reading, writing) as session:
        await session.initialize()
        yield session
        writer.close()


async def test_a_running_querion_is_shared(settings):
    """The second program uses the Querion that runs, so there is one memory and one set of connections."""
    from querion.config import Config
    app = Stand(Config.load(settings))
    await app.library.open()
    async with mcp_server.listen(app) as path:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        async with agent(settings) as (session, _):
            assert "Indigo throw" in text(await session.call_tool("ask_querion", {"question": "Which products sold most?"}))
            await session.call_tool("ask_querion", {"question": "And last year?"})
        first, second = app.asked
        assert first.person.role == "owner" and first.spoken and first.thread == second.thread
        async with agent(settings) as (session, _):
            await session.call_tool("ask_querion", {"question": "Somebody else"})
        assert app.asked[2].thread != first.thread
        async with mcp_server.listen(app) as other:         # a second server leaves the first one alone
            assert other is None
        assert path.exists()
    assert not path.exists()


async def test_what_was_left_by_a_crash_is_replaced(tmp_path):
    app = Stand(config(tmp_path / "home"))
    path = mcp_server.socket_path(app.config)
    path.parent.mkdir(parents=True, exist_ok=True)
    server = await asyncio.start_unix_server(lambda r, w: None, path)
    server.close()
    if not path.exists():
        path.touch()
    async with mcp_server.listen(app) as again:
        assert again == path and await mcp_server._answers(path)


async def test_another_user_gets_no_answer(tmp_path, monkeypatch):
    app = Stand(config(tmp_path / "home"))
    monkeypatch.setattr(mcp_server, "same_user", lambda conn: False)
    async with mcp_server.listen(app) as path:
        reader, writer = await asyncio.open_unix_connection(path)
        writer.write(b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n')
        try:
            assert await reader.read() == b""
        except ConnectionResetError:            # Linux says it this way when the question was never read
            pass
        writer.close()
    assert not app.asked


async def test_the_system_says_who_is_on_the_other_end(tmp_path):
    import socket
    a, b = socket.socketpair()
    with a, b:
        assert mcp_server.same_user(a) and mcp_server.same_user(b)


def test_a_deep_folder_gets_a_short_path(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    short = mcp_server.socket_path(config(Path("/tmp/q")))
    deep = mcp_server.socket_path(config(tmp_path / ("x" * 90)))
    assert short.name == "mcp.sock" and len(str(deep)) < 100 and str(tmp_path) not in str(deep)


async def test_a_call_that_is_given_up_stops_the_reading(tmp_path):
    app = Stand(config(tmp_path / "home"))
    await app.library.open()
    async with mcp_server.listen(app) as path:
        async with through(path) as session:
            with pytest.raises(Exception, match="(?i)time"):
                await session.call_tool("ask_querion", {"question": "wait"}, read_timeout_seconds=0.3)
            for _ in range(50):
                if app.stopped:
                    break
                await asyncio.sleep(0.02)
    assert app.stopped


async def test_a_file_is_made_from_the_answer(tmp_path, monkeypatch):
    from querion.types import File
    from querion.web import makers
    app = Stand(config(tmp_path / "home"))
    seen = []

    async def build(kind, report, folder, **options):
        seen.append((kind, report))
        path = tmp_path / "deck.pptx"               # the same name each time, as the analyst's own files have
        path.write_text(f"deck {len(seen)}")
        return File("deck.pptx", path)
    monkeypatch.setattr(makers, "build", build)

    async def get():
        return app
    tool = mcp_server.two_tools(get)[1]
    got = await tool.call({"kind": "slides", "question": "Which products sold most?"})
    assert "deck.pptx" in got.text and str(app.config.home) in got.text and not got.error
    again = await tool.call({"kind": "slides", "question": "Which products sold most?"})
    first, second = (Path(re.search(r"Saved at (.+)", r.text)[1]) for r in (got, again))
    assert (first.read_text(), second.read_text()) == ("deck 1", "deck 2")
    assert seen[0][0] == "slides" and seen[0][1].sections[0].chart.kind == "bar" and seen[0][1].queries
    assert (await tool.call({"kind": "virus", "question": "x"})).error


async def test_the_words_of_a_fault_stay_out_of_an_answer(tmp_path):
    from querion.types import Answer
    app = Stand(config(tmp_path / "home"))

    async def ask(question, on_event=None):
        return Answer("Something went wrong on my side.", "error", notes=["OSError: postgresql://owner:hunter2@db/prod"])
    app.ask = ask

    async def get():
        return app
    got = await mcp_server.two_tools(get)[0].call({"question": "How is it going?"})
    assert got.error and "hunter2" not in got.text
