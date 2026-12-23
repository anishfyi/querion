"""WhatsApp through Meta's Cloud API, on a number that the company owns.

Meta calls a webhook for every message, so Querion needs a public address here.
Each message that a business sends costs money, so an answer is one message
wherever it fits: the chart as its picture, the text, and the follow-ups as buttons.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from querion.channels import format as fmt
from querion.channels.base import Channel
from querion.channels.gateway import BIGGEST_FILE, Where
from querion.channels.kit import ChannelError, LiveReply, Refused, Slow, patiently, read_file, safe_name
from querion.channels.people import same_id
from querion.types import Answer, File, Person, Question, new_id

log = logging.getLogger("querion.channels.whatsapp")

GRAPH = "https://graph.facebook.com/v27.0"
MEDIA_HOST = "lookaside.fbsbx.com"          # where Meta keeps what people send
WINDOW = 24 * 3600
BIGGEST_CALL = 4 * 1024 * 1024
_SLOW = {4, 80007, 130429, 131056, 133016}
_PASSING = {1, 2, 131000, 131016}
_DOCUMENTS = {
    ".txt": "text/plain", ".csv": "text/plain", ".md": "text/plain", ".sql": "text/plain", ".pdf": "application/pdf",
    ".xls": "application/vnd.ms-excel", ".doc": "application/msword", ".ppt": "application/vnd.ms-powerpoint",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


class WindowClosed(Refused):
    """The person hasn't written for 24 hours, so only a template may reach them."""


class WhatsAppReply(LiveReply):
    refresh = 20.0                  # "typing" fades after 25 seconds

    def __init__(self, whatsapp: WhatsApp, to: str, message: str = "") -> None:
        super().__init__(whatsapp.gateway)
        self.whatsapp = whatsapp
        self.to = to
        self.message = message
        self._typed = 0.0

    async def open(self) -> None:
        await self.show()

    async def show(self) -> None:
        """Only "typing". Progress in words would be a message that costs money."""
        if self.message and time.monotonic() - self._typed > 19:
            self._typed = time.monotonic()
            await self.whatsapp.typing(self.message)

    async def close(self, answer: Answer) -> None:
        await self.whatsapp.deliver(self.to, answer, self)


class WhatsApp(Channel):
    """A company's own WhatsApp Business number.

    Read this before switching it on. Since 15 January 2026 Meta's Business
    Solution Terms allow general-purpose AI assistants only where the law makes Meta
    allow them: Italy, Brazil, a list of European countries, Türkiye and the United
    Kingdom. India and the United States are not on that list. A company that answers
    its own staff about its own data should ask Meta at wabp_aiprovider@meta.com
    whether the rule touches it. Meta can block a number that breaks it.
    """

    name = "whatsapp"
    proof = "Tested against a local stand-in for Meta's Cloud API, not yet with a real number."
    warning = ("Meta doesn't allow AI assistants as the main product on WhatsApp Business in most countries, India and the United States "
               "among them. Ask Meta (wabp_aiprovider@meta.com) whether your use is allowed. It can block your number.")
    settings_help = {
        "phone_number_id": "A number. In your app at developers.facebook.com: WhatsApp > API setup > Phone number ID.",
        "token": "In Meta Business settings: System users > Generate token, with whatsapp_business_messaging. "
                 "Pick one that doesn't expire.",
        "app_secret": "In your app at developers.facebook.com: App settings > Basic > App secret. "
                      "Querion uses it to check that Meta is calling.",
        "verify_token": "Any long word you choose. Type the same one at WhatsApp > Configuration > Webhook, "
                        "with your address and /whatsapp as the callback URL, and subscribe to messages.",
        "template": "Optional. The name of an approved utility template with one variable in its body and a quick reply button. "
                    "Without it Querion can't send scheduled reports to people who haven't written for 24 hours.",
        "template_language": "Optional. The template's language code. It is en when you leave it out.",
    }

    def __init__(self, gateway: Any, settings: dict[str, Any]) -> None:
        super().__init__(gateway, settings)
        for key in ("phone_number_id", "token", "app_secret", "verify_token"):
            if not str(settings.get(key) or "").strip():
                raise ChannelError(f"WhatsApp needs {key}. {self.settings_help[key]}")
        self.number = str(settings["phone_number_id"]).strip()
        if not self.number.isdigit():
            raise ChannelError("WhatsApp's phone_number_id has only digits, and it isn't the phone number. "
                               + self.settings_help["phone_number_id"])
        self.graph = str(settings.get("api") or GRAPH).rstrip("/")
        self.media_host = str(settings.get("media_host") or MEDIA_HOST)
        self._web: httpx.AsyncClient | None = None
        self._heard: OrderedDict[str, float] = OrderedDict()          # when each person last wrote
        self._texts: OrderedDict[str, str] = OrderedDict()            # questions too long for a button's id
        self._held: OrderedDict[str, tuple[str, Answer]] = OrderedDict()    # for whom, and the report behind a template's button
        self._first: OrderedDict[str, tuple[str, Answer]] = OrderedDict()   # what was sent without knowing the window

    # Running

    async def run(self) -> None:
        if not self.gateway.config.web.get("address"):
            log.warning("WhatsApp needs a public address. Set `web: address` so that Meta can reach Querion.")
        while True:
            await self.call("GET", f"/{self.number}", params={"fields": "id"})        # says early when the token is no longer good
            self.gateway.up(self.name)
            await asyncio.sleep(600)

    async def close(self) -> None:
        if self._web:
            web, self._web = self._web, None
            await web.aclose()

    @property
    def web(self) -> httpx.AsyncClient:
        if self._web is None:
            self._web = httpx.AsyncClient(timeout=30, follow_redirects=False)
        return self._web

    async def call(self, method: str, path: str, **options: Any) -> dict[str, Any]:
        """One Graph request, repeated when Meta asks for patience."""
        sign = {"Authorization": f"Bearer {self.settings['token']}"}

        async def once() -> dict[str, Any]:
            try:
                got = await self.web.request(method, self.graph + path, headers=sign, **options)
            except httpx.ConnectError:
                raise ChannelError("Meta could not be reached.") from None
            except httpx.HTTPError as exc:                            # it may have arrived, and a second one would cost money again
                raise Refused(f"Meta didn't answer in time ({type(exc).__name__}).") from None
            try:
                body = got.json()
            except ValueError:
                body = {}
            if got.is_success and isinstance(body, dict):
                return body
            raise problem(got, body if isinstance(body, dict) else {})

        return await patiently(once)

    # Meta calls here

    def routes(self) -> list[Any]:
        return [Route("/whatsapp", self._hello, methods=["GET"]), Route("/whatsapp", self._called, methods=["POST"])]

    async def _hello(self, request: Request) -> Response:
        """Meta checks the address once, with the word that was typed in its settings."""
        asked = request.query_params
        good = hmac.compare_digest(asked.get("hub.verify_token", "").encode(), str(self.settings["verify_token"]).encode())
        challenge = asked.get("hub.challenge", "")
        if asked.get("hub.mode") != "subscribe" or not good or not re.fullmatch(r"[\w.\-]{1,200}", challenge):
            return PlainTextResponse("No", 403)
        return PlainTextResponse(challenge)

    async def _called(self, request: Request) -> Response:
        body = b""
        async for piece in request.stream():
            body += piece
            if len(body) > BIGGEST_CALL:
                return PlainTextResponse("Too large", 413)
        if not self.signed(body, request.headers.get("x-hub-signature-256", "")):
            log.warning("Left out a call to /whatsapp with a wrong signature")
            return PlainTextResponse("No", 401)
        try:
            data = json.loads(body)
        except ValueError:
            return PlainTextResponse("Not JSON", 400)
        self.gateway.later(self._take(data))
        return PlainTextResponse("OK")

    def signed(self, body: bytes, header: str) -> bool:
        expected = "sha256=" + hmac.new(str(self.settings["app_secret"]).encode(), body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected.encode(), header.encode("utf-8", "replace"))

    async def _take(self, data: dict[str, Any]) -> None:
        for entry in data.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                if change.get("field") != "messages" or (value.get("metadata") or {}).get("phone_number_id") != self.number:
                    continue
                names = {}
                for contact in value.get("contacts") or []:
                    name = (contact.get("profile") or {}).get("name") or ""
                    names |= {contact.get("wa_id"): name, contact.get("user_id"): name}
                for status in value.get("statuses") or []:
                    if status.get("status") == "failed":
                        self.gateway.later(self._failed(status))
                for message in value.get("messages") or []:
                    if not message.get("group_id"):
                        self.gateway.later(self._on_message(message, names))

    async def _on_message(self, message: dict[str, Any], names: dict[Any, str]) -> None:
        ids = tuple(str(i) for i in (message.get("from"), message.get("from_user_id")) if i)
        if not ids:
            return
        who, kind, at = ids[0], message.get("type"), float(message.get("timestamp") or 0)
        for id in ids:
            keep(self._heard, id, max(at, self._heard.get(id, 0.0)))
        name = names.get(who) or next((names[i] for i in ids if names.get(i)), "")
        reply = WhatsAppReply(self, who, message.get("id") or "")
        question = Question("", Person(self.name, who, name), thread=f"whatsapp:{who}", channel=self.name)
        content = message.get(kind) or {}
        if kind == "text":
            question.text = content.get("body") or ""
        elif kind == "interactive":
            picked = content.get(content.get("type")) or {}
            question.text = self._picked(str(picked.get("id") or ""), picked.get("description") or picked.get("title") or "")
        elif kind == "button":
            key = str(content.get("payload") or "").removeprefix("show:")
            to, held = self._held.get(key, ("", None))
            if held and any(same_id(self.name, to, i) for i in ids) and await self.gateway.people.find(self.name, ids):     # theirs, and still theirs
                del self._held[key]
                await self.deliver(who, held, reply)
                return
            question.text = content.get("text") or ""
        elif kind in ("document", "image", "audio", "video"):
            question.text = content.get("caption") or ""
            if await self.gateway.people.find(self.name, ids):                    # a stranger's files aren't fetched
                try:
                    question.files = [await self._file(kind, content)]
                except ChannelError as exc:
                    await reply.note(str(exc))
                    return
        else:
            return
        await self.gateway.handle(question, reply, Where(delivery=str(message.get("id") or ""), sent=at, also=ids[1:]))

    def _picked(self, id: str, label: str) -> str:
        return id[2:] if id.startswith("t:") else self._texts.get(id[2:], label.rstrip("…"))

    async def _file(self, kind: str, content: dict[str, Any]) -> File:
        media_type = str(content.get("mime_type") or "").split(";")[0].strip()
        ends = {"image": ".jpg", "audio": ".ogg", "video": ".mp4"}
        name = safe_name(str(content.get("filename") or f"{kind}{ends.get(kind, '')}"))
        found = await self.call("GET", f"/{str(content.get('id') or '')}", params={"phone_number_id": self.number})
        if int(found.get("file_size") or 0) > BIGGEST_FILE:
            raise ChannelError(f"{fmt.clean_value(name)} is larger than {BIGGEST_FILE // 1024 // 1024} MB.")
        url = str(found.get("url") or "")
        if urlsplit(url).netloc != self.media_host:                               # the token goes to Meta and nowhere else
            raise ChannelError(f"I couldn't fetch {fmt.clean_value(name)}. Send it again.")
        try:
            got = await self.web.get(url, headers={"Authorization": f"Bearer {self.settings['token']}"})
        except httpx.HTTPError:
            got = None
        if got is None or got.status_code != 200:
            raise ChannelError(f"I couldn't fetch {fmt.clean_value(name)}. Send it again.")
        return self.gateway.keep_file(self.name, name, got.content, media_type)

    async def _failed(self, status: dict[str, Any]) -> None:
        """Meta can accept a message and say only later that the 24 hours are over."""
        code = next((e.get("code") for e in status.get("errors") or []), None)
        to, answer = self._first.pop(str(status.get("id")), ("", None))
        log.warning("Meta didn't deliver a message (error %s)", code)
        if code == 131047 and answer:
            await self._by_template(to, answer)

    # Going out

    async def typing(self, message: str) -> None:
        await self.call("POST", f"/{self.number}/messages", json={
            "messaging_product": "whatsapp", "status": "read", "message_id": message, "typing_indicator": {"type": "text"}})

    async def message(self, to: str, kind: str, content: dict[str, Any]) -> str:
        """Send one message. `to` is a phone number, or Meta's own id for a person who hides theirs."""
        digits = re.sub(r"[\s().\-+]", "", to)
        aim = {"to": f"+{digits}"} if digits.isdigit() else {"recipient": to}
        sent = await self.call("POST", f"/{self.number}/messages", json={
            "messaging_product": "whatsapp", "recipient_type": "individual", **aim, "type": kind, kind: content})
        return str(((sent.get("messages") or [{}])[0]).get("id") or "")

    async def upload(self, name: str, data: bytes, media_type: str) -> str:
        sent = await self.call("POST", f"/{self.number}/media", data={"messaging_product": "whatsapp", "type": media_type},
                               files={"file": (name, data, media_type)})
        return str(sent["id"])

    async def deliver(self, to: str, answer: Answer, reply: LiveReply) -> list[str]:
        """The answer in as few messages as it fits in. Returns their ids."""
        drawn = await reply.pictures(answer, limit=3)
        text = reply.words(answer)
        for table, note in reply.small_tables(answer, drawn=bool(drawn), columns=3, rows=12):
            text += f"\n\n```\n{fmt.grid(table, 34)}\n```" + (f"\n{note}" if note else "")
        files = [f for f in answer.files if Path(f.name).suffix.lower() in _DOCUMENTS]
        for file in answer.files:
            if file not in files:
                link = self.gateway.link(file)
                text += f"\n\n{file.name}: {link}" if link else f"\n\nWhatsApp can't carry {file.name}. Ask me for a PDF or a spreadsheet."
        asks = [*answer.next[:3]]
        ids = []
        pictures = [(chart, await self.upload(f"chart-{i}.png", data, "image/png")) for i, (chart, data) in enumerate(drawn, 1)]
        shown = fmt.whatsapp(text)
        in_header = bool(asks and pictures and len(shown) <= 1024)
        if pictures and not asks and len(shown) <= 1024:                          # the text fits under the picture
            ids.append(await self.message(to, "image", {"id": pictures.pop(0)[1], "caption": shown}))
            text = ""
        for chart, media in pictures[1 if in_header else 0:]:
            ids.append(await self.message(to, "image", {"id": media, "caption": fmt.cut(fmt.plain(chart.title), 1000)}))
        *first, last = fmt.parts(text, 4096, fmt.whatsapp) or [""]
        for part in first:
            ids.append(await self.message(to, "text", {"body": part, "preview_url": False}))
        if not asks:
            if last:
                ids.append(await self.message(to, "text", {"body": last, "preview_url": False}))
        elif len(last) <= 1024:
            ids.append(await self.message(to, "interactive", self._buttons(last, asks, pictures[0][1] if in_header else "", answer)))
        else:
            ids.append(await self.message(to, "interactive", self._list(last, asks, answer)))
        for file in files:
            kind = _DOCUMENTS[Path(file.name).suffix.lower()]
            media = await self.upload(file.name, await asyncio.to_thread(read_file, file), kind)
            ids.append(await self.message(to, "document", {"id": media, "filename": file.name}))
        return ids

    def _id(self, text: str) -> str:
        if len(text) <= 190:
            return f"t:{text}"
        key = hashlib.sha256(text.encode()).hexdigest()[:24]
        keep(self._texts, key, text)
        return f"n:{key}"

    def _buttons(self, text: str, asks: list[str], picture: str, answer: Answer) -> dict[str, Any]:
        buttons = []
        for ask in asks:
            title = fmt.label(ask, 20)
            if all(b["reply"]["title"] != title for b in buttons):               # Meta refuses two buttons with the same words
                buttons.append({"type": "reply", "reply": {"id": self._id(ask), "title": title}})
        out: dict[str, Any] = {"type": "button", "body": {"text": text or "Done."}, "action": {"buttons": buttons}}
        if picture:
            out["header"] = {"type": "image", "image": {"id": picture}}
        source = fmt.read_from(answer.queries)
        return out | ({"footer": {"text": fmt.cut(source, 60)}} if source else {})

    def _list(self, text: str, asks: list[str], answer: Answer) -> dict[str, Any]:
        rows = [{"id": self._id(ask), "title": fmt.label(ask, 24), "description": fmt.cut(ask, 72)} for ask in asks]
        if answer.queries:
            rows.append({"id": "t:show the sql", "title": "Show the SQL", "description": "How I got these numbers"})
        return {"type": "list", "body": {"text": text}, "action": {"button": "Ask next", "sections": [{"title": "Ask next", "rows": rows}]}}

    async def send(self, to: str, answer: Answer) -> None:
        """A scheduled message. Outside the 24 hours it is a template whose button brings the whole report."""
        last = self._heard.get(re.sub(r"[\s().\-+]", "", to), self._heard.get(to))
        if last and time.time() - last > WINDOW - 60:
            await self._by_template(to, answer)
            return
        try:
            for id in await self.deliver(to, answer, WhatsAppReply(self, to)):
                keep(self._first, id, (to, answer), 500)
        except WindowClosed:
            await self._by_template(to, answer)

    async def _by_template(self, to: str, answer: Answer) -> None:
        name = str(self.settings.get("template") or "")
        for id, (_, sent) in list(self._first.items()):                          # the other parts of the same report
            if sent is answer:
                del self._first[id]
        if not name:
            raise WindowClosed("This person hasn't written for 24 hours, so WhatsApp only takes an approved template. "
                               "Make one in WhatsApp Manager and put its name under channels.whatsapp.template.")
        key = new_id("r_")
        keep(self._held, key, (to, answer), 200)
        line = re.sub(r"\s+", " ", fmt.plain(answer.headline or answer.text))    # Meta refuses line breaks here
        language = {"code": str(self.settings.get("template_language") or "en")}
        await self.message(to, "template", {"name": name, "language": language, "components": [
            {"type": "body", "parameters": [{"type": "text", "text": fmt.cut(line, 500) or "Your report is ready."}]},
            {"type": "button", "sub_type": "quick_reply", "index": "0", "parameters": [{"type": "payload", "payload": f"show:{key}"}]}]})


def keep(store: OrderedDict[str, Any], key: str, value: Any, most: int = 5000) -> None:
    """Remember, and forget the oldest when there are too many."""
    store[key] = value
    store.move_to_end(key)
    while len(store) > most:
        store.popitem(last=False)


def problem(got: httpx.Response, body: dict[str, Any]) -> ChannelError:
    """Meta's error in plain words. The number of the error is enough to look it up."""
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    code = int((error or {}).get("code") or 0)
    if code in (190, 104) or got.status_code == 401:
        return Refused("Meta refused the token. Make a new one for the system user and put it under channels.whatsapp.token.")
    if code == 131047:
        return WindowClosed("This person hasn't written for 24 hours.")
    if code == 132001:
        return Refused("Meta doesn't know that template in that language. Check its name and language in WhatsApp Manager.")
    if code in _SLOW or got.status_code == 429:
        return Slow(4.0, "Meta asked Querion to slow down.")
    if code in _PASSING or got.status_code >= 500:
        return ChannelError(f"Meta had a fault (error {code or got.status_code}).")
    return Refused(f"Meta refused the request (error {code or got.status_code}).")
