"""The server way: what comes in at the web address, and what a stranger can do there. LiveKit's and Chert's sides are stand-ins."""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import hmac
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

pytest.importorskip("livekit.agents", reason="the packages for calls aren't installed")

import jwt
from starlette.applications import Starlette

from querion.call import doorbell
from querion.call.doorbell import DECLINE, PATH, Doorbell, reachable, signed
from querion.call.line import Line
from querion.call.settings import read
from tests.call.brain import ASHA, CODE, STRANGER, Brain, settings
from tests.pace import SLOWER

SECRET, KEY = "whs-secret", "k" * 40
CALL = {"code": CODE, "way": "server", "project_id": "p", "api_key": "k", "webhook_secret": SECRET}


class Rooms:
    """LiveKit's side."""

    def __init__(self, slow: float = 0.0, error: Exception | None = None) -> None:
        self.made: list[str] = []
        self.gone: list[str] = []
        self.jobs: list[Any] = []
        self.slow, self.error = slow, error
        self.room = SimpleNamespace(create_room=self.create, delete_room=self.delete)
        self.agent_dispatch = SimpleNamespace(create_dispatch=self.dispatch)

    async def create(self, asked: Any) -> None:
        await asyncio.sleep(self.slow)
        if self.error:
            raise self.error
        self.made.append(asked.name)

    async def dispatch(self, asked: Any) -> None:
        self.jobs.append(asked)

    async def delete(self, asked: Any) -> None:
        self.gone.append(asked.room)

    async def aclose(self) -> None: ...


class Chert:
    """Chert's side: says when the caller is on the line."""

    def __init__(self, *there: Any) -> None:
        self.there, self.asked = list(there), 0

    async def is_there(self, call_id: str) -> bool | None:
        self.asked += 1
        found = self.there.pop(0) if self.there else False
        if isinstance(found, Exception):
            raise found
        return found


class Door:
    def __init__(self, tmp_path: Path, call: dict[str, Any] | None = None, *, rooms: Rooms | None = None, chert: Chert | None = None) -> None:
        config = settings(tmp_path / "home", call or CALL)
        self.line = Line(Brain(config), config, read(config))
        self.rooms, self.chert = rooms or Rooms(), chert or Chert(False, RuntimeError("down"), True)
        project: Any = self.chert
        self.bell = Doorbell(self.line, "querion-x", project, url="wss://x.livekit.cloud", key="APIx", secret=KEY)
        self.real, self.bell._api = self.bell._api, self.rooms                                 # type: ignore[assignment]
        self.line.ended = self.bell.clean
        self.web = httpx.AsyncClient(transport=httpx.ASGITransport(Starlette(routes=self.bell.routes())), base_url="http://bell")

    async def __aenter__(self) -> Door:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.web.aclose()
        await self.line.close()
        await self.bell.close()
        await self.real.aclose()

    async def rings(self, kind: str = "call.incoming", call_id: str = "call-0001", *, event_id: str = "", number: Any = ASHA, sign: str = SECRET,
                    made: dt.datetime | None = None, **more: Any) -> httpx.Response:
        given = {"type": "phone_number", "value": number} if number else None
        event = {"event_id": event_id or f"{kind}-{call_id}", "type": kind, "created_at": (made or dt.datetime.now(dt.UTC)).isoformat(),
                 "data": {"call_id": call_id, "line_id": "l1", "media": {"audio": True, "video": True}, "from": given, **more}}
        body = json.dumps(event).encode()
        header = "sha256=" + hmac.new(sign.encode(), body, hashlib.sha256).hexdigest()
        return await self.web.post(PATH, content=body, headers={"X-Chert-Signature": header})


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doorbell, "EVERY", 0.01)


async def test_a_known_caller_gets_a_room_of_their_own(tmp_path: Path) -> None:
    async with Door(tmp_path) as door:
        came: list[str] = []
        door.line.when_ready("call-0001", lambda: came.append("there"))
        said = (await door.rings()).json()
        assert set(said) == {"action", "livekit_url", "participant_token", "remote_participant_identity"} and said["action"] == "accept"
        token = jwt.decode(said["participant_token"], KEY, algorithms=["HS256"])
        grants = token["video"]
        assert token["sub"] == "chert-bridge-call-0001" != said["remote_participant_identity"]
        assert grants["room"] == door.rooms.made[0] and grants["roomJoin"] and not grants.get("roomAdmin") and not grants.get("roomCreate")
        assert isinstance(token["exp"], int) and isinstance(token["nbf"], int) and 90 < token["exp"] - token["nbf"] <= 7200
        job = door.rooms.jobs[0]
        assert job.agent_name == "querion-x" and json.loads(job.metadata) == {
            "chert_call": "call-0001", "querion_agent": said["remote_participant_identity"]}
        until = time.monotonic() + 5 * SLOWER
        while not came and time.monotonic() < until:
            await asyncio.sleep(0.01)
        assert came == ["there"] and door.chert.asked == 3, "Chert is asked until the caller is there, also after an answer that failed"
        assert (await door.line.caller(door.rooms.made[0], "call-0001")).person.name == "Asha"                # type: ignore[union-attr]
        await door.rings("call.ended")
        await asyncio.sleep(0.05)
        assert door.rooms.gone == door.rooms.made


async def test_a_stranger_gets_no_room(tmp_path: Path) -> None:
    async with Door(tmp_path) as door:
        for i, number in enumerate((STRANGER, None)):
            assert (await door.rings(call_id=f"call-100{i}", number=number)).json() == DECLINE
        assert door.rooms.made == []


async def test_the_same_call_twice_is_one_room(tmp_path: Path) -> None:
    async with Door(tmp_path, rooms=Rooms(slow=0.01)) as door:
        answers = await asyncio.gather(*(door.rings(event_id=e) for e in ("e1", "e1", "e2")))
        assert len(door.rooms.made) == 1 and len({a.json()["participant_token"] for a in answers}) == 1


async def test_what_isnt_signed_by_chert_is_refused(tmp_path: Path) -> None:
    async with Door(tmp_path) as door:
        assert (await door.rings(sign="another")).status_code == 401
        assert (await door.web.post(PATH, content=b"{}")).status_code == 401
        assert (await door.web.post(PATH, content=b"x" * 70_000)).status_code == 413
        assert (await door.web.get(PATH)).status_code == 405
        assert door.rooms.made == []
    assert not signed(b"x", "sha256=" + hmac.new(b"", b"x", hashlib.sha256).hexdigest(), ""), "without a secret nothing is ever signed"
    body = b'{"a": 1}'
    good = "sha256=" + hmac.new(b"s", body, hashlib.sha256).hexdigest()
    assert signed(body, good, "s") and not signed(body + b" ", good, "s") and not signed(body, good.upper(), "s") and not signed(body, "é", "s")


async def test_an_old_announcement_opens_nothing(tmp_path: Path) -> None:
    async with Door(tmp_path) as door:
        assert (await door.rings(made=dt.datetime.now(dt.UTC) - dt.timedelta(hours=1))).json() == DECLINE and door.rooms.made == []


@pytest.mark.parametrize("body", [b"", b"[]", b"{}", b'{"type": "call.incoming", "event_id": "e", "created_at": "x", "data": {}}',
    b'{"type": "call.incoming", "event_id": "e", "created_at": "2026-12-24T09:00:00Z", "data": {"call_id": "../../etc"}}'])
async def test_odd_announcements(tmp_path: Path, body: bytes) -> None:
    async with Door(tmp_path) as door:
        header = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        assert (await door.web.post(PATH, content=body, headers={"X-Chert-Signature": header})).status_code == 400


async def test_no_answer_in_time_is_a_plain_no(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with Door(tmp_path, rooms=Rooms(error=RuntimeError("down"))) as door:
        assert (await door.rings()).json() == DECLINE
    monkeypatch.setattr(doorbell, "DECIDE", 0.0)
    async with Door(tmp_path, rooms=Rooms(slow=0.2)) as door:
        assert (await door.rings()).json() == DECLINE


async def test_a_caller_who_never_comes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doorbell, "RING", 0.05)
    async with Door(tmp_path, chert=Chert()) as door:
        await door.rings()
        await asyncio.sleep(0.3 * SLOWER)
        assert door.rooms.gone == door.rooms.made != [] and "call-0001" not in door.line._ready
    async with Door(tmp_path, chert=Chert(None)) as door:
        await door.rings()
        await asyncio.sleep(0.05 * SLOWER)
        assert door.rooms.gone == door.rooms.made, "the call was over before it began"


async def test_when_querion_stops_no_room_stays(tmp_path: Path) -> None:
    async with Door(tmp_path, chert=Chert()) as door:
        await door.rings()
    assert door.rooms.gone == door.rooms.made != []


@pytest.mark.parametrize(("url", "good"), [("wss://x.livekit.cloud", True), ("wss://x.example:443", True), ("ws://x.example", False),
                                           ("wss://x.example:7880", False), ("wss://u:p@x.example", False), ("https://x", False)])
def test_addresses_that_chert_takes(url: str, good: bool) -> None:
    assert reachable(url) is good
