"""What the chat apps share: errors people can read, patience with limits, and one live message.

A chat app is slow next to a database. `LiveReply` therefore only notes progress
when the analyst reports it, and paints it from a task of its own, so an app that
is slow or down never holds up the answer.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

from querion.channels import format as fmt
from querion.channels.base import Reply
from querion.types import Answer, Chart, Event, File, Table

if TYPE_CHECKING:
    from querion.channels.gateway import Gateway

T = TypeVar("T")
log = logging.getLogger("querion.channels")


class ChannelError(RuntimeError):
    """A problem in words that are safe to show: no address, no credential."""


class Slow(ChannelError):
    """The app asked for a pause of `seconds`."""

    def __init__(self, seconds: float, message: str = "The app asked Querion to slow down.") -> None:
        super().__init__(message)
        self.seconds = seconds


class Refused(ChannelError):
    """The app understood and said no. Trying again won't help."""


_SECRET = re.compile(r"(?i)xox[a-z]-[\w\-]+|xapp-[\w\-]+|\bbot\d{5,}:[\w\-]+|\bftk_\w+|(?<=bearer )[\w.\-~+/=]+|(?<=ticket=)[^&\s'\"]+")


class Redactor(logging.Filter):
    """Keeps credentials out of the log, also when a library puts one in an error, as Telegram's address does."""

    def __init__(self, settings: dict[str, Any]) -> None:
        super().__init__()
        self.secrets = sorted({v for v in _strings(settings) if len(v) >= 8}, key=len, reverse=True)

    def clean(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, "[hidden]")
        return _SECRET.sub("[hidden]", text)

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        cleaned = self.clean(message)
        if cleaned != message:
            record.msg, record.args = cleaned, ()
        if record.exc_info and record.exc_info[0]:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
            record.exc_info = None
        if record.exc_text:
            record.exc_text = self.clean(record.exc_text)
        return True

    def watch(self, *names: str) -> None:
        """A filter doesn't reach the loggers below it, so each one gets it."""
        for name in {*names, *(n for n in list(logging.root.manager.loggerDict) if n.startswith(tuple(f"{x}." for x in names)))}:
            logging.getLogger(name).addFilter(self)


def _strings(settings: dict[str, Any]) -> list[str]:
    found = []
    for key, value in settings.items():
        if isinstance(value, dict):
            found += _strings(value)
        elif isinstance(value, str) and re.search(r"token|secret|key|password", key, re.I):
            found.append(value)
    return found


async def patiently(call: Callable[[], Awaitable[T]], *, tries: int = 4, longest: float = 60.0) -> T:
    """Call again after a pause that the app asked for, or after a fault that is likely to pass."""
    for attempt in range(tries):
        try:
            return await call()
        except Slow as exc:
            if attempt == tries - 1 or exc.seconds > longest:
                raise
            await asyncio.sleep(exc.seconds)
        except Refused:
            raise
        except (ChannelError, OSError, TimeoutError):
            if attempt == tries - 1:
                raise
            await asyncio.sleep(min(longest, 0.5 * 2**attempt) * random.uniform(0.8, 1.2))  # noqa: S311
    raise AssertionError("unreachable")


async def picture(chart: Chart, width: int = 1200, height: int = 675, scale: float = 1.0) -> bytes | None:
    """The chart as a PNG, or None when it can't be drawn. The answer then goes out without it."""
    def draw() -> bytes:
        from querion.outputs.draw import png, svg
        return png(svg(chart, width, height), scale=scale)

    try:
        return await asyncio.to_thread(draw)
    except Exception as exc:
        log.warning("A chart could not be drawn: %s", type(exc).__name__)
        return None


def rest(sent: str, whole: str) -> str | None:
    """What is still to be sent of `whole`, or None when what was sent isn't its beginning."""
    for start in (sent, sent.rstrip()):
        if whole.startswith(start):
            return whole[len(start):]
    return None


def describe(chart: Chart) -> str:
    """Words for people who can't see the picture."""
    try:
        from querion.outputs.draw import alt
        return fmt.cut(alt(chart), 900)
    except Exception:
        return fmt.cut(". ".join(p for p in (chart.title, chart.note) if p) or "A chart", 900)


def safe_name(name: str, fallback: str = "file") -> str:
    """A file name without folders or odd letters."""
    name = Path(str(name).replace("\\", "/")).name
    name = re.sub(r"[^\w .()\-]", "_", name).strip(" .")
    stem, dot, end = name.rpartition(".")
    return (f"{stem[:80]}.{end[:10]}" if dot and stem else name[:90]) or fallback


@dataclass
class Step:
    """One line of progress."""

    id: str
    title: str
    state: str = "working"       # or "done", "failed"
    detail: str = ""


class LiveReply(Reply):
    """One answer on its way to one thread.

    An app's class says how to `open` it, how to `show` progress and how to
    `close` it with the answer. `show` may fail or be skipped; `close` may not.
    """

    pause = 1.0                  # seconds between two repaints
    refresh = 0.0                # repaint after this many seconds without news, for apps where progress fades

    def __init__(self, gateway: Gateway, *, asked: str = "") -> None:
        self.gateway = gateway
        self.asked = asked       # the button that was pressed, so that the thread shows the question
        self.text = ""
        self.replaced = False    # the text was corrected after a part of it was shown
        self.unsure = False      # a paint was cut off, so nobody knows what the app shows
        self.steps: list[Step] = []
        self.started = 0.0
        self._wake = asyncio.Event()
        self._ending = asyncio.Event()
        self._painter: asyncio.Task[None] | None = None

    # For each app

    async def open(self) -> None:
        """Say that the question arrived."""

    async def show(self) -> None:
        """Paint `text` and `steps`."""

    async def close(self, answer: Answer) -> None:
        raise NotImplementedError

    async def note(self, text: str) -> None:
        """A short remark beside the answer, for example that the question waits its turn."""
        await self.close(Answer(text))

    # The same for all

    async def start(self) -> None:
        self.started = time.monotonic()
        self._painter = asyncio.create_task(self._paint())

    async def event(self, event: Event) -> None:
        if event.kind == "text":
            self.text += event.text
        elif event.kind == "correction":
            self.replaced = self.replaced or bool(self.text)
            self.text = event.text
        elif event.kind in ("status", "agent"):
            self._finish_steps()
            title = fmt.cut(re.sub(r"\s+", " ", fmt.clean_value(event.text)), 200)
            if title:
                self.steps.append(Step(f"s{len(self.steps) + 1}", title))
        elif event.kind == "query" and event.data is not None and self.steps:
            self.steps[-1].detail = f"{event.data.rows:,} {'row' if event.data.rows == 1 else 'rows'} from {event.data.source}"
        else:
            return
        self._wake.set()

    async def finish(self, answer: Answer) -> None:
        self._finish_steps("failed" if answer.status in ("error", "stopped") else "done")
        self._ending.set()
        self._wake.set()
        if self._painter:
            try:
                await asyncio.wait_for(self._painter, 15)     # let a request that is under way land
            except TimeoutError:
                self.unsure = True
        await self.close(answer)

    def _finish_steps(self, state: str = "done") -> None:
        for step in self.steps:
            if step.state == "working":
                step.state = state

    async def _paint(self) -> None:
        await self._try(self.open)
        while not self._ending.is_set():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake.wait(), self.refresh or None)
            self._wake.clear()
            if self._ending.is_set():
                return
            wait = await self._try(self.show)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._ending.wait(), max(self.pause, wait))

    async def _try(self, paint: Callable[[], Awaitable[None]]) -> float:
        try:
            await paint()
        except Slow as exc:
            return exc.seconds
        except Exception as exc:
            log.info("Progress could not be shown: %s", self.gateway.safe(exc))
        return 0.0

    # Pieces for `close`

    def words(self, answer: Answer) -> str:
        """The answer's Markdown with what the checks found below it."""
        notes = "\n".join(f"- {n}" for n in answer.notes if n.strip())
        text = answer.text.strip()
        return f"{text}\n\n{notes}" if notes and answer.status != "error" else text

    async def pictures(self, answer: Answer, limit: int = 4, **size: Any) -> list[tuple[Chart, bytes]]:
        drawn = [(chart, await picture(chart, **size)) for chart in answer.charts[:limit]]
        return [(chart, data) for chart, data in drawn if data]

    def small_tables(self, answer: Answer, *, drawn: bool, columns: int, rows: int) -> list[tuple[Table, str]]:
        """For narrow screens: no table beside a chart that already shows it."""
        return [fmt.narrow(t, columns=columns, rows=rows) for t in fmt.tables_to_show(answer, beside_charts=not drawn)]


def read_file(file: File) -> bytes:
    return Path(file.path).read_bytes()
