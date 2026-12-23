"""Settings for calls, and a stand-in for Querion that can be slow and can be stopped."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from querion.config import Config
from querion.mind.store import Store
from querion.testing import FakeQuerion, sample_answer
from querion.types import Answer, Event, OnEvent, Question

ASHA, RAVI, STRANGER = "+919800000001", "+919800000002", "+919811111111"
CODE = "4812"


def settings(home: Path, call: dict[str, Any] | None = None, **more: Any) -> Config:
    members = [{"name": "Asha", "role": "owner", "call": ASHA, "imessage": ASHA}, {"name": "Ravi", "role": "viewer", "call": RAVI}]
    people = {"roles": {"viewer": {"tables": ["shop.orders"]}}, "members": members}
    return Config.from_dict({"company": "Example Textiles", "home": str(home), "people": people,
                             "call": {"only": "Asha", "code": CODE} if call is None else call, **more})


class Brain(FakeQuerion):
    """`before` seconds pass before the first word, `between` seconds between the words, and `stop` ends an answer."""

    def __init__(self, config: Config, answer: Answer | None = None, *, before: float = 0.0, between: float = 0.0,
                 status: tuple[str, ...] = ("Reading orders by week",)) -> None:
        super().__init__(config, answer or sample_answer())
        self.store = Store.from_config(config)
        self.before, self.between, self.status = before, between, status
        self.ended: list[str] = []
        self._stops: dict[str, asyncio.Event] = {}

    async def ask(self, question: Question, on_event: OnEvent | None = None) -> Answer:
        self.asked.append(question)
        stop = self._stops[question.thread] = asyncio.Event()

        async def tell(event: Event) -> None:
            if on_event:
                await on_event(event)

        async def wait(seconds: float) -> bool:
            if seconds:
                try:
                    async with asyncio.timeout(seconds):
                        await stop.wait()
                except TimeoutError:
                    pass
            return stop.is_set()

        for i, status in enumerate(self.status):
            await tell(Event("status", status))
            if await wait(self.before / len(self.status)):
                self.ended.append("stopped")
                return Answer("", status="stopped")
            if i == 0:
                for chart in self.answer.charts:
                    await tell(Event("chart", data=chart))
        for word in self.answer.text.split(" "):
            await tell(Event("text", word + " "))
            if await wait(self.between):
                self.ended.append("stopped")
                return Answer("", status="stopped")
        self.ended.append(self.answer.status)
        return self.answer

    async def stop(self, thread: str) -> bool:
        self.stopped.append(thread)
        if thread in self._stops:
            self._stops[thread].set()
        return thread in self._stops
