"""Lines, areas and points: values along a scale."""

from __future__ import annotations

from collections.abc import Callable

from querion.outputs import figures as fig
from querion.outputs import lettering as let
from querion.outputs.canvas import TEXT, Canvas
from querion.outputs.shape import Hit, ease, fold, num, stage, trim


class Trends(Canvas):
    """Lines, areas and scatter charts."""

    def _lines(self, filled: bool) -> None:
        data = self.chart
        series, left_over = fold(data.series, 7 if not filled else 6)
        colours = self._colours(series)
        if left_over:
            self._aside(f"The {len(series)} largest of {len(data.series)} series are named. The others are grey.")
        self._x_title()
        moments = fig.times(data.x)
        numeric = [fig.clean(x) for x in data.x] if fig.in_order(data.x) and not any(isinstance(x, str) for x in data.x) else []
        spots = (
            [m.timestamp() if m.tzinfo else (m.toordinal() * 86400 + m.hour * 3600 + m.minute * 60 + m.second) for m in moments]
            if moments
            else numeric
        )
        if spots and len(set(spots)) == len(spots):
            order = sorted(range(len(spots)), key=lambda i: spots[i])
            xs = [data.x[i] for i in order]
            spots = [float(spots[i]) for i in order]
            values = [[s.values[i] for i in order] for s in series]
            rest = [[s.values[i] for i in order] for s in left_over]
        else:
            xs, spots = list(data.x), [float(i) for i in range(len(data.x))]
            values, rest = [s.values for s in series], [s.values for s in left_over]
        known = [v for row in [*values, *rest] for v in row if v is not None]
        low, high = min(known), max(known)
        if low > 0 and (filled or low < high * 0.8):
            low = 0.0
        if high < 0 and (filled or high > low * 0.8):
            high = 0.0
        if low == high:
            low, high = (0.0, high * 1.25) if high > 0 else (low * 1.25, 0.0) if low < 0 else (0.0, 1.0)

        many = len(series) > 1 or bool(left_over)
        names = [s.name or f"Series {i + 1}" for i, s in enumerate(series)]
        size, small = self.t * 0.95, self.a
        ends = [next((i for i in range(len(row) - 1, -1, -1) if row[i] is not None), 0) for row in values]
        tips = [self._short(row[e]) for row, e in zip(values, ends)]
        gutter = max(let.width(n_, small) for n_ in names) + self.t * 0.9
        gutter = max(gutter, max(let.width(x, size, TEXT, 600) for x in tips) + self.t * 0.9)

        def frame(named: bool, top: float) -> tuple[list[float], list[str], float, float, Callable[[float], float]]:
            foot = self.bottom - self.a * 1.75 - (self.a * 1.22 if any(s for _, s in fig.x_labels(xs)) else 0)
            marks = fig.ticks(low, high, max(2, min(6, int((foot - top) / (self.t * 3)))))
            labels = fig.tick_labels(marks, self.unit, numbers=self.numbers)
            marks, bottom, most = trim(marks, low, high)
            head = top + size * (0.9 if many else 1.7)  # the highest point carries its number
            return marks, labels, head, foot, lambda v: foot - (v - bottom) / (most - bottom) * (foot - head)

        caption = data.y_title or self.unit_word
        ahead = self.a + self.t * 0.75 if caption else 0
        named = False
        if many and gutter < (self.right - self.left) * 0.26 and not any(e < len(xs) - 1 for e in ends):
            *_, place = frame(True, self.top + ahead)
            heights = sorted(place(row[e]) for row, e in zip(values, ends) if row[e] is not None)
            named = len(series) <= 6 and all(b - a >= small * 2.35 for a, b in zip(heights, heights[1:]))
        if many and not named:
            self._legend(
                [(c, name, "line") for c, name in zip(colours, names)]
                + ([(self.c.rest, f"{len(left_over)} others", "line")] if left_over else [])
            )
        self._caption(caption)
        marks, labels, head, foot, place = frame(named, self.top)
        left = self.left + max(let.width(x, self.a) for x in labels) + self.t * 0.7
        dot = max(4.0, 4.6 * self.scale)
        right = self.right - (gutter if named else dot + 1)
        for value, label in zip(marks, labels):
            y = place(value)
            self.still.append(self._rule(left, y, self.right if not named else right, y, self.c.axis if value == 0 else self.c.grid))
            self._write(left - self.t * 0.7, y + self.a * 0.35, label, self.a, self.c.faint, anchor="end")
        inset = min(self.t * 1.2, (right - left) / max(2, len(xs)) / 2)
        span = (spots[-1] - spots[0]) or 1.0
        across = [left + inset + (s - spots[0]) / span * (right - left - inset * (1 if named or not self.framed else 1.6)) for s in spots]
        if len(xs) == 1:
            across = [(left + right) / 2]
        dim = [bool(data.highlight) and not self._pointed(x) for x in xs]
        labels_x = fig.x_labels(xs)
        self._x_words(xs, labels_x, [], True, dim if not all(dim) else [False] * len(xs), across, foot, 0)

        thick = max(2.0, 2.6 * self.scale)
        zero = place(min(max(0.0, marks[0]), max(high, marks[-1])))

        def path(row: list[float | None], until: float) -> tuple[list[list[tuple[float, float]]], tuple[float, float, float] | None]:
            """The line up to `until`, in pieces where there are gaps, and where its end is now."""
            pieces: list[list[tuple[float, float]]] = []
            now: list[tuple[float, float]] = []
            tip = None
            for i, value in enumerate(row):
                if value is None:
                    if now:
                        pieces.append(now)
                    now = []
                    continue
                if across[i] <= until + 0.01:
                    now.append((across[i], place(value)))
                    tip = (across[i], place(value), value)
                    continue
                if now and row[i - 1] is not None:
                    share = (until - across[i - 1]) / (across[i] - across[i - 1])
                    if share > 0:
                        level = row[i - 1] + (value - row[i - 1]) * share
                        now.append((until, place(level)))
                        tip = (until, place(level), level)
                break
            if now:
                pieces.append(now)
            return pieces, tip

        def draw(progress: float, row: list, colour: str, back: bool) -> str:
            until = across[0] + (across[-1] - across[0]) * (
                1 if progress >= 1 else ease(progress) if len(xs) < 3 else 1 - (1 - progress) ** 1.7
            )
            if progress <= 0:
                return ""
            pieces, _ = path(row, until)
            out = []
            for piece in pieces:
                line = "M" + "L".join(f"{num(x)} {num(y)}" for x, y in piece)
                if len(piece) == 1:
                    out.append(self._dot(*piece[0], dot * (0.6 if back else 0.8), colour))
                    continue
                if filled and not back:
                    out.append(
                        f'<path d="{line}L{num(piece[-1][0])} {num(zero)}L{num(piece[0][0])} {num(zero)}Z" fill="{colour}" '
                        f'fill-opacity="{0.16 if not many else 0.1}"/>'
                    )
                out.append(
                    f'<path d="{line}" fill="none" stroke="{colour}" stroke-width="{num(thick * (0.6 if back else 1))}" '
                    'stroke-linejoin="round" stroke-linecap="round"/>'
                )
            return "".join(out)

        for row in rest:
            self.marks.append(lambda progress, row=row: draw(progress, row, self.c.rest, True))
        for row, colour in zip(values, colours):
            self.marks.append(lambda progress, row=row, colour=colour: draw(progress, row, colour, False))

        pointed = [i for i, d in enumerate(dim) if not d] if data.highlight and not all(dim) else []

        def finish(progress: float) -> str:
            until = across[0] + (across[-1] - across[0]) * (
                1 if progress >= 1 else ease(progress) if len(xs) < 3 else 1 - (1 - progress) ** 1.7
            )
            if progress <= 0:
                return ""
            out: list[str] = []
            taken: list[tuple[float, float, float, float]] = []

            def tag(x: float, y: float, words: str, strong: bool = True, below: bool = False) -> None:
                half = let.width(words, size, TEXT, 600) / 2
                x = min(max(x, left + half), self.right - half)
                y = y + size * 1.55 if below or y - size * 1.7 < self.top - self.t * 0.8 else y - size * 0.85
                box = (x - half, y - size, x + half, y + size * 0.3)
                if any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in taken):
                    return
                taken.append(box)
                out.append(self._text(x, y, words, size, self.c.ink, anchor="middle", weight=600))

            for row, colour, name, end in zip(values, colours, names, ends):
                _, tip = path(row, until)
                if tip is None:
                    continue
                x, y, level = tip
                done = progress >= 1 or until >= across[end] - 0.5
                out.append(self._dot(x, y, dot, colour))
                if named and done:
                    out.append(self._text(x + self.t * 0.75, y - small * 0.1, name, small, self.c.soft))
                    out.append(self._text(x + self.t * 0.75, y + size * 1.0, self._short(row[end]), size, self.c.ink, weight=600))
                elif not many:
                    falling = done and end > 0 and row[end - 1] is not None and row[end - 1] > (row[end] or 0)
                    tag(x, y, self._short(row[end] if done else level, row[end]), below=falling and y < foot - size * 2.4)
            if not many:
                row = values[0]
                points = pointed or ([max((i for i, v in enumerate(row) if v is not None), key=lambda i: row[i])] if len(known) > 2 else [])
                for i in points:
                    if row[i] is not None and across[i] <= until + 0.01 and i != ends[0]:
                        out.append(self._dot(across[i], place(row[i]), dot * (1 if pointed else 0.8), colours[0]))
                        tag(across[i], place(row[i]), self._short(row[i]))
            else:
                for i in pointed:
                    for row, colour in zip(values, colours):
                        if row[i] is not None and across[i] <= until + 0.01:
                            out.append(self._dot(across[i], place(row[i]), dot, colour))
            return "".join(out)

        self.marks.append(finish)
        self.guide = True
        self.start, self.foot = left, foot
        for i, x in enumerate(xs):
            a = (across[i - 1] + across[i]) / 2 if i else left
            b = (across[i] + across[i + 1]) / 2 if i < len(xs) - 1 else right
            rows = [
                (c, name if many else (s.name or ""), self._full(row[i]) or "No value")
                for c, name, s, row in zip(colours, names, series, values)
            ]
            self.hits.append(
                Hit(
                    fig.long_label(x, xs),
                    rows,
                    (a, head, b - a, foot - head),
                    [(across[i], place(row[i]), c) for row, c in zip(values, colours) if row[i] is not None],
                )
            )

    # -- points

    def _scatter(self) -> None:
        data = self.chart
        series, left_over = fold(data.series, 6)
        colours = self._colours(series)
        shapes = [0 if len(series) <= 3 else k % 4 for k in range(len(series))]
        moments = fig.times(data.x)
        spots = [float(m.toordinal()) for m in moments] if moments else [fig.clean(x) or 0.0 for x in data.x]
        if left_over:
            self._aside(f"The {len(series)} largest of {len(data.series)} groups are named. The others are grey.")
        self._x_title()
        if len(series) > 1:
            self._legend(
                [(c, s.name or f"Group {i + 1}", str(shape)) for i, (c, s, shape) in enumerate(zip(colours, series, shapes))]
                + ([(self.c.rest, f"{len(left_over)} others", "0")] if left_over else [])
            )
        self._caption(data.y_title or self.unit_word)
        known = [v for s in data.series for v in s.values if v is not None]
        low, high = min(known), max(known)
        low = 0.0 if 0 < low < high * 0.5 or low == high > 0 else low
        foot = self.bottom - self.a * 1.75
        head = self.top + self.t * 0.4
        marks = fig.ticks(low, high, max(2, min(6, int((foot - head) / (self.t * 3)))))
        labels = fig.tick_labels(marks, self.unit, numbers=self.numbers)
        left = self.left + max(let.width(x, self.a) for x in labels) + self.t * 0.7
        place = lambda v: foot - (v - marks[0]) / ((marks[-1] - marks[0]) or 1) * (foot - head)  # noqa: E731
        for value, label in zip(marks, labels):
            y = place(value)
            self.still.append(self._rule(left, y, self.right, y, self.c.axis if value == marks[0] else self.c.grid))
            self._write(left - self.t * 0.7, y + self.a * 0.35, label, self.a, self.c.faint, anchor="end")
        r = max(3.4, 5.2 * self.scale * (0.8 if len(data.x) > 60 else 1))
        near, far = min(spots), max(spots)
        if moments:
            across = lambda v: left + r * 2 + (v - near) / ((far - near) or 1) * (self.right - left - r * 4)  # noqa: E731
            order = sorted(range(len(spots)), key=lambda i: spots[i])
            self._x_words(
                [data.x[i] for i in order],
                fig.x_labels([data.x[i] for i in order]),
                [],
                True,
                [False] * len(spots),
                [across(spots[i]) for i in order],
                foot,
                0,
            )
        else:
            near = 0.0 if 0 < near < far * 0.35 else near
            ends = fig.ticks(near, far, max(2, min(8, int((self.right - left) / (self.t * 5)))))
            across = lambda v: left + (v - ends[0]) / ((ends[-1] - ends[0]) or 1) * (self.right - left - self.t)  # noqa: E731
            for value, label in zip(ends, fig.tick_labels(ends, "", numbers=self.numbers)):
                self._write(across(value), foot + self.a * 1.35, label, self.a, self.c.faint, anchor="middle")
        pointed = [self._pointed(x) for x in data.x]
        some, n = any(pointed), len(data.x)

        def points(progress: float) -> str:
            back, front = [], []
            for one, colour, shape in [*((s, self.c.rest, 0) for s in left_over), *zip(series, colours, shapes)]:
                for i, value in enumerate(one.values):
                    part = stage(progress, i, n)
                    if value is None or part <= 0:
                        continue
                    quiet = some and not pointed[i]
                    size = r * (0.4 + 0.6 * part) * (1.25 if some and pointed[i] else 1)
                    fade = 0.9 * part * (0.5 if quiet else 1)
                    mark = self._dot(
                        across(spots[i]),
                        place(value),
                        size,
                        colour if not (quiet and len(series) == 1) else self.c.other,
                        shape,
                        more=f' fill-opacity="{fade:.2f}"' if fade < 1 else "",
                    )
                    (front if pointed[i] else back).append(mark)
                    if some and pointed[i] and part >= 1:
                        words = self._short(value)
                        half = let.width(words, self.t * 0.95, TEXT, 600) / 2
                        front.append(
                            self._text(
                                min(max(across(spots[i]), left + half), self.right - half),
                                place(value) - r * 2.1,
                                words,
                                self.t * 0.95,
                                self.c.ink,
                                anchor="middle",
                                weight=600,
                            )
                        )
            return "".join([*back, *front])

        self.marks.append(points)
        name = " ".join(data.x_title.split()) or "x"
        for one, colour in zip(series, colours):
            for i, value in enumerate(one.values):
                if value is not None:
                    x, y = across(spots[i]), place(value)
                    self.hits.append(
                        Hit(
                            one.name or data.title,
                            [("", name, fig.long_label(data.x[i], data.x)), (colour, data.y_title or "Value", self._full(value))],
                            (x - 12, y - 12, 24, 24),
                            [(x, y, colour)],
                        )
                    )
        self.start, self.foot = left, foot
