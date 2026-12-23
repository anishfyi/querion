"""A local Bot connector with Microsoft's signing keys beside it.

It follows Microsoft's documentation for the Bot Connector API and for streaming:
every call to the bot carries a signed token, a stream has growing numbers, and a
finished stream takes no more text.
"""

from __future__ import annotations

import datetime as dt
import http.server
import json
import threading
import time
from typing import Any

import httpx
import jwt
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.applications import Starlette

from querion.channels.gateway import Gateway

CLIENT = "11111111-2222-3333-4444-555555555555"
TENANT = "99999999-8888-7777-6666-555555555555"
ISSUER = "https://api.botframework.com"
BOT_TOKEN = jwt.encode({"appid": CLIENT, "tid": TENANT, "exp": 9_999_999_999}, "k" * 40, algorithm="HS256")


class Keys:
    """Serves the public key from a thread, because the SDK fetches it without giving the loop a turn."""

    def __init__(self) -> None:
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.private.public_key()))
        body = json.dumps({"keys": [{**public, "kid": "k1", "use": "sig", "alg": "RS256", "endorsements": ["msteams"]}]}).encode()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_: Any) -> None: ...

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/.well-known/openidconfiguration"


class FakeTeams:
    def __init__(self, keys: Keys) -> None:
        self.keys = keys
        self.messages: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        self.said: list[str] = []                    # informative updates
        self.chunks = 0
        self.fail: list[tuple[int, dict[str, str], str]] = []
        self.no_streams = False
        self.members = {"29:priya": {"id": "29:priya", "aadObjectId": "aad-priya", "name": "Priya N", "email": "Priya@example.com",
                                     "userPrincipalName": "priya@example.com", "tenantId": TENANT, "userRole": "user"}}
        self.rosters: dict[str, list[str]] = {}
        self.created: list[dict[str, Any]] = []
        self.files: dict[str, bytes] = {}
        app = web.Application(client_max_size=8 * 1024 * 1024)
        app.router.add_post("/v3/conversations", self._create)
        app.router.add_post("/v3/conversations/{talk}/activities", self._post)
        app.router.add_post("/v3/conversations/{talk}/activities/{id}", self._post)
        app.router.add_put("/v3/conversations/{talk}/activities/{id}", self._put)
        app.router.add_get("/v3/conversations/{talk}/members/{id}", self._member)
        app.router.add_get("/v3/conversations/{talk}/pagedMembers", self._roster)
        app.router.add_route("*", "/{rest:.*}", self._other)
        self.other: list[str] = []
        self.server = TestServer(app)

    async def __aenter__(self) -> FakeTeams:
        await self.server.start_server()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.server.close()

    @property
    def url(self) -> str:
        return str(self.server.make_url("")).rstrip("/")

    # The connector

    async def _other(self, request: web.Request) -> web.Response:
        self.other.append(f"{request.method} {request.path}")
        return web.Response(status=404)

    def _refused(self, request: web.Request) -> web.Response | None:
        if request.headers.get("Authorization") != f"Bearer {BOT_TOKEN}":
            return web.Response(status=401)
        if self.fail:
            status, headers, words = self.fail.pop(0)
            return web.json_response({"error": {"code": "x", "message": words}}, status=status, headers=headers)
        return None

    async def _create(self, request: web.Request) -> web.Response:
        refused = self._refused(request)
        if refused:
            return refused
        body = await request.json()
        self.created.append(body)
        return web.json_response({"id": f"a:{body['members'][0]['id']}", "serviceUrl": self.url}, status=201)

    async def _member(self, request: web.Request) -> web.Response:
        member = self.members.get(request.match_info["id"])
        return web.json_response(member) if member else web.Response(status=404)

    async def _roster(self, request: web.Request) -> web.Response:
        """One person a page, as Teams does it with 50 or more."""
        assert 50 <= int(request.query["pageSize"]) <= 500
        at = int(request.query.get("continuationToken") or 0)
        ids = self.rosters.get(request.match_info["talk"].split(";")[0], [])
        more = {"continuationToken": str(at + 1)} if at + 1 < len(ids) else {}
        return web.json_response({"members": [self.members[i] for i in ids[at:at + 1]], **more})

    async def _post(self, request: web.Request) -> web.Response:
        body = await request.json()
        info = next((e for e in body.get("entities") or [] if e["type"].lower() == "streaminfo"), None)
        if info and self.no_streams:
            return web.json_response({"error": {"code": "ContentStreamNotAllowed", "message": "Content stream is not allowed"}}, status=403)
        refused = self._refused(request)
        if refused:
            return refused
        size = len(json.dumps(body, ensure_ascii=False).encode("utf-16-le"))
        assert size < 100_000 * 2, "Teams takes about 100 KB"
        talk = request.match_info["talk"]
        if info is None:
            return web.json_response({"id": self._keep(talk, body)}, status=201)
        id = info.get("streamId")
        kind = info["streamType"]
        if not id:
            assert info["streamSequence"] == 1
            id = self._keep(talk, body, streaming=True)
        message = self.messages[id]
        if not message["streaming"]:
            words = "Content stream is not allowed on an already completed streamed message"
            return web.json_response({"error": {"code": "x", "message": words}}, status=403)
        if kind == "informative":
            assert body["type"] == "typing" and len(body["text"]) <= 1000
            self.said.append(body["text"])
        elif kind == "streaming":
            assert body["type"] == "typing"
            self.chunks += 1
            message["body"] = body
        else:
            assert kind == "final" and body["type"] == "message" and "streamSequence" not in info
            message.update(body=body, streaming=False)
        return web.json_response({"id": id}, status=201)

    def _keep(self, talk: str, body: dict[str, Any], streaming: bool = False) -> str:
        id = f"m{len(self.order) + 1}"
        self.order.append(id)
        self.messages[id] = {"talk": talk, "body": body, "streaming": streaming}
        return id

    async def _put(self, request: web.Request) -> web.Response:
        self.messages[request.match_info["id"]].update(body=await request.json(), streaming=False)
        return web.json_response({"id": request.match_info["id"]})

    # Microsoft calls the bot

    def token(self, key: Any = None, **more: Any) -> str:
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": CLIENT, "iat": now, "nbf": now, "exp": now + 600, "serviceurl": self.url, **more}
        return jwt.encode(claims, key or self.keys.private, algorithm="RS256", headers={"kid": "k1"})

    def activity(self, text: str, *, who: str = "29:priya", kind: str = "personal", talk: str = "a:priya-chat",
                 **more: Any) -> dict[str, Any]:
        return {
            "type": "message", "id": f"in{time.monotonic()}", "timestamp": dt.datetime.now(dt.UTC).isoformat(), "serviceUrl": self.url,
            "channelId": "msteams", "from": {"id": who, "name": "Priya N", "aadObjectId": "aad-" + who.split(":")[-1]},
            "recipient": {"id": f"28:{CLIENT}", "name": "Querion"}, "text": text, "textFormat": "plain", "locale": "en-IN",
            "conversation": {"id": talk, "conversationType": kind, "tenantId": TENANT, "isGroup": kind != "personal"},
            "channelData": {"tenant": {"id": TENANT}}, **more}

    async def post(self, gateway: Gateway, body: dict[str, Any], token: str | None = None) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.token() if token is None else token}"} if token != "" else {}
        transport = httpx.ASGITransport(Starlette(routes=gateway.routes()))
        async with httpx.AsyncClient(transport=transport, base_url="https://data.example.com") as web_client:
            return await web_client.post("/api/messages", json=body, headers=headers)

    async def say(self, gateway: Gateway, text: str, **more: Any) -> None:
        got = await self.post(gateway, self.activity(text, **more))
        assert got.status_code == 200, got.text

    def done(self, count: int = 1) -> list[dict[str, Any]] | None:
        found = [self.messages[i] for i in self.order]
        return found if len(found) >= count and not any(m["streaming"] for m in found) else None


def card(message: dict[str, Any]) -> dict[str, Any]:
    attachment, = message["body"]["attachments"]
    assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
    return attachment["content"]
