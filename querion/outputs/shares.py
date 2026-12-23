"""Parts of a whole, grids of values and single figures."""

from __future__ import annotations

import math

from querion.outputs import figures as fig
from querion.outputs import lettering as let
from querion.outputs import look
from querion.outputs.canvas import HEAD, TEXT, Canvas
from querion.outputs.shape import Hit, ease, fold, is_other, num, stage
from querion.types import Series


class Shares(Canvas):
    """Rings, heat maps and big numbers."""

    def _pie(self) -> None:
        data = self.chart
        parts = [(fig.long_label(x, data.x), v, x) for x, v in zip(data.x, data.series[0].values) if v]
        if not fig.in_order(data.x):
            parts.sort(key=lambda p: (not is_other(p[0]), p[1]), reverse=True)
        whole = math.fsum(p[1] for p in parts)
        if len(parts) > 6:
            ranked = sorted((p for p in parts if not is_other(p[0])), key=lambda p: p[1], reverse=True)
            keep = {id(p) for p in ranked[:5]}
            left = [p for p in parts if id(p) not in keep]
            parts = [p for p in parts if id(p) in keep] + [("Other", math.fsum(p[1] for p in left), None)]
            self._aside(f"Other is {len(left)} smaller parts together.")
        colours = self._colours([Series(p[0], []) for p in parts]) if len(parts) > 1 else [self.c.one]
        percent = self.unit.strip() == "%"
        shares = [f"{fig.short(p[1] / whole * 100, '%')}" for p in parts]
        amounts = [self._short(p[1]) for p in parts]
        self.top += self.t * 0.4
        room, width = self.bottom - self.top, self.right - self.left
        size, row = self.t, self.t * 2.05
        tall = width < room * 1.25
        if tall:
            across = min(width * 0.78, room - row * len(parts) - self.t * 1.5)
            cx, cy = self.left + width / 2, self.top + across / 2
            list_x, list_w, list_y = self.left, width, self.top + across + self.t * 1.5
        else:
            across = min(room, width * 0.44)
            cx, cy = self.left + across / 2, self.top + room / 2
            gap = self.t * 3
            list_w = min(self.right - (self.left + across + gap), self.t * 26)
            list_x, list_y = self.left + across + gap, self.top + (room - row * len(parts)) / 2
        outer = max(self.t * 2, across / 2)
        inner = outer * 0.64
        dim = [bool(data.highlight) and not (p[2] is not None and self._pointed(p[2])) for p in parts]
        if all(dim):
            dim = [False] * len(parts)
        faded = [' opacity="0.35"' if d else "" for d in dim]
        turns, start = [], 0.0
        for part in parts:
            turns.append((start, start + part[1] / whole))
            start += part[1] / whole
        gap_angle = max(1.5, 2 * self.scale) / ((outer + inner) / 2) / math.tau if len(parts) > 1 else 0

        def ring(progress: float) -> str:
            swept, out = ease(progress), []
            for i, ((a, b), colour) in enumerate(zip(turns, colours)):
                a2, b2 = a + min(gap_angle / 2, (b - a) * 0.25), min(b, swept) - min(gap_angle / 2, (b - a) * 0.25)
                if b2 <= a2:
                    continue
                more = f'{faded[i]} data-i="{i}"'
                if b2 - a2 > 0.9999:
                    out.append(
                        f'<circle cx="{num(cx)}" cy="{num(cy)}" r="{num((outer + inner) / 2)}" fill="none" stroke="{colour}" '
                        f'stroke-width="{num(outer - inner)}"{more}/>'
                    )
                    continue
                at = lambda turn, r: f"{num(cx + r * math.sin(turn * math.tau))} {num(cy - r * math.cos(turn * math.tau))}"  # noqa: E731
                big = 1 if b2 - a2 > 0.5 else 0
                out.append(
                    f'<path d="M{at(a2, outer)}A{num(outer)} {num(outer)} 0 {big} 1 {at(b2, outer)}L{at(b2, inner)}'
                    f'A{num(inner)} {num(inner)} 0 {big} 0 {at(a2, inner)}Z" fill="{colour}"{more}/>'
                )
            if not percent:
                words = self._short(whole * swept if swept < 1 else whole, whole)
                big_size = min(outer * 0.46, inner * 1.55 / max(0.1, let.width(self._short(whole), 1, HEAD, 600)))
                out.append(self._text(cx, cy + big_size * 0.26, words, big_size, self.c.ink, anchor="middle", weight=600, family=HEAD))
                out.append(
                    self._text(cx, cy + big_size * 0.26 + self.a * 1.6, self.unit_word or "in total", self.a, self.c.faint, anchor="middle")
                )
            return "".join(out)

        self.marks.append(ring)
        amount_w = 0 if percent else max(let.width(x, size) for x in amounts) + self.t * 1.2
        share_w = max(let.width(x, size, TEXT, 600) for x in shares)
        for i, ((name, value, _x), colour) in enumerate(zip(parts, colours)):
            y = list_y + row * i + row / 2
            bold = any(dim) and not dim[i]
            if i:
                self.still.append(self._rule(list_x, y - row / 2, list_x + list_w, y - row / 2, self.c.grid))
            key = self.t * 0.75
            self.still.append(
                f'<rect x="{num(list_x)}" y="{num(y - key / 2)}" width="{num(key)}" height="{num(key)}" rx="{num(key * 0.22)}" '
                f'fill="{colour}"{faded[i]}/>'
            )
            self._write(
                list_x + key * 1.8,
                y + size * 0.35,
                let.fit(name, list_w - key * 1.8 - share_w - amount_w - self.t, size, TEXT, 600 if bold else 400),
                size,
                self.c.ink if bold else self.c.soft,
                weight=600 if bold else 400,
            )

            def figures(progress: float, i=i, y=y, value=value) -> str:
                part = stage(progress, i, len(parts))
                now = part if part < 1 else 1
                share = value / whole * 100
                out = self._text(
                    list_x + list_w - amount_w,
                    y + size * 0.35,
                    shares[i] if part >= 1 else fig.short(share * now, "%", like=share),
                    size,
                    self.c.ink,
                    anchor="end",
                    weight=600,
                )
                if not percent:
                    out += self._text(
                        list_x + list_w,
                        y + size * 0.35,
                        self._short(value * now, value if part < 1 else None),
                        size,
                        self.c.faint,
                        anchor="end",
                    )
                return out if part > 0 else ""

            self.marks.append(figures)
            middle = (turns[i][0] + turns[i][1]) / 2 * math.tau
            r = (outer + inner) / 2
            rows = [(colour, "", self._full(value))] + ([] if percent else [("", "Share", shares[i])])
            self.hits.append(
                Hit(name, rows, (list_x, y - row / 2, list_w, row), [(cx + r * math.sin(middle), cy - r * math.cos(middle), colour)])
            )

    # -- a grid of values

    def _heat(self) -> None:
        data = self.chart
        rows, xs = list(data.series), list(data.x)
        room = self.bottom - self.top - self.a * 3.2
        most = max(1, int(room / (self.t * 1.35)))
        if len(rows) > most:
            kept, left = fold(rows, max(1, int((room - self.t * 1.7) / (self.t * 1.35))))
            self._aside(f"The {len(kept)} largest of {len(rows)} rows are shown.")
            rows = kept
        self._x_title()
        known = [v for s in rows for v in s.values if v is not None]
        low, high = min(known), max(known)
        both = low < 0 < high
        far = max(abs(low), abs(high)) or 1
        names = [s.name or f"Row {i + 1}" for i, s in enumerate(rows)]
        width = self.right - self.left
        gutter = min(max(let.width(x, self.a) for x in names), width * 0.3) + self.t * 0.8
        cell = (width - gutter) / len(xs)
        size = self.a
        labels = [[self._short(v) for v in s.values] for s in rows]
        printed = max(let.width(x, size) for row in labels for x in row) <= cell - self.t * 0.5

        def shade(value: float) -> tuple[str, str]:
            """The colour of a cell in nine steps, and the ink that reads on it."""
            if both:
                step = round(abs(value) / far * 4) / 4
                pole = self.c.up if value >= 0 else self.c.down
                on = self.c.ink if step < 0.75 else self.c.on_pole
                return look.mix(self.c.middle, pole, step), on
            step = round((value - low) / ((high - low) or 1) * 8) / 8
            colour = (
                look.mix(self.c.heat[0], self.c.heat[1], step * 2)
                if step <= 0.5
                else look.mix(self.c.heat[1], self.c.heat[2], step * 2 - 1)
            )
            return colour, self.c.on_heat[0 if step <= 0.45 else 1 if step < 0.7 else 2]

        if not printed:  # then the colours need a key
            y, wide = self.top, self.t * 1.5
            first, last = self._short(low), self._short(high)
            x = self.left
            self._write(x, y + self.a * 0.9, first, self.a, self.c.faint)
            x += let.width(first, self.a) + self.t * 0.5
            for k in range(9):
                value = low + (high - low) * k / 8
                self.still.append(
                    f'<rect x="{num(x + k * wide)}" y="{num(y + self.a * 0.08)}" width="{num(wide + 0.5)}" height="{num(self.a * 0.85)}" '
                    f'fill="{shade(value)[0]}"/>'
                )
            self._write(x + 9 * wide + self.t * 0.5, y + self.a * 0.9, last, self.a, self.c.faint)
            self.top += self.a * 2.4
        self._caption(data.y_title or (self.unit_word if printed else ""))
        left = self.left + gutter
        heads = fig.x_labels(xs)
        ordered = fig.in_order(xs)
        wrapped = [] if ordered else [let.even(m, cell * 0.94, self.a, 2) for m, _ in heads]
        deep = self.a * (1.75 + (1.22 if any(s for _, s in heads) or any(len(w) > 1 for w in wrapped) else 0))
        tall = min((self.bottom - deep - self.top) / len(rows), self.t * 5.5)
        foot = self.top + tall * len(rows)
        gap = max(1.0, 1.6 * self.scale) if min(cell, tall) > 8 else 0.4
        dim = [bool(data.highlight) and not self._pointed(x) for x in xs]
        self._x_words(
            xs,
            heads,
            wrapped,
            ordered,
            dim if not all(dim) else [False] * len(xs),
            [left + cell * (i + 0.5) for i in range(len(xs))],
            foot,
            cell,
        )
        shape = f' rx="{num(min(4 * self.scale, tall / 5, cell / 5))}"'
        for r, (one, name) in enumerate(zip(rows, names)):
            y = self.top + tall * r
            self._write(self.left, y + tall / 2 + self.a * 0.35, let.fit(name, gutter - self.t * 0.8, self.a), self.a, self.c.soft)
            for i, value in enumerate(one.values):
                x = left + cell * i
                box = f'x="{num(x + gap / 2)}" y="{num(y + gap / 2)}" width="{num(cell - gap)}" height="{num(tall - gap)}"{shape}'
                self.hits.append(
                    Hit(
                        f"{name}, {fig.long_label(xs[i], xs)}",
                        [(shade(value)[0] if value is not None else "", "", self._full(value) or "No value")],
                        (x, y, cell, tall),
                    )
                )
                if value is None:
                    self.still.append(f'<rect {box} fill="none" stroke="{self.c.grid}" stroke-width="{num(self.hair)}"/>')
                    continue
                colour, ink = shade(value)

                def draw(progress: float, order=i + r, box=box, colour=colour, ink=ink, x=x, y=y, words=labels[r][i]) -> str:
                    part = stage(progress, order, len(xs) + len(rows), 1.0)
                    if part <= 0:
                        return ""
                    fade = "" if part >= 1 else f' opacity="{part:.2f}"'
                    out = f'<rect {box} fill="{colour}"{fade}/>'
                    if printed:
                        out += self._text(x + cell / 2, y + tall / 2 + size * 0.35, words, size, ink, anchor="middle", more=fade)
                    return out

                self.marks.append(draw)
        self.start, self.foot = left, foot

    # -- one figure

    def _number(self) -> None:
        data = self.chart
        values = data.series[0].values
        first = next((i for i, v in enumerate(values) if v is not None), None)
        if first is None:
            return
        value = values[first]
        width, room = self.right - self.left, self.bottom - self.top
        others = (
            [(fig.long_label(x), v) for x, v in list(zip(data.x, values))[first + 1 :] if v is not None and x not in ("", None)][:3]
            if data.kind == "number"
            else []
        )
        note = data.note
        if data.kind != "number":
            name = data.series[0].name
            note = ", ".join(p for p in ("" if name.lower() in data.title.lower() else name, fig.long_label(data.x[0]), data.note) if p)
        lines = let.wrap(note, width, self.t * 1.25, 2) if note and self.framed else []
        below = self.t * 1.25 * 1.4 * len(lines) + (self.t * 3.6 if others else 0) + self.t * 1.6
        before, after, word_ = fig.split_unit(self.unit)
        most = min((room - below) / 0.8, self.h * 0.42)
        words = fig.full(value, self.unit, numbers=self.numbers)
        small = 0.34
        need = lambda text: let.width(text, 1, HEAD, 600) + (small * (let.width(word_, 1, HEAD, 600) + 0.6) if word_ else 0)  # noqa: E731
        whole = need(words) * most <= width or need(words) * most * 0.62 <= width
        if not whole:
            words = fig.short(value, self.unit, numbers=self.numbers, long=True)
            if need(words) * most * 0.62 > width:
                words = fig.short(value, self.unit, numbers=self.numbers)
        size = max(self.t * 1.6, min(most, width / need(words)))
        block = size * 0.76 + below
        y = self.top + max(0.0, (room - block) * 0.46) + size * 0.74

        def figure(progress: float, y: float = y) -> str:
            part = ease(progress)
            if part >= 1:
                text = words
            elif whole:
                now = value * part
                text = fig.full(round(now) if float(value).is_integer() else round(now, 2) or 0.0, self.unit, numbers=self.numbers)
            else:
                text = fig.short(
                    value * part,
                    self.unit,
                    numbers=self.numbers,
                    like=value,
                    long=words == fig.short(value, self.unit, numbers=self.numbers, long=True),
                )
            out = self._text(self.left, y, text, size, self.c.ink, weight=600, family=HEAD)
            if word_:
                x = self.left + let.width(words, size, HEAD, 600) + size * small * 0.35
                out += self._text(x, y, word_, size * small, self.c.soft, weight=600, family=HEAD)
            return out

        self.marks.append(figure)
        y += self.t * 0.35 + size * 0.14
        for line in lines:
            y += self.t * 1.25 * 1.4
            self._write(self.left, y, line, self.t * 1.25, self.c.soft)
        if others:
            y += self.t * 1.4
            self.still.append(self._rule(self.left, y, self.right, y, self.c.grid))
            wide = width / len(others)
            for i, (name, extra) in enumerate(others):
                self._write(self.left + wide * i, y + self.t * 1.45, let.fit(name, wide - self.t, self.a), self.a, self.c.faint)
                words_ = self._full(extra)
                self.marks.append(
                    self._late(
                        i,
                        len(others),
                        lambda f, x=self.left + wide * i, y=y + self.t * 2.8, w=words_: self._text(
                            x, y, w, self.t * 1.1, self.c.ink, weight=600, more=f
                        ),
                    )
                )
