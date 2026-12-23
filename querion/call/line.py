"""What every call shares: who may call, Querion's answers, and what happens after a call.

Querion lives in one event loop, and each call in a loop of its own, so that reading a table never makes a voice
stutter. This is the only place where the two meet: everything a call needs from Querion goes through a `Line`.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import OrderedDict
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from querion.call.door import Door, Tries
from querion.call.phrases import say
from querion.call.settings import Call
from querion.channels.gateway import Gateway
from querion.channels.people import Tally
from querion.config import Config
from querion.types import Answer, Chart, Event, Person, Question

log = logging.getLogger("querion")

Tell = Callable[[Event | Answer], None]


class Phonebook(Protocol):
    """Says which number a call comes from, and can end the call."""

    async def caller(self, call_id: str) -> str: ...

    async def hang_up(self, call_id: str) -> None: ...


@dataclass
class Caller:
    number: str = ""
    person: Person | None = None
    trusted: bool = False                   # sits at Querion's own computer, so there is no door


@dataclass
class Notes:
    """What came out of a call, for the message afterwards."""

    headlines: list[str] = field(default_factory=list)
    charts: list[Chart] = field(default_factory=list)


class Line:
    def __init__(self, app: Any, config: Config, call: Call, *, book: Phonebook | None = None) -> None:
        self.app, self.config, self.call, self.book = app, config, call, book
        self.loop = asyncio.get_running_loop()
        self.tries = Tries(config.home / "call-tries.json")
        self.here: dict[str, Caller] = {}               # rooms that Querion opened for the person at this computer
        self.numbers: dict[str, str] = {}               # who calls, when Chert has said it with the call itself
        self.busy: set[str] = set()                     # calls going on now
        self._ready: OrderedDict[str, None] = OrderedDict()
        self._waiting: dict[str, list[Callable[[], None]]] = {}
        self._lock = threading.Lock()
        self._gateway: Gateway | None = None
        self._jobs: set[Future[Any]] = set()
        self._leaving: dict[Callable[[], None], None] = {}                          # how each room that Querion is in is left
        self.ended: Callable[[str], Coroutine[Any, Any, Any]] | None = None         # tidies up after a call

    @property
    def gateway(self) -> Any:
        """The one that runs, if Querion runs its chat apps too. Else one that can count questions and send a message."""
        running = getattr(getattr(self.app, "scheduler", None), "gateway", None)
        if running is not None:
            return running
        if self._gateway is None:
            channels = {name: more for name, more in self.config.channels.items() if name == "imessage"}
            self._gateway = Gateway(self.app, replace(self.config, channels=channels), self.app.store)
        return self._gateway

    def run(self, work: Coroutine[Any, Any, Any]) -> Future[Any]:
        """Do something in Querion's loop, from the loop of a call."""
        job = asyncio.run_coroutine_threadsafe(work, self.loop)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)
        return job

    # Who calls

    async def caller(self, room: str, call_id: str) -> Caller:
        """The person behind a call, as far as anybody can tell. Without a number and without `call.only` it is a stranger."""
        if room in self.here:
            return self.here[room]
        number = self.numbers.get(call_id, "")
        if not number and self.book is not None and call_id:
            try:
                async with asyncio.timeout(4):
                    number = await self.book.caller(call_id)
            except Exception as exc:
                log.warning("Chert didn't say who is calling (%s).", type(exc).__name__)
        return await self.known(number)

    async def known(self, number: str) -> Caller:
        if only := self.call.only:
            return Caller(number, Person("call", only.ids.get("call") or f"only:{only.name}", only.name, only.role))
        if not number:
            return Caller()
        known = await self.gateway.people.find("call", dict.fromkeys((number, number.lower())))
        return Caller(number, Person("call", number, known.name, known.role) if known else None)

    def door(self, caller: Caller) -> Door:
        if caller.trusted:
            return Door(replace(self.call, code="", open=True), caller.person, self.tries)
        return Door(self.call, caller.person, self.tries, caller.number)

    # The caller is there. The connector may say so before or after the call asks.

    def ready(self, call_id: str) -> None:
        with self._lock:
            self._ready[call_id] = None
            while len(self._ready) > 200:
                self._ready.popitem(last=False)
            waiting = self._waiting.pop(call_id, [])
        for tell in waiting:
            tell()

    def when_ready(self, call_id: str, tell: Callable[[], None]) -> None:
        with self._lock:
            if call_id not in self._ready:
                self._waiting.setdefault(call_id, []).append(tell)
                return
        tell()

    # Questions

    def ask(self, question: Question, tell: Tell) -> Future[None]:
        return self.run(self._ask(question, tell))

    async def _ask(self, question: Question, tell: Tell) -> None:
        async def on_event(event: Event) -> None:
            tell(event)

        try:
            if not await self.gateway._count(question):
                tell(Answer(say("limit", self.config.language, count=f"{self.config.limits.per_day:,}"), status="refused"))
                return
            failed = False
            try:
                answer = await self.app.ask(question, on_event)
                failed = answer.status == "error"
            finally:
                Tally.of(self.app.store).end(question.id, give_back=failed)
            tell(answer)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.error("A question on a call failed: %s: %s", type(exc).__name__, str(exc)[:300])
            tell(Answer(say("failed", self.config.language), status="error"))

    def stop(self, question: Question, asked: Future[None]) -> None:
        async def end() -> None:
            if not await self.app.stop(question.thread):
                asked.cancel()                          # it hadn't begun yet

        if not asked.done():
            self.run(end())

    # Afterwards

    def hang_up(self, call_id: str) -> None:
        """End the call at Chert, when the person's key may do that. Leaving the room is all Querion can do otherwise."""
        book = self.book
        if book is None or not call_id:
            return

        async def end() -> None:
            try:
                async with asyncio.timeout(8):
                    await book.hang_up(call_id)
            except Exception as exc:
                log.info("Chert didn't end the call (%s). It ends when the caller hangs up.", type(exc).__name__)

        self.run(end())

    def after(self, caller: Caller, notes: Notes) -> Future[None]:
        return self.run(self._after(caller, notes))

    def over(self, call_id: str) -> None:
        self.busy.discard(call_id)
        with self._lock:
            self._waiting.pop(call_id, None)
            self._ready.pop(call_id, None)
        if self.ended:
            self.run(self.ended(call_id))

    async def _after(self, caller: Caller, notes: Notes) -> None:
        """Text the caller what they heard, when they are known on iMessage under a number that is written down for them."""
        if not (self.call.text and caller.person and notes.headlines) or caller.trusted or "imessage" not in self.config.channels:
            return
        gateway = self.gateway
        only = self.call.only
        try:
            to = only.ids.get("imessage", "") if only else next((i for i in await gateway.people.ids("imessage") if _same(i, caller.number)), "")
            if not to:
                return
            text = "From our call:\n\n" + "\n\n".join(notes.headlines[-4:])
            await gateway.send("imessage", to, Answer(text, headline=notes.headlines[-1], charts=notes.charts[-2:]))
        except Exception as exc:
            log.warning("The summary of a call couldn't be sent: %s", type(exc).__name__)

    def inside(self, leave: Callable[[], None]) -> Callable[[], None]:
        """A room was entered, and `leave` leaves it when Querion stops. Returns what to call afterwards."""
        with self._lock:
            self._leaving[leave] = None

        def left() -> None:
            with self._lock:
                self._leaving.pop(leave, None)
        return left

    async def leave(self, within: float = 4.0) -> None:
        """Out of every room, also in the middle of a call."""
        with self._lock:
            leaving = list(self._leaving)
        for leave in leaving:
            leave()
        for _ in range(int(within * 20)):
            if not self._leaving:
                return
            await asyncio.sleep(0.05)

    async def close(self) -> None:
        """Wait a moment for what calls have left to do."""
        if self._jobs:
            await asyncio.wait([asyncio.wrap_future(job) for job in list(self._jobs)], timeout=10)
        for job in list(self._jobs):
            job.cancel()


def _same(one: str, other: str) -> bool:
    from querion.channels.people import same_id
    return bool(one and other) and same_id("imessage", one, other)
