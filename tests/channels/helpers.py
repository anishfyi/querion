"""A store in memory, settings, and a chat app made of lists."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import struct
import time
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from querion.channels.base import Channel, Reply
from querion.channels.gateway import Gateway, Where
from querion.config import Config
from querion.testing import FakeQuerion
from querion.types import Answer, Event, Person, Question


class MemoryStore:
    """The calls the gateway makes, without a file."""

    def __init__(self) -> None:
        self.used: collections.Counter[tuple[str, str]] = collections.Counter()
        self._codes: dict[str, dict[str, Any]] = {}
        self._people: list[dict[str, Any]] = []
        self.logged: list[tuple[str, dict[str, Any]]] = []

    def used_today(self, person: Person) -> int:
        return self.used[person.channel, person.id]

    def log(self, kind: str, **fields: Any) -> None:
        self.logged.append((kind, fields))

    def codes(self) -> list[dict[str, Any]]:
        return list(self._codes.values())

    def save_code(self, code: dict[str, Any]) -> None:
        self._codes[code["code"]] = code

    def drop_code(self, code: str) -> None:
        self._codes.pop(code, None)

    def people(self) -> list[dict[str, Any]]:
        return list(self._people)

    def save_person(self, person: dict[str, Any]) -> None:
        self._people.append(person)

    def drop_person(self, channel: str, id: str) -> None:
        self._people = [p for p in self._people if (p["channel"], p["id"]) != (channel, id)]


class CountingQuerion(FakeQuerion):
    """Counts questions the way the real one does, by writing them down."""

    def __init__(self, store: MemoryStore, **options: Any) -> None:
        super().__init__(**options)
        self.store = store

    async def ask(self, question: Question, on_event: Any = None) -> Answer:
        answer = await super().ask(question, on_event)
        self.store.used[question.person.channel, question.person.id] += 1             # when it is over, as the real one does
        return answer


def settings(home: Path, channels: dict[str, Any], **more: Any) -> Config:
    raw = {
        "company": "Example Textiles",
        "home": str(home),
        "web": {"address": "https://data.example.com"},
        "people": {
            "roles": {
                "owner": {"manage": True},
                "analyst": {"hide": ["shop.users.email"]},
                "sales": {"sources": ["shop"], "tables": ["shop.orders", "shop.products"]},
                "finance": {"sources": ["shop", "books"], "tables": ["shop.*", "books.*"], "hide": ["shop.users.phone"]},
            },
            "members": [
                {"name": "Anish", "role": "owner", "slack": "UANISH", "telegram": "1001", "whatsapp": "+91 98000 00001",
                 "imessage": "+1 (415) 555-0101", "teams": "aad-anish", "discord": "5001", "test": "anish"},
                {"name": "Priya", "role": "sales", "slack": "UPRIYA", "telegram": "1002", "whatsapp": "919800000002",
                 "imessage": "+14155550102", "teams": "aad-priya", "discord": "5002", "test": "priya"},
            ],
        },
        "channels": channels,
        **more,
    }
    return Config.from_dict(raw)


class Page(Reply):
    """Remembers what a person would have seen."""

    def __init__(self) -> None:
        self.started = False
        self.events: list[Event] = []
        self.answers: list[Answer] = []
        self.notes: list[str] = []

    async def start(self) -> None:
        self.started = True

    async def event(self, event: Event) -> None:
        self.events.append(event)

    async def finish(self, answer: Answer) -> None:
        self.answers.append(answer)

    async def note(self, text: str) -> None:
        self.notes.append(text)

    @property
    def text(self) -> str:
        return self.answers[-1].text


class ListChannel(Channel):
    """A chat app made of lists. `run` does what the test puts in `script`."""

    name = "test"

    def __init__(self, gateway: Gateway, settings: dict[str, Any]) -> None:
        super().__init__(gateway, settings)
        self.sent: list[tuple[str, Answer]] = []
        self.runs = 0
        self.script: list[Any] = []
        self.there: set[str] | None = None             # who is in the group; None when the app can't say

    async def among(self, chat: str, ids: list[str]) -> set[str] | None:
        return None if self.there is None else self.there & set(ids)

    async def run(self) -> None:
        self.runs += 1
        step = self.script.pop(0) if self.script else None
        if isinstance(step, Exception):
            raise step
        self.gateway.up(self.name)
        await asyncio.Event().wait()

    async def send(self, to: str, answer: Answer) -> None:
        self.sent.append((to, answer))


async def ask(gateway: Gateway, text: str, who: str = "priya", *, thread: str = "test:1", where: Where | None = None,
              name: str = "") -> Page:
    page = Page()
    await gateway.handle(Question(text, Person("test", who, name), thread=thread, channel="test"), page, where)
    return page


async def until(check: Callable[[], Any], seconds: float = 20.0) -> Any:
    """Wait for something to become true."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = check()
        if found:
            return found
        await asyncio.sleep(0.01)
    raise AssertionError("It never happened")


@contextlib.asynccontextmanager
async def running(gateway: Gateway):
    """The gateway at work, with every channel connected."""
    task = asyncio.create_task(gateway.run())
    try:
        await until(lambda: task.done() or all(h.state == "working" for h in gateway.health.values()))
        if task.done():
            task.result()
        yield gateway
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def tiny_png(width: int = 2, height: int = 2) -> bytes:
    """A real picture, small enough to compare."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    row = b"\x00" + b"\xdc\xb6\x70" * width
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(row * height)) + chunk(b"IEND", b"")
