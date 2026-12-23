"""iMessage on a Chert line, through Chert's public API (https://app.chert.dev/skills.md).

A Shared line has no webhook, so Querion reads the newest messages every few
seconds. Chert shows only the last four digits of the phone a text came from, and
nothing else that tells two phones apart. Another phone can end in the same four. So
a text counts as a member's only when it carries a code that Querion sent to that
member's full number. Whoever writes without one gets nothing: their question waits,
and the code for it goes to the number in the settings. iMessage shows no Markdown,
so the answer goes out as plain sentences.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import secrets
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from querion.channels import format as fmt
from querion.channels.base import Channel
from querion.channels.gateway import Where
from querion.channels.kit import ChannelError, LiveReply, Refused, Slow, patiently
from querion.types import Answer, File, Person, Question, new_id

log = logging.getLogger("querion.channels.imessage")

API = "https://app.chert.dev/api/v1"
HOSTS = {"app.chert.dev", "app.trychert.com"}       # the key goes nowhere else
LONGEST = 1500                                      # Chert takes 4,000 characters, but a bubble that long is hard to read
BIGGEST_PICTURE = 4 * 1024 * 1024
FRESH = 600.0                                       # after a start, only unanswered texts of the last ten minutes count
_OVER = {"sent", "unknown", "cancelled"}
CODE_LIFE = 12 * 3600.0
HELD = 3600.0                                       # how long a question waits for its code
MOST_ASKED = (5, 600.0)                             # codes sent to one number in this many seconds
MOST_WRONG = (5, 900.0)                             # wrong codes from numbers with one ending


@dataclass
class Code:
    """Sent to one full number, so whoever repeats it reads that number's messages."""

    phone: str
    made: float
    held: dict[str, Any] | None = None              # the text that waits for it


class IMessageReply(LiveReply):
    refresh = 2.0

    def __init__(self, imessage: IMessage, to: str) -> None:
        super().__init__(imessage.gateway)
        self.imessage = imessage
        self.to = to
        self._told = False

    async def show(self) -> None:
        """One word of comfort when it takes long. More would use up the hour's messages."""
        if not self._told and time.monotonic() - self.started > self.imessage.patience:
            self._told = True
            await self.imessage.text(self.to, "Working on it. This one takes a little longer.", new_id("note_"))

    async def close(self, answer: Answer) -> None:
        await self.imessage.deliver(self.to, answer, self)


class IMessage(Channel):
    name = "imessage"
    proof = "Tested against a local stand-in for Chert's API, not yet on a real line."
    settings_help = {
        "api_key": "Starts with ftk_. On https://app.chert.dev/developer, a project owner makes a project API key.",
        "project_id": "Your project's id, from https://app.chert.dev or from `chert status`.",
        "line_id": "Optional. Which line to use, when your project has more than one.",
        "codes": "Optional. false trusts the last four digits of a number, so nobody types a code. Answers still go only to the listed number, "
                 "but somebody whose number ends in the same four digits could then ask in that person's name.",
    }

    def __init__(self, gateway: Any, settings: dict[str, Any]) -> None:
        super().__init__(gateway, settings)
        for key in ("api_key", "project_id"):
            if not str(settings.get(key) or "").strip():
                raise ChannelError(f"iMessage needs {key}. {self.settings_help[key]}")
        self.api = str(settings.get("api") or API).rstrip("/")
        at = urlsplit(self.api)
        if not (at.scheme == "https" and at.netloc in HOSTS) and at.hostname != "127.0.0.1":
            raise ChannelError("iMessage's address must be app.chert.dev, because the key may go nowhere else.")
        self.every = float(settings.get("every") or 2.0)
        self.patience = float(settings.get("patience") or 12.0)
        self.line = str(settings.get("line_id") or "")
        self.codes = settings.get("codes", True)
        if not isinstance(self.codes, bool):
            raise ChannelError("iMessage's `codes` should be true or false.")
        self.pictures_ok: set[str] = set()
        self._states: OrderedDict[str, str] = OrderedDict()
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._codes: OrderedDict[str, Code] = OrderedDict()
        self._sent_codes: dict[str, deque[float]] = {}
        self._wrong: dict[str, deque[float]] = {}
        self._web: httpx.AsyncClient | None = None

    @property
    def web(self) -> httpx.AsyncClient:
        if self._web is None:
            self._web = httpx.AsyncClient(timeout=30, follow_redirects=False)
        return self._web

    async def close(self) -> None:
        if self._web:
            web, self._web = self._web, None
            await web.aclose()

    async def call(self, method: str, path: str, *, key: str = "", tries: int = 4, **options: Any) -> dict[str, Any]:
        """One request. A POST carries a key, so Chert takes a repeat for the same message."""
        headers = {"Authorization": f"Bearer {self.settings['api_key']}", "X-Chert-Project-Id": str(self.settings["project_id"])}
        if key:
            headers["Idempotency-Key"] = f"querion-{key}"[:200]
        headers |= options.pop("headers", {})

        async def once() -> dict[str, Any]:
            try:
                got = await self.web.request(method, self.api + path, headers=headers, **options)
            except httpx.HTTPError as exc:
                raise ChannelError(f"Chert could not be reached ({type(exc).__name__}).") from None
            try:
                body = got.json()
            except ValueError:
                body = None
            if got.is_success and isinstance(body, (dict, list)):
                return body if isinstance(body, dict) else {"items": body}
            raise problem(got, body if isinstance(body, dict) else {})

        return await patiently(once, tries=tries)

    # Running

    async def run(self) -> None:
        await self._pick_line()
        first, last_news = True, time.monotonic()
        while True:
            page = await self.call("GET", "/shared-messages", tries=6)
            self.gateway.up(self.name)
            if await self._read(page, first):
                last_news = time.monotonic()
            first = False
            quiet = time.monotonic() - last_news > 300
            await asyncio.sleep(self.every * (2.5 if quiet else 1))

    async def _pick_line(self) -> None:
        body = await self.call("GET", "/lines", tries=2)
        found = body.get("items") or body.get("lines") or body.get("data") or []
        lines = [str(x.get("id")) for x in found if isinstance(x, dict) and x.get("id")]
        if self.line:
            if self.line not in lines:
                raise ChannelError("Your Chert project has no line with that line_id.")
        elif len(lines) == 1:
            self.line = lines[0]
        elif lines:
            raise ChannelError(f"Your Chert project has {len(lines)} lines. Put the one to use under channels.imessage.line_id.")
        else:
            raise ChannelError("Your Chert project has no line yet. Get one at https://app.chert.dev.")

    async def _read(self, page: dict[str, Any], first: bool) -> bool:
        """Take the new texts, oldest first. The list has no cursor, so what was seen is remembered."""
        can = page.get("image_capability") or {}
        self.pictures_ok = set(can.get("content_types") or []) if can.get("enabled") else set()
        items = [i for i in page.get("items") or [] if isinstance(i, dict) and i.get("line_id") in (None, self.line)]
        answered: dict[str, float] = {}
        for item in items:
            if item.get("direction") == "outbound":
                remember(self._states, str(item.get("id")), str(item.get("state")))
                who = digits(item.get("masked_recipient"))
                answered[who] = max(answered.get(who, 0.0), when(item))
        news = False
        for item in reversed(items):
            id = str(item.get("id"))
            if item.get("direction") != "inbound" or id in self._seen:
                continue
            remember(self._seen, id, None)
            old = when(item) < max(time.time() - FRESH, answered.get(digits(item.get("masked_recipient")), 0.0))
            if first and old:
                continue
            news = True
            self.gateway.later(self._on_text(item))
        return news

    async def _on_text(self, item: dict[str, Any]) -> None:
        text = str(item.get("text") or "").strip()
        if re.fullmatch(r"(?i)join\s+\S+", text):                       # how a phone joins a Chert project, not a question
            return
        end = digits(item.get("masked_recipient"))[-4:]
        phones = {digits(p): p for p in await self.gateway.people.ids(self.name) if digits(p).endswith(end)} if len(end) == 4 else {}
        if not phones:
            await self.gateway.remark(self.name, f"Somebody whose number ends in {end} wrote to me on iMessage. To let them in, "
                                                 "add their full number under people.members.")
            return
        if not self.codes and len(phones) == 1:
            code, rest = Code(next(iter(phones.values())), time.time()), text
        else:
            code, rest = self._proven(text, end, phones)            # also when two listed numbers end alike
        if code is None:
            for phone in phones.values():
                await self._ask_back(phone, item if len(phones) == 1 else None)
            return
        if not rest and not item.get("attachments"):
            item, code.held = code.held if code.held and time.time() - when(code.held) < HELD else {}, None
            rest = str(item.get("text") or "").strip()
        reply = IMessageReply(self, code.phone)
        if not rest and not item.get("attachments"):
            await reply.note("That's the right code. Write your question after it, in the same message.")
            return
        question = Question(rest, Person(self.name, code.phone), thread=f"imessage:{digits(code.phone)}", channel=self.name)
        try:
            question.files = [await self._picture(a) for a in (item.get("attachments") or [])[:3]]
        except ChannelError as exc:
            await reply.note(str(exc))
            return
        await self.gateway.handle(question, reply, Where(delivery=str(item.get("id")), sure=False))

    # Who writes

    def _proven(self, text: str, end: str, phones: dict[str, str]) -> tuple[Code | None, str]:
        """The code at the start of a text and the words after it. Only one that went to a number with this ending counts."""
        match = re.match(r"\s*(\d{3})[ \-]?(\d{3})(?!\d)[\s,.:;\-]*", text)
        now = time.time()
        if not match or not allowed(self._wrong, end, *MOST_WRONG, now):
            return None, text
        code = self._codes.get("".join(match.groups()))
        if code and now - code.made < CODE_LIFE and digits(code.phone) in phones:
            return code, text[match.end():].strip()
        self._wrong[end].append(now)
        return None, text

    def _code(self, phone: str, held: dict[str, Any] | None = None) -> str:
        """A code for this number. One without a question of its own is used again while it is fresh."""
        now = time.time()
        for word in reversed(self._codes):
            old = self._codes[word]
            if held is None and digits(old.phone) == digits(phone) and now - old.made < CODE_LIFE / 2:
                return word
        while (word := str(100_000 + secrets.randbelow(900_000))) in self._codes:
            pass
        remember(self._codes, word, Code(phone, now, held))
        return word

    async def _ask_back(self, phone: str, item: dict[str, Any] | None) -> None:
        """Ask the listed number whether it was them. Whoever wrote hears nothing, unless it was."""
        if not allowed(self._sent_codes, digits(phone), *MOST_ASKED, time.time()):
            return
        self._sent_codes[digits(phone)].append(time.time())
        why = "I see only the last four digits of a number, so this shows me that it was you. If it wasn't, do nothing."
        if item is None:                            # two members share an ending, and one mustn't read what the other asked
            said = f"Somebody whose number ends like yours wrote to me. To ask, send your question again and start it with {self._code(phone)}."
        else:
            words = fmt.cut(re.sub(r"\s+", " ", fmt.unlinked(fmt.clean_value(str(item.get("text") or "")))), 200)
            said = f'You asked: "{words}".' if words else "You sent a picture."
            said += f" Reply {self._code(phone, item)} to get the answer."
        try:
            await self.text(phone, f"{said}\n\n{why}", new_id("code_"))
        except ChannelError as exc:
            log.warning("The code could not be sent. %s", exc)

    async def _picture(self, attachment: dict[str, Any]) -> File:
        found = await self.call("GET", f"/shared-messages/attachments/{attachment.get('id')}")
        url = str(found.get("download_url") or found.get("url") or "")
        at = urlsplit(url)
        if at.scheme != "https" and at.hostname != "127.0.0.1":
            raise ChannelError("I couldn't open that picture. Send it again.")
        try:
            got = await self.web.get(url)                                # a short-lived address of its own, so without the key
        except httpx.HTTPError:
            raise ChannelError("I couldn't open that picture. Send it again.") from None
        if got.status_code != 200:
            raise ChannelError("I couldn't open that picture. Send it again.")
        kind = str(attachment.get("content_type") or got.headers.get("content-type") or "")
        end = {"image/png": "png", "image/jpeg": "jpg", "video/mp4": "mp4", "video/quicktime": "mov"}.get(kind, "bin")
        return self.gateway.keep_file(self.name, f"picture.{end}", got.content, kind)

    # Going out

    async def text(self, to: str, text: str, key: str, attachment: str = "") -> str:
        body: dict[str, Any] = {"line_id": self.line, "recipient": "+" + re.sub(r"\D", "", to)}
        if text:
            body["text"] = text
        if attachment:
            body["attachments"] = [attachment]
        sent = await self.call("POST", "/shared-messages", key=key, json=body)
        sent = sent.get("message") if isinstance(sent.get("message"), dict) else sent
        return str(sent.get("id") or "")

    async def deliver(self, to: str, answer: Answer, reply: LiveReply) -> None:
        kind = "image/png" if "image/png" in self.pictures_ok else ""
        drawn = [d for d in await reply.pictures(answer, limit=2) if len(d[1]) <= BIGGEST_PICTURE] if kind else []
        text = fmt.plain(reply.words(answer))
        for table, note in reply.small_tables(answer, drawn=bool(drawn), columns=3, rows=10):
            text += f"\n\n{fmt.rows_as_lines(table)}" + (f"\n{note}" if note else "")
        for file in answer.files:
            link = self.gateway.link(file)
            text += f"\n\n{file.name}: {link}" if link else f"\n\n{file.name} is ready. Ask me for it in an app that takes files."
        asks = "\n".join(f"{i}. {ask}" for i, ask in enumerate(answer.next[:4], 1))
        end = digits(to)[-4:]
        if self.codes or sum(digits(p).endswith(end) for p in await self.gateway.people.ids(self.name)) > 1:
            code = self._code(to)
            text += f"\n\nStart your next message with {code}." + (f" For example, {code} 1 asks the first of these:\n{asks}" if asks else "")
        elif asks:
            text += f"\n\nAnswer with a number to ask one of these:\n{asks}"
        text = fmt.unlinked(text)              # Messages makes a link of every name that looks like a site
        key = new_id("m_")                 # one for each delivery: the same report can go to several people
        out: list[tuple[str, str]] = [(part, "") for part in fmt.split(text, LONGEST)]
        for i, (_, data) in enumerate(drawn):
            sent = await self.call("POST", "/shared-messages/attachments", key=f"{key}-p{i}", content=data,
                                   headers={"Content-Type": kind},
                                   params={"line_id": self.line, "filename": f"chart-{i + 1}.png", "content_type": kind})
            out.insert(i, ("", str(sent.get("attachment_id") or "")))
        before = ""
        for i, (words, attachment) in enumerate(out):
            await self._settled(before)                                 # or the bubbles could arrive in another order
            before = await self.text(to, words, f"{key}-{i}", attachment)

    async def _settled(self, id: str) -> None:
        for _ in range(32):
            if not id or self._states.get(id) in _OVER:
                return
            await asyncio.sleep(0.25)

    async def send(self, to: str, answer: Answer) -> None:
        if not self.line:
            await self._pick_line()
        await self.deliver(to, answer, IMessageReply(self, to))


def allowed(times: dict[str, deque[float]], key: str, most: int, seconds: float, now: float) -> bool:
    """Whether something happened fewer than `most` times in the last `seconds`."""
    kept = times.setdefault(key, deque(maxlen=most))
    while kept and now - kept[0] > seconds:
        kept.popleft()
    return len(kept) < most


def digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def when(item: dict[str, Any]) -> float:
    try:
        return dt.datetime.fromisoformat(str(item.get("created_at")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time()


def remember(store: OrderedDict[str, Any], key: str, value: Any) -> None:
    store[key] = value
    while len(store) > 2000:
        store.popitem(last=False)


def problem(got: httpx.Response, body: dict[str, Any]) -> ChannelError:
    """Chert's refusal in its own code, with the next step it names."""
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    error = error or {}
    code = re.sub(r"[^\w.\-]", "", str(error.get("code") or ""))[:60]
    details = error.get("details") if isinstance(error.get("details"), dict) else {}
    step = fmt.cut(re.sub(r"\s+", " ", str((details or {}).get("next_step") or "")), 200)
    if got.status_code in (401, 403):
        return Refused(f"Chert refused the key ({code or got.status_code}). Check api_key and project_id. {step}".strip())
    if got.status_code == 402:
        return Refused("Your Chert project has no credit left for texts. See https://app.chert.dev/billing.")
    if got.status_code == 429:
        pause = got.headers.get("retry-after", "")
        return Slow(float(pause) if re.fullmatch(r"\d{1,5}", pause) else 30.0, "Chert's limit of messages an hour is reached.")
    if got.status_code >= 500:
        return ChannelError(f"Chert had a fault ({code or got.status_code}).")
    return Refused(f"Chert refused the request ({code or got.status_code}). {step}".strip())
