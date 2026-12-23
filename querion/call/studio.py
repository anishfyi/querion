"""The live picture of a call, drawn frame by frame.

While Querion listens, thinks and talks, its mark stands in the middle as a field of gold dots:
the rings move with its voice, turn while it reads, and the cream dot answers to the caller's
voice. When there is something to show, the mark steps into the corner and the chart grows in
its place. The words being said stand at the bottom, so a call also works without sound.

The picture lays itself out for any size, since nobody can promise how a phone is held.
Setters only say what is so. All movement comes from `frame(now)`, which makes it repeatable.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from functools import lru_cache
from io import BytesIO
from typing import Any, Literal
from xml.sax.saxutils import escape

import numpy as np
import resvg_py
from PIL import Image, ImageFilter

from querion.outputs import draw, look
from querion.outputs import lettering as let
from querion.outputs.shape import ease, num
from querion.types import Chart, Series

State = Literal["hello", "door", "listening", "thinking", "speaking", "goodbye"]
STATES = ("hello", "door", "listening", "thinking", "speaking", "goodbye")
SIZES = {"wide": (1280, 720), "upright": (720, 1280), "square": (720, 720)}

_GROW = 1.0             # seconds in which a chart grows
_TURN = 0.45            # seconds in which the mark and a chart change places
_FADE = 0.2             # seconds in which words or a pointed bar change
_NEAR, _NEARER = 1.45, 1.8      # a chart is laid out smaller and shown larger, wide and upright, so that a phone shows readable print
_THEME = look.DARK
_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")

# The mark, in its own 97 by 97 box: two open rings around (45, 45), and a dot.
_RINGS = ("M41.3 87.84A43 43 0 1 1 86.92 54.58L76.62 52.39A33.7 33.7 0 1 0 41.87 79.69Z",
          "M36.84 78.1A30.5 30.5 0 1 1 67.43 32.81L52.29 41.55A18 18 0 1 0 37.5 68.72Z")
_BOX, _MIDDLE, _DOT, _DOT_SIZE = 97.0, 45.0, 81.77, 13.0
_FINE = 6               # pixels of the ring pictures for one unit of that box


@dataclass
class _Words:
    """What stands at the bottom, and since when."""

    text: str = ""
    colour: str = _THEME.ink
    since: float | None = None


class Studio:
    def __init__(self, width: int = 1280, height: int = 720, *, numbers: str = "") -> None:
        if width < 160 or height < 160:
            raise ValueError("The picture has to be at least 160 by 160.")
        self.width, self.height, self.numbers = width, height, numbers
        self.name: State = "hello"
        u = self._u = min(width, height) / 720
        self._edge = round(width * 0.05)
        self._size = round(40 * u)                                       # the words being said
        self._step = round(self._size * 1.34)
        self._lines = 3 if height > width * 1.2 else 2
        self._foot = height - round(height * 0.045) - self._step * self._lines
        self._top = round(24 * u + 52 * u + 14 * u)                      # below the small mark
        self._near = _NEARER if height > width * 1.2 else _NEAR
        high = self._foot - self._top - round(12 * u)
        inner = draw.plan(Chart("number", "", [""], [Series("", [0])]), round(width / self._near), round(high / self._near), theme="dark").left
        aside = max(0, round(self._edge - inner * self._near))            # so that the chart's words begin under the small mark
        self._box = (aside, self._top, width - 2 * aside, high)

        self._voice = self._ear = self._voice_now = self._ear_now = 0.0
        self._words, self._before = _Words(), _Words()
        self._rows: tuple[str, ...] = ()
        self._row = 0.0
        self._chart: Chart | None = None
        self._last_chart: bytes | None = None                            # what a new one covers
        self._chart_since: float | None = None
        self._lit_since: float | None = None
        self._left: int | None = None
        self._place = 0.0                                                # 0: the mark has the picture, 1: the chart has it
        self._angle = 0.0
        self._came = 0.0                                                 # how much of the mark is there
        self._began: float | None = None
        self._then: float | None = None
        self._key: Any = None
        self._bytes = b""
        self._dots = _Dots(width, self._foot, 10.5 * u)

    # -- what is so

    def state(self, name: str, words: str = "") -> None:
        """What Querion is doing. `words` is what it reads while thinking, or what it says at the door."""
        if name not in STATES:
            raise ValueError(f"There is no state called {name}. Use {', '.join(STATES)}.")
        same = name == self.name
        self.name = name                                                 # type: ignore[assignment]
        colour = {"thinking": _THEME.one, "listening": _THEME.faint}.get(name, _THEME.ink)
        if name == "speaking":
            if not same:
                self._say(words, colour)
        elif name == "listening":
            if not same or words:
                self._say(words or "Listening", colour)
        elif words or not same:
            self._say(words, colour)

    def caption(self, words: str) -> None:
        """More words that Querion is saying."""
        if self.name != "speaking":
            self.state("speaking")
        self._words.text = (self._words.text + _BAD.sub("", words))[-4000:]
        self._rows = self._wrap(self._words.text)

    def heard(self, words: str) -> None:
        """What the caller is saying, so far. Nothing is shown at the door, where it could be the code."""
        if self.name == "listening" and words.strip():
            text = _BAD.sub("", words)
            if self._words.colour == _THEME.soft:                        # the same sentence, longer
                self._words.text, self._rows = text, self._wrap(text)
            else:
                self._say(text, _THEME.soft)

    def show(self, chart: Chart | None) -> None:
        """A figure or a chart, which grows by itself. None takes it away."""
        if chart is not None and (not chart.x or not chart.series):
            return
        self._chart, self._chart_since, self._lit_since = chart, None, None
        self._last_chart = None

    def light(self, x: Any) -> None:
        """Point at one value of the chart that is shown. What isn't in it changes nothing."""
        if self._chart is None or self._chart.kind in ("number", "scatter"):
            return
        found = next((v for v in self._chart.x if v == x or str(v) == str(x)), None)
        if found is None or self._chart.highlight == [found]:
            return
        self._last_chart = self._drawn(1.0) if self._chart_since is not None else None
        self._chart = replace(self._chart, highlight=[found])
        self._lit_since = None if self._last_chart is None else -1.0     # begins with the next frame

    def level(self, voice: float, ear: float) -> None:
        """How loud Querion and the caller are, from 0 to 1."""
        self._voice, self._ear = (min(1.0, max(0.0, float(v) if math.isfinite(v) else 0.0)) for v in (voice, ear))

    def left(self, seconds: float | None) -> None:
        """How long the call can still last. It is shown in the last minute."""
        self._left = None if seconds is None else max(0, math.ceil(seconds))

    # -- one frame

    def frame(self, now: float) -> bytes:
        """The picture at this moment, RGBA. The same object again when nothing has changed."""
        since = 0.0 if self._then is None else min(0.25, max(0.0, now - self._then))
        self._then = now
        self._begin(now)
        self._move(since)
        key = self._what(now)
        if key is not None and key == self._key:
            return self._bytes
        canvas = np.empty((self.height, self.width, 4), np.uint8)
        canvas[:] = _INK
        if self._place < 1:
            self._mark(canvas, now)
        if self._place > 0:
            self._corner(canvas)
            if self._chart is not None:
                self._figure(canvas, now)
        self._clock(canvas)
        self._foot_words(canvas, now)
        self._key, self._bytes = key, canvas.tobytes()
        return self._bytes

    def _begin(self, now: float) -> None:
        """Things that were said since the last frame start now."""
        if self._began is None:
            self._began = now
        if self._words.since is None:
            self._words.since = now
            self._row = 0.0
        if self._chart is not None and self._chart_since is None:
            self._chart_since = now + (_TURN * 0.5 if self._place < 1 else 0.0)
        if self._lit_since == -1.0:
            self._lit_since = now

    def _move(self, since: float) -> None:
        self._voice_now += (self._voice - self._voice_now) * min(1.0, since * (18 if self._voice > self._voice_now else 7))
        self._ear_now += (self._ear - self._ear_now) * min(1.0, since * (18 if self._ear > self._ear_now else 7))
        goal = 1.0 if self._chart is not None and self.name not in ("hello", "door", "goodbye") else 0.0
        self._place = _toward(self._place, goal, since / _TURN)
        self._came = _toward(self._came, 0.0 if self.name == "goodbye" else 1.0, since / 0.9)
        if self.name == "thinking":
            self._angle += since * 75
        elif self._angle % 360:                                          # come to rest upright, not where it happens to be
            rest = 360 - self._angle % 360
            self._angle += max(min(rest, since * 40), rest * min(1.0, since * 5))
            if rest < 0.5:
                self._angle = 0.0
        else:
            self._angle = 0.0
        goal_row = max(0, len(self._rows) - self._lines)
        self._row = goal_row if abs(goal_row - self._row) < 0.02 else self._row + (goal_row - self._row) * min(1.0, since * 9)

    def _what(self, now: float) -> Any:
        """Everything that decides the picture when only a chart and words stand there. The big mark always moves."""
        if self._place < 1 or self._chart is None or self._chart_since is None:
            return None
        lit = 1.0 if self._lit_since is None else min(1.0, (now - self._lit_since) / _FADE)
        words = min(1.0, (now - (self._words.since or 0.0)) / _FADE)
        return (id(self._chart), min(1.0, (now - self._chart_since) / _GROW), lit, words, self._words.text, self._words.colour,
                round(self._row, 2), round(self._angle % 360), round(self._voice_now, 2), round(self._ear_now, 2), self._clock_words())

    # -- the mark

    def _mark(self, canvas: np.ndarray, now: float) -> None:
        there = ease(1 - self._place)
        size = min(self.width * 0.66, (self._foot - self._edge * 0.4) * 0.8)
        middle = (self.width / 2, self._foot * 0.5)
        beat = now - (self._began or 0.0)
        calm = 0.80 + 0.035 * math.sin(beat * 1.9)
        self._dots.draw(canvas, middle, size, turn=self._angle, calm=calm, voice=self._voice_now, came=ease(self._came) * there, beat=beat)
        unit = size / _BOX
        shift = _DOT - _BOX / 2
        swell = 1 + 0.42 * self._ear_now + (0.05 * math.sin(beat * 3.1) if self.name in ("listening", "door") else 0.0)
        _disc(canvas, middle[0] + shift * unit, middle[1] + shift * unit, _DOT_SIZE * unit * swell * ease(self._came) * there, _CREAM)

    def _corner(self, canvas: np.ndarray) -> None:
        """The small mark beside a chart: still Querion, still listening."""
        size, u = 52 * self._u, self._u
        x, y = self._edge, 24 * u
        _lay(canvas, _small_mark(round(size), round(self._angle % 360 / 6) * 6 % 360), round(x), round(y), self._place)
        unit = size / _BOX
        swell = 1 + 0.3 * max(self._ear_now, self._voice_now)
        colour = _GOLD if self._voice_now > self._ear_now else _CREAM
        _disc(canvas, x + _DOT * unit, y + _DOT * unit, _DOT_SIZE * unit * swell * self._place, colour)

    # -- the chart

    def _drawn(self, progress: float) -> bytes:
        assert self._chart is not None
        _, _, w, h = self._box
        small = draw.svg(self._chart, round(w / self._near), round(h / self._near), theme="dark", progress=progress, numbers=self.numbers)
        return draw.rgba(small, w, h)

    def _figure(self, canvas: np.ndarray, now: float) -> None:
        begun = now - (self._chart_since or now)
        if begun < 0:
            return
        x, y, w, h = self._box
        picture = np.frombuffer(self._drawn(min(1.0, begun / _GROW)), np.uint8).reshape(h, w, 4)
        spot = canvas[y:y + h, x:x + w]
        spot[:] = picture
        if self._last_chart is not None and self._lit_since is not None:
            part = ease(min(1.0, (now - self._lit_since) / _FADE))
            if part < 1:
                old = np.frombuffer(self._last_chart, np.uint8).reshape(h, w, 4)
                spot[:] = _between(old, picture, part)
            else:
                self._last_chart, self._lit_since = None, None

    # -- words

    def _say(self, text: str, colour: str) -> None:
        self._before = replace(self._words, text=" ".join(self._rows[-self._lines:]))
        self._words = _Words(_BAD.sub("", text), colour)
        self._rows = self._wrap(self._words.text)

    def _wrap(self, text: str) -> tuple[str, ...]:
        return _wrap(text, self.width - 2 * self._edge, self._size)

    def _foot_words(self, canvas: np.ndarray, now: float) -> None:
        part = min(1.0, max(0.0, (now - (self._words.since or now)) / _FADE))
        if part < 0.5 and self._before.text:
            for i, row in enumerate(self._wrap(self._before.text)[-self._lines:]):
                self._line(canvas, row, self._foot + i * self._step, self._before.colour, 1 - part * 2)
            return
        shown = 1.0 if not self._before.text else (part - 0.5) * 2
        for i, row in enumerate(self._rows):
            at = i - self._row
            if -1 < at < self._lines:
                near = min(1.0, at + 1, self._lines - at)                # a line that leaves or comes is half there
                self._line(canvas, row, self._foot + at * self._step, self._words.colour, shown * near)

    def _line(self, canvas: np.ndarray, row: str, y: float, colour: str, there: float) -> None:
        if there > 0.02 and row.strip():
            picture = _set(row, self._size, colour, 600)
            _lay(canvas, picture, round((self.width - picture.shape[1]) / 2), round(y), there)

    def _clock_words(self) -> str:
        if self._left is None or self._left > 60 or self.name == "goodbye":
            return ""
        return f"{self._left // 60}:{self._left % 60:02d} left"

    def _clock(self, canvas: np.ndarray) -> None:
        if words := self._clock_words():
            picture = _set(words, round(28 * self._u), _THEME.one, 600)
            _lay(canvas, picture, self.width - self._edge - picture.shape[1], round(30 * self._u), 1.0)


# -- dots

def _pixel(colour: str) -> np.ndarray:
    return np.array([*look.rgb(colour), 255], np.uint8)


_INK, _CREAM, _GOLD = _pixel(look.BLACK), _pixel(look.CREAM), _pixel(look.GOLD)
_RAMP = (_INK + (np.arange(256)[:, None] / 255) * (_GOLD.astype(float) - _INK)).round().astype(np.uint8)
_RAMP32 = _RAMP.copy().view(np.uint32).ravel()


class _Dots:
    """A field of dots on a slanted grid. Where the mark covers it they are large, and the voice sends rings outward."""

    def __init__(self, width: int, height: int, pitch: float) -> None:
        self.width, self.height, self.pitch = width, height, pitch
        y, x = np.mgrid[0:height, 0:width].astype(np.float32)
        a, b = (x + y) / (math.sqrt(2) * pitch), (x - y) / (math.sqrt(2) * pitch)
        i, j = np.floor(a), np.floor(b)
        self.far = np.hypot(a - i - 0.5, b - j - 0.5).astype(np.float32) * pitch      # from the middle of its dot
        i, j = (i - i.min()).astype(np.int32), (j - j.min()).astype(np.int32)
        across = int(j.max()) + 1
        self.cell = i * across + j
        rows, columns = np.divmod(np.arange((int(i.max()) + 1) * across), across)
        u, v = (rows + math.floor(float(a.min())) + 0.5) * pitch, (columns + math.floor(float(b.min())) + 0.5) * pitch
        self.x, self.y = ((u + v) / math.sqrt(2)).astype(np.float32), ((u - v) / math.sqrt(2)).astype(np.float32)
        self.fade = np.clip((height - self.y) / (height * 0.22), 0, 1)                 # the field thins out above the words

    def draw(self, canvas: np.ndarray, middle: tuple[float, float], size: float, *, turn: float, calm: float, voice: float,
             came: float, beat: float) -> None:
        if came <= 0.001:
            return
        dx, dy = (self.x - middle[0]) / size, (self.y - middle[1]) / size
        dx, dy = dx + 0.5 - _MIDDLE / _BOX, dy + 0.5 - _MIDDLE / _BOX                 # from the middle of the rings
        far = np.hypot(dx, dy)
        cover = np.maximum(_look_up(0, dx, dy, turn), _look_up(1, dx, dy, -turn))
        wave = 0.5 + 0.5 * np.sin(far * 26 - beat * 9)
        grown = np.clip(came * 1.9 - far * 1.3, 0, 1)                                 # it comes from the middle outward
        rings = cover * self.pitch * 0.5 * grown * (calm + voice * (0.32 * wave - 0.06))
        outside = np.clip((far - 0.50) * 9, 0, 1) * np.clip(1.25 - far, 0, 1) * self.fade
        field = outside * grown * self.pitch * (0.05 + 0.24 * voice * wave)
        size_of = np.maximum(rings, field)
        light = np.where(rings >= field, 1.0, 0.30 + 0.45 * voice * wave).astype(np.float32)
        there = np.take(size_of.astype(np.float32), self.cell)
        there -= self.far
        there += 0.5
        np.clip(there, 0, 1, out=there)
        there *= np.take(light, self.cell) * 255
        spot = canvas[:self.height, :self.width]
        spot.view(np.uint32)[..., 0] = np.take(_RAMP32, there.astype(np.uint8))


@lru_cache(maxsize=2)
def _ring(which: int) -> np.ndarray:
    side = round(_BOX * _FINE)
    drawn = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_BOX:g} {_BOX:g}" width="{side}" height="{side}">'
             f'<path fill="#fff" d="{_RINGS[which]}"/></svg>')
    soft = Image.fromarray(_pixels(drawn)[..., 3]).filter(ImageFilter.GaussianBlur(_FINE * 0.75))      # dots at the edge get smaller
    return (np.asarray(soft) / 255).astype(np.float32)


def _look_up(which: int, dx: np.ndarray, dy: np.ndarray, turn: float) -> np.ndarray:
    """How much of a ring, turned by so many degrees, lies at these places."""
    ring = _ring(which)
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    x = ((dx * c + dy * s) * _BOX + _MIDDLE) * _FINE
    y = ((dy * c - dx * s) * _BOX + _MIDDLE) * _FINE
    inside = (x >= 0) & (y >= 0) & (x < ring.shape[1]) & (y < ring.shape[0])
    out = np.zeros(x.shape, np.float32)
    out[inside] = ring[y[inside].astype(np.int32), x[inside].astype(np.int32)]
    return out


@lru_cache(maxsize=64)
def _small_mark(size: int, turn: int) -> np.ndarray:
    paths = "".join(f'<path fill="{look.GOLD}" transform="rotate({sign * turn} {_MIDDLE:g} {_MIDDLE:g})" d="{ring}"/>'
                    for sign, ring in zip((1, -1), _RINGS))
    return _pixels(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_BOX:g} {_BOX:g}" width="{size}" height="{size}">{paths}</svg>')


def _disc(canvas: np.ndarray, x: float, y: float, r: float, colour: np.ndarray) -> None:
    if r <= 0.3:
        return
    x1, x2 = max(0, math.floor(x - r - 1)), min(canvas.shape[1], math.ceil(x + r + 2))
    y1, y2 = max(0, math.floor(y - r - 1)), min(canvas.shape[0], math.ceil(y + r + 2))
    if x1 >= x2 or y1 >= y2:
        return
    down, across = np.mgrid[y1:y2, x1:x2]
    there = np.clip(r + 0.5 - np.hypot(across + 0.5 - x, down + 0.5 - y), 0, 1)[..., None]
    spot = canvas[y1:y2, x1:x2]
    spot[:] = (spot + (colour - spot.astype(np.float32)) * there).round()


# -- laying pictures over each other, and setting words

def _toward(value: float, goal: float, step: float) -> float:
    return min(goal, value + step) if goal > value else max(goal, value - step)


def _between(old: np.ndarray, new: np.ndarray, part: float) -> np.ndarray:
    share = round(part * 256)
    return ((old.astype(np.uint16) * (256 - share) + new.astype(np.uint16) * share) >> 8).astype(np.uint8)


def _lay(canvas: np.ndarray, picture: np.ndarray, x: int, y: int, there: float) -> None:
    """Put a picture with see-through places on the canvas. What hangs over the edge is cut."""
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(canvas.shape[1], x + picture.shape[1]), min(canvas.shape[0], y + picture.shape[0])
    if x1 >= x2 or y1 >= y2 or there <= 0:
        return
    part = picture[y1 - y:y2 - y, x1 - x:x2 - x]
    share = part[..., 3:].astype(np.int32) * round(min(1.0, there) * 256) >> 8
    spot = canvas[y1:y2, x1:x2, :3]
    base = spot.astype(np.int32)
    spot[:] = base + (part[..., :3].astype(np.int32) - base) * share // 255


def _pixels(svg: str, *, own: bool = True) -> np.ndarray:
    data = bytes(resvg_py.svg_to_bytes(svg_string=svg, font_files=let.FILES, skip_system_fonts=own, font_family=let.TEXT,
                                       sans_serif_family=let.TEXT, monospace_family=let.TEXT, serif_family=let.TEXT))
    with Image.open(BytesIO(data)) as picture:
        return np.asarray(picture.convert("RGBA"))


@lru_cache(maxsize=96)
def _set(words: str, size: int, colour: str, weight: int) -> np.ndarray:
    """One line of words as a picture, with room for what hangs below the line."""
    words = words.strip()
    x, inside = 2.0, ""
    for family, part in let.runs(words, let.TEXT, weight):
        inside += f'<tspan x="{num(x)}" font-family="{family}">{escape(part)}</tspan>'
        x += size * let.run_width(part, family, weight)
    wide, high = math.ceil(x + size * 0.3), math.ceil(size * 1.34)
    return _pixels(f'<svg xmlns="http://www.w3.org/2000/svg" width="{wide}" height="{high}"><text y="{num(size * 0.98)}" font-size="{size}" '
                   f'font-weight="{weight}" fill="{colour}" xml:space="preserve">{inside}</text></svg>', own=let.ours(words))


@lru_cache(maxsize=64)
def _wrap(text: str, room: float, size: int) -> tuple[str, ...]:
    """Whole lines from the start, so that a line which stands doesn't change when more words come."""
    rows, row = [], ""
    for word in text.split():
        while let.width(word, size, let.TEXT, 600) > room and len(word) > 1:          # an address or a long name
            cut = max(1, int(len(word) * room / let.width(word, size, let.TEXT, 600)) - 1)
            if row:
                rows.append(row)
                row = ""
            rows.append(word[:cut])
            word = word[cut:]
        longer = f"{row} {word}" if row else word
        if row and let.width(longer, size, let.TEXT, 600) > room:
            rows.append(row)
            row = word
        else:
            row = longer
    return tuple([*rows, row] if row else rows)
