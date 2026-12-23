"""Discord: direct messages and mentions in a server, with one message that fills up as the answer is written.

Discord shows a bot the text of a message only when the bot is named in it or
written to directly, and that is all Querion asks for. The library keeps the
connection, resumes it after a cut and waits when Discord asks for it.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import logging
import re
import secrets
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar
from urllib.parse import urlsplit

import aiohttp
import discord

from querion.channels import format as fmt
from querion.channels.base import Channel
from querion.channels.gateway import BIGGEST_FILE, Where
from querion.channels.kit import ChannelError, LiveReply, Refused, describe, patiently, read_file
from querion.types import Answer, File, Person, Question

T = TypeVar("T")
log = logging.getLogger("querion.channels.discord")

LONGEST = 2000
BIGGEST_UPLOAD = 20 * 1024 * 1024
BIGGEST_REQUEST = 24 * 1024 * 1024
NOBODY = discord.AllowedMentions.none()         # an answer never pings anybody, whatever the data says


class DiscordReply(LiveReply):
    pause = 1.3                     # about five edits in five seconds is the most Discord takes
    refresh = 8.0                   # "typing" fades after ten seconds

    def __init__(self, app: Discord, place: Any, *, reply_to: discord.Message | None = None, asked: str = "") -> None:
        super().__init__(app.gateway, asked=asked)
        self.app = app
        self.place = place
        self.reply_to = reply_to
        self.message: discord.Message | None = None
        self._shown = ""
        self._nonce = nonce()       # the first message has one key, so a send that was cut off isn't doubled

    async def open(self) -> None:
        await self.app.call(self.place.typing, tries=1)

    async def show(self) -> None:
        text = fmt.discord(self.text).strip()
        if len(text) > LONGEST - 200:
            text = fmt.split(text, LONGEST - 200)[0] + "\n-# The rest follows."
        if not text:
            text = f"-# {fmt.cut(self.steps[-1].title, 300)}" if self.steps else ""
        text = self.quote() + text
        if not text.strip() or text == self._shown:
            await self.open()
            return
        await self.put(text)
        self._shown = text

    def quote(self) -> str:
        return f"> {fmt.literal(fmt.cut(self.asked, 300))}\n" if self.asked else ""

    async def put(self, text: str, *, files: Any = None, **more: Any) -> None:
        """Write the first message, or write over it."""
        if self.message is None:
            aim = {"reference": self.reply_to.to_reference(fail_if_not_exists=False), "mention_author": False} if self.reply_to else {}
            self.message = await self.app.post(self.place, text, key=self._nonce, files=files, **aim, **more)
            return
        message = self.message

        def work() -> Awaitable[Any]:
            extra = {"attachments": attached(files)} if files else {}
            return message.edit(content=text, allowed_mentions=NOBODY, suppress=True, **extra, **more)

        await self.app.call(work)

    async def close(self, answer: Answer) -> None:
        await self.app.deliver(self, answer)


class Discord(Channel):
    name = "discord"
    proof = "Tested against a local stand-in for Discord's API and gateway, not yet with a real bot."
    settings_help = {
        "bot_token": "At discord.com/developers/applications: New Application > Bot > Reset Token, and copy it. Then invite the bot under "
                     "Installation with the scope bot and the permissions Send Messages, Send Messages in Threads, Attach Files "
                     "and Read Message History. In a server, start a question with the bot's name.",
        "groups": "Optional. A role for each channel, by its id, for example  1234567890123456789: sales. "
                  "Switch on Developer Mode in Discord to copy an id.",
    }

    def __init__(self, gateway: Any, settings: dict[str, Any]) -> None:
        super().__init__(gateway, settings)
        self.token = str(settings.get("bot_token") or "").strip()
        if not re.fullmatch(r"[\w\-]+\.[\w\-]+\.[\w\-]+", self.token):
            raise ChannelError(f"Discord needs bot_token. {self.settings_help['bot_token']}")
        self.options: dict[str, Any] = {}                 # for a stand-in
        self.file_hosts = {"cdn.discordapp.com", "media.discordapp.net"}
        self.client: discord.Client | None = None
        self._ready = asyncio.Event()
        self._questions: OrderedDict[str, str] = OrderedDict()

    # Running

    async def run(self) -> None:
        intents = discord.Intents(guilds=True, guild_messages=True, dm_messages=True)
        discord.VoiceClient.warn_nacl = discord.VoiceClient.warn_dave = False        # Querion doesn't join voice channels
        client = discord.Client(intents=intents, allowed_mentions=NOBODY, max_messages=None, **self.options)

        async def on_ready() -> None:
            self._ready.set()
            self.gateway.up(self.name)

        async def on_message(message: discord.Message) -> None:
            self.gateway.later(self._on_message(message))

        async def on_interaction(interaction: discord.Interaction) -> None:
            self.gateway.later(self._on_button(interaction))

        async def on_error(event: str, *_: Any) -> None:
            log.warning("Discord's event %s could not be handled.", event)

        for handler in (on_ready, on_message, on_interaction, on_error):
            client.event(handler)
        self.client = client
        try:
            await client.start(self.token)
        except discord.LoginFailure:
            raise ChannelError("Discord refused the token. Copy it again from the Bot page of your application.") from None
        except discord.ConnectionClosed as exc:
            raise ChannelError(f"Discord closed the connection (code {exc.code}).") from None
        except (discord.HTTPException, discord.GatewayNotFound, aiohttp.ClientError, OSError) as exc:
            raise ChannelError(f"Discord could not be reached ({type(exc).__name__}).") from None
        finally:
            await self.close()
        raise ChannelError("Discord ended the connection.")

    async def close(self) -> None:
        self._ready.clear()
        client, self.client = self.client, None
        if client and not client.is_closed():
            await client.close()

    async def call(self, work: Callable[[], Awaitable[T]], tries: int = 4) -> T:
        """One request. The library has already waited where Discord asked it to."""
        async def once() -> T:
            try:
                return await work()
            except discord.Forbidden:
                raise Refused("Discord doesn't let Querion write there. Check the bot's permissions in that channel.") from None
            except discord.HTTPException as exc:
                if exc.status >= 500 or exc.status == 429:
                    raise ChannelError(f"Discord answered with error {exc.status}.") from None
                raise Refused(f"Discord refused the message (error {exc.status}, code {exc.code}).") from None
            except (aiohttp.ClientError, OSError, TimeoutError) as exc:
                raise ChannelError(f"Discord could not be reached ({type(exc).__name__}).") from None

        return await patiently(once, tries=tries)

    async def post(self, place: Any, text: str, *, key: str = "", files: Any = None, **more: Any) -> discord.Message:
        """One new message. Its key makes Discord drop a repeat."""
        key = key or nonce()

        def work() -> Awaitable[discord.Message]:
            extra = {"files": attached(files)} if files else {}
            return place.send(text, nonce=key, allowed_mentions=NOBODY, suppress_embeds=True, **extra, **more)

        return await self.call(work)

    async def among(self, chat: str, ids: list[str]) -> set[str] | None:
        """Which of these people are on the server of a channel. A closed channel may have fewer readers, which makes this the careful answer."""
        place = self.client.get_channel(int(chat)) if self.client else None
        server = getattr(place, "guild", None)
        if server is None or len(ids) > 40:
            return None

        async def there(id: str) -> bool:
            try:
                await server.fetch_member(int(id))
            except discord.NotFound:
                return False
            except (discord.HTTPException, aiohttp.ClientError, OSError, ValueError):
                return True                                       # in doubt they read along
            return True

        return {id for id, here in zip(ids, await asyncio.gather(*(there(i) for i in ids))) if here}

    # Coming in

    async def _on_message(self, message: discord.Message) -> None:
        client = self.client
        if client is None or client.user is None or message.author.bot or message.webhook_id:
            return
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        private = isinstance(message.channel, discord.DMChannel)
        named = client.user in message.mentions or any(r.tags and r.tags.bot_id == client.user.id for r in message.role_mentions)
        if not private and not named:
            return
        person = Person(self.name, str(message.author.id), message.author.display_name)
        question = Question(self.read(message), person, thread=f"discord:{message.channel.id}", channel=self.name)
        reply = DiscordReply(self, message.channel, reply_to=None if private else message)
        try:
            if message.attachments and await self.gateway.people.find(self.name, [person.id]):      # a stranger's files aren't fetched
                question.files = [await self._file(a) for a in message.attachments[:5]]
        except ChannelError as exc:
            await reply.note(str(exc))
            return
        where = Where(private, room(message.channel), True, str(message.id), message.created_at.timestamp())
        await self.gateway.handle(question, reply, where)

    def read(self, message: discord.Message) -> str:
        """The question without Querion's name, and with other people's names in place of their numbers."""
        text = message.content
        me = self.client.user.id if self.client and self.client.user else 0
        text = re.sub(rf"<@!?{me}>", " ", text)
        for role in message.role_mentions:
            if role.tags and role.tags.bot_id == me:
                text = text.replace(role.mention, " ")
        for person in message.mentions:
            text = re.sub(rf"<@!?{person.id}>", lambda _, p=person: p.display_name, text)
        return re.sub(r"[ \t]{2,}", " ", text).strip(" ,:")

    async def _file(self, file: discord.Attachment) -> File:
        shown = fmt.clean_value(file.filename)
        if file.size > BIGGEST_FILE:
            raise ChannelError(f"{shown} is larger than {BIGGEST_FILE // 1024 // 1024} MB.")
        if (urlsplit(file.url).hostname or "") not in self.file_hosts:
            raise ChannelError(f"I couldn't fetch {shown}, because it isn't on Discord's own server.")
        try:
            data = await self.call(file.read)
        except ChannelError:
            raise ChannelError(f"I couldn't fetch {shown}. Send it again.") from None
        return self.gateway.keep_file(self.name, file.filename, data, file.content_type or "")

    async def _on_button(self, press: discord.Interaction) -> None:
        if press.type is not discord.InteractionType.component or press.channel is None:
            return
        with contextlib.suppress(ChannelError):
            await self.call(press.response.defer, tries=1)               # Discord wants to hear back within three seconds
        key = str((press.data or {}).get("custom_id") or "")
        text = key[2:] if key.startswith("t:") else self._questions.get(key[2:], "")
        if not text and press.message:                                    # after a restart only the label is left
            buttons = (b for row in press.message.components for b in getattr(row, "children", []))
            text = next(((b.label or "").rstrip("…") for b in buttons if getattr(b, "custom_id", None) == key), "")
        if not text:
            return
        private = isinstance(press.channel, discord.DMChannel)
        question = Question(text, Person(self.name, str(press.user.id), press.user.display_name),
                            thread=f"discord:{press.channel.id}", channel=self.name)
        reply = DiscordReply(self, press.channel, asked=text)
        await self.gateway.handle(question, reply, Where(private, room(press.channel), True, f"button:{press.id}"))

    # Going out

    def buttons(self, answer: Answer) -> discord.ui.View | None:
        """A button carries 100 characters. A longer question is kept here, and its label is the fallback."""
        texts = [*answer.next[:4], *(["Show the SQL"] if answer.queries else [])]
        if not texts:
            return None
        view = discord.ui.View(timeout=None)
        for text in dict.fromkeys(texts):
            key = f"t:{text}"
            if len(key) > 100:
                short = hashlib.sha256(text.encode()).hexdigest()[:20]
                self._questions[short] = text
                key = f"n:{short}"
            view.add_item(discord.ui.Button(label=fmt.label(text, 78), custom_id=key, style=discord.ButtonStyle.secondary))
        while len(self._questions) > 5000:
            self._questions.popitem(last=False)
        view.stop()                       # presses are read from the event, so the library needn't keep every view
        return view

    async def deliver(self, reply: DiscordReply, answer: Answer) -> None:
        drawn = await reply.pictures(answer)
        text = reply.quote() + reply.words(answer)
        for table, note in reply.small_tables(answer, drawn=bool(drawn), columns=5, rows=15):
            title = f"**{fmt.literal(fmt.cut(table.title, 200))}**\n" if table.title else ""
            text += f"\n\n{title}```\n{fmt.grid(table, 56).replace('```', '')}\n```" + (f"\n-# {note}" if note else "")
        files = [(data, f"chart-{i + 1}.png", describe(chart)) for i, (chart, data) in enumerate(drawn)]
        for file in answer.files:
            data = await asyncio.to_thread(read_file, file)
            if len(data) <= BIGGEST_UPLOAD:
                files.append((data, file.name, ""))
            else:
                link = self.gateway.link(file)
                missing = f"{fmt.literal(file.name)} is ready, but it is larger than the 20 MB that Discord takes."
                text += f"\n\n{fmt.linked(file.name, link) if link else missing}"
        source = fmt.read_from(answer.queries)
        if source:
            text += f"\n-# {fmt.literal(source)}"
        parts = fmt.parts(text, LONGEST, fmt.discord) or ["Done."]
        loads = batches(files)
        for i, part in enumerate(parts):
            more: dict[str, Any] = {}
            if i == len(parts) - 1:
                view = self.buttons(answer)
                more = ({"view": view} if view else {}) | ({"files": loads.pop(0)} if loads else {})
            if i == 0:
                await self._first(reply, part, more)
            else:
                await self.post(reply.place, part, **more)
        for load in loads:
            await self.post(reply.place, "", files=load)

    async def _first(self, reply: DiscordReply, text: str, more: dict[str, Any]) -> None:
        """The answer takes the place of the progress. When that message was deleted, it is written anew."""
        try:
            await reply.put(text, **more)
        except Refused:
            if reply.message is None:
                raise
            reply.message = None
            await self.post(reply.place, text, **more)

    async def send(self, to: str, answer: Answer) -> None:
        """To a person or a channel, by the id that Discord gives it."""
        if not re.fullmatch(r"\d{1,20}", to):
            raise Refused("Discord needs the id of a person or a channel, which is a long number.")
        try:
            await asyncio.wait_for(self._ready.wait(), 30)
        except TimeoutError:
            raise ChannelError("Discord isn't connected right now.") from None
        client = self.client
        if client is None:
            raise ChannelError("Discord isn't connected right now.")
        place: Any = client.get_channel(int(to))
        if place is None:
            try:
                place = await self.call(lambda: self._direct(client, int(to)))
            except Refused:
                place = await self.call(lambda: client.fetch_channel(int(to)))
        await self.deliver(DiscordReply(self, place), answer)

    async def _direct(self, client: discord.Client, person: int) -> discord.DMChannel:
        user = await client.fetch_user(person)
        return user.dm_channel or await user.create_dm()


def room(channel: Any) -> str:
    """The channel that a role is given to. A thread belongs to the channel it started in."""
    return str(getattr(channel, "parent_id", None) or channel.id)


def nonce() -> str:
    return secrets.token_hex(12)


def attached(files: list[tuple[bytes, str, str]]) -> list[discord.File]:
    """Made new for each try, because a file can be sent only once."""
    return [discord.File(io.BytesIO(data), filename=name, description=words or None) for data, name, words in files]


def batches(files: list[tuple[bytes, str, str]]) -> list[list[tuple[bytes, str, str]]]:
    """At most ten files and 24 MB in one message."""
    out: list[list[tuple[bytes, str, str]]] = []
    for file in files:
        if not out or len(out[-1]) == 10 or sum(len(f[0]) for f in out[-1]) + len(file[0]) > BIGGEST_REQUEST:
            out.append([])
        out[-1].append(file)
    return out
