"""A local Slack: the Web API methods Querion uses, and Socket Mode.

It follows docs.slack.dev as of December 2026: streams take 12,000 characters and
only chunks after chunks, a stopped stream can't be written to, a message can't be
updated while it streams, and every envelope must be acknowledged.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer

BOT = "xoxb-1-test-bot-token"
APP = "xapp-1-test-app-token"


class FakeSlack:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.messages: dict[str, dict[str, Any]] = {}
        self.uploads: dict[str, dict[str, Any]] = {}
        self.statuses: list[str] = []
        self.downloads: dict[str, tuple[bytes, str]] = {}
        self.limits: dict[str, list[float]] = {}       # method -> pauses to ask for, one per call
        self.members: dict[str, list[str]] = {}
        self.refuse: dict[str, str] = {}               # method or block type -> error
        self.sockets: list[web.WebSocketResponse] = []
        self.acks: list[str] = []
        self.opened = 0
        self.users = {"UPRIYA": {"team_id": "T1", "profile": {"display_name": "Priya"}},
                      "UGUEST": {"team_id": "T1", "is_restricted": True, "profile": {"real_name": "Gus"}}}
        self._clock = 1_700_000_000.0
        app = web.Application(client_max_size=64 * 1024 * 1024)
        app.router.add_post("/api/{method}", self._method)
        app.router.add_get("/api/{method}", self._method)
        app.router.add_get("/socket", self._socket)
        app.router.add_post("/upload/{id}", self._upload)
        app.router.add_get("/files/{name}", self._download)
        self.server = TestServer(app)

    async def __aenter__(self) -> FakeSlack:
        await self.server.start_server()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.server.close()

    def settings(self) -> dict[str, Any]:
        return {"bot_token": BOT, "app_token": APP, "api": str(self.server.make_url("/api/")),
                "files": str(self.server.make_url("/files"))}

    # Socket Mode

    async def _socket(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        self.sockets.append(socket)
        await socket.send_json({"type": "hello", "num_connections": 1, "connection_info": {"app_id": "A1"}})
        async for message in socket:
            if message.type == WSMsgType.TEXT:
                self.acks.append(json.loads(message.data)["envelope_id"])
        return socket

    async def deliver(self, kind: str, payload: dict[str, Any], envelope: str = "") -> str:
        envelope = envelope or f"env-{len(self.acks)}-{time.monotonic()}"
        await self.sockets[-1].send_json({"type": kind, "envelope_id": envelope, "accepts_response_payload": False, "payload": payload})
        return envelope

    async def say(self, text: str, *, user: str = "UPRIYA", channel: str = "D1", thread: str = "", ts: str = "", **more: Any) -> str:
        """A person writes: a direct message, or a mention in a channel."""
        ts = ts or f"{time.time():.6f}"
        kind = {"type": "message", "channel_type": "im"} if channel.startswith("D") else {"type": "app_mention"}
        event = {**kind, "user": user, "text": text, "ts": ts, "channel": channel, "team": "T1", "event_ts": ts, **more}
        if thread:
            event["thread_ts"] = thread
        await self.deliver("events_api", {"type": "event_callback", "team_id": "T1", "event_id": f"Ev{ts}", "event": event})
        return ts

    async def press(self, message: str, value: str, user: str = "UPRIYA") -> None:
        found = self.messages[message]
        await self.deliver("interactive", {
            "type": "block_actions", "team": {"id": "T1"}, "user": {"id": user, "team_id": "T1"}, "api_app_id": "A1",
            "channel": {"id": found["channel"]}, "container": {"type": "message", "message_ts": message, "channel_id": found["channel"]},
            "message": {"ts": message, "thread_ts": found["thread_ts"]},
            "actions": [{"type": "button", "action_id": "ask:0", "value": value, "action_ts": f"{time.time():.6f}"}]})

    # Web API

    async def _method(self, request: web.Request) -> web.Response:
        name = request.match_info["method"]
        if request.content_type == "application/json":
            body = await request.json()
        else:
            body = {k: _loads(v) for k, v in {**request.query, **(await request.post())}.items()}
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if token != (APP if name == "apps.connections.open" else BOT):
            return web.json_response({"ok": False, "error": "invalid_auth"})
        self.calls.append((name, body))
        if self.limits.get(name):
            pause = {"Retry-After": str(self.limits[name].pop(0))}
            return web.json_response({"ok": False, "error": "ratelimited"}, status=429, headers=pause)
        error = self.refuse.get(name) or next((self.refuse[b["type"]] for b in body.get("blocks") or [] if b["type"] in self.refuse), "")
        if error:
            return web.json_response({"ok": False, "error": error})
        handler = getattr(self, "do_" + name.replace(".", "_"), None)
        if handler is None:
            return web.json_response({"ok": False, "error": "unknown_method"})
        result = handler(body)
        return web.json_response({"ok": True, **result} if isinstance(result, dict) else {"ok": False, "error": result})

    def _ts(self) -> str:
        self._clock += 1
        return f"{self._clock:.6f}"

    def do_auth_test(self, body: dict[str, Any]) -> Any:
        return {"user_id": "UBOT", "team_id": "T1", "bot_id": "B1", "url": "https://example.slack.com/", "team": "Example"}

    def do_apps_connections_open(self, body: dict[str, Any]) -> Any:
        self.opened += 1
        return {"url": str(self.server.make_url("/socket")).replace("http", "ws") + "?ticket=abc"}

    def do_users_info(self, body: dict[str, Any]) -> Any:
        user = self.users.get(body["user"])
        return {"user": {"id": body["user"], **user}} if user else "user_not_found"

    def do_conversations_members(self, body: dict[str, Any]) -> Any:
        """One person a page, so that the cursor is used."""
        people, at = self.members.get(body["channel"], []), int(body.get("cursor") or 0)
        assert int(body["limit"]) <= 200
        return {"members": people[at:at + 1], "response_metadata": {"next_cursor": str(at + 1) if at + 1 < len(people) else ""}}

    def do_conversations_open(self, body: dict[str, Any]) -> Any:
        return {"channel": {"id": "D" + body["users"]}}

    def do_agents_sessions_setStatus(self, body: dict[str, Any]) -> Any:
        assert body["status"] in ("processing", "active", "suspended", "closed") and len(body.get("title", "")) <= 200
        self.statuses.append(body["status"])
        return {}

    def do_chat_startStream(self, body: dict[str, Any]) -> Any:
        if not body["channel"].startswith("D") and not (body.get("recipient_user_id") and body.get("recipient_team_id")):
            return "missing_recipient_user_id"
        ts = self._ts()
        self.messages[ts] = {"channel": body["channel"], "thread_ts": body["thread_ts"], "streaming": True,
                             "text": "", "tasks": {}, "blocks": []}
        return self._chunks(ts, body) or {"ts": ts, "channel": body["channel"]}

    def _chunks(self, ts: str, body: dict[str, Any]) -> str:
        message = self.messages[ts]
        for chunk in body.get("chunks") or []:
            if chunk["type"] == "markdown_text":
                message["text"] += chunk["text"]
            elif chunk["type"] == "task_update":
                assert chunk["title"] and chunk["status"] in ("pending", "in_progress", "complete", "error")
                message["tasks"][chunk["id"]] = chunk
            else:
                return "invalid_chunks"
        return "msg_too_long" if len(message["text"]) > 12_000 else ""

    def do_chat_appendStream(self, body: dict[str, Any]) -> Any:
        message = self.messages.get(body["ts"])
        if message is None:
            return "message_not_found"
        if not message["streaming"]:
            return "message_not_in_streaming_state"
        return self._chunks(body["ts"], body) or {"ts": body["ts"]}

    def do_chat_stopStream(self, body: dict[str, Any]) -> Any:
        message = self.messages[body["ts"]]
        if not message["streaming"]:
            return "message_not_in_streaming_state"
        message["streaming"] = False
        message["blocks"] = _checked(body.get("blocks") or [])
        self.statuses.append(body.get("session_status", "active"))
        return {"ts": body["ts"]}

    def do_chat_postMessage(self, body: dict[str, Any]) -> Any:
        ts = self._ts()
        self.messages[ts] = {"channel": body["channel"], "thread_ts": body.get("thread_ts") or ts, "streaming": False, "tasks": {}}
        return self.do_chat_update({**body, "ts": ts})

    def do_chat_update(self, body: dict[str, Any]) -> Any:
        message = self.messages[body["ts"]]
        if message["streaming"]:
            return "streaming_state_conflict"
        blocks = _checked(body.get("blocks") or [])
        texts = [b["text"] for b in blocks if b["type"] == "markdown"]
        if sum(map(len, texts)) > 12_000:
            return "msg_blocks_too_long"
        message.update(text="".join(texts), blocks=[b for b in blocks if b["type"] != "markdown"], fallback=body["text"], tasks={})
        return {"ts": body["ts"]}

    def do_chat_delete(self, body: dict[str, Any]) -> Any:
        del self.messages[body["ts"]]
        return {}

    def do_files_getUploadURLExternal(self, body: dict[str, Any]) -> Any:
        id = f"F{len(self.uploads) + 1}"
        self.uploads[id] = {"name": body["filename"], "length": int(body["length"]), "alt": body.get("alt_txt")}
        return {"file_id": id, "upload_url": str(self.server.make_url(f"/upload/{id}"))}

    async def _upload(self, request: web.Request) -> web.Response:
        upload = self.uploads[request.match_info["id"]]
        upload["data"] = await request.read()
        assert len(upload["data"]) == upload["length"]
        return web.Response(text="OK")

    def do_files_completeUploadExternal(self, body: dict[str, Any]) -> Any:
        files = body["files"]
        for file in files:
            self.uploads[file["id"]].update(title=file["title"], channel=body.get("channel_id"), thread=body.get("thread_ts"))
        return {"files": [{"id": f["id"], "title": f["title"]} for f in files]}

    async def _download(self, request: web.Request) -> web.Response:
        if request.headers.get("Authorization") != f"Bearer {BOT}":
            return web.Response(text="<html>Sign in</html>", content_type="text/html")
        data, kind = self.downloads[request.match_info["name"]]
        return web.Response(body=data, content_type=kind)

    # For tests

    def named(self, method: str) -> list[dict[str, Any]]:
        return [body for name, body in self.calls if name == method]

    def thread(self, ts: str) -> list[dict[str, Any]]:
        return [m for m in self.messages.values() if m["thread_ts"] == ts]

    async def drop(self) -> None:
        await self.sockets[-1].close(code=1011)

    async def settled(self) -> None:
        await asyncio.sleep(0.05)


def _loads(value: Any) -> Any:
    try:
        return json.loads(value) if isinstance(value, str) and value[:1] in "[{" else value
    except ValueError:
        return value


def _checked(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    assert len(blocks) <= 50
    for block in blocks:
        if block["type"] == "data_table":
            assert block["caption"] and 2 <= len(block["rows"]) <= 201 and 1 <= len(block["rows"][0]) <= 20
            for row in block["rows"]:
                assert len(row) == len(block["rows"][0])
                for cell in row:
                    assert cell["text"] and (cell["type"] == "raw_text" or isinstance(cell["value"], (int, float)))
            assert sum(len(c["text"]) for r in block["rows"] for c in r) <= 20_000
        elif block["type"] == "actions":
            ids = [e["action_id"] for e in block["elements"]]
            assert len(ids) == len(set(ids)) <= 25
            assert all(len(e["text"]["text"]) <= 75 and len(e["value"]) <= 2000 for e in block["elements"])
        elif block["type"] == "context":
            assert len(block["elements"]) <= 10
        else:
            assert block["type"] in ("markdown", "section")
    return blocks
