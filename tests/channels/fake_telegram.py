"""A local Bot API with the methods Querion uses, following core.telegram.org/bots/api (Bot API 10.5)."""

from __future__ import annotations

import asyncio
import json
import re
import time
from html.parser import HTMLParser
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer

TOKEN = "123456789:AAtest-token-for-the-local-stand-in"
TAGS = {"a", "b", "strong", "i", "em", "u", "s", "code", "h1", "h2", "h3", "h4", "h5", "h6", "p", "pre", "footer", "hr", "ul", "ol", "li",
        "blockquote", "br", "img", "figure", "figcaption", "table", "tr", "th", "td", "tg-thinking"}


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: set[str] = set()
        self.words = ""
        self.pictures: list[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        self.tags.add(tag)
        if tag == "img":
            self.pictures.append(re.fullmatch(r"tg://photo\?id=([\w-]{1,64})", dict(attrs)["src"]).group(1))

    def handle_data(self, data: str) -> None:
        self.words += data


class FakeTelegram:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.sent: list[dict[str, Any]] = []
        self.drafts: list[dict[str, Any]] = []
        self.updates: list[dict[str, Any]] = []
        self.pauses: dict[str, list[int]] = {}
        self.fail: dict[str, list[tuple[int, str]]] = {}
        self.members: dict[int, str] = {}                    # id -> status in every group
        self.files: dict[str, bytes] = {}
        self.ids = 100
        self.offsets: list[int] = []
        self.closing = False
        self._new = asyncio.Event()
        app = web.Application(client_max_size=64 * 1024 * 1024)
        app.router.add_post("/bot{token}/{method}", self._method)
        app.router.add_get("/file/bot{token}/{path:.*}", self._file)
        self.server = TestServer(app)

    async def __aenter__(self) -> FakeTelegram:
        await self.server.start_server()
        return self

    async def __aexit__(self, *_: object) -> None:
        self.closing = True
        self._new.set()
        await self.server.close()

    def settings(self) -> dict[str, Any]:
        return {"bot_token": TOKEN, "api": str(self.server.make_url("")).rstrip("/"), "wait": 1}

    # A person

    def push(self, **update: Any) -> None:
        self.updates.append({"update_id": 1000 + len(self.updates) + len(self.offsets) * 0, **update})
        self._new.set()

    def say(self, text: str = "", *, user: int = 1002, chat: int = 0, **more: Any) -> int:
        self.ids += 1
        kind: dict[str, Any] = {"id": user, "type": "private", "first_name": "P"}
        if chat:
            kind = {"id": chat, "type": "supergroup", "title": "Sales"}
        sender = {"id": user, "is_bot": False, "first_name": "Priya", "last_name": "N"}
        words = {"text": text} if text else {}
        self.push(message={"message_id": self.ids, "date": int(time.time()), "chat": kind, "from": sender, **words, **more})
        return self.ids

    def press(self, message: dict[str, Any], label: str, user: int = 1002) -> None:
        key = next(b for row in message["reply_markup"]["inline_keyboard"] for b in row if b["text"] == label)
        chat = message["chat_id"]
        self.push(callback_query={
            "id": f"cb{self.ids}", "chat_instance": "x", "from": {"id": user, "is_bot": False, "first_name": "Priya"},
            "data": key["callback_data"],
            "message": {"message_id": message["message_id"], "date": int(time.time()), "reply_markup": message["reply_markup"],
                        "chat": {"id": chat, "type": "private" if chat > 0 else "supergroup", "first_name": "P", "title": "S"}}})

    # The API

    async def _method(self, request: web.Request) -> web.Response:
        name = request.match_info["method"]
        if request.match_info["token"] != TOKEN:
            return self._error(401, "Unauthorized")
        body: dict[str, Any] = {}
        for key, value in (await request.post()).items():
            body[key] = value.file.read() if isinstance(value, web.FileField) else _loads(value)
        self.calls.append((name, body))
        if self.fail.get(name):
            return self._error(*self.fail[name].pop(0))
        if self.pauses.get(name):
            pause = self.pauses[name].pop(0)
            return web.json_response({"ok": False, "error_code": 429, "description": f"Too Many Requests: retry after {pause}",
                                      "parameters": {"retry_after": pause}}, status=429)
        result = getattr(self, f"do_{name}")(body)
        if asyncio.iscoroutine(result):
            result = await result
        if isinstance(result, str) and result.startswith("Bad Request"):
            return self._error(400, result)
        return web.json_response({"ok": True, "result": result})

    @staticmethod
    def _error(code: int, words: str) -> web.Response:
        return web.json_response({"ok": False, "error_code": code, "description": words}, status=code)

    def do_getMe(self, body: Any) -> Any:
        rights = ("can_join_groups", "can_read_all_group_messages", "supports_guest_queries", "supports_inline_queries",
                  "needs_inline_query_location", "can_connect_to_business", "has_main_web_app", "has_topics_enabled",
                  "allows_users_to_create_topics", "has_topic_sidebar", "can_manage_bots", "supports_join_request_queries")
        return {"id": 9, "is_bot": True, "first_name": "Querion", "username": "QuerionTestBot", **dict.fromkeys(rights, False)}

    def do_getChatMember(self, body: Any) -> Any:
        status = self.members.get(int(body["user_id"]))
        if status is None:
            return "Bad Request: member not found"
        user = {"id": int(body["user_id"]), "is_bot": False, "first_name": "Somebody"}
        return {"status": status, "user": user, **({"until_date": 0} if status == "kicked" else {}),
                **({"is_anonymous": False} if status == "creator" else {})}

    def do_deleteWebhook(self, body: Any) -> Any:
        return True

    def do_setMyCommands(self, body: Any) -> Any:
        return all(re.fullmatch(r"[a-z0-9_]{1,32}", c["command"]) and len(c["description"]) <= 256 for c in body["commands"])

    def do_answerCallbackQuery(self, body: Any) -> Any:
        return True

    def do_sendChatAction(self, body: Any) -> Any:
        return True

    async def do_getUpdates(self, body: Any) -> Any:
        offset = int(body.get("offset") or 0)
        self.offsets.append(offset)
        end = time.monotonic() + 1
        while time.monotonic() < end and not self.closing:
            found = [u for u in self.updates if u["update_id"] >= offset]
            if found:
                return found
            self._new.clear()
            try:
                await asyncio.wait_for(self._new.wait(), end - time.monotonic())
            except TimeoutError:
                break
        return []

    def _rich(self, body: dict[str, Any], draft: bool) -> tuple[str, _Tags]:
        rich = body["rich_message"]
        page = _Tags()
        page.feed(rich["html"])
        odd = page.tags - TAGS
        if odd or ("tg-thinking" in page.tags and not draft):
            return f"Bad Request: can't parse rich message: unsupported tag {odd}", page
        if len(rich["html"]) > 32_768:
            return "Bad Request: message is too long", page
        media = {m["id"]: m["media"] for m in rich.get("media") or []}
        for id in page.pictures:
            if draft or not body[media[id]["media"].removeprefix("attach://")].startswith(b"\x89PNG"):
                return "Bad Request: wrong media", page
        return "", page

    def do_sendRichMessageDraft(self, body: Any) -> Any:
        if int(body["chat_id"]) < 0 or not int(body["draft_id"]):
            return "Bad Request: drafts are for private chats"
        problem, page = self._rich(body, True)
        self.drafts.append({**body, "words": page.words, "html": body["rich_message"]["html"]})
        return problem or True

    def _keep(self, body: dict[str, Any], **more: Any) -> Any:
        self.ids += 1
        for row in ((body.get("reply_markup") or {}).get("inline_keyboard")) or []:
            for key in row:
                if len(key["callback_data"].encode()) > 64:
                    return "Bad Request: BUTTON_DATA_INVALID"
        chat = body["chat_id"]
        message = {**body, "message_id": self.ids, "chat_id": int(chat), **more}
        self.sent.append(message)
        kind = {"id": int(chat), "type": "private" if int(chat) > 0 else "supergroup"}
        return {"message_id": self.ids, "date": int(time.time()), "chat": kind}

    def do_sendRichMessage(self, body: Any) -> Any:
        problem, page = self._rich(body, False)
        return problem or self._keep(body, words=page.words, html=body["rich_message"]["html"], pictures=page.pictures)

    def do_sendMessage(self, body: Any) -> Any:
        return self._keep(body, words=body["text"]) if len(body["text"]) <= 4096 else "Bad Request: message is too long"

    def do_sendPhoto(self, body: Any) -> Any:
        return self._keep(body, words="[photo]")

    def do_sendDocument(self, body: Any) -> Any:
        name = body["document"].removeprefix("attach://")
        return self._keep(body, words="[document]", data=body[name])

    def do_getFile(self, body: Any) -> Any:
        return {"file_id": body["file_id"], "file_unique_id": "u", "file_path": f"documents/{body['file_id']}"}

    async def _file(self, request: web.Request) -> web.Response:
        name = request.match_info["path"].split("/")[-1]
        found = request.match_info["token"] == TOKEN and name in self.files
        return web.Response(body=self.files[name]) if found else web.Response(status=404)

    def named(self, method: str) -> list[dict[str, Any]]:
        return [body for name, body in self.calls if name == method]


def _loads(value: str) -> Any:
    return json.loads(value) if value[:1] in ("{", "[") else value
