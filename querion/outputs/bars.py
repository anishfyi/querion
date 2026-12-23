"""Bars of every sort: side by side, stacked, and the steps of a waterfall, upright or sideways."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from querion.outputs import figures as fig
from querion.outputs import lettering as let
from querion.outputs.canvas import TEXT, Canvas
from querion.outputs.shape import Hit, adds_up, fold, is_other, mixed, num, stage, steps, total, trim
from querion.types import Series


class Bars(Canvas):
    """Columns, bars, stacks and waterfalls."""

    def _bands(self, mode: str, sideways: bool) -> None:
        data = self.chart
        series, asides = list(data.series), []
        if mode == "fall":
            falls = steps(data)
            xs: list[Any] = [f[0] for f in falls]
            names = [(f[0], "") for f in falls]
            ordered = False
            series = [Series(series[0].name, [f[4] for f in falls])]
        else:
            falls, xs = [], list(data.x)
            names, ordered = fig.x_labels(xs), fig.in_order(xs)
            limit = len(self.c.series)
            if mode == "group":  # bars thinner than this can't be told apart
                long = (self.bottom - self.top) if sideways else (self.right - self.left)
                limit = min(limit, max(2, int(long / len(xs) * 0.8 / (4.5 * self.scale))))
            if len(series) > limit:
                kept, left = fold(series, limit - (1 if mode == "stack" or adds_up(self.unit) else 0))
                if mode == "stack" or adds_up(self.unit):
                    series = [*[s for s in kept if not is_other(s.name)], total(left)]
                    asides.append(f"Other is {len(left)} smaller series together.")
                else:
                    series = kept
                    asides.append(f"The {len(kept)} largest of {len(kept) + len(left)} series are shown.")
        many = len(series) > 1
        width = self.right - self.left

        wrapped: list[list[str]] = []
        if not sideways and not ordered:
            slot = width / len(xs) * (0.96 if mode == "fall" else 0.92)
            wrapped = [let.even(main, slot, self.a, 3) for main, _ in names]
            if any("…" in line and "…" not in main for lines, (main, _) in zip(wrapped, names) for line in lines) or len(xs) > 30:
                sideways, wrapped = True, []

        if sideways:  # keep only as many rows as people can read
            need = self.t * (1.45 if not many or mode != "group" else max(1.6, len(series) * 0.62 + 0.5))
            room = self.bottom - self.top - (self.t * 1.9 if many else 0) - (self.t * 1.6 if asides else 0)
            most = max(2, int(room / need))
            if len(xs) > most and mode != "fall":
                most = max(2, int((room - self.t * 1.7) / need))
                weight = [sum(abs(s.values[i] or 0) for s in series) for i in range(len(xs))]
                order = sorted(range(len(xs)), key=lambda i: (self._pointed(xs[i]), weight[i]), reverse=True)
                adds = mode == "stack" or adds_up(self.unit)
                keep = sorted(order[: most - 1 if adds else most])
                left = [i for i in range(len(xs)) if i not in set(keep)]
                before = len(xs)
                series = [
                    Series(s.name, [s.values[i] for i in keep] + ([math.fsum(s.values[i] or 0 for i in left)] if adds else []))
                    for s in series
                ]
                xs = [xs[i] for i in keep] + ([f"Other ({len(left)})"] if adds else [])
                names = [names[i] for i in keep] + ([(f"Other ({len(left)})", "")] if adds else [])
                asides.append(f"The {len(keep)} largest of {before} are shown" + (", and the rest together as Other." if adds else "."))

        if asides:
            self._aside(" ".join(asides))
        rest_row = len(xs) - 1 if sideways and mode != "fall" and str(xs[-1]).startswith("Other (") else -1
        self._x_title()
        colours = self._colours(series)
        if many:
            self._legend(
                [(c, s.name or f"Series {i + 1}", "block") for i, (c, s) in enumerate(zip(colours, series))]
                + ([(self.c.ink, "Net", "line")] if mode == "stack" and mixed(series) else [])
            )
        elif mode == "fall":
            self._legend([(self.c.total, "Total", "block"), (self.c.up, "Up", "block"), (self.c.down, "Down", "block")])
        self._caption(data.y_title or self.unit_word)

        # Every bar as (band, lane, from, to, colour, printed value, is it a total of a waterfall)
        bars: list[tuple[int, int, float, float, str, float, bool]] = []
        sums: list[tuple[float, float, float]] = []  # lowest, highest, net
        dim = [bool(data.highlight) and not self._pointed(x) for x in xs]
        some = any(not d for d in dim)
        for i in range(len(xs)):
            if mode == "fall":
                _, start, end, what, shown = falls[i]
                bars.append((i, 0, start, end, {"up": self.c.up, "down": self.c.down}.get(what, self.c.total), shown, what == "total"))
                sums.append((min(start, end), max(start, end), shown))
                continue
            high = low = 0.0
            for k, one in enumerate(series):
                value = one.values[i]
                if value is None:
                    continue
                if mode == "stack":
                    start = high if value >= 0 else low
                    bars.append((i, 0, start, start + value, colours[k], value, False))
                    high, low = (start + value, low) if value >= 0 else (high, start + value)
                else:
                    colour = colours[k] if many or not some or not dim[i] else self.c.rest
                    if not many and i == rest_row:
                        colour = self.c.other
                    bars.append((i, k, 0.0, value, colour, value, False))
                    high, low = max(high, value), min(low, value)
            sums.append((low, high, high + low if mode == "stack" else high))
        lowest, highest = min(0.0, *(s[0] for s in sums)), max(0.0, *(s[1] for s in sums))
        broken = 0.0
        if mode == "fall":
            inner = [v for f in falls for v in (f[1], f[2]) if not (f[3] == "total" and v == 0)]
            if min(inner) > 0 and (max(inner) - min(inner)) < max(inner) * 0.3:  # small changes on a big total
                span = (max(inner) - min(inner)) or max(inner)
                broken = max(0.0, min(inner) - span * 0.55)
                lowest = broken
        if highest == lowest:
            highest = lowest + 1
        (self._sideways if sideways else self._upright)(
            mode, xs, names, wrapped, ordered, series, bars, sums, dim if some else [False] * len(xs), lowest, highest, broken
        )
        self._band_hits(mode, xs, series, colours, falls, sideways)

    def _band_hits(self, mode: str, xs: list, series: list[Series], colours: list[str], falls: list, sideways: bool) -> None:
        for i, x in enumerate(xs):
            if mode == "fall":
                what = falls[i][3]
                rows = [
                    (
                        {"up": self.c.up, "down": self.c.down}.get(what, self.c.total),
                        "Total" if what == "total" else "Change",
                        self._full(falls[i][4]),
                    )
                ]
            else:
                rows = [(c, s.name, self._full(s.values[i]) or "No value") for s, c in zip(series, colours)]
                if mode == "stack" and adds_up(self.unit):
                    rows.append(("", "Total", self._full(math.fsum(s.values[i] or 0 for s in series))))
            band = self.band
            box = (
                (self.left, self.start + i * band, self.right - self.left, band)
                if sideways
                else (self.start + i * band, self.top, band, self.foot - self.top)
            )
            self.hits.append(Hit(fig.long_label(x, xs), rows, box))

    def _upright(
        self,
        mode: str,
        xs: list,
        names: list,
        wrapped: list,
        ordered: bool,
        series: list[Series],
        bars: list,
        sums: list,
        dim: list[bool],
        lowest: float,
        highest: float,
        broken: float,
    ) -> None:
        n, lanes = len(xs), len(series) if mode == "group" else 1
        size = self.t * 0.95
        lines = max((len(w) for w in wrapped), default=1)
        second = any(sub for _, sub in names)
        words = self.a * (1.75 + 1.22 * (lines - 1 if wrapped else (1 if second else 0)))
        foot = self.bottom - words
        band = (self.right - self.left) / n

        shown = [b[5] for b in bars] if mode != "stack" else [s[2] for s in sums]
        widest = max((let.width(self._mark_label(v, mode, "total" if mode != "fall" else ""), size, TEXT, 600) for v in shown), default=0)
        cap = self.t * (3.0 if mode != "stack" else 3.6) * (lanes if lanes < 3 else lanes * 0.8)
        space = band * 0.97 if lanes == 1 else min(band * 0.76, cap) / lanes - size * 0.3
        net = mode == "stack" and mixed(series)
        printed = widest <= space and len(shown) <= 26 and not net and not (mode == "stack" and not adds_up(self.unit))
        whole = mode == "stack" and self.unit.strip() == "%"
        head = self.top + (size * 1.5 if printed or not whole else 0)
        tail = foot - (size * 1.5 if printed and lowest < 0 else 0)
        left = self.left
        if not printed:
            marks = fig.ticks(
                lowest,
                highest if not whole else min(highest, 100) if highest <= 100.5 else highest,
                max(2, min(6, int((tail - head) / (self.t * 3)))),
            )
            labels = fig.tick_labels(marks, self.unit, numbers=self.numbers)
            left += max(let.width(x, self.a) for x in labels) + self.t * 0.7
            marks, lowest, highest = trim(marks, lowest, highest)
            labels = labels[: len(marks)]
            band = (self.right - left) / n
        place = lambda v: tail - (v - lowest) / (highest - lowest) * (tail - head)  # noqa: E731
        if not printed:
            for value, label in zip(marks, labels):
                y = place(value)
                if value != 0:
                    self.still.append(self._rule(left, y, self.right, y, self.c.grid))
                self._write(left - self.t * 0.7, y + self.a * 0.35, label, self.a, self.c.faint, anchor="end")

        self._x_words(xs, names, wrapped, ordered, dim, [left + band * (i + 0.5) for i in range(n)], foot, band)
        group = min(band * (0.76 if lanes > 1 else 0.64), cap)
        gap = max(1.0, 2 * self.scale * 0.8) if group / lanes > 5 else group / lanes * 0.2
        lane = (group - gap * (lanes - 1)) / lanes
        base = place(max(lowest, broken) if broken else 0.0)
        chosen = {i for i, d in enumerate(dim) if not d} if any(dim) else set()
        if not printed and not chosen and lanes == 1 and shown:
            top = max(range(len(shown)), key=lambda i: shown[i])
            chosen = {bars[top][0] if mode != "stack" else top}
        last = {i: k for k, (i, *_rest) in enumerate(bars) if mode == "stack" and bars[k][5] >= 0}
        under = {i: k for k, (i, *_rest) in enumerate(bars) if mode == "stack" and bars[k][5] < 0}

        roomy = mode == "stack" and n <= 12 and max(let.width(self._short(b[5]), self.a) for b in bars) < lane - self.t * 0.6

        for k, (i, at, start, end, colour, value, ground) in enumerate(bars):
            x1 = left + band * (i + 0.5) - group / 2 + at * (lane + gap)
            tip = ("up" if value >= 0 else "down") if mode != "stack" or k in (last.get(i), under.get(i)) else ""
            if ground:
                start = broken
            fade = ' opacity="0.35"' if dim[i] and (mode == "stack" or lanes > 1) else ""
            shift = gap if mode == "stack" and start != 0 else 0

            def bar(progress: float, i=i, x1=x1, start=start, end=end, colour=colour, tip=tip, fade=fade, shift=shift) -> str:
                part = stage(progress, i, n, 1.6 if mode == "fall" else 0.6)
                if part <= 0:
                    return ""
                if mode == "stack":
                    y1, y2 = place(start * part), place(end * part)
                    y1 += -shift if y2 < y1 else shift
                    if (y2 - y1) * (place(end) - place(start)) <= 0:
                        return ""
                else:
                    y1, y2 = place(start), place(start + (end - start) * part)
                if abs(y2 - y1) < 1 and end != start:
                    y2 = y1 + (1 if y2 > y1 else -1)
                return self._block(x1, y1, x1 + lane, y2, colour, tip, fade)

            self.marks.append(bar)
            if mode == "stack" and roomy:
                inside = self._short(value)
                tall = abs(place(end) - place(start))
                slot = self.c.series.index(colour) if colour in self.c.series else -1
                ink = self.c.on_series[slot] if slot >= 0 else self.c.surface
                if tall > self.a * 1.9:
                    y = (place(start) + place(end)) / 2 + self.a * 0.35
                    self.marks.append(
                        self._late(
                            i,
                            n,
                            lambda f, x=x1 + lane / 2, y=y, w=inside, ink=ink: self._text(x, y, w, self.a, ink, anchor="middle", more=f),
                            after=0.93,
                        )
                    )
        if net:
            for i, item in enumerate(sums):
                y, x = place(item[2]), left + band * (i + 0.5)
                line = self._rule(x - group * 0.72, y, x + group * 0.72, y, self.c.ink, max(2.0, 2.6 * self.scale))
                halo = self._rule(x - group * 0.72, y, x + group * 0.72, y, self.c.surface, max(4.0, 5 * self.scale))
                self.marks.append(self._late(i, n, lambda f, mark=halo + line: f"<g{f}>{mark}</g>"))
        if mode == "fall":
            for i in range(n - 1):
                y = place(bars[i][3])
                x = left + band * (i + 0.5)
                self.marks.append(
                    self._late(
                        i + 1, n, lambda f, x=x, y=y: f"<g{f}>{self._rule(x + group / 2, y, x + band - group / 2, y, self.c.axis)}</g>", 1.6
                    )
                )
            if broken:
                for i, item in enumerate(bars):
                    if item[6]:
                        self.marks.append(self._break(left + band * (i + 0.5), tail - self.t * 0.9, group / 2))
        if not broken:
            self.still.append(self._rule(left, base, self.right, base, self.c.axis))

        for k, (i, at, value) in enumerate(
            [(b[0], b[1], b[5]) for b in bars] if mode != "stack" else [(i, 0, s[2]) for i, s in enumerate(sums)]
        ):
            if not printed and (i not in chosen or lanes > 1 and not any(dim)):
                continue
            if mode == "stack" and (net or not adds_up(self.unit)):
                continue
            if mode == "stack":
                edge, above = sums[i][1] if sums[i][1] > 0 else sums[i][0], sums[i][1] > 0
                begin = 0.0
            else:
                begin, edge = bars[k][2], bars[k][3]
                above = value >= 0
                if bars[k][6]:
                    begin = broken
            x = left + band * (i + 0.5) - (group / 2 - lane / 2 if lanes > 1 else 0) + (at * (lane + gap) if lanes > 1 else 0)
            what = "" if mode == "fall" and not bars[k][6] else "total"
            label_wide = let.width(self._mark_label(value, mode, what), size, TEXT, 600)
            x = min(max(x, left + label_wide / 2), self.right - label_wide / 2) if not printed else x
            strong = not dim[i]

            def label(progress: float, i=i, x=x, value=value, begin=begin, edge=edge, above=above, what=what, strong=strong) -> str:
                part = stage(progress, i, n, 1.6 if mode == "fall" else 0.6)
                if part <= 0.02:
                    return ""
                y = place(begin + (edge - begin) * part)
                y += -size * 0.45 if above else size * 1.12
                fade = "" if part >= 1 else f' opacity="{min(1.0, part * 1.6):.2f}"'
                return self._text(
                    x,
                    y,
                    self._mark_label(value * part, mode, what, value) if part < 1 else self._mark_label(value, mode, what),
                    size,
                    self.c.ink if strong else self.c.faint,
                    anchor="middle",
                    weight=600 if strong else 400,
                    more=fade,
                )

            self.marks.append(label)
        self.start, self.band, self.foot = left, band, foot

    def _break(self, x: float, y: float, half: float) -> Callable[[float], str]:
        """The cut in a bar that does not start at zero."""
        tilt, thick = self.t * 0.22, max(2.0, 3 * self.scale)
        path = f"M{num(x - half - 1)} {num(y + tilt)}L{num(x + half + 1)} {num(y - tilt)}"
        return lambda progress: f'<path d="{path}" stroke="{self.c.surface}" stroke-width="{num(thick)}" fill="none"/>'

    def _mark_label(self, value: float, mode: str, what: str, like: float | None = None) -> str:
        """The number on a bar. A change in a waterfall carries its sign."""
        words = self._short(value, like)
        return f"+{words}" if mode == "fall" and not what and value > 0 else words

    def _sideways(
        self,
        mode: str,
        xs: list,
        names: list,
        wrapped: list,
        ordered: bool,
        series: list[Series],
        bars: list,
        sums: list,
        dim: list[bool],
        lowest: float,
        highest: float,
        broken: float,
    ) -> None:
        n, lanes = len(xs), len(series) if mode == "group" else 1
        size = self.t * 0.95
        titles = [" ".join(p for p in pair if p) for pair in names]
        if fig.times(xs):
            titles = [fig.long_label(x, xs) for x in xs]
        room, width = self.bottom - self.top, self.right - self.left
        longest = max(let.width(x, self.a, TEXT, 600 if any(dim) else 400) for x in titles)
        row = room / n
        over = longest > width * 0.36 and row >= self.t * (2.5 + 0.8 * (lanes - 1)) and (longest > width * 0.5 or self.w < self.h)
        two = not over and longest > width * 0.36 and row >= self.a * 2.7
        gutter = 0.0 if over else min(longest, width * (0.4 if not two else 0.34)) + self.t * 0.8
        row = min(row, self.t * ((6.0 if over else 4.0) + 1.0 * (lanes - 1)))
        thick = row - (self.a * 1.9 if over else 0)
        group = min(thick * (0.66 if lanes == 1 else 0.8), self.t * (2.5 if over else 2.1) * (1 if lanes == 1 else lanes * 0.6))
        gap = max(1.0, 1.6 * self.scale) if group / lanes > 5 else 0.5
        lane = (group - gap * (lanes - 1)) / lanes

        shown = [b[5] for b in bars] if mode != "stack" else [s[2] for s in sums]
        whats = ["total"] * len(shown)
        if mode == "fall":
            whats = ["total" if b[6] else "" for b in bars]
        net = mode == "stack" and mixed(series)
        printed = (mode == "stack" and adds_up(self.unit) and not net) or (mode != "stack" and lane >= size * 0.8)
        labels = [self._mark_label(v, mode, w) for v, w in zip(shown, whats)]
        plus = max((let.width(x, size, TEXT, 600) for x, v in zip(labels, shown) if v >= 0), default=0) + self.t * 0.5 if printed else 0
        minus = (
            max((let.width(x, size, TEXT, 600) for x, v in zip(labels, shown) if v < 0), default=0) + self.t * 0.5
            if printed and lowest < 0
            else 0
        )
        x1, x2 = self.left + gutter + minus, self.right - plus
        low_end = self.bottom
        if not printed:
            low_end -= self.a * 1.8
            marks = fig.ticks(lowest, highest, max(2, min(6, int((x2 - x1) / (self.t * 5)))))
            texts = fig.tick_labels(marks, self.unit, numbers=self.numbers)
            lowest, highest = marks[0], marks[-1]
            x2 -= let.width(texts[-1], self.a) / 2
            row = min(row, (low_end - self.top) / n)
            group = min(group, row * 0.8)
            lane = (group - gap * (lanes - 1)) / lanes
        place = lambda v: x1 + (v - lowest) / (highest - lowest) * (x2 - x1)  # noqa: E731
        top = self.top
        if not printed:
            for value, words in zip(marks, texts):
                x = place(value)
                if value:
                    self.still.append(self._rule(x, top, x, top + row * n, self.c.grid))
                self._write(x, top + row * n + self.a * 1.5, words, self.a, self.c.faint, anchor="middle")
        middle_of = lambda i: top + row * i + (self.a * 1.75 + group / 2 if over else row / 2)  # noqa: E731
        for i, words in enumerate(titles):
            bold = any(dim) and not dim[i]
            style = {"weight": 600 if bold else 400}
            colour = self.c.ink if bold else self.c.soft
            if over:
                self._write(
                    self.left, top + row * i + self.a * 1.1, let.fit(words, width, self.a, TEXT, style["weight"]), self.a, colour, **style
                )
                continue
            lines = let.even(words, gutter - self.t * 0.8 + 1, self.a, 2 if two else 1, TEXT, style["weight"])
            for r, line in enumerate(lines):
                y = middle_of(i) + self.a * (0.35 + (r - (len(lines) - 1) / 2) * 1.15)
                self._write(self.left, y, line, self.a, colour, **style)

        last = {b[0]: k for k, b in enumerate(bars) if mode == "stack" and b[5] >= 0}
        under = {b[0]: k for k, b in enumerate(bars) if mode == "stack" and b[5] < 0}
        for k, (i, at, start, end, colour, value, ground) in enumerate(bars):
            y1 = middle_of(i) - group / 2 + at * (lane + gap)
            tip = ("right" if value >= 0 else "left") if mode != "stack" or k in (last.get(i), under.get(i)) else ""
            if ground:
                start = broken
            fade = ' opacity="0.35"' if dim[i] and (mode == "stack" or lanes > 1) else ""
            shift = gap if mode == "stack" and start != 0 else 0

            def bar(progress: float, i=i, y1=y1, start=start, end=end, colour=colour, tip=tip, fade=fade, shift=shift) -> str:
                part = stage(progress, i, n, 1.6 if mode == "fall" else 0.6)
                if part <= 0:
                    return ""
                if mode == "stack":
                    a, b = place(start * part), place(end * part)
                    a += shift if b > a else -shift
                    if (b - a) * (place(end) - place(start)) <= 0:
                        return ""
                else:
                    a, b = place(start), place(start + (end - start) * part)
                if abs(b - a) < 1 and end != start:
                    b = a + (1 if b >= a else -1)
                return self._block(a, y1, b, y1 + lane, colour, tip, fade)

            self.marks.append(bar)
            if mode == "stack" and lane > self.a * 1.15:
                inside, slot = self._short(value), self.c.series.index(colour) if colour in self.c.series else -1
                if slot >= 0 and let.width(inside, self.a) < abs(place(end) - place(start)) - self.t * 0.8:
                    x, ink = (place(start) + place(end)) / 2, self.c.on_series[slot]
                    self.marks.append(
                        self._late(
                            i,
                            n,
                            lambda f, x=x, y=y1 + lane / 2 + self.a * 0.35, w=inside, ink=ink: self._text(
                                x, y, w, self.a, ink, anchor="middle", more=f
                            ),
                            after=0.93,
                        )
                    )
        for i, item in enumerate(sums if net else ()):
            x, y = place(item[2]), middle_of(i)
            marks_ = "".join(
                self._rule(x, y - group * 0.72, x, y + group * 0.72, colour, thick_ * self.scale)
                for colour, thick_ in ((self.c.surface, 5), (self.c.ink, 2.6))
            )
            self.marks.append(self._late(i, n, lambda f, mark=marks_: f"<g{f}>{mark}</g>"))
        if broken:
            self.marks.extend(self._cut(place(broken) + self.t * 0.9, middle_of(b[0]), group / 2) for b in bars if b[6])
        else:
            zero, reach = place(0.0), group / 2 + self.t * 0.25
            for i in range(n) if over else ():
                self.still.append(self._rule(zero, middle_of(i) - reach, zero, middle_of(i) + reach, self.c.axis))
            if not over:
                self.still.append(self._rule(zero, top + row * 0.08, zero, top + row * n - row * 0.08, self.c.axis))
        if printed:
            for k, value in enumerate(shown):
                if mode == "stack":
                    i, at, begin = k, 0, 0.0
                    edge = sums[i][1] if value >= 0 else sums[i][0]
                else:
                    i, at, begin, edge = bars[k][0], bars[k][1], bars[k][2], bars[k][3]
                    if bars[k][6]:
                        begin = broken
                y = middle_of(i) - group / 2 + at * (lane + gap) + lane / 2 + size * 0.35
                strong = not dim[i]

                def label(progress: float, i=i, y=y, value=value, begin=begin, edge=edge, what=whats[k], strong=strong) -> str:
                    part = stage(progress, i, n, 1.6 if mode == "fall" else 0.6)
                    if part <= 0.02:
                        return ""
                    x = place(begin + (edge - begin) * part) + self.t * (0.4 if value >= 0 else -0.4)
                    fade = "" if part >= 1 else f' opacity="{min(1.0, part * 1.6):.2f}"'
                    return self._text(
                        x,
                        y,
                        self._mark_label(value * part, mode, what, value) if part < 1 else self._mark_label(value, mode, what),
                        size,
                        self.c.ink if strong else self.c.faint,
                        anchor="start" if value >= 0 else "end",
                        weight=600 if strong else 400,
                        more=fade,
                    )

                self.marks.append(label)
        self.start, self.band, self.foot = top, row, top + row * n

    def _cut(self, x: float, y: float, half: float) -> Callable[[float], str]:
        tilt, thick = self.t * 0.22, max(2.0, 3 * self.scale)
        path = f"M{num(x + tilt)} {num(y - half - 1)}L{num(x - tilt)} {num(y + half + 1)}"
        return lambda progress: f'<path d="{path}" stroke="{self.c.surface}" stroke-width="{num(thick)}" fill="none"/>'
