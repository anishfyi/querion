"""Answers in the making. The work goes on when a phone sleeps or a page is closed.

Each run keeps what it has said so far, so a page that comes back gets the part it missed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import traceback
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from querion.types import Answer, Event, Question
from querion.web import shapes

log = logging.getLogger("querion.web")

KEPT_SECONDS = 600
PING_SECONDS = 15


SECRET = re.compile(r"(?i)(://[^\s/@:]*:)[^\s@]+(?=@)|((?:password|passwd|pwd|secret|token|api[_-]?key|authorization)[\"']?\s*[=:]\s*(?:bearer\s+)?)[^\s&,;\"']+")


def because(exc: BaseException) -> str:
    """The reason for the log, with where it happened and without what looks like a password or a key."""
    frames = traceback.extract_tb(exc.__traceback__)
    where = " < ".join(f"{Path(f.filename).name}:{f.lineno}" for f in reversed(frames[-4:]))
    return f"{type(exc).__name__}: {redact(str(exc))} ({where})"


def redact(text: str) -> str:
    return SECRET.sub(lambda m: (m.group(1) or m.group(2)) + "...", text)[:500]


class Run:
    def __init__(self, question: Question) -> None:
        self.question = question
        self.id = question.id
        self.thread = question.thread
        self.person = question.person.id
        self.said: list[dict[str, Any]] = []
        self.more = asyncio.Event()
        self.over = False
        self.ended = 0.0
        self.task: asyncio.Task[None] | None = None

    def say(self, item: dict[str, Any]) -> None:
        self.said.append(item)
        self.more.set()
        self.more = asyncio.Event()

    async def follow(self, after: int = 0) -> AsyncIterator[str]:
        """Server-sent events, from the piece after `after`."""
        at = max(0, after)
        yield "retry: 1000\n\n"
        while True:
            while at < len(self.said):
                at += 1
                yield f"id: {at}\ndata: {json.dumps(self.said[at - 1], ensure_ascii=False)}\n\n"
            if self.over:
                return
            more = self.more
            try:
                await asyncio.wait_for(more.wait(), PING_SECONDS)
            except TimeoutError:
                yield ": still here\n\n"


class Runs:
    def __init__(self, app: Any, finish: Callable[[Question, Answer], dict[str, Any]]) -> None:
        self.app = app
        self.finish = finish
        self.runs: dict[str, Run] = {}

    def start(self, question: Question) -> Run:
        self._tidy()
        run = Run(question)
        self.runs[run.id] = run
        run.task = asyncio.create_task(self._work(run), name=f"answer {run.id}")
        return run

    async def _work(self, run: Run) -> None:
        async def on_event(event: Event) -> None:
            run.say(shapes.event(event))

        began = time.monotonic()
        try:
            answer = await self.app.ask(run.question, on_event)
        except asyncio.CancelledError:
            answer = Answer("Stopped.", status="stopped")
        except Exception as exc:
            log.error("An answer failed: %s", because(exc))       # the page gets no detail
            answer = Answer("Something went wrong inside Querion. The owner can find the details in its log.", status="error")
        if answer.status == "error" and answer.notes:
            log.error("An answer failed: %s", redact("; ".join(answer.notes)))
        answer.seconds = answer.seconds or time.monotonic() - began
        try:
            kept = await asyncio.to_thread(self.finish, run.question, answer)
        except Exception as exc:
            log.error("An answer could not be kept: %s", because(exc))
            kept = {"id": run.id, "thread": run.thread, **shapes.answer(answer, [])}
        run.say({"kind": "answer", "data": kept})
        run.over, run.ended = True, time.monotonic()
        run.more.set()

    async def stop(self, run: Run) -> None:
        """Asks the analyst to stop, and stops the task itself when that takes too long."""
        try:
            await self.app.stop(run.thread)
        except Exception as exc:
            log.error("Could not ask the analyst to stop: %s", because(exc))
        if run.task:
            done, _ = await asyncio.wait({run.task}, timeout=2)
            if not done:
                run.task.cancel()

    def of_thread(self, thread: str) -> Run | None:
        return next((r for r in self.runs.values() if r.thread == thread and not r.over), None)

    def of_person(self, person: str) -> int:
        return sum(1 for r in self.runs.values() if r.person == person and not r.over)

    def get(self, id: str, person: str) -> Run | None:
        run = self.runs.get(id)
        return run if run and run.person == person else None

    def _tidy(self) -> None:
        now = time.monotonic()
        self.runs = {k: r for k, r in self.runs.items() if not r.over or now - r.ended < KEPT_SECONDS}

    async def close(self) -> None:
        tasks = [r.task for r in self.runs.values() if r.task and not r.task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
