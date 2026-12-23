"""Keeps a run within its dollars, and counts the tokens of each question."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any


class Purse:
    """Money for a question is set aside before it is asked. What requests really cost is taken
    off as they come back, and `over` is set at once when the limit is reached."""

    def __init__(self, limit: float, spent: float = 0.0) -> None:
        self.limit, self.spent, self.held = limit, spent, 0.0
        self.over = asyncio.Event()
        self.working: set[asyncio.Task[Any]] = set()  # stopped at once when the limit is reached
        self._freed = asyncio.Condition()

    @property
    def left(self) -> float:
        return max(0.0, self.limit - self.spent)

    def pay(self, dollars: float) -> None:
        self.spent += dollars
        if self.spent >= self.limit:
            self.over.set()
            for task in self.working:
                task.cancel()

    async def take(self, dollars: float) -> bool:
        """Set money aside. Waits while others may still give some back; False when there isn't enough."""
        async with self._freed:
            while self.spent + self.held + dollars > self.limit + 1e-9:
                if self.held <= 1e-9:
                    return False
                await self._freed.wait()
            self.held += dollars
            return True

    async def give_back(self, dollars: float) -> None:
        async with self._freed:
            self.held = max(0.0, self.held - dollars)
            self._freed.notify_all()


@dataclass
class Meter:
    """What one question used, helpers included."""

    pay: Callable[[float], None] = lambda dollars: None
    dollars: float = 0.0
    read: int = 0  # input tokens, with the cached ones
    cached: int = 0
    written: int = 0
    rounds: int = 0
    models: set[str] = field(default_factory=set)

    def add(self, *, dollars: float, read: int, cached: int, written: int, model: str = "") -> None:
        self.dollars += dollars
        self.read += read
        self.cached += cached
        self.written += written
        self.rounds += 1
        if model:
            self.models.add(model)
        self.pay(dollars)

    def settle(self, dollars: float) -> None:
        """An answer can say it cost more than was seen here. Then that counts."""
        if dollars > self.dollars:
            self.pay(dollars - self.dollars)
            self.dollars = dollars

    def tokens(self) -> dict[str, int]:
        return {"read": self.read, "cached": self.cached, "written": self.written}


METER: ContextVar[Meter | None] = ContextVar("meter", default=None)


def listen() -> None:
    """Count every request of Querion's own brain. An Answer says what it cost but not how many tokens it took."""
    from querion.brain import claude_api

    if getattr(claude_api.cost, "listens", False):
        return
    price = claude_api.cost

    def cost(model: str, usage: Any, **more: Any) -> Any:
        spent = price(model, usage, **more)
        meter = METER.get()
        if meter:
            meter.add(dollars=spent.dollars, read=spent.read, cached=spent.cached, written=spent.written, model=model)
        return spent

    cost.listens = True  # type: ignore[attr-defined]
    claude_api.cost = cost  # type: ignore[assignment]
