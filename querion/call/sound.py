"""How loud each side is, and which words are being spoken right now: what the picture needs from the sound."""

from __future__ import annotations

import datetime as dt
import math
import re
import time
from collections.abc import Callable
from typing import Any

import numpy as np
from livekit import rtc
from livekit.agents.voice import io

from querion.call.ear import _MONTHS
from querion.types import Chart

QUIET = "\u2063"                    # begins words that the picture already shows, so that they aren't written twice
_STEP = 0.05                        # seconds for one level


def loudness(samples: Any) -> float:
    """0 is silence and 1 a loud voice, on the scale that ears have."""
    data = np.frombuffer(samples, np.int16)
    if not len(data):
        return 0.0
    level = math.sqrt(float(np.mean(np.square(data.astype(np.float32))))) / 32768
    return min(1.0, max(0.0, 1 + math.log10(max(level, 1e-5)) / 2.2) * 1.35 - 0.1) if level > 0.003 else 0.0


class Meter(io.AudioOutput):
    """Stands before the room's sound and knows how loud the voice is at this moment, though the sound comes in faster than it plays."""

    def __init__(self, next_in_chain: io.AudioOutput) -> None:
        super().__init__(label="Meter", capabilities=io.AudioOutputCapabilities(pause=True), next_in_chain=next_in_chain,
                         sample_rate=next_in_chain.sample_rate)
        self._levels: list[float] = []
        self._over = True
        self._since: float | None = None
        self._stood = 0.0
        self.first: float | None = None                 # when the words being said now began to play

    async def capture_frame(self, frame: rtc.AudioFrame) -> None:
        if self._over:
            self._levels, self._over, self._since, self._stood = [], False, None, 0.0
        step = max(1, int(frame.sample_rate * _STEP)) * frame.num_channels * 2
        data = memoryview(frame.data).cast("B")
        self._levels += [loudness(data[at:at + step]) for at in range(0, len(data), step)]
        await super().capture_frame(frame)
        if self.next_in_chain:
            await self.next_in_chain.capture_frame(frame)

    def flush(self) -> None:
        super().flush()
        if self.next_in_chain:
            self.next_in_chain.flush()

    def clear_buffer(self) -> None:
        self._levels, self._since = [], None
        if self.next_in_chain:
            self.next_in_chain.clear_buffer()

    def on_playback_started(self, *, created_at: float) -> None:
        self._since = self.first = time.monotonic()
        super().on_playback_started(created_at=created_at)

    def on_playback_finished(self, **more: Any) -> None:
        self._over, self._since = True, None
        super().on_playback_finished(**more)

    def pause(self) -> None:
        if self._since is not None:
            self._stood, self._since = time.monotonic() - self._since, None
        super().pause()

    def resume(self) -> None:
        if self._stood:
            self._since, self._stood = time.monotonic() - self._stood, 0.0
        super().resume()

    def now(self) -> float:
        since, levels = self._since, self._levels
        at = int((time.monotonic() - since) / _STEP) if since is not None else -1
        return levels[at] if 0 <= at < len(levels) else 0.0


class Captions(io.TextOutput):
    """Gets the words as they are spoken and passes them to the picture."""

    def __init__(self, write: Callable[[str], None]) -> None:
        super().__init__(label="Captions", next_in_chain=None)
        self._write = write
        self._quiet: bool | None = None

    async def capture_text(self, text: str) -> None:
        text = str(text)
        if self._quiet is None:
            if not text:
                return
            self._quiet = text.startswith(QUIET)
        if not self._quiet:
            self._write(text)

    def flush(self) -> None:
        self._quiet = None


def pointed_at(chart: Chart, words: str) -> Any:
    """The value on the chart that these words name last, so that the picture can light it."""
    low, best, found = words.lower(), -1, None
    for x in chart.x:
        for name in _names(x):
            hits = [m.start() for m in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", low)] if name in low else []
            if hits and hits[-1] > best:
                best, found = hits[-1], x
    return found


def _names(x: Any) -> list[str]:
    if isinstance(x, dt.date):
        month = _MONTHS[x.month - 1].lower()
        return [f"{x.day} {month}", f"{month} {x.day}", f"{x.day} {month[:3]}"]
    name = str(x).strip().lower()
    return [name] if len(name) > 2 and not name.replace(".", "").isdigit() or re.fullmatch(r"(19|20)\d\d", name) else []
