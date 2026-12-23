"""Querion's own drawing of a chart, as SVG.

One drawing serves chat pictures, the dashboard, slides and live video, so a chart looks
the same wherever it is seen. `svg()` lays a chart out once and keeps the layout; a frame
of video only moves the marks. `progress` runs from 0 to 1: bars grow, lines run to the
right, slices sweep round and numbers count up. At 1 it is the finished chart.

How the kinds read their data, where types.Chart leaves room:
- waterfall: the first value is where it starts, the next ones are changes. If the last
  value equals the sum so far it is drawn as the total; otherwise a total is added.
- number: the first value is the big figure. Further values of the first series, with
  their x as the name, stand smaller below it (for example "Last week").
- column and stacked turn sideways when long names would not fit below the bars.
- one point of one series is drawn as a number, because a single bar says less.
"""

from __future__ import annotations

import io
from collections import OrderedDict
from dataclasses import replace
from functools import lru_cache

import resvg_py

from querion.outputs import figures as fig
from querion.outputs import lettering as let
from querion.outputs import look
from querion.outputs.bars import Bars
from querion.outputs.shape import alt, tidy
from querion.outputs.shares import Shares
from querion.outputs.trends import Trends
from querion.types import Chart

proof = "Our tests draw every kind, light and dark, and check that the words fit and don't touch"

__all__ = ["alt", "plan", "png", "rgba", "svg", "tidy"]
TEXT = let.TEXT


def svg(chart: Chart, width: int, height: int, *, theme: str = "light", progress: float = 1.0, numbers: str = "") -> str:
    """The whole picture: title, note, legend, axes and marks. `numbers` is western or indian."""
    drawing = plan(chart, width, height, theme=theme, numbers=numbers)
    return drawing.svg(progress)


def png(svg: str, *, scale: float = 1.0) -> bytes:
    """The picture as PNG. Our fonts come with the package, so it looks the same on any server."""
    return bytes(
        resvg_py.svg_to_bytes(
            svg_string=svg,
            zoom=scale if scale != 1.0 else None,
            font_files=let.FILES,
            skip_system_fonts=let.ours(svg),
            font_family=TEXT,
            sans_serif_family=TEXT,
            monospace_family=TEXT,
            serif_family=TEXT,
        )
    )


@lru_cache(maxsize=4)
def rgba(svg: str, width: int, height: int) -> bytes:
    """One frame of live video: width x height x 4 bytes. A chart that stands still costs nothing."""
    from PIL import Image

    data = bytes(
        resvg_py.svg_to_bytes(
            svg_string=svg,
            width=width,
            height=height,
            font_files=let.FILES,
            skip_system_fonts=let.ours(svg),
            font_family=TEXT,
            sans_serif_family=TEXT,
            monospace_family=TEXT,
            serif_family=TEXT,
        )
    )
    with Image.open(io.BytesIO(data)) as picture:
        frame = picture.convert("RGBA")
    if frame.size != (width, height):  # another shape than was asked for: centre it, never stretch it
        room = Image.new("RGBA", (width, height), frame.getpixel((0, 0)))
        room.paste(frame, ((width - frame.width) // 2, (height - frame.height) // 2))
        frame = room
    return frame.tobytes()


_kept: OrderedDict[tuple, Drawing] = OrderedDict()


def plan(chart: Chart, width: int, height: int, *, theme: str | look.Theme = "light", numbers: str = "", framed: bool = True) -> Drawing:
    """The layout of a chart, kept so that the next frame costs only the marks."""
    colours = look.theme(theme) if isinstance(theme, str) else theme
    key = (repr(chart), int(width), int(height), colours.name, fig.grouping(numbers), framed)
    drawing = _kept.get(key)
    if drawing is None:
        drawing = _kept[key] = Drawing(chart, int(width), int(height), colours, fig.grouping(numbers), framed)
        while len(_kept) > 48:
            _kept.popitem(last=False)
    else:
        _kept.move_to_end(key)
    return drawing


class Drawing(Bars, Trends, Shares):
    """One chart at one size. It picks the drawing that suits the data."""

    def _draw(self) -> None:
        data, kind = self.chart, self.chart.kind
        if not data.series or not data.x:
            size = self.t * 1.1
            self._write(
                self.left, max(self.top + size, (self.top + self.bottom) / 2), "There is nothing to draw for this.", size, self.c.faint
            )
            return
        lone = len(data.series) == 1 and sum(v is not None for v in data.series[0].values) == 1 and len(data.x) == 1
        if kind == "number" or (lone and kind != "heatmap"):
            self._number()
        elif kind == "pie":
            values = [v or 0 for v in data.series[0].values]
            if min(values) < 0 or sum(values) <= 0:
                self.chart = replace(data, series=data.series[:1])
                self._bands("group", True)  # a share of a loss means nothing
            else:
                self._pie()
        elif kind == "scatter" and (fig.times(data.x) or all(fig.clean(x) is not None and not isinstance(x, str) for x in data.x)):
            self._scatter()
        elif kind == "heatmap":
            self._heat()
        elif kind in ("line", "area"):
            self._lines(kind == "area")
        elif kind == "waterfall":
            self._bands("fall", False)
        elif kind == "stacked":
            self._bands("stack", False)
        else:
            self._bands("group", kind == "bar")
