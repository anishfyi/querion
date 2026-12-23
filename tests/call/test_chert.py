"""The connector, tried with a stand-in for Chert's program, and the client, tried with a stand-in for Chert's API.
Nothing here speaks to Chert."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shlex
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from querion.call.chert import API, ChertError, Connector, Project, _parent, advice, origin
from querion.call.line import Line
from querion.call.settings import read
from querion.config import ConfigError
from tests.call.brain import CODE, Brain, settings
from tests.pace import SLOWER

PROGRAM = Path(__file__).with_name("fake_connector.py")
READY = [{"code": "dev_ready", "project": "p", "line": "+14155550100", "address": None, "agent": "a", "binding_id": "b", "state_dir": "/x"},
         {"code": "line_state", "ok": True, "line_status": "ready"}, {"code": "agent_warm"}]
SECRET = "livekit-secret-1f2e"


class Rig:
    def __init__(self, folder: Path) -> None:
        self.folder, self.plan = folder, folder / "plan.json"
        self.said: list[str] = []
        self.connector: Any = None

    def make(self, *runs: dict, **more: Any) -> Connector:
        self.plan.write_text(json.dumps(runs))
        command = shlex.join([sys.executable, "-I", str(PROGRAM), str(self.plan)])
        config = settings(self.folder / "home", {"only": "Asha", "code": CODE, "connector": {"command": command, **more}})
        line = Line(Brain(config), config, read(config))
        self.connector = Connector(line, "querion-test", url="wss://x.livekit.cloud", key="APIx", secret=SECRET, tell=self.said.append)
        self.connector.first_wait, self.connector.person_wait, self.connector.longest_wait = 0.01, 0.05, 0.05
        return self.connector

    @property
    def diary(self) -> list[dict[str, Any]]:
        path = self.plan.with_suffix(".diary")
        return [json.loads(row) for row in path.read_text().splitlines()] if path.exists() else []

    @property
    def starts(self) -> list[dict[str, Any]]:
        return [row for row in self.diary if "argv" in row]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


@contextlib.asynccontextmanager
async def running(connector: Connector) -> AsyncIterator[asyncio.Task[None]]:
    task = asyncio.create_task(connector.run())
    try:
        yield task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def until(true: Any, within: float = 10.0) -> None:
    end = time.monotonic() + within * SLOWER
    while not true():
        assert time.monotonic() < end, "it didn't happen in time"
        await asyncio.sleep(0.01)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def test_from_the_start_to_the_ring_to_the_end(rig: Rig) -> None:
    calls = [{"code": "call_incoming", "call_id": "c1"}, {"code": "call_accepted", "call_id": "c1"},
             {"code": "call_bridge_ready", "call_id": "c1", "room_signal": False}, {"code": "call_media", "call_id": "c1", "state": "ok"}]
    connector = rig.make({"out": ["npm notice something", *READY, "[1, 2]", "x" * 2_000_000, *calls], "stays": True})
    there: list[str] = []
    connector.line.when_ready("c1", lambda: there.append("c1"))
    async with running(connector):
        await until(lambda: there)
        assert connector.up.is_set() and rig.said == ["Querion takes calls now. Call +14155550100 on FaceTime."]
        pid = rig.starts[0]["pid"]
    assert not alive(pid)
    assert [row["signal"] for row in rig.diary if "signal" in row] == ["SIGINT"], "it is told once, and then it may give the line back"
    assert rig.diary[-1].get("ended")
    assert not (rig.folder / "home" / "connector.json").exists()


async def test_what_the_program_is_given(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ANTHROPIC_API_KEY", "QUERION_CALL_CODE", "SHOP_DB_PASSWORD", "NODE_OPTIONS", "CHERT_CONTROL_ORIGIN"):
        monkeypatch.setenv(name, "not-for-others")
    connector = rig.make({"out": READY, "stays": True}, project="1b2c")
    async with running(connector):
        await until(connector.up.is_set)
    given = rig.starts[0]
    assert given["argv"] == ["dev", "--agent", "querion-test", "--project", "1b2c", "--json"]
    assert "not-for-others" not in json.dumps(given), "the program gets no key that isn't meant for it"
    assert given["environ"]["LIVEKIT_API_SECRET"] == SECRET and given["environ"]["CHERT_TELEMETRY_DISABLED"] == "1"
    assert SECRET not in json.dumps(given["argv"]), "arguments can be read by everybody on the computer"


async def test_the_command_is_the_published_package(tmp_path: Path) -> None:
    config = settings(tmp_path)
    connector = Connector(Line(Brain(config), config, read(config)), "a", url="u", key="k", secret="s")
    assert connector.command[0] == "npx" and any(w.startswith("@trychert/facetime@") for w in connector.command)
    assert connector.command[-4:] == ["dev", "--agent", "a", "--json"]


@pytest.mark.parametrize(("code", "word"), [("login_required", "login"), ("line_required", "no FaceTime line"), ("unsupported_runtime", "Node.js"),
                                            ("project_requires_one_line", "exactly one line"), ("livekit_credentials_invalid", "one project")])
async def test_what_a_person_has_to_do_first_stops_the_start(rig: Rig, code: str, word: str) -> None:
    connector = rig.make({"err": ["npm warn old", {"code": code, "action": "its own words"}], "exit": 3})
    with pytest.raises(ConfigError, match=word):
        await asyncio.wait_for(connector.run(), 10 * SLOWER)
    assert len(rig.starts) == 1


async def test_a_broken_network_is_tried_again_with_growing_pauses(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    bad = {"err": [{"code": "backend_unreachable", "action": "x"}], "exit": 6}
    connector = rig.make(bad, bad, bad, bad, {"out": READY, "stays": True})
    connector.first_wait, connector.longest_wait = 1.0, 5.0
    waits: list[float] = []
    sleep = asyncio.sleep

    async def quick(seconds: float) -> None:
        if seconds >= 0.5:
            waits.append(seconds)
            seconds = 0
        await sleep(seconds)

    monkeypatch.setattr("querion.call.chert.asyncio.sleep", quick)
    async with running(connector):
        await until(connector.up.is_set, 20)
    assert len(waits) == 4 and 0.8 <= waits[0] <= 1.2 and 1.6 <= waits[1] <= 2.4 and 3.2 <= waits[2] <= 4.8 and 4 <= waits[3] <= 6
    assert rig.said == ["Chert can't be reached. Querion tries again.", "Querion takes calls now. Call +14155550100 on FaceTime."], "once is enough"


async def test_a_sign_in_that_ends_later_doesnt_end_querion(rig: Rig) -> None:
    ends = {"out": READY, "err": [{"code": "login_required", "action": "x"}], "exit": 3}
    connector = rig.make(ends, ends, {"out": READY, "stays": True})
    async with running(connector) as task:
        await until(lambda: len(rig.starts) == 3, 20)
        await until(connector.up.is_set)
        assert not task.done()
    assert any("login" in words for words in rig.said)


async def test_words_that_querion_doesnt_know(rig: Rig) -> None:
    assert advice("brand_new", "Do this instead.") == "Chert's connector says: Do this instead. (brand_new)"
    assert advice("exit_1") == "Chert's connector stopped (exit_1)."
    connector = rig.make({"exit": 1}, {"out": [{"code": "something_new"}, *READY], "stays": True})
    async with running(connector):
        await until(connector.up.is_set)
    assert "(exit_1)" in rig.said[0]


async def test_the_program_behind_npx_ends_too(rig: Rig) -> None:
    connector = rig.make({"out": READY, "stays": True, "wrapped": True, "release": 0.3})
    async with running(connector):
        await until(connector.up.is_set)
        pids = {row["pid"] for row in rig.diary}
    pids |= {row["pid"] for row in rig.diary}
    assert len(pids) == 2 and not any(alive(pid) for pid in pids)
    assert any(row.get("ended") for row in rig.diary), "it was given the time to end by itself"


async def test_a_program_that_was_left_alone_is_ended_before_the_next_start(rig: Rig) -> None:
    connector = rig.make({"out": READY, "stays": True, "wrapped": True, "leaves": True}, {"out": READY, "stays": True})
    async with running(connector):
        await until(lambda: len(rig.starts) == 2)
        await until(lambda: any(row.get("ended") for row in rig.diary))
    assert not any(alive(row["pid"]) for row in rig.diary)


async def test_a_program_that_doesnt_listen_is_ended_by_force(rig: Rig) -> None:
    connector = rig.make({"out": READY, "stays": True, "stubborn": True})
    connector.release, connector.patience = 0.2, 0.3 * SLOWER
    async with running(connector):
        await until(connector.up.is_set)
    assert [row["signal"] for row in rig.diary if "signal" in row] == ["SIGINT", "SIGTERM"] and not alive(rig.starts[0]["pid"])


async def test_a_program_from_an_earlier_querion(rig: Rig) -> None:
    """After a crash the old connector still holds the line."""
    connector = rig.make({"out": READY, "stays": True})
    note = rig.folder / "home" / "connector.json"
    note.parent.mkdir()
    old = subprocess.Popen(connector.command, start_new_session=True, stdout=subprocess.DEVNULL)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        await until(lambda: rig.starts)
        note.write_text(json.dumps({"pid": old.pid, "agent": "querion-test", "querion": os.getpid()}))
        with pytest.raises(ConfigError, match="Another Querion"):       # it still runs, so its line isn't taken away
            await connector.run()
        assert old.poll() is None
        note.write_text(json.dumps({"pid": old.pid, "agent": "querion-test", "querion": 1}))
        async with running(connector):
            await until(connector.up.is_set, 20)
            assert old.wait(5) == 130
        note.write_text(json.dumps({"pid": other.pid, "agent": "querion-test"}))
        assert _parent(old.pid, "querion-test") == _parent(other.pid, "querion-test") == 0
        await connector._end_orphan()
        assert other.poll() is None, "the number now belongs to another program"
    finally:
        for child in (old, other):
            child.kill()
            child.wait()


async def test_a_program_that_isnt_there(tmp_path: Path) -> None:
    config = settings(tmp_path, {"only": "Asha", "code": CODE, "connector": {"command": "no-such-program"}})
    with pytest.raises(ConfigError, match="no-such-program"):
        await Connector(Line(Brain(config), config, read(config)), "a", url="u", key="k", secret="s").run()


# Who calls

@pytest.mark.parametrize(("given", "found"), [
    ({"type": "phone_number", "value": "+919800000001"}, "+919800000001"), ({"type": "email", "value": "asha@example.com"}, "asha@example.com"),
    (None, ""), ({"type": "phone_number", "value": None}, ""), ({"type": "name", "value": "Asha"}, ""), ("+91980", ""),
    ({"type": "phone_number", "value": "call\nme"}, ""), ({"type": "email", "value": "a b@c"}, "")])
def test_who_calls(given: Any, found: str) -> None:
    assert origin(given) == found


@respx.mock
async def test_asking_the_persons_own_project(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    route = respx.get(f"{API}/calls/c1").mock(side_effect=[httpx.Response(404), httpx.Response(200, json={"data": {
        "id": "c1", "status": "active", "from": {"type": "phone_number", "value": "+919800000001"},
        "facetime_call_events": [{"event_type": "bridge_ready", "source": "worker"}]}})] * 3)
    project = Project("p1", "ftk_secret")
    assert await project.caller("c1") == "+919800000001"
    sent = route.calls[0].request
    assert sent.headers["authorization"] == "Bearer ftk_secret" and sent.headers["x-chert-project-id"] == "p1"
    with pytest.raises(ChertError):
        await project.is_there("c1")
    assert await project.is_there("c1") is True
    await project.close()
    assert "ftk_secret" not in caplog.text


@respx.mock
@pytest.mark.parametrize(("data", "there"), [
    ({"status": "active", "facetime_call_events": []}, False), ({"status": "active"}, False), ({"status": "ended"}, None),
    ({"status": "active", "facetime_call_events": [{"event_type": "bridge_ready", "source": "control"}]}, False),
    ({"status": "ringing", "facetime_call_events": [{"event_type": "bridge_ready", "source": "worker"}]}, False)])
async def test_whether_the_caller_is_there(data: dict, there: bool | None) -> None:
    respx.get(f"{API}/calls/c1").mock(return_value=httpx.Response(200, json={"data": data}))
    project = Project("p1", "k")
    assert await project.is_there("c1") is there
    await project.close()


@respx.mock
async def test_ending_a_call() -> None:
    route = respx.post(f"{API}/calls/c1/end").mock(side_effect=[httpx.Response(202, json={}), httpx.Response(403)])
    project = Project("p1", "k")
    await project.hang_up("c1")
    sent = route.calls[0].request
    assert 8 <= len(sent.headers["idempotency-key"]) <= 200 and json.loads(sent.content) == {}
    with pytest.raises(ChertError):
        await project.hang_up("c1")
    await project.close()


@respx.mock
async def test_the_key_doesnt_follow_to_another_address() -> None:
    respx.get(f"{API}/calls/c1").mock(return_value=httpx.Response(302, headers={"location": "https://elsewhere.example/calls/c1"}))
    elsewhere = respx.get("https://elsewhere.example/calls/c1").mock(return_value=httpx.Response(200))
    project = Project("p1", "k")
    with pytest.raises(ChertError):
        await project.call("c1")
    assert not elsewhere.called
    await project.close()
    for api in ("http://app.chert.dev/api/v1", "https://app.chert.dev.example.com/api/v1", "https://app.chert.dev@example.com/api/v1"):
        with pytest.raises(ConfigError):
            Project("p1", "k", api=api)
