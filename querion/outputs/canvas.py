"""What every chart shares: its size, words, shapes, title, legend and axis labels."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from querion.outputs import figures as fig
from querion.outputs import lettering as let
from querion.outputs import look
from querion.outputs.shape import Hit, alt, is_other, num, stage, tidy
from querion.types import Chart, Series

HEAD, TEXT = let.HEAD, let.TEXT
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")


class Canvas:
    """Room for one chart: words, shapes, title, legend and axis labels. The marks come from the classes on top."""

    def __init__(self, chart: Chart, width: int, height: int, colours: look.Theme, numbers: str, framed: bool) -> None:
        self.chart, self.w, self.h, self.c, self.numbers, self.framed = tidy(chart), width, height, colours, numbers, framed
        self.still: list[str] = []
        self.marks: list[Callable[[float], str]] = []
        self.hits: list[Hit] = []
        self.guide = False  # does a pointer show a line at x?
        self.scale = min(4.0, max(0.5, math.sqrt(width * height / (960 * 540))))
        tall = 1.15 if framed and height > width * 1.2 else 1.0  # an upright picture is read on a phone
        self.t = min(72.0, max(12.0 if framed else 12.5, 15.5 * self.scale * tall))
        self.a = max(11.0, self.t * 0.9)  # axis words
        self.hair = max(1.0, round(self.scale))
        pad = self.t * 2.1 if framed else 0.0
        self.left, self.right, self.top, self.bottom = (
            pad,
            width - pad,
            pad if framed else self.t * 0.2,
            height - (pad * 0.9 if framed else 2),
        )
        self.unit = chart.unit
        self.unit_word = fig.split_unit(chart.unit)[2]
        self.label = alt(chart, numbers)
        self._head()
        self._draw()

    def _draw(self) -> None:
        raise NotImplementedError

    # -- words and shapes

    def _text(
        self,
        x: float,
        y: float,
        words: str,
        size: float,
        colour: str,
        *,
        anchor: str = "start",
        weight: int = 400,
        family: str = TEXT,
        more: str = "",
    ) -> str:
        words = _BAD_XML.sub("", words)
        pieces = let.runs(words, family, weight)
        name = pieces[0][0] if pieces else family
        if len(pieces) < 2:
            inside = escape(words)
        else:  # each piece has its own place, or the renderer would set them all in one font
            x -= {"start": 0, "middle": 0.5, "end": 1}[anchor] * let.width(words, size, family, weight)
            anchor, inside, at = "start", "", x
            for fam, part in pieces:
                inside += f'<tspan x="{num(at)}" font-family="{fam}">{escape(part)}</tspan>'
                at += size * let.run_width(part, fam, weight)
        where = "" if anchor == "start" else f' text-anchor="{anchor}"'
        return (
            f'<text x="{num(x)}" y="{num(y)}" font-family="{name}" font-size="{num(size)}" font-weight="{weight}" fill="{colour}"'
            f'{where}{more} xml:space="preserve">{inside}</text>'
        )

    def _write(self, *args: Any, **more: Any) -> None:
        self.still.append(self._text(*args, **more))

    def _rule(self, x1: float, y1: float, x2: float, y2: float, colour: str, thick: float = 0) -> str:
        thick = thick or self.hair
        if y1 == y2 and thick < 2:  # sit on the pixel grid, so hairlines stay sharp
            y1 = y2 = math.floor(y1) + thick / 2
        if x1 == x2 and thick < 2:
            x1 = x2 = math.floor(x1) + thick / 2
        return f'<path d="M{num(x1)} {num(y1)}L{num(x2)} {num(y2)}" stroke="{colour}" stroke-width="{num(thick)}" fill="none"/>'

    def _block(self, x1: float, y1: float, x2: float, y2: float, colour: str, end: str = "", more: str = "") -> str:
        """A bar. `end` is the side the value is on, which is the only side with round corners."""
        x1, x2, y1, y2 = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
        w, h = x2 - x1, y2 - y1
        if w <= 0.05 or h <= 0.05:
            return ""
        thick, long = (w, h) if end in ("up", "down", "") else (h, w)
        r = min(max(2.0, 4 * self.scale), thick / 2, long) if end else 0
        if r < 0.5:
            return f'<rect x="{num(x1)}" y="{num(y1)}" width="{num(w)}" height="{num(h)}" fill="{colour}"{more}/>'
        a, b, c, d, k = num(x1), num(y1), num(x2), num(y2), num(r)
        path = {
            "up": f"M{a} {d}V{num(y1 + r)}Q{a} {b} {num(x1 + r)} {b}H{num(x2 - r)}Q{c} {b} {c} {num(y1 + r)}V{d}Z",
            "down": f"M{a} {b}V{num(y2 - r)}Q{a} {d} {num(x1 + r)} {d}H{num(x2 - r)}Q{c} {d} {c} {num(y2 - r)}V{b}Z",
            "right": f"M{a} {b}H{num(x2 - r)}Q{c} {b} {c} {num(y1 + r)}V{num(y2 - r)}Q{c} {d} {num(x2 - r)} {d}H{a}Z",
            "left": f"M{c} {b}H{num(x1 + r)}Q{a} {b} {a} {num(y1 + r)}V{num(y2 - r)}Q{a} {d} {num(x1 + r)} {d}H{c}Z",
            "all": f"M{num(x1 + r)} {b}h{num(w - 2 * r)}a{k} {k} 0 0 1 {k} {k}v{num(h - 2 * r)}a{k} {k} 0 0 1 -{k} {k}h-{num(w - 2 * r)}"
            f"a{k} {k} 0 0 1 -{k} -{k}v-{num(h - 2 * r)}a{k} {k} 0 0 1 {k} -{k}Z",
        }[end]
        return f'<path d="{path}" fill="{colour}"{more}/>'

    def _dot(self, x: float, y: float, r: float, colour: str, shape: int = 0, ring: bool = True, more: str = "") -> str:
        edge = f' stroke="{self.c.surface}" stroke-width="{num(max(1.5, 2 * self.scale))}" paint-order="stroke"' if ring else ""
        if shape == 0:
            return f'<circle cx="{num(x)}" cy="{num(y)}" r="{num(r)}" fill="{colour}"{edge}{more}/>'
        if shape == 1:
            path = f"M{num(x - r * 0.9)} {num(y - r * 0.9)}h{num(r * 1.8)}v{num(r * 1.8)}h-{num(r * 1.8)}Z"
        elif shape == 2:
            path = f"M{num(x)} {num(y - r * 1.15)}L{num(x + r * 1.1)} {num(y + r * 0.85)}H{num(x - r * 1.1)}Z"
        else:
            path = f"M{num(x)} {num(y - r * 1.3)}L{num(x + r * 1.3)} {num(y)}L{num(x)} {num(y + r * 1.3)}L{num(x - r * 1.3)} {num(y)}Z"
        return f'<path d="{path}" fill="{colour}"{edge}{more}/>'

    def _short(self, value: float | None, like: float | None = None) -> str:
        return fig.short(value, self.unit, numbers=self.numbers, like=like)

    def _full(self, value: float | None) -> str:
        return fig.full(value, self.unit, numbers=self.numbers, word=True)

    # -- the parts around the marks

    def _head(self) -> None:
        if not self.framed:
            return
        room = self.right - self.left
        if title := " ".join(self.chart.title.split()):
            size, most = self.t * 2.3, 3 if self.h > self.w else 2
            while size > self.t * 1.7 and let.width(title, size, HEAD, 600) > room * (most - 0.25):
                size *= 0.94
            for line in let.even(title, room, size, most, HEAD, 600):
                self.top += size * 0.78
                self._write(self.left, self.top, line, size, self.c.ink, weight=600, family=HEAD)
                self.top += size * 0.24
        if self.chart.note and self.chart.kind != "number":
            for line in let.wrap(self.chart.note, room, self.t, 2):
                self.top += self.t * 1.28
                self._write(self.left, self.top, line, self.t, self.c.soft)
        self.top += self.t * 1.1

    def _aside(self, words: str) -> None:
        """A small line at the foot that says what the picture leaves out."""
        size = max(10.5, self.t * 0.8)
        self._write(self.left, self.bottom, let.fit(words, self.right - self.left, size), size, self.c.faint)
        self.bottom -= size * 1.9

    def _caption(self, words: str) -> None:
        """What the values are, above the axis, so that nobody reads sideways."""
        words = " ".join(words.split())
        if words:
            self.top += self.a
            self._write(self.left, self.top, let.fit(words, self.right - self.left, self.a), self.a, self.c.faint)
            self.top += self.t * 0.75

    def _legend(self, items: Sequence[tuple[str, str, str]]) -> None:
        """Colour, name and shape (block, line, or a dot number) for each series, over as many rows as they need."""
        size, key, gap = self.a, self.a * 0.8, self.t * 1.3
        x, y = self.left, self.top + size * 0.9
        for colour, name, shape in items:
            wide = 1.5 if shape == "line" else 1
            name = let.fit(name, min(self.right - self.left, self.t * 16), size)
            need = key * wide + size * 0.45 + let.width(name, size)
            if x > self.left and x + need > self.right:
                x, y = self.left, y + size * 1.65
            middle = y - size * 0.34
            if shape == "line":
                self.still.append(
                    f'<path d="M{num(x)} {num(middle)}h{num(key * wide)}" stroke="{colour}" stroke-width="{num(max(2.5, 3 * self.scale))}" '
                    'stroke-linecap="round"/>'
                )
            elif shape == "block":
                self.still.append(
                    f'<rect x="{num(x)}" y="{num(middle - key / 2)}" width="{num(key)}" height="{num(key)}" rx="{num(key * 0.22)}" '
                    f'fill="{colour}"/>'
                )
            else:
                self.still.append(self._dot(x + key / 2, middle, key * 0.45, colour, int(shape), ring=False))
            self._write(x + key * wide + size * 0.45, y, name, size, self.c.soft)
            x += need + gap
        self.top = y + self.t * 1.15

    def _colours(self, series: Sequence[Series]) -> list[str]:
        if len(series) == 1:
            return [self.c.one]
        out, slot = [], 0
        for one in series:
            if is_other(one.name) or slot >= len(self.c.series):
                out.append(self.c.other)
            else:
                out.append(self.c.series[slot])
                slot += 1
        return out

    def _pointed(self, x: Any) -> bool:
        return any(fig.same(x, h) for h in self.chart.highlight)

    def _x_title(self) -> None:
        if title := " ".join(self.chart.x_title.split()):
            self._write(self.right, self.bottom, let.fit(title, self.right - self.left, self.a), self.a, self.c.faint, anchor="end")
            self.bottom -= self.a * 1.7

    def _x_words(
        self, xs: list, names: list, wrapped: list, ordered: bool, dim: list[bool], centres: list[float], foot: float, band: float
    ) -> None:
        y = foot + self.a * 1.35
        strong = [any(dim) and not d for d in dim]
        if wrapped:
            for lines, x, bold in zip(wrapped, centres, strong):
                for row, line in enumerate(lines):
                    self._write(
                        x,
                        y + row * self.a * 1.22,
                        line,
                        self.a,
                        self.c.ink if bold else self.c.soft,
                        anchor="middle",
                        weight=600 if bold else 400,
                    )
            return
        for i in self._thin(names, centres, strong):
            main, sub = names[i]
            wide = let.width(main, self.a, TEXT, 600 if strong[i] else 400)
            x = min(max(centres[i], self.left + wide / 2), self.right - wide / 2)
            self._write(x, y, main, self.a, self.c.ink if strong[i] else self.c.soft, anchor="middle", weight=600 if strong[i] else 400)
            if sub:
                self._write(x, y + self.a * 1.22, sub, self.a * 0.92, self.c.faint, anchor="middle")

    def _thin(self, names: list, centres: list[float], strong: Sequence[bool] = ()) -> list[int]:
        """Which labels to print so that none touch. The newest always stays, and so does what is pointed at."""
        n = len(names)
        if not n:
            return []
        wide = [max(let.width(main, self.a), let.width(sub, self.a)) for main, sub in names]
        centres = [min(max(c, self.left + w / 2), self.right - w / 2) for c, w in zip(centres, wide)]
        gap = self.a * 0.7
        marked = [i for i in range(n) if strong and strong[i]]
        for step in (1, 2, 3, 4, 5, 6, 7, 10, 12, 13, 14, 20, 24, 26, 30, 50, 100, 365, n):
            chosen = list(range(n - 1, -1, -step))[::-1]
            if all(centres[b] - centres[a] >= (wide[a] + wide[b]) / 2 + gap for a, b in zip(chosen, chosen[1:])):
                break
        out = [i for i in chosen if not any(i != m and abs(centres[i] - centres[m]) < (wide[i] + wide[m]) / 2 + gap for m in marked)]
        kept = sorted(set(out) | set(marked))
        # A year or a day that was printed on a label we dropped moves to the next one that stays.
        waiting = ""
        for i in range(n):
            waiting = names[i][1] or waiting
            if i in set(kept) and waiting:
                names[i] = (names[i][0], waiting)
                waiting = ""
        return kept

    def _late(self, i: int, n: int, make: Callable[[str], str], spread: float = 0.6, after: float = 0.6) -> Callable[[float], str]:
        """Something that fades in once its bar has arrived."""

        def mark(progress: float) -> str:
            part = stage(progress, i, n, spread)
            shown = min(1.0, max(0.0, (part - after) / (1 - after)))
            return "" if shown <= 0 else make("" if shown >= 1 else f' opacity="{shown:.2f}"')

        return mark

    # -- putting it together

    def body(self, progress: float = 1.0) -> str:
        progress = min(1.0, max(0.0, float(progress)))
        return f"<g>{''.join(self.still)}</g><g>{''.join(mark(progress) for mark in self.marks)}</g>"

    def svg(self, progress: float = 1.0) -> str:
        back = f'<rect width="{self.w}" height="{self.h}" fill="{self.c.surface}"/>' if self.framed else ""
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" viewBox="0 0 {self.w} {self.h}" role="img" '
            f"aria-label={quoteattr(_BAD_XML.sub('', self.label))}>{back}{self.body(progress)}</svg>"
        )
