"""MCP servers as a program and over HTTP, both real ones that run on this computer."""

from __future__ import annotations

import asyncio
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from api_standin import Standin

from querion.sources import make
from querion.sources.base import SourceError

SERVER = str(Path(__file__).with_name("mcp_server.py"))


def program(*tools: str, **more):
    return make("tracker", "mcp", {"command": [sys.executable, SERVER], "tools": list(tools), **more})


@pytest.fixture(scope="module")
def address():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    running = subprocess.Popen([sys.executable, SERVER, str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ends = time.time() + 20
    while time.time() < ends:
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp"
    running.terminate()
    running.wait(5)


async def test_a_program_gives_rows():
    source = program("list_issues", "as_text")
    assert source.actions() == []
    await source.open()
    assert [a.name for a in source.actions()] == ["list_issues", "as_text"]
    assert source.actions()[0].parameters["properties"]["count"]["type"] == "integer"
    table = await source.fetch("list_issues", {"state": "closed", "count": 3}, limit=2, timeout=10)
    assert (
        table.columns == ["id", "state", "owner_name"] and table.rows == [[0, "closed", "Asha"], [1, "closed", "Asha"]] and table.truncated
    )
    assert (await source.fetch("as_text", {}, limit=10, timeout=10)).rows == [["All is well."]]
    checked = await source.check()
    assert checked.ok and checked.can_write is None
    await source.close()


async def test_the_same_over_http(address):
    source = make("tracker", "mcp", {"url": address, "headers": {"Authorization": "Bearer abc-secret"}, "tools": ["list_issues"]})
    assert len((await source.fetch("list_issues", {}, limit=10, timeout=10)).rows) == 2
    many = await asyncio.gather(*(source.fetch("list_issues", {"count": n}, limit=10, timeout=10) for n in range(1, 6)))
    assert [len(t.rows) for t in many] == [1, 2, 3, 4, 5]
    await source.close()


async def test_only_listed_tools_can_be_called(address):
    source = make("tracker", "mcp", {"url": address, "tools": ["deleted_so_far"]})
    await source.open()
    assert [a.name for a in source.actions()] == ["deleted_so_far"]
    for name in ("delete_issue", "Deleted_so_far", "deleted_so_far ", ""):
        with pytest.raises(SourceError, match="isn't on the list"):
            await source.fetch(name, {"id": 1}, limit=10, timeout=10)
    assert (await source.fetch("deleted_so_far", {}, limit=10, timeout=10)).rows == [[0]]
    await source.close()


async def test_nothing_is_allowed_by_default():
    checked = await program().check()
    assert not checked.ok and "No tools are allowed yet" in checked.detail and "list_issues" in checked.detail
    checked = await program("list_isues").check()
    assert not checked.ok and "no tool 'list_isues'" in checked.detail


async def test_a_listed_tool_that_changes_things_is_reported():
    source = program("list_issues", "delete_issue")
    checked = await source.check()
    assert checked.can_write is True and "delete_issue changes things" in checked.detail
    await source.close()


async def test_a_program_gets_only_its_own_settings(monkeypatch):
    monkeypatch.setenv("QUERION_OTHER_SECRET", "x")
    source = program("surroundings", "fails", env={"TRACKER_KEY": "key-1234567"})
    names = [r[0] for r in (await source.fetch("surroundings", {}, limit=1000, timeout=10)).rows]
    assert "TRACKER_KEY" in names and "QUERION_OTHER_SECRET" not in names
    with pytest.raises(SourceError) as failed:
        await source.fetch("fails", {}, limit=10, timeout=10)
    assert "no access" in str(failed.value) and "key-1234567" not in str(failed.value)
    await source.close()


async def test_time_limit_cancel_and_a_program_that_dies():
    source = program("slow", "dies", "as_text")
    await source.open()
    with pytest.raises(SourceError, match="longer than 0.3 seconds"):
        await source.fetch("slow", {}, limit=10, timeout=0.3)
    task = asyncio.create_task(source.fetch("slow", {}, limit=10, timeout=30))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(SourceError):
        await source.fetch("dies", {}, limit=10, timeout=10)
    assert (await source.fetch("as_text", {}, limit=10, timeout=20)).rows == [["All is well."]]               # it is started again
    await source.close()


async def test_what_to_do_when_a_server_can_not_be_reached():
    assert "isn't installed" in (await make("t", "mcp", {"command": "no-such-program-here --x", "tools": ["a"]}).check()).detail
    checked = await make(
        "t", "mcp", {"command": [sys.executable, "-c", "import sys; sys.exit('the key is missing')"], "tools": ["a"]}
    ).check()
    assert not checked.ok and "the key is missing" in checked.detail
    assert "url" in (await make("t", "mcp", {"tools": ["a"]}).check()).detail
    checked = await make(
        "t", "mcp", {"url": "http://mcp.example.com/mcp", "headers": {"Authorization": "Bearer abc"}, "tools": ["a"]}
    ).check()
    assert "without encryption" in checked.detail


async def test_a_redirect_does_not_take_the_credential_along():
    async with Standin(lambda a: (200, {})) as other, Standin(lambda a: (307, "", {"location": f"{other.url}/mcp"})) as server:
        checked = await make(
            "t", "mcp", {"url": f"{server.url}/mcp", "headers": {"Authorization": "Bearer abc-secret"}, "tools": ["a"]}
        ).check()
        assert not checked.ok and not other.asked and "abc-secret" not in checked.detail
