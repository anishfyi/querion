"""What every chat app does: turn a message into a Question, and show the Answer.

A channel knows its app's rules (sizes, formats, limits) and nothing about data.
Everything that is the same everywhere (who may ask, commands, one question at a
time per thread, stopping) lives in Gateway.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

from querion.types import Answer, Event, Question

if TYPE_CHECKING:
    from querion.channels.gateway import Gateway


class Reply(ABC):
    """One answer on its way to one thread. Methods are called in this order."""

    @abstractmethod
    async def start(self) -> None:
        """Show at once that the question arrived."""

    @abstractmethod
    async def event(self, event: Event) -> None:
        """Show progress. May drop or join events to stay inside the app's limits."""

    @abstractmethod
    async def finish(self, answer: Answer) -> None:
        """Replace the progress with the answer, its charts, files and follow-ups."""

    # A reply may also have `async def note(text)`, for a line that is no part of the answer, such as "You're next in line".


class Channel(ABC):
    name: str = ""

    def __init__(self, gateway: Gateway, settings: dict[str, Any]) -> None:
        self.gateway = gateway
        self.settings = settings

    @abstractmethod
    async def run(self) -> None:
        """Listen until cancelled. Reconnect by itself after a lost connection."""

    @abstractmethod
    async def send(self, to: str, answer: Answer) -> None:
        """Start a message, for schedules and alerts. `to` is a channel, chat or person id."""

    async def close(self) -> None: ...  # noqa: B027

    def routes(self) -> list[Any]:
        """Starlette routes for apps that call a web address (Teams, WhatsApp). Others return nothing."""
        return []


async def ask(gateway: Gateway, question: Question, reply: Reply) -> None:
    await gateway.handle(question, reply)
