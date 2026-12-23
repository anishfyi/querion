"""A local Chert: the public Shared line calls described at https://app.chert.dev/skills.md."""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer

KEY = "ftk_test_key_for_the_stand_in"
PROJECT = "project-1"
LINE = "11111111-2222-3333-4444-555555555555"


class FakeChert:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []               # oldest first; the API answers newest first
        self.posts: dict[str, dict[str, Any]] = {}          # by idempotency key
        self.uploads: list[bytes] = []
        self.images = False
        self.lines = [LINE]
        self.fail: list[tuple[int, str, dict[str, str]]] = []
        self.drop_after_accepting = 0
        self.reads = 0
        self.fetched = 0
        app = web.Application(client_max_size=8 * 1024 * 1024)
        app.router.add_get("/api/v1/lines", self._lines)
        app.router.add_get("/api/v1/shared-messages", self._list)
        app.router.add_post("/api/v1/shared-messages", self._send)
        app.router.add_post("/api/v1/shared-messages/attachments", self._upload)
        app.router.add_get("/api/v1/shared-messages/attachments/{id}", self._attachment)
        app.router.add_get("/stored/{id}", self._stored)
        self.server = TestServer(app)

    async def __aenter__(self) -> FakeChert:
        await self.server.start_server()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.server.close()

    def settings(self, **more: Any) -> dict[str, Any]:
        return {"api_key": KEY, "project_id": PROJECT, "api": str(self.server.make_url("/api/v1")), "every": 0.02, **more}

    def say(self, text: str, phone: str = "+14155550102", *, ago: float = 0.0, **more: Any) -> str:
        return self._add("inbound", phone, text, "received", ago, **more)

    def _add(self, direction: str, phone: str, text: str, state: str, ago: float = 0.0, **more: Any) -> str:
        id = f"msg-{len(self.items) + 1}"
        at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=ago)
        self.items.append({"id": id, "line_id": LINE, "direction": direction, "state": state, "masked_recipient": f"•••• {phone[-4:]}",
                           "text": text, "created_at": at.isoformat().replace("+00:00", "Z"), "attachments": [], "_to": phone, **more})
        return id

    @property
    def sent(self) -> list[dict[str, Any]]:
        return [i for i in self.items if i["direction"] == "outbound"]

    def _refused(self, request: web.Request, post: bool = False) -> web.Response | None:
        if request.headers.get("Authorization") != f"Bearer {KEY}" or request.headers.get("X-Chert-Project-Id") != PROJECT:
            return self._error(401, "invalid_api_key")
        if post and not 8 <= len(request.headers.get("Idempotency-Key", "")) <= 200:
            return self._error(400, "idempotency_key_required")
        if self.fail:
            status, code, headers = self.fail.pop(0)
            return self._error(status, code, headers)
        return None

    @staticmethod
    def _error(status: int, code: str, headers: dict[str, str] | None = None) -> web.Response:
        body = {"error": {"code": code, "message": "No", "details": {"next_step": "Do the next thing."}}, "request_id": "r1"}
        return web.json_response(body, status=status, headers=headers)

    async def _lines(self, request: web.Request) -> web.Response:
        return self._refused(request) or web.json_response({"items": [{"id": id} for id in self.lines]})

    async def _list(self, request: web.Request) -> web.Response:
        self.reads += 1
        refused = self._refused(request)
        if refused:
            return refused
        page = [{k: v for k, v in i.items() if not k.startswith("_")} for i in reversed(self.items[-50:])]
        for item in self.items:                              # what was on its way has gone by the next look
            if item["state"] == "pending":
                item["state"] = "sent"
        can = {"enabled": True, "content_types": ["image/png", "image/jpeg"]} if self.images else {"enabled": False}
        return web.json_response({"items": page, "image_capability": can})

    async def _send(self, request: web.Request) -> web.Response:
        refused = self._refused(request, post=True)
        if refused:
            return refused
        key, body = request.headers["Idempotency-Key"], await request.json()
        if key not in self.posts:
            assert body["line_id"] == LINE and len(body.get("text", "")) <= 4000 and body["recipient"].startswith("+")
            assert body.get("text") or body.get("attachments")
            whole = re.sub(r"-\d+$", "", key)
            assert not [i for i in self.items if i.get("_whole") == whole and i["state"] == "pending"], "the parts of one answer, one after the other"
            id = self._add("outbound", body["recipient"], body.get("text", ""), "pending", attachments=body.get("attachments", []), _whole=whole)
            self.posts[key] = {"id": id, "state": "pending"}
        if self.drop_after_accepting:
            self.drop_after_accepting -= 1
            assert request.transport
            request.transport.close()
        return web.json_response(self.posts[key], status=202)

    async def _upload(self, request: web.Request) -> web.Response:
        refused = self._refused(request, post=True)
        if refused or not self.images:
            return refused or self._error(409, "shared_images_disabled")
        self.uploads.append(await request.read())
        assert request.query["line_id"] == LINE and request.query["content_type"] == "image/png" and request.query["filename"]
        return web.json_response({"attachment_id": f"att-{len(self.uploads)}"})

    async def _attachment(self, request: web.Request) -> web.Response:
        self.fetched += 1
        return self._refused(request) or web.json_response({"download_url": str(self.server.make_url("/stored/1"))})

    async def _stored(self, request: web.Request) -> web.Response:
        assert "Authorization" not in request.headers
        return web.Response(body=b"\x89PNG", content_type="image/png")
