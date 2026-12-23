"""`querion call` as a person starts it, with a real LiveKit server on this computer: the laptop way, the server way, and
the page for this computer in a browser without a window. Only Chert, the speech companies and Claude are stand-ins."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import shlex
import socket
import sys
import time
import wave
from collections.abc import AsyncIterator, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest

pytest.importorskip("livekit.plugins.silero", reason="the packages for calls aren't installed")

from livekit import rtc

from querion.call import chert, speech
from querion.call import run as calls
from querion.call.speech import Speech, voice_activity
from querion.config import ConfigError
from tests.call import rig
from tests.call.brain import ASHA, CODE, Brain, settings
from tests.pace import SLOWER

pytestmark = pytest.mark.skipif(bool(rig.why_not()), reason=rig.why_not() or "-")

CLOUD = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")
PROGRAM = Path(__file__).with_name("fake_connector.py")
DIGITS, REVENUE = "four eight one two", "How was revenue in the last eight weeks?"


@pytest.fixture(scope="module")
def folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("run")


@pytest.fixture(scope="module")
def url(folder: Path) -> Iterator[str]:
    with rig.server(folder) as address:
        yield address


@pytest.fixture(scope="module")
def recordings(folder: Path) -> rig.Recordings:
    made = rig.Recordings(folder)
    for text in (DIGITS, REVENUE):
        made.make(text)
    return made


@pytest.fixture
def speaks(recordings: rig.Recordings, monkeypatch: pytest.MonkeyPatch) -> rig.Speaks:
    """Stand-ins for the speech companies, and which key they were to use."""
    hear, speak = rig.Listens(recordings), rig.Speaks()

    def engines(call: Any, language: str = "", project: Any = None) -> Speech:
        speak.project = project                                                                     # type: ignore[attr-defined]
        return Speech(hear, speak, voice_activity(), "vad")

    monkeypatch.setattr(speech, "engines", engines)
    return speak


@contextlib.asynccontextmanager
async def running(work: Any) -> AsyncIterator[asyncio.Task[int]]:
    task = asyncio.create_task(work)
    try:
        yield task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def until(true: Any, task: asyncio.Task[int], within: float = 15.0) -> None:
    end = time.monotonic() + within * SLOWER
    while not true():
        if task.done():
            task.result()
        assert time.monotonic() < end, "it didn't happen in time"
        await asyncio.sleep(0.02)


async def test_the_laptop_way(url: str, recordings: rig.Recordings, speaks: rig.Speaks, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                              capsys: pytest.CaptureFixture[str]) -> None:
    for name, value in zip(CLOUD, (url, rig.KEY, rig.SECRET), strict=True):
        monkeypatch.setenv(name, value)
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps([{"out": [{"code": "dev_ready", "line": "+14155550100"}, {"code": "agent_warm"}], "stays": True}]))
    command = shlex.join([sys.executable, "-I", str(PROGRAM), str(plan)])
    config = settings(tmp_path / "home", {"only": "Asha", "code": CODE, "agent": "querion-laptop", "connector": {"command": command}})
    app = Brain(config)
    shown = ""
    async with running(calls.run(app, config)) as task:
        def told() -> bool:
            nonlocal shown
            shown += capsys.readouterr().err
            return "Call +14155550100 on FaceTime" in shown

        await until(told, task)
        given = json.loads(plan.with_suffix(".diary").read_text().splitlines()[0])
        assert given["argv"][:3] == ["dev", "--agent", "querion-laptop"] and given["environ"]["LIVEKIT_URL"] == url
        client = rig.api.LiveKitAPI(url.replace("ws", "http", 1), rig.KEY, rig.SECRET)
        await client.agent_dispatch.create_dispatch(rig.api.CreateAgentDispatchRequest(
            agent_name="querion-laptop", room="warm", metadata='{"chert_warm":true}'))
        await client.aclose()
        person = rig.Person(url, "warm", "call-1")
        await person.join()
        plan.with_suffix(".more").write_text('{"code": "call_bridge_ready", "call_id": "call-1", "room_signal": false}\n')
        await until(lambda: "Please say your code" in speaks.words, task)
        await person.silence()
        await person.say(recordings.known[DIGITS])
        await until(lambda: "Thank you, Asha" in speaks.words, task)
        assert speaks.project == (rig.KEY, rig.SECRET)                                              # type: ignore[attr-defined]
    pid = given["pid"]
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    await until(lambda: not person.room.remote_participants, asyncio.create_task(asyncio.sleep(60)))
    await person.leave()


async def test_a_wrong_key_stops_the_start(url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in zip(CLOUD, (url, rig.KEY, "x" * 40), strict=True):
        monkeypatch.setenv(name, value)
    config = settings(tmp_path / "home")
    with pytest.raises(ConfigError, match="doesn't accept the key"):
        await calls.run(Brain(config), config)


async def test_the_server_way(url: str, recordings: rig.Recordings, speaks: rig.Speaks, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Chert is a small web server here: it says who calls, and after a moment that the caller is on the line."""
    import uvicorn
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    state: dict[str, Any] = {"events": [], "ended": [], "asked": 0}

    async def look(request: Any) -> JSONResponse:
        assert request.headers["authorization"] == "Bearer ftk_x"
        state["asked"] += 1
        return JSONResponse({"data": {"id": "call-0002", "status": "active", "from": None, "facetime_call_events": state["events"]}})

    async def end(request: Any) -> JSONResponse:
        state["ended"].append(request.path_params["id"])
        return JSONResponse({}, status_code=202)

    ports = [rig.free_port(), rig.free_port()]
    side = uvicorn.Server(uvicorn.Config(Starlette(routes=[Route("/calls/{id}", look), Route("/calls/{id}/end", end, methods=["POST"])]),
                                         port=ports[0], log_level="error"))
    monkeypatch.setattr(chert, "Project", partial(chert.Project, api=f"http://127.0.0.1:{ports[0]}"))
    for name, value in zip(CLOUD, (url, rig.KEY, rig.SECRET), strict=True):
        monkeypatch.setenv(name, value)
    config = settings(tmp_path / "home", {"code": CODE, "way": "server", "project_id": "p", "api_key": "ftk_x", "webhook_secret": "whs",
                                          "port": str(ports[1]), "agent": "querion-server"})
    event = {"event_id": "e1", "type": "call.incoming", "created_at": dt.datetime.now(dt.UTC).isoformat(),
             "data": {"call_id": "call-0002", "from": {"type": "phone_number", "value": ASHA}}}
    body = json.dumps(event).encode()
    header = {"X-Chert-Signature": "sha256=" + hmac.new(b"whs", body, hashlib.sha256).hexdigest()}
    aside = asyncio.create_task(side.serve())
    async with running(calls.run(Brain(config), config)) as task, httpx.AsyncClient(base_url=f"http://127.0.0.1:{ports[1]}") as web:
        await until(lambda: _open(ports[1]), task)
        began = time.monotonic()
        said = (await web.post("/call/chert", content=body, headers=header)).json()
        took = time.monotonic() - began
        assert said["action"] == "accept" and said["livekit_url"] == url and took < 4
        print(f"\nanswered Chert in {took:.2f} s")
        person = rig.Person(url, "", "call-0002")
        await person.join(said["participant_token"])
        await until(lambda: said["remote_participant_identity"] in person.room.remote_participants, task)
        await until(lambda: state["asked"] > 1, task)
        assert speaks.words == "", "Chert hasn't said yet that the caller is there"
        state["events"].append({"event_type": "bridge_ready", "source": "worker"})
        await until(lambda: "Please say your code" in speaks.words, task)
        await person.silence()
        await person.say(recordings.known[DIGITS])
        await until(lambda: "Thank you, Asha" in speaks.words, task)
        over = json.dumps({**event, "event_id": "e2", "type": "call.ended"}).encode()
        await web.post("/call/chert", content=over, headers={"X-Chert-Signature": "sha256=" + hmac.new(b"whs", over, hashlib.sha256).hexdigest()})
        await until(lambda: person.room.connection_state != rtc.ConnectionState.CONN_CONNECTED, task)
        await person.leave()
    side.should_exit = True
    await aside


def _open(port: int) -> bool:
    with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), 0.2):
        return True
    return False


# The page for this computer

@contextlib.asynccontextmanager
async def opened(app: Any, config: Any, capsys: pytest.CaptureFixture[str]) -> AsyncIterator[tuple[str, asyncio.Task[int]]]:
    async with running(calls.here(app, config)) as task:
        shown = ""

        def told() -> bool:
            nonlocal shown
            shown += capsys.readouterr().out
            return "?k=" in shown

        await until(told, task, 30)
        yield re.findall(r"http://127\.0\.0\.1:\d+/\?k=\S+", shown)[0], task


async def test_the_page_is_for_the_person_at_this_computer(speaks: rig.Speaks, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv(CLOUD[0], "wss://cloud.example")
    monkeypatch.setenv(CLOUD[1], "APIcloud")
    monkeypatch.setenv(CLOUD[2], "cloud-secret")
    config = settings(tmp_path / "home", {})
    async with opened(Brain(config), config, capsys) as (link, _):
        base, _, key = link.partition("/?k=")
        async with httpx.AsyncClient(base_url=base) as web:
            page = await web.get(f"/?k={key}")
            assert page.status_code == 200 and "default-src 'none'" in page.headers["content-security-policy"] and key not in page.text
            assert (await web.get("/")).status_code == 403 and (await web.get("/?k=guess")).status_code == 403
            assert (await web.get(f"/?k={key}", headers={"Host": "evil.example"})).status_code == 403, "a name that points here from elsewhere"
            assert (await web.post("/join", json={})).status_code == 403
            assert (await web.post("/there", json={"call": "x"})).status_code == 403
            assert (await web.post("/there", json={"call": "x"}, headers={"X-Querion-Key": key})).status_code == 404
            for path in ("/call.js", "/call.css", "/livekit-client.js", "/mark.svg", "/fonts/schibsted.woff2"):
                assert (await web.get(path)).status_code == 200
            assert (await web.get("/../settings.py")).status_code == 404
        port = int(base.rpartition(":")[2])
        for address in {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)} - {"127.0.0.1"}:
            with pytest.raises(OSError), socket.create_connection((address, port), 0.5):
                pass
        assert os.environ[CLOUD[0]] == "wss://cloud.example" and os.environ[CLOUD[2]] == "cloud-secret", "the person's own keys stay as they are"


async def test_talking_in_a_browser(recordings: rig.Recordings, speaks: rig.Speaks, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    """A browser without a window, a file instead of the microphone, and its sound switched off."""
    playwright = pytest.importorskip("playwright.async_api")
    monkeypatch.setenv(CLOUD[1], "APIcloud")
    monkeypatch.setenv(CLOUD[2], "cloud-secret")
    sound = tmp_path / "question.wav"
    with wave.open(str(sound), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rig.RATE)
        file.writeframes(bytes(2 * rig.RATE * 5) + recordings.known[REVENUE].tobytes() + bytes(2 * rig.RATE * 30))
    config = settings(tmp_path / "home", {})
    app = Brain(config)
    async with opened(app, config, capsys) as (link, task), playwright.async_playwright() as play:
        try:
            browser = await play.chromium.launch(args=[
                "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", f"--use-file-for-fake-audio-capture={sound}%noloop", "--mute-audio"])
        except playwright.Error as exc:
            pytest.skip(f"no browser for this test: {str(exc).splitlines()[0]}")
        page = await browser.new_page(viewport={"width": 1000, "height": 700})
        wrong: list[str] = []
        page.on("console", lambda m: wrong.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: wrong.append(str(e)))
        asked: set[str] = set()
        page.on("request", lambda r: asked.add(re.sub(r"^(\w+://[^/:?]+).*", r"\1", r.url)))
        await page.goto(link)
        await page.click("#talk")
        await until(lambda: "Hello Asha. What would you like to know?" in speaks.words, task, 20)
        for _ in range(200 * SLOWER):                       # the page allows no eval, so it is asked from outside
            if await page.evaluate("document.querySelector('video')?.videoWidth") == 1280:
                break
            await asyncio.sleep(0.1)
        else:
            pytest.fail("no picture came")
        assert speaks.project == ("APIcloud", "cloud-secret"), "the speech goes through the person's own project"           # type: ignore[attr-defined]
        await until(lambda: "1 million 205 thousand 730 rupees" in speaks.words, task, 30)
        assert app.asked[0].person.role == "owner"
        if folder := os.environ.get("QUERION_SHOTS"):
            await page.screenshot(path=f"{folder}/here.png")
        await page.click("#mute")
        assert await page.text_content("#mute") == "Unmute"
        await page.click("#talk")
        await page.wait_for_selector("video", state="detached")
        assert await page.text_content("#talk") == "Start talking"
        await until(lambda: app.ended, task)
        assert wrong == [] and asked <= {"http://127.0.0.1", "ws://127.0.0.1", "blob:http://127.0.0.1"}, (wrong, asked)
        await browser.close()
