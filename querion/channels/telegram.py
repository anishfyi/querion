"""Telegram: long polling, answers that appear while they are written, charts inside the message.

Bots can send rich messages: headings, tables and pictures in one message. In a
direct chat the answer is first shown as a draft, with a stop button. A draft
fades after 30 seconds, so it is repainted while the work goes on.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import html
import json
import logging
import re
import secrets
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import httpx
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import PRODUCTION, TelegramAPIServer
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramAPIError,
    TelegramBadRequest,
    TelegramConflictError,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramNotFound,
    TelegramRetryAfter,
    TelegramUnauthorizedError,
)
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputRichMessage,
    InputRichMessageMedia,
    Message,
    ReplyParameters,
    Update,
)
from pydantic import ValidationError

from querion.channels import format as fmt
from querion.channels.base import Channel
from querion.channels.gateway import Where
from querion.channels.kit import ChannelError, LiveReply, Refused, Slow, patiently, read_file
from querion.types import Answer, File, Person, Question

T = TypeVar("T")
log = logging.getLogger("querion.channels.telegram")

BIGGEST = 20 * 1024 * 1024          # Telegram gives bots files up to 20 MB
LONGEST = 30_000                    # a rich message takes 32,768 characters
UPDATES = ["message", "callback_query", "stopped_message_generation"]
MENU = {"ask": "Ask a question in a group", "new": "Start a fresh conversation", "stop": "End what I'm working on",
        "status": "What I'm doing and what is left today", "metrics": "The numbers I know",
        "schedule": "Reports I send on their own", "help": "What you can ask"}


class TelegramReply(LiveReply):
    pause = 1.0
    refresh = 4.0                   # "typing" fades after five seconds and a draft after thirty

    def __init__(self, telegram: Telegram, chat: int | str, topic: int | None, *, private: bool, reply_to: int = 0,
                 asked: str = "") -> None:
        super().__init__(telegram.gateway, asked=asked)
        self.telegram = telegram
        self.chat = chat
        self.topic = topic
        self.private = private
        self.reply_to = reply_to
        self.draft = secrets.randbelow(2**31 - 1) + 1
        self._quote = f"<blockquote>{html.escape(fmt.cut(asked, 500))}</blockquote>\n" if asked else ""

    async def open(self) -> None:
        await self.telegram.call(lambda: self.telegram.bot.send_chat_action(self.chat, "typing", message_thread_id=self.topic), tries=1)

    async def show(self) -> None:
        if not self.private:
            await self.open()
            return
        doing = next((s.title for s in reversed(self.steps) if s.state == "working"), "")
        text = fmt.parts(self.text, LONGEST, fmt.telegram)[-1:] if self.text.strip() else []
        thinking = f"<tg-thinking>{html.escape(doing or 'Working on it')}</tg-thinking>" if not text or doing else ""
        body = InputRichMessage(html=self._quote + "".join(text) + thinking, skip_entity_detection=True)
        await self.telegram.call(lambda: self.telegram.bot.send_rich_message_draft(
            int(self.chat), self.draft, body, message_thread_id=self.topic, can_stop=True, keep_on_stop=True), tries=1)

    async def close(self, answer: Answer) -> None:
        await self.telegram.deliver(self.chat, answer, self, topic=self.topic, reply_to=self.reply_to, quote=self._quote)


class Telegram(Channel):
    name = "telegram"
    proof = "Tested against a local stand-in for the Bot API, not yet with a real bot."
    settings_help = {
        "bot_token": "Write to @BotFather in Telegram, send /newbot, and copy the token it gives you.",
        "groups": "Optional. A role for each group, for example  -1001234567890: sales. "
                  "In a group, reply to Querion or start with /ask, because Telegram shows bots nothing else.",
    }

    def __init__(self, gateway: Any, settings: dict[str, Any]) -> None:
        super().__init__(gateway, settings)
        self.token = str(settings.get("bot_token") or "")
        if not re.fullmatch(r"\d+:[\w\-]{20,}", self.token):
            raise ChannelError(f"Telegram needs bot_token. {self.settings_help['bot_token']}")
        api = str(settings.get("api") or "")
        self.server = TelegramAPIServer.from_base(api) if api else PRODUCTION
        self._bot: Bot | None = None
        self.me = ""
        self.my_id = 0
        self.wait = int(settings.get("wait") or 50)
        self._albums: dict[str, list[Message]] = {}
        self._buttons: OrderedDict[str, str] = OrderedDict()

    @property
    def bot(self) -> Bot:
        if self._bot is None:
            self._bot = Bot(self.token, session=AiohttpSession(api=self.server, timeout=60))
        return self._bot

    async def call(self, work: Callable[[], Awaitable[T]], tries: int = 4) -> T:
        """One request, with Telegram's errors in words that hold no address, since the address holds the token."""
        async def once() -> T:
            try:
                return await work()
            except TelegramRetryAfter as exc:
                raise Slow(exc.retry_after, "Telegram asked Querion to slow down.") from None
            except TelegramUnauthorizedError:
                raise Refused("Telegram refused the token. Copy it again from @BotFather.") from None
            except TelegramConflictError:
                raise Refused("Another program is reading this bot's messages. Stop it, or make a new bot for Querion.") from None
            except TelegramForbiddenError:
                raise Refused("Telegram doesn't let Querion write there. The person has to write first.") from None
            except (TelegramBadRequest, TelegramNotFound) as exc:
                raise Refused(f"Telegram refused the message: {exc.message}") from None
            except ClientDecodeError:
                raise Refused("Telegram sent an answer that Querion can't read.") from None
            except TelegramNetworkError:
                raise ChannelError("Telegram could not be reached.") from None
            except TelegramAPIError as exc:
                raise ChannelError(f"Telegram answered with an error ({type(exc).__name__}).") from None

        return await patiently(once, tries=tries)

    # Running

    async def run(self) -> None:
        me = await self.call(self.bot.get_me, tries=1)
        self.me, self.my_id = me.username or "", me.id
        await self.call(self.bot.delete_webhook)
        with contextlib.suppress(ChannelError):
            await self.call(lambda: self.bot.set_my_commands([BotCommand(command=c, description=d) for c, d in MENU.items()]))
        self.gateway.up(self.name)
        after: int | None = None
        while True:
            updates = await self.call(lambda: self._updates(after), tries=5)  # noqa: B023
            self.gateway.up(self.name)
            for update in updates:
                after = update.update_id + 1
                self._take(update)

    async def _updates(self, after: int | None) -> list[Update]:
        """New updates. One that can't be read is left out, or it would come back forever and block the rest."""
        try:
            return await self.bot.get_updates(offset=after, timeout=self.wait, allowed_updates=UPDATES, request_timeout=self.wait + 15)
        except ClientDecodeError as exc:
            raw = json.loads(exc.data) if isinstance(exc.data, (str, bytes)) else exc.data
            out = []
            for item in raw["result"]:
                try:
                    out.append(Update.model_validate(item, context={"bot": self.bot}))
                except ValidationError:
                    log.warning("Left out an update from Telegram that couldn't be read")
                    out.append(Update(update_id=item["update_id"]))
            return out

    async def close(self) -> None:
        if self._bot:
            bot, self._bot = self._bot, None
            await bot.session.close()

    async def among(self, chat: str, ids: list[str]) -> set[str]:
        """Which of these people are in a group. Telegram answers for one at a time, and only surely where the bot is an admin."""
        if len(ids) > 40:
            raise ChannelError("Too many people to look up one by one.")

        async def there(id: str) -> bool:
            try:
                member = await self.call(lambda: self.bot.get_chat_member(int(chat), int(id)), tries=1)
            except (ChannelError, ValueError):
                return True                                       # in doubt they read along
            return member.status not in ("left", "kicked") and getattr(member, "is_member", True)

        return {id for id, here in zip(ids, await asyncio.gather(*(there(i) for i in ids))) if here}

    # Coming in

    def _take(self, update: Update) -> None:
        if update.message:
            message = update.message
            if message.media_group_id:                        # an album arrives as one message per file
                group = self._albums.setdefault(message.media_group_id, [])
                group.append(message)
                if len(group) == 1:
                    self.gateway.later(self._on_album(message.media_group_id))
                return
            self.gateway.later(self._on_message([message]))
        elif update.callback_query:
            self.gateway.later(self._on_button(update.callback_query))
        elif update.stopped_message_generation:
            stopped = update.stopped_message_generation
            self.gateway.later(self.gateway.stop(thread(stopped.chat.id, stopped.message_thread_id)))

    async def _on_album(self, group: str) -> None:
        await asyncio.sleep(1)
        await self._on_message(self._albums.pop(group))

    async def _on_message(self, messages: list[Message]) -> None:
        message = messages[0]
        sender = message.from_user
        if sender is None or sender.is_bot:
            return
        private = message.chat.type == "private"
        topic = message.message_thread_id if message.is_topic_message or private else None
        written = next((t for m in messages if (t := m.text or m.caption)), "")
        text, named = self.read(written)
        replied = message.reply_to_message
        named = named or bool(replied and replied.from_user and replied.from_user.id == self.my_id)
        person = Person(self.name, str(sender.id), sender.full_name)
        question = Question(text, person, thread=thread(message.chat.id, topic), channel=self.name)
        where = Where(private, str(message.chat.id), named, f"{message.chat.id}:{message.message_id}", message.date.timestamp())
        reply = TelegramReply(self, message.chat.id, topic, private=private, reply_to=0 if private else message.message_id)
        if private or named:
            try:
                if await self.gateway.people.find(self.name, [str(sender.id)]):       # a stranger's files aren't fetched
                    question.files = [f for m in messages if (f := await self._file(m))]
            except ChannelError as exc:
                await reply.note(str(exc))
                return
        await self.gateway.handle(question, reply, where)

    def read(self, text: str) -> tuple[str, bool]:
        """The question without the bot's name, and whether the bot was named."""
        me = re.escape(self.me)
        named = bool(self.me and re.search(rf"@{me}\b", text, re.I))
        text = re.sub(r"^/ask(@\w+)?\s*", "", text)
        command = re.match(r"^/\w+(?:@\w+)?", text)
        if command:
            return text, named                          # the gateway reads commands with the bot's name on them
        return re.sub(rf"\s*@{me}\b[,:]?\s*", " ", text, flags=re.I).strip() if named else text.strip(), named

    async def _file(self, message: Message) -> File | None:
        photo = message.photo[-1] if message.photo else None
        found: Any = message.document or message.voice or message.audio or message.video_note or photo
        if found is None:
            return None
        ends = {"voice": "voice.ogg", "audio": "audio.mp3", "video_note": "video.mp4", "photo": "photo.jpg"}
        name = getattr(found, "file_name", None) or next((n for k, n in ends.items() if getattr(message, k)), "file")
        shown = fmt.clean_value(name)
        if (found.file_size or 0) > BIGGEST:
            raise ChannelError(f"{shown} is larger than 20 MB, the most that Telegram gives to a bot.")
        file = await self.call(lambda: self.bot.get_file(found.file_id))
        try:
            async with httpx.AsyncClient(timeout=60, follow_redirects=False) as web:
                got = await web.get(self.server.file_url(self.token, file.file_path or ""))
        except httpx.HTTPError as exc:
            raise ChannelError(f"I couldn't fetch {shown} ({type(exc).__name__}). Send it again.") from None
        if got.status_code != 200:
            raise ChannelError(f"Telegram didn't give me {shown}. Send it again.")
        return self.gateway.keep_file(self.name, name, got.content, getattr(found, "mime_type", None) or "")

    async def _on_button(self, query: CallbackQuery) -> None:
        with contextlib.suppress(ChannelError):
            await self.call(lambda: self.bot.answer_callback_query(query.id), tries=1)
        message, data = query.message, query.data or ""
        if message is None or not data:
            return
        text = data[2:] if data.startswith("t:") else self._buttons.get(data[2:], "")
        if not text and isinstance(message, Message) and message.reply_markup:            # after a restart only the label is left
            text = next((b.text.rstrip("…") for row in message.reply_markup.inline_keyboard for b in row if b.callback_data == data), "")
        if not text:
            return
        private = message.chat.type == "private"
        topic = getattr(message, "message_thread_id", None) if private or getattr(message, "is_topic_message", False) else None
        question = Question(text, Person(self.name, str(query.from_user.id), query.from_user.full_name),
                            thread=thread(message.chat.id, topic), channel=self.name)
        reply = TelegramReply(self, message.chat.id, topic, private=private, reply_to=0 if private else message.message_id, asked=text)
        await self.gateway.handle(question, reply, Where(private, str(message.chat.id), True, f"button:{query.id}"))

    # Going out

    def buttons(self, answer: Answer) -> InlineKeyboardMarkup | None:
        """A button carries 64 bytes. A longer question is kept here, and its label is the fallback."""
        rows = []
        for text in [*answer.next[:4], *(["Show the SQL"] if answer.queries else [])]:
            data = f"t:{text}"
            if len(data.encode()) > 64:
                key = hashlib.sha256(text.encode()).hexdigest()[:20]
                self._buttons[key] = text
                data = f"n:{key}"
            rows.append([InlineKeyboardButton(text=fmt.label(text, 60), callback_data=data)])
        while len(self._buttons) > 5000:
            self._buttons.popitem(last=False)
        return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None

    async def deliver(self, chat: int | str, answer: Answer, reply: LiveReply, *, topic: int | None = None, reply_to: int = 0,
                      quote: str = "") -> None:
        drawn = await reply.pictures(answer)
        below = []
        for i, (chart, _) in enumerate(drawn):
            title = html.escape(fmt.cut(" ".join(p for p in (chart.title, f"({chart.note})" if chart.note else "") if p), 300))
            below.append(f'<figure><img src="tg://photo?id=c{i}"/><figcaption>{title}</figcaption></figure>')
        for table, note in reply.small_tables(answer, drawn=bool(drawn), columns=5, rows=20):
            below.append(rich_table(table) + (f"<p>{html.escape(note)}</p>" if note else ""))
        source = fmt.read_from(answer.queries)
        if source:
            below.append(f"<footer>{html.escape(source)}</footer>")
        media = [InputRichMessageMedia(id=f"c{i}", media=InputMediaPhoto(media=BufferedInputFile(data, f"chart-{i + 1}.png")))
                 for i, (_, data) in enumerate(drawn)]
        parts = fmt.parts(reply.words(answer), LONGEST - len(quote) - sum(map(len, below)), fmt.telegram) or [""]
        parts[0] = quote + parts[0]
        aim: dict[str, Any] = {"message_thread_id": topic}
        if reply_to:
            aim["reply_parameters"] = ReplyParameters(message_id=reply_to, allow_sending_without_reply=True)
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            body = InputRichMessage(html=part + ("\n".join(below) if last else ""), media=media if last and media else None,
                                    skip_entity_detection=True)
            keys = self.buttons(answer) if last else None
            try:
                await self.call(lambda: self.bot.send_rich_message(chat, body, reply_markup=keys, **aim))  # noqa: B023
            except Refused as exc:
                log.warning("The rich message was refused, so a plain one goes out. %s", exc)
                await self._plainly(chat, fmt.plain(reply.words(answer)), drawn, keys, aim)
                break
        for file in answer.files:
            data = await asyncio.to_thread(read_file, file)
            await self.call(lambda: self.bot.send_document(chat, BufferedInputFile(data, file.name), message_thread_id=topic))  # noqa: B023

    async def _plainly(self, chat: int | str, text: str, drawn: list[Any], keys: Any, aim: dict[str, Any]) -> None:
        for _, data in drawn:
            with contextlib.suppress(Refused):
                await self.call(lambda: self.bot.send_photo(chat, BufferedInputFile(data, "chart.png"), **aim))  # noqa: B023
        parts = fmt.split(text, 4096) or ["Done."]
        for part in parts:
            await self.call(lambda: self.bot.send_message(  # noqa: B023
                chat, part, reply_markup=keys if part is parts[-1] else None, **aim))  # noqa: B023

    async def send(self, to: str, answer: Answer) -> None:
        chat: int | str = int(to) if re.fullmatch(r"-?\d+", to) else to
        await self.deliver(chat, answer, TelegramReply(self, chat, None, private=False))


def thread(chat: int, topic: int | None) -> str:
    return f"telegram:{chat}:{topic}" if topic else f"telegram:{chat}"


def rich_table(table: Any) -> str:
    """A table in Telegram's own HTML."""
    side = ["right" if kind == "number" else "left" for kind in table.kinds]
    head = "".join(f'<th align="{s}">{html.escape(fmt.heading(c))}</th>' for c, s in zip(table.columns, side))
    rows = ["<tr>" + "".join(f'<td align="{s}">{html.escape(fmt.cut(fmt.show(v), 120))}</td>' for v, s in zip(row, side)) + "</tr>"
            for row in table.rows]
    return f"<table bordered striped compact><tr>{head}</tr>{''.join(rows)}</table>"
