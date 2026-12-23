"""A local Cloud API: messages, media and signed webhooks, following Meta's documentation for v27.0."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import httpx
from aiohttp import web
from aiohttp.test_utils import TestServer
from starlette.applications import Starlette

from querion.channels.gateway import Gateway

NUMBER = "106540352242922"
TOKEN = "EAAtest-token-for-the-stand-in"
SECRET = "app-secret-for-the-stand-in"
VERIFY = "a-long-word-we-chose"


class FakeMeta:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.typed: list[str] = []
        self.media: dict[str, tuple[bytes, str]] = {}
        self.uploads: dict[str, dict[str, Any]] = {}
        self.errors: list[tuple[int, int]] = []         # (http status, code) for the next messages
        self.closed: set[str] = set()                   # people outside the 24 hours
        self.downloads: list[str] = []
        app = web.Application(client_max_size=64 * 1024 * 1024)
        app.router.add_post("/v27.0/{number}/messages", self._messages)
        app.router.add_post("/v27.0/{number}/media", self._upload)
        app.router.add_get("/v27.0/{id}", self._read)
        app.router.add_get("/media/{id}", self._media)
        self.server = TestServer(app)

    async def __aenter__(self) -> FakeMeta:
        await self.server.start_server()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.server.close()

    def settings(self, **more: Any) -> dict[str, Any]:
        root = self.server.make_url("/v27.0")
        return {"phone_number_id": NUMBER, "token": TOKEN, "app_secret": SECRET, "verify_token": VERIFY,
                "api": str(root), "media_host": root.authority, **more}

    # Meta's side

    @staticmethod
    def _error(status: int, code: int) -> web.Response:
        return web.json_response({"error": {"message": f"(#{code}) Something", "type": "OAuthException", "code": code, "fbtrace_id": "x"}},
                                 status=status)

    def _known(self, request: web.Request) -> bool:
        return request.headers.get("Authorization") == f"Bearer {TOKEN}"

    async def _messages(self, request: web.Request) -> web.Response:
        body = await request.json()
        if not self._known(request):
            return self._error(401, 190)
        if self.errors:
            return self._error(*self.errors.pop(0))
        assert body["messaging_product"] == "whatsapp" and request.match_info["number"] == NUMBER
        if body.get("status") == "read":
            assert body["typing_indicator"] == {"type": "text"}
            self.typed.append(body["message_id"])
            return web.json_response({"success": True})
        to = body.get("to") or body["recipient"]
        if to in self.closed and body["type"] != "template":
            return self._error(400, 131047)
        check(body, self.uploads)
        self.sent.append(body)
        return web.json_response({"messaging_product": "whatsapp", "contacts": [{"input": to, "wa_id": to.lstrip("+")}],
                                  "messages": [{"id": f"wamid.{len(self.sent)}"}]})

    async def _upload(self, request: web.Request) -> web.Response:
        form = await request.post()
        file = form["file"]
        assert form["messaging_product"] == "whatsapp" and isinstance(file, web.FileField) and self._known(request)
        assert file.content_type in ("image/png", "text/plain", "application/pdf") or "officedocument" in file.content_type
        id = f"m{len(self.uploads) + 1}"
        self.uploads[id] = {"name": file.filename, "type": file.content_type, "data": file.file.read()}
        return web.json_response({"id": id})

    async def _read(self, request: web.Request) -> web.Response:
        id = request.match_info["id"]
        if not self._known(request):
            return self._error(401, 190)
        if id == NUMBER:
            return web.json_response({"id": NUMBER})
        if id not in self.media:
            return self._error(404, 100)
        data, url = self.media[id]
        return web.json_response({"messaging_product": "whatsapp", "id": id, "mime_type": "text/csv", "file_size": len(data),
                                  "url": url or str(self.server.make_url(f"/media/{id}"))})

    async def _media(self, request: web.Request) -> web.Response:
        self.downloads.append(request.match_info["id"])
        return web.Response(body=self.media[request.match_info["id"]][0]) if self._known(request) else web.Response(status=404)

    # Webhooks

    async def call(self, gateway: Gateway, value: dict[str, Any], *, secret: str = SECRET, sign: bool = True) -> httpx.Response:
        body = json.dumps({"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [
            {"field": "messages", "value": {"messaging_product": "whatsapp", "metadata": {
                "display_phone_number": "15550783881", "phone_number_id": NUMBER}, **value}}]}]}).encode()
        headers = {"content-type": "application/json"}
        if sign:
            headers["X-Hub-Signature-256"] = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        async with client(gateway) as web_client:
            return await web_client.post("/whatsapp", content=body, headers=headers)

    async def say(self, gateway: Gateway, text: str = "", *, who: str = "919800000002", id: str = "", at: float = 0.0, **more: Any) -> str:
        id = id or f"wamid.in{time.monotonic()}"
        message = {"from": who, "from_user_id": "IN.1", "id": id, "timestamp": str(int(at or time.time())),
                   **({"type": "text", "text": {"body": text}} if text else {}), **more}
        contact = {"profile": {"name": "Priya"}, "wa_id": who, "user_id": "IN.1"}
        got = await self.call(gateway, {"contacts": [contact], "messages": [message]})
        assert got.status_code == 200 and got.elapsed.total_seconds() < 1
        return id


def client(gateway: Gateway) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(Starlette(routes=gateway.routes())), base_url="https://data.example.com")


def check(body: dict[str, Any], uploads: dict[str, Any]) -> None:
    """The limits in Meta's documentation."""
    kind = body["type"]
    content = body[kind]
    if kind == "text":
        assert 0 < len(content["body"]) <= 4096
    elif kind == "image":
        assert content["id"] in uploads and len(content.get("caption", "")) <= 1024
    elif kind == "document":
        assert content["id"] in uploads and content["filename"]
    elif kind == "interactive" and content["type"] == "button":
        buttons = [b["reply"] for b in content["action"]["buttons"]]
        assert 1 <= len(buttons) <= 3 and 0 < len(content["body"]["text"]) <= 1024
        assert all(0 < len(b["title"]) <= 20 and len(b["id"]) <= 256 for b in buttons)
        assert len({b["title"] for b in buttons}) == len(buttons) == len({b["id"] for b in buttons})
        assert len(content.get("footer", {}).get("text", "")) <= 60
        assert "header" not in content or content["header"]["image"]["id"] in uploads
    elif kind == "interactive":
        rows = [r for s in content["action"]["sections"] for r in s["rows"]]
        assert content["type"] == "list" and 1 <= len(rows) <= 10 and len(content["body"]["text"]) <= 4096
        assert all(len(r["title"]) <= 24 and len(r["description"]) <= 72 and len(r["id"]) <= 200 for r in rows)
        assert len(content["action"]["button"]) <= 20
    elif kind == "template":
        for part in content["components"]:
            for value in part["parameters"]:
                assert "\n" not in value.get("text", "") and "    " not in value.get("text", "")
    else:
        raise AssertionError(kind)
