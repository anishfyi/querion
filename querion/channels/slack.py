"""Slack: direct messages, mentions, threads, streamed answers.

Bolt keeps a socket open to Slack, so Querion needs no public address. An answer
is one streamed message with the steps on top, the text, the tables and the
follow-up buttons. Charts and files are uploaded into the same thread.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from slack_bolt.adapter.socket_mode.aiohttp import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp
from slack_sdk.errors import SlackApiError, SlackClientError
from slack_sdk.http_retry.builtin_async_handlers import AsyncConnectionErrorRetryHandler, AsyncRateLimitErrorRetryHandler
from slack_sdk.web.async_client import AsyncWebClient

from querion.channels import format as fmt
from querion.channels.base import Channel
from querion.channels.gateway import BIGGEST_FILE, Where
from querion.channels.kit import ChannelError, LiveReply, describe, read_file, rest
from querion.types import Answer, File, Person, Question, Table

log = logging.getLogger("querion.channels.slack")

ROOM = 10_500                       # Slack takes 12,000 characters in one stream
MANIFEST = Path(__file__).with_name("slack_manifest.yaml")
_NO_STREAM = {"message_not_in_streaming_state", "message_not_found", "msg_too_long", "streaming_mode_mismatch", "message_not_owned_by_app"}
MORE_SCOPES = ("Slack doesn't tell me who is in a channel, so there I show only what everybody I know on Slack may see. "
               "Add the scopes channels:read, groups:read and mpim:read under OAuth & Permissions, and install the app again.")
_BAD_BLOCKS = {"invalid_blocks", "invalid_blocks_format", "msg_blocks_too_long", "msg_blocks_too_many", "invalid_arguments"}


@dataclass(frozen=True)
class Place:
    """A thread, and who is asking in it."""

    channel: str
    thread: str
    user: str
    team: str

    @property
    def private(self) -> bool:
        return self.channel.startswith("D")

    @property
    def id(self) -> str:
        return f"slack:{self.channel}:{self.thread}"


class SlackReply(LiveReply):
    pause = 0.8

    def __init__(self, slack: Slack, place: Place, title: str = "", asked: str = "") -> None:
        super().__init__(slack.gateway, asked=fmt.literal(asked) if asked else "")
        self.slack = slack
        self.place = place
        self.title = title
        self.stream = ""                         # the message that is being written
        self.messages: list[str] = []            # all messages of this answer
        self.sent = ""
        self.in_stream = 0
        self.fenced = False
        self.shown: dict[str, tuple[str, str]] = {}

    async def open(self) -> None:
        await self.slack.status(self.place, "processing", self.title)
        if self.asked:
            await self._append([], f"> {fmt.slack(self.asked)}\n\n", count=False)

    async def show(self) -> None:
        await self._append(self._tasks(), "" if self.replaced else self.text[len(self.sent):])

    def _tasks(self) -> list[dict[str, Any]]:
        states = {"working": "in_progress", "done": "complete", "failed": "error"}
        chunks = []
        for step in self.steps[:50]:
            now = (states[step.state], step.detail)
            if self.shown.get(step.id) != now:
                self.shown[step.id] = now
                chunk = {"type": "task_update", "id": step.id, "title": step.title, "status": now[0]}
                chunks.append(chunk | ({"output": step.detail} if step.detail else {}))
        return chunks

    async def _append(self, chunks: list[dict[str, Any]], text: str, *, count: bool = True) -> None:
        """Add to the message. A new one is started when this one is full."""
        while True:
            piece = text[:fitting(text, ROOM - self.in_stream)]
            if piece:
                fence = "```\n" if self.fenced and not self.in_stream else ""
                chunks = [*chunks, {"type": "markdown_text", "text": fence + fmt.slack(piece)}]
            if chunks:
                await self._send(chunks)
                self.in_stream += len(piece)
                self.fenced ^= piece.count("```") % 2 == 1
                if count:
                    self.sent += piece
            text = text[len(piece):]
            if not text:
                return
            if self.fenced:                      # a code block that goes on in the next message is closed here
                await self._send([{"type": "markdown_text", "text": "\n```"}])
            await self.slack.client.chat_stopStream(channel=self.place.channel, ts=self.stream, session_status="processing")
            self.stream, self.in_stream, chunks = "", 0, []

    async def _send(self, chunks: list[dict[str, Any]]) -> None:
        client, place = self.slack.client, self.place
        if self.stream:
            await client.chat_appendStream(channel=place.channel, ts=self.stream, chunks=chunks)
            return
        for_whom = {} if place.private else {"recipient_user_id": place.user, "recipient_team_id": place.team}
        begun = await client.chat_startStream(channel=place.channel, thread_ts=place.thread, chunks=chunks,
                                              task_display_mode="timeline", **for_whom)
        self.stream = str(begun["ts"])
        self.messages.append(self.stream)

    async def close(self, answer: Answer) -> None:
        text = self.words(answer)
        blocks = self.slack.blocks(answer)
        try:
            if self.messages:
                await self._end(text, blocks)
            else:
                quote = f"> {self.asked}\n\n" if self.asked else ""
                await self.slack.post(self.place.channel, self.place.thread, quote + text, blocks)
        finally:
            if self.started:
                await self.slack.status(self.place, "active")
        await self.slack.upload(self.place.channel, self.place.thread, answer, await self.pictures(answer))

    async def _end(self, text: str, blocks: list[dict[str, Any]]) -> None:
        more = None if self.replaced or self.unsure else rest(self.sent, text)
        if more is not None and self.stream:
            try:
                await self._append(self._tasks(), more)
                await self._stop(blocks)
                return
            except SlackApiError as exc:
                if exc.response["error"] not in _NO_STREAM:
                    raise
        if self.stream:                          # stopped by Slack's own button, too old, or corrected: write it anew
            try:
                await self.slack.client.chat_stopStream(channel=self.place.channel, ts=self.stream)
            except SlackApiError as exc:
                if exc.response["error"] not in _NO_STREAM:
                    raise
            self.stream = ""
        quote = f"> {self.asked}\n\n" if self.asked else ""
        await self.slack.rewrite(self.place, self.messages, quote + text, blocks)

    async def _stop(self, blocks: list[dict[str, Any]]) -> None:
        client, at = self.slack.client, {"channel": self.place.channel, "ts": self.stream}
        try:
            await client.chat_stopStream(**at, blocks=blocks or None)
        except SlackApiError as exc:
            if exc.response["error"] not in _BAD_BLOCKS or not blocks:
                raise
            log.warning("Slack refused the table blocks: %s", exc.response["error"])
            await client.chat_stopStream(**at, blocks=simple(blocks) or None)
        self.stream = ""


class Slack(Channel):
    name = "slack"
    proof = "Tested against a local stand-in for Slack's Web API and Socket Mode, not yet in a real workspace."
    settings_help = {
        "bot_token": "Starts with xoxb-. In your Slack app: OAuth & Permissions > Install, then copy the Bot User OAuth Token.",
        "app_token": "Starts with xapp-. In your Slack app: Basic Information > App-Level Tokens > Generate, "
                     "with the scope connections:write.",
        "everyone": "Optional. A role for all full members of your workspace, so that nobody needs a code. Guests still do.",
        "groups": "Optional. The most that a channel may show, for example  C0123456789: sales. "
                  "Answers there also leave out what somebody in the channel may not see.",
    }

    def __init__(self, gateway: Any, settings: dict[str, Any]) -> None:
        super().__init__(gateway, settings)
        for key, start in (("bot_token", "xoxb-"), ("app_token", "xapp-")):
            if not str(settings.get(key) or "").startswith(start):
                raise ChannelError(f"Slack needs {key}. {self.settings_help[key]}")
        self.client = self._new_client()
        self.me = ""
        self.team = ""
        self._handler: AsyncSocketModeHandler | None = None
        self._users: OrderedDict[str, tuple[float, str, bool]] = OrderedDict()

    def _new_client(self) -> AsyncWebClient:
        base = str(self.settings.get("api") or "https://slack.com/api/")
        return AsyncWebClient(token=self.settings["bot_token"], base_url=base, timeout=30, logger=log, retry_handlers=[
            AsyncConnectionErrorRetryHandler(max_retry_count=2), AsyncRateLimitErrorRetryHandler(max_retry_count=3)])

    # Running

    async def run(self) -> None:
        try:
            me = await self.client.auth_test()
        except SlackApiError as exc:
            raise ChannelError(f"Slack refused the bot token ({exc.response['error']}). Copy it again from OAuth & Permissions.") from None
        except (SlackClientError, OSError) as exc:
            raise ChannelError(f"Slack could not be reached ({type(exc).__name__}).") from None
        self.me, self.team = str(me["user_id"]), str(me["team_id"])
        try:
            opened = await self.client.apps_connections_open(app_token=self.settings["app_token"])
        except SlackApiError as exc:
            raise ChannelError(f"Slack refused the app token ({exc.response['error']}). It needs the scope connections:write, "
                               "and Socket Mode must be on.") from None
        app = AsyncApp(client=self.client, logger=log)
        app.event("message")(self._on_message)
        app.event("app_mention")(self._on_message)
        app.event("agent_session_stopped")(self._on_stop)
        app.action(re.compile(r"^ask:"))(self._on_button)
        self._handler = AsyncSocketModeHandler(app, self.settings["app_token"], logger=log, web_client=self.client)
        socket = self._handler.client
        socket.wss_uri = opened["url"]
        try:
            await asyncio.wait_for(socket.connect(), 60)
            self.gateway.up(self.name)
            alive = time.monotonic()
            while time.monotonic() - alive < 60:              # the SDK reconnects by itself; this notices when it can't
                await asyncio.sleep(2)
                if await socket.is_connected():
                    alive = time.monotonic()
            raise ChannelError("The connection to Slack was lost.")
        except TimeoutError:
            raise ChannelError("Slack's socket did not open.") from None
        finally:
            await self.close()

    async def close(self) -> None:
        if self._handler:
            handler, self._handler = self._handler, None
            await handler.close_async()

    async def among(self, chat: str, ids: list[str]) -> set[str]:
        """Which of these people are in a channel, so that its answers fit all of them."""
        found: set[str] = set()
        after = ""
        for _ in range(50):
            try:
                page = await self.client.conversations_members(channel=chat, limit=200, cursor=after or None)
            except SlackApiError as exc:
                if exc.response["error"] == "missing_scope":
                    raise ChannelError(MORE_SCOPES) from None
                raise
            found |= set(page.get("members") or [])
            after = (page.get("response_metadata") or {}).get("next_cursor") or ""
            if not after:
                return found & set(ids)
        raise ChannelError("That channel has too many people to list.")

    # Coming in

    async def _on_message(self, event: dict[str, Any], body: dict[str, Any]) -> None:
        if event.get("bot_id") or event.get("subtype") not in (None, "file_share") or not event.get("user"):
            return
        if event["type"] == "message" and event.get("channel_type") != "im":
            return
        team = event.get("team") or body.get("team_id") or self.team
        place = Place(event["channel"], event.get("thread_ts") or event["ts"], event["user"], team)
        text = self.read(event.get("text") or "")
        self.gateway.later(self._ask(place, text, event["ts"], event.get("files") or [], sent=float(event["ts"])))

    async def _on_button(self, ack: Any, body: dict[str, Any]) -> None:
        await ack()
        message, action = body.get("message") or {}, body["actions"][0]
        channel = (body.get("channel") or {}).get("id") or (body.get("container") or {}).get("channel_id") or ""
        user = body["user"]
        place = Place(channel, message.get("thread_ts") or message.get("ts") or "", user["id"], user.get("team_id") or self.team)
        text = str(action.get("value") or "")
        self.gateway.later(self._ask(place, text, f"button:{action.get('action_ts')}", [], asked=text))

    async def _on_stop(self, event: dict[str, Any]) -> None:
        self.gateway.later(self.gateway.stop(f"slack:{event['channel']}:{event['thread_ts']}"))

    async def _ask(self, place: Place, text: str, delivery: str, files: list[dict[str, Any]], *,
                   sent: float = 0.0, asked: str = "") -> None:
        name, outsider = await self._who(place)
        reply = SlackReply(self, place, fmt.cut(fmt.clean_value(text), 200), asked)
        question = Question(text, Person(self.name, place.user, name), thread=place.id, channel=self.name)
        where = Where(place.private, place.channel, True, f"{place.channel}:{delivery}", sent, outsider)
        try:
            question.files = await self._files(files) if files and await self._may_send(place, outsider) else []
        except ChannelError as exc:
            await reply.note(str(exc))
            return
        await self.gateway.handle(question, reply, where)

    async def _may_send(self, place: Place, outsider: bool) -> bool:
        """A stranger's files aren't fetched."""
        return await self.gateway.people.find(self.name, [place.user], outsider=outsider) is not None

    async def _who(self, place: Place) -> tuple[str, bool]:
        """The person's name, and whether they are a guest or from another company."""
        known = self._users.get(place.user)
        if known and time.monotonic() - known[0] < 600:              # somebody can become a guest later
            return known[1], known[2]
        try:
            user = (await self.client.users_info(user=place.user))["user"]
        except (SlackClientError, OSError):
            return "", True
        profile = user.get("profile") or {}
        name = profile.get("display_name") or profile.get("real_name") or user.get("real_name") or user.get("name") or ""
        outsider = bool(user.get("is_restricted") or user.get("is_ultra_restricted") or user.get("is_stranger")
                        or user.get("team_id", self.team) != self.team)
        self._users[place.user] = (time.monotonic(), name, outsider)
        while len(self._users) > 2000:
            self._users.popitem(last=False)
        return name, outsider

    def read(self, text: str) -> str:
        """Slack's own marks for people, channels and links as plain words."""
        text = re.sub(rf"<@{re.escape(self.me)}(?:\|[^>]*)?>", " ", text) if self.me else text
        text = re.sub(r"<@(\w+)(?:\|([^>]*))?>", lambda m: f"@{m.group(2) or m.group(1)}", text)
        text = re.sub(r"<#(\w+)(?:\|([^>]*))?>", lambda m: f"#{m.group(2) or m.group(1)}", text)
        text = re.sub(r"<!(\w+)[^>]*>", r"@\1", text)
        text = re.sub(r"<(?:mailto:|tel:)?([^>|]+)(?:\|([^>]*))?>", lambda m: m.group(2) or m.group(1), text)
        return re.sub(r"[ \t]{2,}", " ", html.unescape(text)).strip()

    async def _files(self, files: list[dict[str, Any]]) -> list[File]:
        out = []
        home = urlsplit(str(self.settings.get("files") or "https://files.slack.com")).netloc
        async with httpx.AsyncClient(timeout=60, follow_redirects=False) as web:
            for file in files[:5]:
                if file.get("file_access") == "check_file_info":
                    file = (await self.client.files_info(file=file["id"]))["file"]
                name = str(file.get("name") or "file")
                url = str(file.get("url_private_download") or file.get("url_private") or "")
                if urlsplit(url).netloc != home:                  # the token goes to Slack's own files and nowhere else
                    raise ChannelError(f"I can't open {fmt.clean_value(name)}, because it isn't kept in Slack.")
                if int(file.get("size") or 0) > BIGGEST_FILE:
                    raise ChannelError(f"{fmt.clean_value(name)} is larger than {BIGGEST_FILE // 1024 // 1024} MB.")
                try:
                    got = await web.get(url, headers={"Authorization": f"Bearer {self.settings['bot_token']}"})
                except httpx.HTTPError as exc:
                    raise ChannelError(f"I couldn't fetch {fmt.clean_value(name)} ({type(exc).__name__}). Send it again.") from None
                kind = got.headers.get("content-type", "")
                if got.status_code != 200 or ("text/html" in kind and not name.lower().endswith((".html", ".htm"))):
                    raise ChannelError(f"Slack didn't give me {fmt.clean_value(name)}. Check that the app has the scope files:read.")
                out.append(self.gateway.keep_file(self.name, name, got.content, str(file.get("mimetype") or "")))
        return out

    # Going out

    async def status(self, place: Place, status: str, title: str = "") -> None:
        """Slack shows "Working..." with a stop button while a session is processing."""
        extra = {"title": title} if title else {}
        try:
            await self.client.agents_sessions_setStatus(channel_id=place.channel, thread_ts=place.thread, status=status, **extra)
        except SlackApiError as exc:
            log.info("The session's status was not set: %s", exc.response["error"])

    def blocks(self, answer: Answer) -> list[dict[str, Any]]:
        """What stands below the text: tables, buttons, and where the numbers came from."""
        out: list[dict[str, Any]] = [data_table(t) for t in fmt.tables_to_show(answer, limit=2) if len(t.columns) <= 20]
        buttons = [button(i, text) for i, text in enumerate(answer.next[:4])]
        if answer.queries:
            buttons.append(button(9, "Show the SQL"))
        if buttons:
            out.append({"type": "actions", "elements": buttons})
        source = fmt.read_from(answer.queries)
        if source:
            out.append({"type": "context", "elements": [{"type": "plain_text", "text": fmt.cut(fmt.clean_value(source), 300)}]})
        return out

    async def post(self, channel: str, thread: str, text: str, blocks: list[dict[str, Any]]) -> None:
        *first, last = fmt.parts(text, ROOM, fmt.slack) or [""]
        at = {"channel": channel, "unfurl_links": False, "unfurl_media": False} | ({"thread_ts": thread} if thread else {})
        for part in first:
            await self.client.chat_postMessage(**at, text=short(part), blocks=[words(part)])
        await with_blocks(self.client.chat_postMessage, last, blocks, **at)

    async def rewrite(self, place: Place, messages: list[str], text: str, blocks: list[dict[str, Any]]) -> None:
        """Put the right answer in place of what was streamed."""
        parts = fmt.parts(text, ROOM, fmt.slack) or [""]
        for ts, part in zip(messages, parts):
            below = blocks if part is parts[-1] else []
            await with_blocks(self.client.chat_update, part, below, channel=place.channel, ts=ts)
        for ts in messages[len(parts):]:
            await self.client.chat_delete(channel=place.channel, ts=ts)
        if len(parts) > len(messages):
            await self.post(place.channel, place.thread, "\n\n".join(parts[len(messages):]), blocks)

    async def upload(self, channel: str, thread: str, answer: Answer, pictures: list[Any]) -> None:
        """All pictures and files in one message."""
        uploads: list[dict[str, Any]] = [
            {"file": data, "filename": f"chart-{i}.png", "title": fmt.cut(chart.title, 200) or "Chart", "alt_txt": describe(chart)}
            for i, (chart, data) in enumerate(pictures, 1)]
        for file in answer.files:
            uploads.append({"file": await asyncio.to_thread(read_file, file), "filename": file.name, "title": file.name})
        if uploads:
            await self.client.files_upload_v2(file_uploads=uploads, channel=channel, **({"thread_ts": thread} if thread else {}))

    async def send(self, to: str, answer: Answer) -> None:
        if to[:1] in "UW":
            to = (await self.client.conversations_open(users=to))["channel"]["id"]
        reply = SlackReply(self, Place(to, "", "", self.team))
        await self.post(to, "", reply.words(answer), self.blocks(answer))
        await self.upload(to, "", answer, await reply.pictures(answer))


def fitting(text: str, room: int) -> int:
    """How much of the text fits, ending at a paragraph, a line or a word."""
    if len(text) <= room:
        return len(text)
    for mark in ("\n\n", "\n", " "):
        at = text.rfind(mark, 0, max(0, room))
        if at > room * 0.6:
            return at + len(mark)
    return room if room > 1000 else 0


# Blocks

def words(text: str) -> dict[str, Any]:
    return {"type": "markdown", "text": text}


def short(text: str) -> str:
    """The line for the notification."""
    return fmt.cut(fmt.plain(text), 300)


async def with_blocks(call: Any, text: str, blocks: list[dict[str, Any]], **at: Any) -> None:
    """Send with blocks, and once more with simpler ones when Slack refuses them."""
    body = [words(text)] if text else []
    try:
        await call(**at, text=short(text) or "Querion", blocks=[*body, *blocks])
    except SlackApiError as exc:
        if exc.response["error"] not in _BAD_BLOCKS or not blocks:
            raise
        log.warning("Slack refused the blocks: %s", exc.response["error"])
        await call(**at, text=short(text) or "Querion", blocks=[*body, *simple(blocks)])


def button(index: int, text: str) -> dict[str, Any]:
    label = {"type": "plain_text", "text": fmt.label(text, 75)}
    return {"type": "button", "action_id": f"ask:{index}", "value": text[:2000], "text": label}


def data_table(table: Table) -> dict[str, Any]:
    """Slack's own table: people can sort it, page through it and copy it. It takes 200 rows and 20,000 characters."""
    header = [{"type": "raw_text", "text": fmt.heading(c)} for c in table.columns]
    rows, size = [header], sum(len(c["text"]) for c in header)
    for row in table.rows[:200]:
        cells = []
        for value in row[:len(header)]:
            text = fmt.cut(fmt.show(value), 200)
            number = isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) < 1e15
            cells.append({"type": "raw_number", "value": value, "text": text} if number else {"type": "raw_text", "text": text})
        cells += [{"type": "raw_text", "text": "-"}] * (len(header) - len(cells))
        size += sum(len(c["text"]) for c in cells)
        if size > 9_000:
            break
        rows.append(cells)
    left = len(table.rows) - len(rows) + 1
    caption = fmt.cut(table.title or "The numbers", 120) + (f" ({left:,} more rows, ask for a spreadsheet)" if left else "")
    return {"type": "data_table", "caption": caption, "rows": rows, "page_size": 10}


def simple(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same with tables in letters of equal width, for a workspace that has no table block yet."""
    out = []
    for block in blocks:
        if block["type"] == "data_table":
            head, *body = [[cell["text"] for cell in row] for row in block["rows"][:16]]
            kinds = ["number" if c["type"] == "raw_number" else "text" for c in block["rows"][-1]]
            grid = html.escape(fmt.grid(Table(head, body, kinds), 80), quote=False)[:2900]
            block = {"type": "section", "text": {"type": "mrkdwn", "text": f"```\n{grid}\n```"}}
        out.append(block)
    return out
