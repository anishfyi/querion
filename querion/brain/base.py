"""What does the thinking. The rest of Querion only knows these few words.

A Talk is one conversation that stays open, so a second question costs little. It is
only ever added to: earlier turns are never edited, which keeps the cache warm and the
model's own notes valid.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import jsonschema

from querion.config import BrainSettings


class BrainError(RuntimeError):
    """Something a person can act on, in plain words and without credentials."""


@dataclass
class Result:
    text: str
    error: bool = False


@dataclass
class Tool:
    name: str
    about: str
    parameters: dict[str, Any]                                  # JSON Schema
    run: Callable[[dict[str, Any]], Awaitable[Result]]
    last: bool = False          # its result needs no second look, so it may go out together with the answer

    async def call(self, arguments: Any) -> Result:
        """Run it, and turn every failure into words the model can use."""
        try:
            jsonschema.validate(arguments, self.parameters)
        except jsonschema.ValidationError as exc:
            where = ".".join(str(p) for p in exc.absolute_path)
            return Result(f"The arguments don't fit{f' at {where}' if where else ''}: {exc.message[:300]}", error=True)
        try:
            return await self.run(arguments)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                                # a tool must never end the answer
            return Result(f"{type(exc).__name__}: {str(exc)[:600]}", error=True)


@dataclass
class Spent:
    dollars: float = 0.0
    steps: int = 0
    read: int = 0               # input tokens, cached ones included
    cached: int = 0
    written: int = 0            # output tokens

    def add(self, other: Spent) -> None:
        self.dollars += other.dollars
        self.steps += other.steps
        self.read += other.read
        self.cached += other.cached
        self.written += other.written


@dataclass
class Turn:
    text: str
    end: str = "done"           # done, refused, steps, dollars, cut
    spent: Spent = field(default_factory=Spent)
    size: int = 0               # tokens the conversation holds now
    asks: list[str] = field(default_factory=list)               # follow-up questions the person could tap


OnText = Callable[[str], Awaitable[None]]


@dataclass
class Bounds:
    steps: int = 24
    dollars: float = 2.0


class Talk(ABC):
    @abstractmethod
    async def say(self, text: str, on_text: OnText, bounds: Bounds, on_note: OnText | None = None) -> Turn:
        """Add a message and work until the answer is done. Cancelling it leaves the talk usable.
        `on_text` gets the answer as it is written, `on_note` what is said on the way there."""

    async def close(self) -> None:  # noqa: B027
        """Let go of the connection."""


class Brain(ABC):
    def __init__(self, settings: BrainSettings) -> None:
        self.settings = settings

    @abstractmethod
    async def talk(
        self, system: list[str], tools: list[Tool], *, model: str, effort: str, before: list[tuple[str, str]] | None = None, live: bool = False,
    ) -> Talk:
        """Open a conversation. `system` goes from what never changes to what changes rarely.
        `before` holds earlier questions and answers of the same thread. In a `live` one a person watches the answer being written."""

    @abstractmethod
    async def think(self, system: str, prompt: str, schema: dict[str, Any], *, model: str = "", effort: str = "medium") -> dict[str, Any]:
        """One question with an answer in the given shape."""

    async def check(self) -> str:
        """Say what is ready in one line, or raise BrainError with what to do."""
        shape = {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}
        found = await self.think("Answer in the given shape.", "Say ready.", shape, effort="low")
        return f"{self.settings.model} answers" if found.get("word") else "It answered in an unexpected way"

    async def close(self) -> None:  # noqa: B027
        """Let go of the connection."""


def make(settings: BrainSettings) -> Brain:
    from querion.brain.claude_api import ClaudeApi
    return ClaudeApi(settings)
