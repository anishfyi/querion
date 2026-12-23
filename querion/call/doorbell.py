"""The server way: Chert announces each call to a web address of yours, and Querion opens a room for it.

As https://docs.chert.dev/facetime/bring-your-own-room and /facetime/webhooks describe it. Chert lets people leave
announcements unsigned. Querion doesn't: whoever knew the address could make it open rooms and talk.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import hmac
import json
import logging
import re
import secrets
from collections import OrderedDict
from typing import Any
from urllib.parse import urlsplit

from livekit import api
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from querion.call.chert import Project, origin
from querion.call.line import Line

log = logging.getLogger("querion")

PATH = "/call/chert"
BIGGEST = 64 * 1024
OLD = 600.0                             # seconds after which an announcement is an old one sent again
DECIDE = 4.0                            # Chert waits five seconds for the answer
RING, EVERY = 30.0, 0.5                 # how long to look for the caller after the call was accepted, and how often
DECLINE = {"action": "decline"}


def signed(body: bytes, header: str, secret: str) -> bool:
    """Chert's `X-Chert-Signature`, compared in constant time. Never true without a secret."""
    wanted = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return bool(secret) and hmac.compare_digest(header.encode("utf-8", "replace"), wanted.encode())


class Doorbell:
    def __init__(self, line: Line, agent: str, project: Project, *, url: str, key: str, secret: str, public: str = "") -> None:
        self.line, self.agent, self.project = line, agent, project
        self.url = public or url                        # what Chert's side connects to
        self._api = api.LiveKitAPI(re.sub("^ws", "http", url), key, secret)
        self._key, self._secret = key, secret
        self._answers: OrderedDict[str, asyncio.Task[dict[str, str]]] = OrderedDict()       # by event and by call: Chert may send one twice
        self._rooms: dict[str, str] = {}                # call id -> room
        self._over: OrderedDict[str, None] = OrderedDict()
        self._jobs: set[asyncio.Task[Any]] = set()

    def routes(self) -> list[Route]:
        return [Route(PATH, self.rings, methods=["POST"])]

    async def rings(self, request: Request) -> Response:
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > BIGGEST:
                return Response(status_code=413)
        if not signed(body, request.headers.get("x-chert-signature", ""), self.line.call.webhook_secret):
            log.warning("An announcement of a call had no valid signature, so it was refused. "
                        "Check that signing is on at Chert and that `call.webhook_secret` is its secret.")
            return Response(status_code=401)
        try:
            event = json.loads(body)
            kind, event_id, data = str(event["type"]), str(event["event_id"]), event["data"]
            call_id = str(data["call_id"])
            made = dt.datetime.fromisoformat(str(event["created_at"]).replace("Z", "+00:00"))
            old = abs((dt.datetime.now(dt.UTC) - made).total_seconds()) > OLD
        except (ValueError, KeyError, TypeError, AttributeError):
            return Response(status_code=400)
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", call_id):
            return Response(status_code=400)
        if kind == "call.incoming":
            return JSONResponse(DECLINE if old else await self._decide(event_id, call_id, data))
        if kind in ("call.ended", "call.failed"):
            self._remember(self._over, call_id, None)
            self._later(self.clean(call_id))
        return JSONResponse({"ok": True})

    async def _decide(self, event_id: str, call_id: str, data: dict[str, Any]) -> dict[str, str]:
        """The same call gets the same answer, however often it is announced, and only one room."""
        found = self._answers.get(call_id) or self._answers.get(event_id)
        if found is None:
            found = asyncio.create_task(self._answer(call_id, data))
            self._remember(self._answers, call_id, found)
            self._remember(self._answers, event_id, found)
        return await asyncio.shield(found)

    async def _answer(self, call_id: str, data: dict[str, Any]) -> dict[str, str]:
        number = origin(data.get("from"))
        try:
            async with asyncio.timeout(DECIDE):
                caller = await self.line.known(number)
                if caller.person is None:
                    log.info("Declined a call from somebody Querion doesn't know")
                    return DECLINE
                self.line.numbers[call_id] = number
                accepted = await self._open(call_id)
        except Exception as exc:                        # whatever it is, a late or broken answer is worse than a plain no
            log.error("A call was declined, because no room could be opened: %s", type(exc).__name__)
            self._later(self.clean(call_id))
            return DECLINE
        self._later(self._watch(call_id))
        return accepted

    async def _open(self, call_id: str) -> dict[str, str]:
        room, ours, theirs = f"querion-{secrets.token_urlsafe(12)}", f"querion-{secrets.token_hex(6)}", f"chert-bridge-{call_id}"
        self._rooms[call_id] = room
        minutes = self.line.call.minutes
        await self._api.room.create_room(api.CreateRoomRequest(name=room, empty_timeout=60, departure_timeout=10, max_participants=2))
        await self._api.agent_dispatch.create_dispatch(api.CreateAgentDispatchRequest(
            agent_name=self.agent, room=room, metadata=json.dumps({"chert_call": call_id, "querion_agent": ours})))
        token = (api.AccessToken(self._key, self._secret).with_identity(theirs)
                 .with_ttl(dt.timedelta(seconds=min(7200, minutes * 60 + 300)))
                 .with_grants(api.VideoGrants(room_join=True, room=room, can_publish=True, can_subscribe=True)).to_jwt())
        return {"action": "accept", "livekit_url": self.url, "participant_token": token, "remote_participant_identity": ours}

    async def _watch(self, call_id: str) -> None:
        """Nobody writes the ready signal into a room that is ours, so Querion asks Chert twice a second."""
        until = asyncio.get_running_loop().time() + RING
        while asyncio.get_running_loop().time() < until and call_id not in self._over:
            there: bool | None = False
            with contextlib.suppress(Exception):        # one answer that doesn't come is no reason to give up
                there = await self.project.is_there(call_id)
            if there:
                self.line.ready(call_id)
                return
            if there is None:
                break
            await asyncio.sleep(EVERY)
        await self.clean(call_id)

    async def clean(self, call_id: str) -> None:
        """Close the room of a call that is over. Everybody in it is sent out, Querion too."""
        self.line.numbers.pop(call_id, None)
        room = self._rooms.pop(call_id, None)
        if room:
            with contextlib.suppress(api.TwirpError):   # LiveKit has closed it already
                await self._api.room.delete_room(api.DeleteRoomRequest(room=room))

    def _later(self, work: Any) -> None:
        job = asyncio.create_task(work)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    @staticmethod
    def _remember(where: OrderedDict[str, Any], key: str, value: Any) -> None:
        where[key] = value
        while len(where) > 1000:
            where.popitem(last=False)

    async def close(self) -> None:
        for job in list(self._jobs):
            job.cancel()
        await asyncio.gather(*self._jobs, return_exceptions=True)
        for call_id in list(self._rooms):
            with contextlib.suppress(Exception):
                await self.clean(call_id)
        await self._api.aclose()


def reachable(url: str) -> bool:
    """Whether Chert takes this LiveKit address: wss, no password in it, on the usual port."""
    at = urlsplit(url)
    return at.scheme == "wss" and not at.username and not at.fragment and at.port in (None, 443)
