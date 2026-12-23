"""Sends the live picture: one plain thread draws and hands over fifteen frames a second.

The Studio isn't made for two threads, and drawing takes a while. So everything it is told goes through a queue
into this thread, and the sound never waits for the picture.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from livekit import rtc

from querion.call.studio import Studio

log = logging.getLogger("querion")

FRAMES = 15                             # a second


class Painter:
    def __init__(self, width: int, height: int, *, numbers: str = "", clock: Callable[[], float] = time.monotonic) -> None:
        self.source = rtc.VideoSource(width, height)
        self.levels: Callable[[], tuple[float, float]] = lambda: (0.0, 0.0)     # how loud Querion and the caller are now
        self.drawn: deque[tuple[float, float]] = deque(maxlen=FRAMES * 60)      # when each frame was drawn, and how long it took
        self._studio = Studio(width, height, numbers=numbers)
        self._size = (width, height)
        self._told: queue.SimpleQueue[tuple[str, tuple[Any, ...]]] = queue.SimpleQueue()
        self._clock = clock
        self._end = threading.Event()
        self._thread: threading.Thread | None = None

    def track(self) -> tuple[rtc.LocalVideoTrack, rtc.TrackPublishOptions]:
        track = rtc.LocalVideoTrack.create_video_track("querion", self.source)
        # One layer, since one caller watches. Letters need more than a face does.
        return track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_CAMERA, simulcast=False,
                                              video_encoding=rtc.VideoEncoding(max_framerate=FRAMES, max_bitrate=1_800_000))

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="querion-picture", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._end.set()
        if self._thread:
            self._thread.join(2.0)

    # What the picture is told. Any thread may call these.

    def state(self, name: str, words: str = "") -> None:
        self._told.put(("state", (name, words)))

    def caption(self, words: str) -> None:
        self._told.put(("caption", (words,)))

    def heard(self, words: str) -> None:
        self._told.put(("heard", (words,)))

    def show(self, chart: Any) -> None:
        self._told.put(("show", (chart,)))

    def light(self, x: Any) -> None:
        self._told.put(("light", (x,)))

    def left(self, seconds: float | None) -> None:
        self._told.put(("left", (seconds,)))

    # The thread

    def _run(self) -> None:
        begun, count = self._clock(), 0
        while not self._end.is_set():
            before = self._clock()
            try:
                self._tell()
                self._studio.level(*self.levels())
                picture = self._studio.frame(before)
                self.source.capture_frame(rtc.VideoFrame(*self._size, rtc.VideoBufferType.RGBA, picture))
            except Exception as exc:                    # one bad chart must not end the picture
                log.warning("A frame of the call couldn't be drawn: %s", type(exc).__name__)
                self._studio.show(None)
            now = self._clock()
            self.drawn.append((before, now - before))
            count = max(count + 1, int((now - begun) * FRAMES))         # after a slow frame, go on from now instead of catching up
            self._end.wait(max(0.0, begun + count / FRAMES - self._clock()))

    def _tell(self) -> None:
        while True:
            try:
                name, given = self._told.get_nowait()
            except queue.Empty:
                return
            getattr(self._studio, name)(*given)
