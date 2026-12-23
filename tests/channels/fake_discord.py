"""A local Discord: the REST API and the gateway socket, after Discord's developer documentation.

It says hello, takes the identify or resume, counts the events it sends, and
keeps to the limits: 2,000 characters, 100 for a button's id, and one message
for one nonce.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import discord
import yarl
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer
from discord.gateway import DiscordWebSocket
from discord.http import Route

TOKEN = "stand-in.for.discord"
ME, GUILD, SALES, THREAD, DM, BOT_ROLE = 900, 700, 701, 702, 800, 750


def user(id: int, name: str, bot: bool = False) -> dict[str, Any]:
    return {"id": str(id), "username": name.lower(), "global_name": name, "discriminator": "0", "avatar": None, "bot": bot}


def answer(body: Any, status: int = 200) -> web.Response:
    """Discord names the type without a character set, and the library compares it letter for letter."""
    return web.Response(body=json.dumps(body).encode(), status=status, headers={"Content-Type": "application/json"})


class FakeDiscord:
    def __init__(self) -> None:
        self.users = {ME: user(ME, "Querion", True), 5001: user(5001, "Anish"), 5002: user(5002, "Priya"), 5009: user(5009, "Zoe")}
        self.members = {5001, 5002}
        self.messages: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        self.extra: dict[str, dict[str, Any]] = {}                   # what the bot sent and uploaded for a message
        self.calls: list[tuple[str, str, Any]] = []
        self.nonces: dict[str, str] = {}
        self.acked: list[str] = []
        self.identified: list[dict[str, Any]] = []
        self.resumed: list[dict[str, Any]] = []
        self.fail: list[tuple[int, dict[str, Any], bool]] = []       # status, body, and whether the message was kept all the same
        self.files: dict[str, bytes] = {}
        self.refuse_token = False
        self.no_text = False
        self.seq = 0
        self.sent: list[tuple[int, str]] = []
        self.next_id = int(time.time() * 1000 - discord.utils.DISCORD_EPOCH) << 22
        self.ws: web.WebSocketResponse | None = None
        app = web.Application(client_max_size=30 * 1024 * 1024)
        api = "/api/v10"
        app.router.add_get(f"{api}/users/@me", self._me)
        app.router.add_get(f"{api}/oauth2/applications/@me", self._application)
        app.router.add_get(f"{api}/users/{{id}}", self._user)
        app.router.add_get(f"{api}/guilds/{{guild}}/members/{{id}}", self._member)
        app.router.add_post(f"{api}/users/@me/channels", self._direct)
        app.router.add_get(f"{api}/channels/{{id}}", self._channel)
        app.router.add_post(f"{api}/channels/{{id}}/typing", self._typing)
        app.router.add_post(f"{api}/channels/{{id}}/messages", self._post)
        app.router.add_patch(f"{api}/channels/{{id}}/messages/{{message}}", self._edit)
        app.router.add_post(f"{api}/interactions/{{id}}/{{token}}/callback", self._ack)
        app.router.add_get("/files/{name}", self._get_file)
        app.router.add_get("/gateway/", self._gateway)
        self.server = TestServer(app)

    async def __aenter__(self) -> FakeDiscord:
        await self.server.start_server()
        self._was = Route.BASE, DiscordWebSocket.DEFAULT_GATEWAY
        Route.BASE = str(self.server.make_url("/api/v10"))
        DiscordWebSocket.DEFAULT_GATEWAY = yarl.URL(self.socket)
        return self

    async def __aexit__(self, *_: object) -> None:
        Route.BASE, DiscordWebSocket.DEFAULT_GATEWAY = self._was
        await self.server.close()

    @property
    def socket(self) -> str:
        return str(self.server.make_url("/gateway/")).replace("http", "ws", 1)

    def id(self) -> str:
        self.next_id += 1 << 22
        return str(self.next_id)

    # REST

    async def _log(self, request: web.Request) -> tuple[Any, list[tuple[str, bytes]]]:
        assert request.headers.get("Authorization") == f"Bot {TOKEN}"
        files: list[tuple[str, bytes]] = []
        body: Any = None
        if request.content_type.startswith("multipart/"):
            async for part in await request.multipart():
                if part.name == "payload_json":
                    body = json.loads(await part.text())
                else:
                    files.append((part.filename or "", bytes(await part.read())))
        elif request.can_read_body:
            body = await request.json()
        self.calls.append((request.method, request.path.removeprefix("/api/v10"), body))
        return body, files

    async def _me(self, request: web.Request) -> web.Response:
        if self.refuse_token:
            return answer({"message": "401: Unauthorized", "code": 0}, status=401)
        await self._log(request)
        return answer({**self.users[ME], "verified": True, "mfa_enabled": False, "locale": "en-US", "flags": 0})

    async def _application(self, request: web.Request) -> web.Response:
        await self._log(request)
        return answer({
            "id": str(ME), "name": "Querion", "icon": None, "description": "", "bot_public": False, "bot_require_code_grant": False,
            "verify_key": "0" * 64, "flags": 0, "owner": self.users[5001], "summary": "", "team": None})

    async def _user(self, request: web.Request) -> web.Response:
        await self._log(request)
        found = self.users.get(int(request.match_info["id"]))
        return answer(found) if found else answer({"message": "Unknown User", "code": 10013}, status=404)

    async def _member(self, request: web.Request) -> web.Response:
        id = int(request.match_info["id"])
        if id not in self.members:
            return answer({"message": "Unknown Member", "code": 10007}, status=404)
        return answer({"user": self.users[id], "roles": [], "joined_at": "2026-01-01T00:00:00+00:00", "deaf": False, "mute": False, "flags": 0})

    async def _direct(self, request: web.Request) -> web.Response:
        body, _ = await self._log(request)
        return answer(self.channel(DM + int(body["recipient_id"]) % 100))

    def channel(self, id: int) -> dict[str, Any]:
        if id >= DM:
            return {"id": str(id), "type": 1, "last_message_id": None, "recipients": [self.users[5000 + id - DM]]}
        if id == THREAD:
            return {"id": str(id), "type": 11, "guild_id": str(GUILD), "parent_id": str(SALES), "owner_id": "5002", "name": "a thread",
                    "message_count": 1, "member_count": 1, "rate_limit_per_user": 0, "last_message_id": None,
                    "thread_metadata": {"archived": False, "auto_archive_duration": 60, "archive_timestamp": "2026-12-23T00:00:00+00:00",
                                        "locked": False}}
        return {"id": str(id), "type": 0, "guild_id": str(GUILD), "name": "sales", "position": 0, "permission_overwrites": [],
                "topic": None, "nsfw": False, "parent_id": None, "rate_limit_per_user": 0, "last_message_id": None}

    async def _channel(self, request: web.Request) -> web.Response:
        await self._log(request)
        return answer(self.channel(int(request.match_info["id"])))

    async def _typing(self, request: web.Request) -> web.Response:
        await self._log(request)
        return web.Response(status=204)

    def _check(self, body: dict[str, Any]) -> None:
        assert len(body.get("content") or "") <= 2000 and body["allowed_mentions"]["parse"] == []
        for row in body.get("components") or []:
            assert len(row["components"]) <= 5
            assert all(len(b["custom_id"]) <= 100 and len(b["label"]) <= 80 for b in row["components"])

    async def _post(self, request: web.Request) -> web.Response:
        body, files = await self._log(request)
        self._check(body)
        kept = True
        status, words = 200, {}
        if self.fail:
            status, words, kept = self.fail.pop(0)
        if body["nonce"] in self.nonces and body["enforce_nonce"]:
            return answer(self.messages[self.nonces[body["nonce"]]])
        if kept:
            id = self.id()
            self.messages[id] = {
                **self.message(id, int(request.match_info["id"]), ME, body.get("content") or ""),
                "components": body.get("components") or [], "flags": body.get("flags") or 0}
            self.extra[id] = {"uploaded": files, "asked": body, "edited": False}
            self.order.append(id)
            self.nonces[body["nonce"]] = id
        return answer(self.messages[id] if status == 200 else words, status=status)

    async def _edit(self, request: web.Request) -> web.Response:
        body, files = await self._log(request)
        self._check(body)
        if self.fail:
            status, words, _ = self.fail.pop(0)
            return answer(words, status=status)
        message = self.messages.get(request.match_info["message"])
        if message is None:
            return answer({"message": "Unknown Message", "code": 10008}, status=404)
        message.update(content=body.get("content") or "", components=body.get("components") or message["components"])
        self.extra[message["id"]] |= {"uploaded": files, "edited": True}
        return answer(message)

    async def _ack(self, request: web.Request) -> web.Response:
        assert (await request.json())["type"] == 6
        id = request.match_info["id"]
        self.acked.append(id)
        if request.query.get("with_response", "").lower() not in ("1", "true"):
            return web.Response(status=204)
        return answer({"interaction": {"id": id, "type": 3, "response_message_loading": False, "response_message_ephemeral": False}})

    async def _get_file(self, request: web.Request) -> web.Response:
        assert "Authorization" not in request.headers
        data = self.files.get(request.match_info["name"])
        return web.Response(body=data) if data is not None else web.Response(status=404)

    # The gateway

    async def _gateway(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=None)
        await ws.prepare(request)
        await ws.send_json({"op": 10, "d": {"heartbeat_interval": 41_250}, "s": None, "t": None})
        async for raw in ws:
            if raw.type is not WSMsgType.TEXT:
                break
            got = json.loads(raw.data)
            if got["op"] == 1:
                await ws.send_json({"op": 11, "d": None, "s": None, "t": None})
            elif got["op"] == 2:
                assert got["d"]["token"] == TOKEN
                self.identified.append(got["d"])
                self.ws = ws
                await self.event("READY", {
                    "v": 10, "user": self.users[ME], "guilds": [{"id": str(GUILD), "unavailable": True}], "session_id": "s1",
                    "resume_gateway_url": self.socket, "application": {"id": str(ME), "flags": 0}})
                await self.event("GUILD_CREATE", self.guild())
            elif got["op"] == 6:
                assert got["d"]["token"] == TOKEN and got["d"]["session_id"] == "s1"
                self.resumed.append(got["d"])
                self.ws = ws
                for seq, line in self.sent:
                    if seq > got["d"]["seq"]:
                        await ws.send_str(line)
                await self.event("RESUMED", {})
        return ws

    def guild(self) -> dict[str, Any]:
        role = {"name": "Querion", "color": 0, "colors": {"primary_color": 0, "secondary_color": None, "tertiary_color": None},
                "hoist": False, "position": 1, "permissions": "0", "managed": True, "mentionable": True, "flags": 0}
        everyone = {**role, "id": str(GUILD), "name": "@everyone", "managed": False}
        mine = {**role, "id": str(BOT_ROLE), "tags": {"bot_id": str(ME)}}
        return {"id": str(GUILD), "name": "Acme", "icon": None, "splash": None, "owner_id": "5001", "afk_timeout": 300,
                "verification_level": 0,
                "default_message_notifications": 0, "explicit_content_filter": 0, "mfa_level": 0, "premium_tier": 0, "nsfw_level": 0,
                "preferred_locale": "en-US", "features": [], "emojis": [], "stickers": [], "member_count": 3, "unavailable": False,
                "large": False, "roles": [everyone, mine], "channels": [self.channel(SALES)], "threads": [self.channel(THREAD)],
                "members": [], "presences": [], "voice_states": [],
                "stage_instances": [], "guild_scheduled_events": [], "soundboard_sounds": [], "system_channel_flags": 0}

    async def event(self, name: str, data: dict[str, Any]) -> None:
        self.seq += 1
        line = json.dumps({"op": 0, "t": name, "s": self.seq, "d": data})
        self.sent.append((self.seq, line))
        if self.ws is not None and not self.ws.closed:
            await self.ws.send_str(line)

    async def cut(self) -> None:
        """The line drops, as it does when a laptop changes networks."""
        ws, self.ws = self.ws, None
        assert ws is not None
        await ws.close(code=4000)

    # People

    def message(self, id: str, channel: int, who: int, text: str, **more: Any) -> dict[str, Any]:
        return {"id": id, "channel_id": str(channel), "author": self.users[who], "content": text, "timestamp": "2026-12-23T10:00:00+00:00",
                "edited_timestamp": None, "tts": False, "mention_everyone": False, "mentions": [], "mention_roles": [], "attachments": [],
                "embeds": [], "pinned": False, "type": 0, "components": [], **more}

    async def say(self, text: str, who: int = 5002, channel: int | None = None, **more: Any) -> dict[str, Any]:
        channel = channel or DM + who % 100
        body = self.message(self.id(), channel, who, text, **more)
        body["timestamp"] = discord.utils.utcnow().isoformat()
        body["mentions"] = [self.users[i] for i in self.users if f"<@{i}>" in text]
        body["mention_roles"] = [str(BOT_ROLE)] if f"<@&{BOT_ROLE}>" in text else []
        if channel < DM:
            body |= {"guild_id": str(GUILD), "member": {"roles": [], "joined_at": "2026-01-01T00:00:00+00:00", "deaf": False, "mute": False,
                                                        "flags": 0}}
        await self.event("MESSAGE_CREATE", body)
        return body

    async def press(self, message: dict[str, Any], label: str, who: int = 5002) -> None:
        button = next(b for row in message["components"] for b in row["components"] if b["label"] == label)
        channel = int(message["channel_id"])
        body: dict[str, Any] = {
            "id": self.id(), "application_id": str(ME), "type": 3, "token": "press-token", "version": 1, "channel_id": str(channel),
            "channel": self.channel(channel), "message": message,
            "data": {"custom_id": button["custom_id"], "component_type": 2}, "locale": "en-US", "entitlements": [], "app_permissions": "0",
            "authorizing_integration_owners": {}, "context": 1, "attachment_size_limit": 20971520}
        if channel < DM:
            body |= {"guild_id": str(GUILD), "member": {"user": self.users[who], "roles": [], "joined_at": "2026-01-01T00:00:00+00:00",
                                                        "deaf": False, "mute": False, "permissions": "0", "flags": 0}}
        else:
            body["user"] = self.users[who]
        await self.event("INTERACTION_CREATE", body)

    def done(self, count: int = 1) -> list[dict[str, Any]] | None:
        """The bot's messages, once the last one is whole."""
        found = [self.messages[i] for i in self.order]
        return found if len(found) >= count and (found[-1]["components"] or not found[-1]["content"].startswith("-#")) else None

    async def quiet(self, seconds: float = 0.2) -> None:
        await asyncio.sleep(seconds)
