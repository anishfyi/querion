"""Talking to Querion at this computer: a small page on 127.0.0.1 that takes the microphone and shows the picture.

The room is made by this program for the person who sits here and who could read the settings file anyway. So there is
no door. Everybody else is kept out by a secret in the address of the page.
"""

from __future__ import annotations

import datetime as dt
import hmac
import json
import re
import secrets
from pathlib import Path
from typing import Any

from livekit import api
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from querion.call.line import Caller, Line
from querion.call.local import Rooms
from querion.config import Config
from querion.types import Person

_PAGE = Path(__file__).parent / "page"
_WEB = Path(__file__).parent.parent / "web"
_FILES = {"/call.css": (_PAGE / "call.css", "text/css"), "/call.js": (_PAGE / "call.js", "text/javascript"),
          "/livekit-client.js": (_PAGE / "livekit-client.js", "text/javascript"), "/mark.svg": (_WEB / "assets" / "mark.svg", "image/svg+xml"),
          "/fonts/schibsted.woff2": (_WEB / "fonts" / "schibsted.woff2", "font/woff2"),
          "/fonts/sofia-condensed.woff2": (_WEB / "fonts" / "sofia-condensed.woff2", "font/woff2")}


def owner(config: Config) -> Person:
    """Whoever sits here is the owner of this Querion."""
    found = next((m for m in config.members if config.roles[m.role].manage), None)
    if found:
        return Person("call", found.ids.get("call") or f"only:{found.name}", found.name, found.role)
    return Person("call", "here", "", "owner")


class Booth:
    def __init__(self, line: Line, agent: str, rooms: Rooms) -> None:
        self.line, self.agent, self.rooms = line, agent, rooms
        self.key = secrets.token_urlsafe(24)
        self._api = api.LiveKitAPI(re.sub("^ws", "http", rooms.url), rooms.key, rooms.secret)
        self._calls: dict[str, str] = {}

    def app(self) -> Starlette:
        files = [Route(path, self._file, methods=["GET"]) for path in _FILES]
        return Starlette(routes=[Route("/", self.page, methods=["GET"]), *files, Route("/join", self.join, methods=["POST"]),
                                 Route("/there", self.there, methods=["POST"])])

    def _may(self, request: Request) -> bool:
        """The page of this program, opened with its secret, and not a page elsewhere that points its name at this computer."""
        given = request.headers.get("x-querion-key") or request.query_params.get("k") or ""
        host = (request.headers.get("host") or "").rpartition(":")[0]
        return host in ("127.0.0.1", "localhost") and hmac.compare_digest(given.encode(), self.key.encode())

    def _safe(self, response: Response) -> Response:
        response.headers.update({
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; "
                                       "media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; "
                                       f"connect-src 'self' {_connects(self.rooms.url)}",
            "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
            "Permissions-Policy": "microphone=(self), camera=(), geolocation=()"})
        return response

    async def page(self, request: Request) -> Response:
        if not self._may(request):
            return Response("Open the address that querion call --here has printed.\n", status_code=403, media_type="text/plain")
        return self._safe(FileResponse(_PAGE / "index.html", media_type="text/html"))

    async def _file(self, request: Request) -> Response:
        path, kind = _FILES[request.url.path]
        return self._safe(FileResponse(path, media_type=kind))

    async def join(self, request: Request) -> Response:
        if not self._may(request):
            return JSONResponse({"problem": "Open the address that querion call --here has printed."}, status_code=403)
        call_id, room = f"here-{secrets.token_hex(6)}", f"querion-here-{secrets.token_urlsafe(12)}"
        try:
            await self._api.room.create_room(api.CreateRoomRequest(name=room, empty_timeout=60, departure_timeout=5, max_participants=2))
            self.line.here[room] = Caller(person=owner(self.line.config), trusted=True)
            self._calls[call_id] = room
            await self._api.agent_dispatch.create_dispatch(
                api.CreateAgentDispatchRequest(agent_name=self.agent, room=room, metadata=json.dumps({"chert_call": call_id})))
        except Exception as exc:
            return JSONResponse({"problem": f"LiveKit didn't open a room ({type(exc).__name__}). Run: querion doctor"}, status_code=502)
        token = (api.AccessToken(self.rooms.key, self.rooms.secret).with_identity(call_id).with_ttl(dt.timedelta(minutes=5))
                 .with_grants(api.VideoGrants(room_join=True, room=room, can_publish=True, can_subscribe=True, can_publish_data=False)).to_jwt())
        return self._safe(JSONResponse({"url": self.rooms.url, "token": token, "call": call_id}))

    async def there(self, request: Request) -> Response:
        """The microphone is in the room, so Querion may begin."""
        if not self._may(request):
            return JSONResponse({"problem": "This page is too old. Open the address again."}, status_code=403)
        try:
            call_id = str((await request.json())["call"])
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"problem": "Which call?"}, status_code=400)
        if call_id not in self._calls:
            return JSONResponse({"problem": "This call is over. Start again."}, status_code=404)
        self.line.ready(call_id)
        return self._safe(JSONResponse({"ok": True}))

    async def ended(self, call_id: str) -> Any:
        room = self._calls.pop(call_id, None)
        if room:
            self.line.here.pop(room, None)

    async def close(self) -> None:
        await self._api.aclose()


def _connects(url: str) -> str:
    """Where the page may connect to: the room's server, and for LiveKit Cloud the regions that it names."""
    http = re.sub("^ws", "http", url)
    return f"{url} {http}" + (" https://*.livekit.cloud wss://*.livekit.cloud" if ".livekit.cloud" in url else "")
