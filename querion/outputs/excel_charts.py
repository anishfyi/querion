"""Native Excel charts, each on a sheet beside the numbers that it draws."""

from __future__ import annotations

import datetime as dt
import math
import re
from collections.abc import Sequence
from typing import Any

from xlsxwriter.utility import xl_col_to_name

from querion.outputs import figures as fig
from querion.outputs import look, office, shape
from querion.outputs.draw import alt
from querion.outputs.office import Ready
from querion.outputs.slides_words import _roomy
from querion.types import Chart, Section, Series

L = look.LIGHT
WIDE, TALL = 780, 430  # pixels
FONT = {"name": "Arial", "size": 10, "color": L.soft}
KINDS = {
    "column": {"type": "column"},
    "stacked": {"type": "column", "subtype": "stacked"},
    "bar": {"type": "bar"},
    "line": {"type": "line"},
    "area": {"type": "area"},
    "scatter": {"type": "scatter"},
    "pie": {"type": "doughnut"},
}


class Charts:
    book: Any
    numbers: str

    def _chart_sheet(self, section: Section, chart: Chart) -> Any:
        """The numbers on the left, whole, and the chart to the right of them."""
        title = section.heading or chart.title or "Chart"
        sheet = self._sheet(title)  # type: ignore[attr-defined]
        top = self._head(sheet, title, self._origin(section.table, chart))  # type: ignore[attr-defined]
        if chart.kind == "waterfall":
            self._waterfall(sheet, chart, top)
            return sheet
        rows = [(s.name or chart.title or "Value", s.values) for s in chart.series]
        if chart.kind == "heatmap":
            self._heat(sheet, chart, top)
            return sheet
        ring = chart.kind == "pie" and all((v or 0) >= 0 for v in chart.series[0].values) and any(chart.series[0].values)
        made = office.ready(chart, self.numbers, room=11, raw=True)
        times = fig.times(chart.x)
        width = self._block(sheet, top, 0, chart, times or [fig.long_label(x) if not _is_number(x) else x for x in chart.x], rows)
        at = 0
        if ring:
            parts = office.parts(chart)
            if len(parts) != len([v for v in chart.series[0].values if v]):
                at = width + 1
                width = at + self._block(sheet, top, at, chart, [p[0] for p in parts], [("In the chart", [p[1] for p in parts])])
            made = Ready("pie", [p[0] for p in parts], [Series("", [p[1] for p in parts])], [], form=made.form)
            made.colours = office.colours([Series(p[0], []) for p in parts]) if len(parts) > 1 else [L.one]
        elif made.note:
            at = width + 1
            rows = [(s.name or "Value", s.values) for s in made.series]
            folded = len(made.names) != len(chart.x)
            width = at + self._block(sheet, top, at, chart, made.names if folded else times or made.names, rows)
            self._words(sheet, top - 1, at, made.note, font_color=L.faint, font_size=9)  # type: ignore[attr-defined]
            times = None if folded else times
        native = self.book.add_chart(dict(KINDS[made.kind]))
        self._series(native, made, sheet.get_name(), top, at)
        self._dress(native, made, chart, times)
        self._place(sheet, native, top, width + 1, chart)
        return sheet

    def _block(self, sheet: Any, top: int, at: int, chart: Chart, names: Sequence[Any], rows: list[tuple[str, list[float | None]]]) -> int:
        """Names down the side and one column for each series. Returns how many columns it took."""
        put, words = self._put, self._words  # type: ignore[attr-defined]
        times = [n for n in names if isinstance(n, dt.datetime)]
        form = _day_form(times)
        first = chart.x_title or _kind_of_name(times)
        self._heads(sheet, top, at, [first, *(name for name, _ in rows)], [False] + [True] * len(rows))  # type: ignore[attr-defined]
        shown = [w for n in names[:300] for w in [fig.long_label(n, list(names))]]
        sheet.set_column_pixels(
            at, at, int(min(max([80, _roomy(first, 10, True) * 1.42 + 14, *(_roomy(w, 10) * 1.42 + 14 for w in shown)]), 300))
        )
        for r, name in enumerate(names, top + 1):
            put(
                sheet,
                r,
                at,
                name,
                form=form if times else "General" if _is_number(name) else "",
                align="left",
                bottom=1,
                bottom_color=L.grid,
            )
        values = [v for _, row in rows for v in row if v is not None]
        places = office.places(values, 1 if chart.unit.strip() == "%" else 2)
        places = 2 if places == 1 and chart.unit.strip() != "%" else places
        number = office.whole_format(chart.unit, self.numbers, places)
        for c, (name, row) in enumerate(rows, at + 1):
            for r, value in enumerate(row, top + 1):
                put(sheet, r, c, value, form=number, bottom=1, bottom_color=L.grid)
            widest = max([_roomy(name, 10, True), *(_roomy(fig.full(v, chart.unit, numbers=self.numbers), 10) for v in row[:300])])
            sheet.set_column_pixels(c, c, int(min(max(widest * 1.42 + 16, 74), 240)))
        if len(names) > 1 and len(rows) and shape.adds_up(chart.unit) and chart.kind in ("bar", "column", "stacked", "pie"):
            looks = {"bold": True, "top": 1, "top_color": L.ink}
            last = top + len(names)
            words(sheet, last + 1, at, "Total", **looks)
            for c, (_, row) in enumerate(rows, at + 1):
                column, total = xl_col_to_name(c), math.fsum(v for v in row if v is not None)
                style = self._style(num_format=number, **looks)  # type: ignore[attr-defined]
                sheet.write_formula(last + 1, c, f"=SUM({column}{top + 2}:{column}{last + 1})", style, total)
        sheet.freeze_panes(top + 1, 0)
        return 1 + len(rows)

    # -- drawing

    def _series(self, native: Any, made: Ready, name: str, top: int, at: int) -> None:
        n, many = len(made.names), len(made.series) > 1
        last = top + max(1, len(made.series[0].values))
        printed = made.kind in ("column", "bar") and n * len(made.series) <= (20 if made.kind == "bar" else 14)
        for c, (one, colour) in enumerate(zip(made.series, made.colours or [L.one]), at + 1):
            looks: dict[str, Any] = {
                "name": [name, top, c],
                "categories": [name, top + 1, at, last, at],
                "values": [name, top + 1, c, last, c],
            }
            if made.kind in ("column", "bar", "stacked"):
                looks |= {"fill": {"color": colour}, "gap": 55 if n > 3 else 120, "invert_if_negative": False}
                looks["overlap"] = 100 if made.kind == "stacked" else -6 if many else 0
                looks["border"] = {"color": L.surface, "width": 1} if made.kind == "stacked" else {"none": True}
                if made.pointed and not many:
                    looks["points"] = [{"fill": {"color": L.one if hit else L.rest}} for hit in made.pointed]
                elif made.other and not many:
                    looks["points"] = [None] * (n - 1) + [{"fill": {"color": L.other}}]
                if printed:
                    looks["data_labels"] = {"value": True, "num_format": made.form, "font": {**FONT, "bold": True, "color": L.ink}}
                    looks["data_labels"]["position"] = "outside_end"
            elif made.kind == "pie":
                looks["points"] = [{"fill": {"color": k}, "border": {"color": L.surface, "width": 1.5}} for k in made.colours]
                whole = math.fsum(v or 0 for v in one.values)
                thin = [{"delete": True} if (v or 0) < whole * 0.05 else None for v in one.values]
                font = {**FONT, "bold": True, "color": "#ffffff"}
                looks["data_labels"] = {"percentage": True, "font": font, "custom": thin}
            elif made.kind == "scatter":
                mark = {"type": "circle", "size": 7, "fill": {"color": colour}, "border": {"color": L.surface}}
                looks |= {"marker": mark, "line": {"none": True}}
            elif made.kind == "area":
                looks |= {"fill": {"color": look.mix(L.surface, colour, 0.5)}, "border": {"none": True}}
            else:
                looks |= {"line": {"color": colour, "width": 2.25}, "marker": {"type": "none"}, "smooth": False}
                known = [i for i, v in enumerate(one.values) if v is not None]
                marked = {i for i, hit in enumerate(made.pointed) if hit} | set(known[-1:])
                if not many:
                    font = {**FONT, "bold": True, "color": L.ink}
                    custom = [None if i in marked else {"delete": True} for i in range(len(one.values))]
                    looks["data_labels"] = {"value": True, "position": "above", "num_format": made.form, "font": font, "custom": custom}
            native.add_series(looks)

    def _dress(self, native: Any, made: Ready, chart: Chart, times: list[dt.datetime] | None) -> None:
        native.set_title({"none": True})
        native.set_chartarea({"border": {"none": True}, "fill": {"color": L.surface}})
        native.set_plotarea({"fill": {"none": True}, "border": {"none": True}})
        native.show_blanks_as("gap")
        if len(made.series) > 1 or made.kind == "pie":
            native.set_legend({"position": "right" if made.kind == "pie" else "top", "font": FONT})
        else:
            native.set_legend({"none": True})
        if made.kind == "pie":
            native.set_hole_size(62)
            return
        n = len(made.names)
        printed = made.kind in ("column", "bar") and n * len(made.series) <= (20 if made.kind == "bar" else 14)
        known = made.values
        low, high = min(known, default=0.0), max(known, default=0.0)
        values: dict[str, Any] = {
            "num_format": made.axis,
            "num_font": {**FONT, "size": 9, "color": L.faint},
            "line": {"none": True},
            "major_tick_mark": "none",
            "minor_tick_mark": "none",
            "major_gridlines": {"visible": not printed, "line": {"color": L.grid, "width": 0.75}},
            "visible": not printed,
        }
        if low >= 0 and (made.kind != "line" or low < high * 0.8):
            values["min"] = 0
        names: dict[str, Any] = {
            "num_font": FONT,
            "line": {"color": L.axis, "width": 0.75},
            "major_tick_mark": "none",
            "minor_tick_mark": "none",
            "label_position": "low",
        }
        if made.kind == "bar":
            names["reverse"] = True
        elif made.kind == "scatter":
            names |= {"name": _no_reference(chart.x_title.strip()) or None, "name_font": {**FONT, "bold": False}, "num_format": "General"}
            names["major_gridlines"] = {"visible": False}
        elif times:
            names |= _calendar(times, made.kind)
        elif n > 14:
            names["interval_unit"] = _every(max(_roomy(w, 10) for w in made.names), n)
        across, up = (values, names) if made.kind == "bar" else (names, values)
        native.set_x_axis(across)
        native.set_y_axis(up)

    def _place(self, sheet: Any, native: Any, top: int, column: int, chart: Chart, gap: bool = True) -> None:
        native.set_size({"width": WIDE, "height": TALL})
        if gap:
            sheet.set_column_pixels(column - 1, column - 1, 28)
        sheet.insert_chart(top, column, native, {"description": alt(chart, self.numbers)[:2000], "object_position": 3})

    # -- the two kinds that Excel lacks

    def _waterfall(self, sheet: Any, chart: Chart, top: int) -> None:
        """The steps as numbers and the bars as formulas, so that a changed step moves the chart.

        Excel's own waterfall is missing in older versions and in most other programs, so the
        bars are stacked columns. What they are made of stands below the chart.
        """
        put, words, style = self._put, self._words, self._style  # type: ignore[attr-defined]
        way = office.bridge(chart)
        steps, n, name = way.steps, len(way.steps), sheet.get_name()
        form = office.whole_format(chart.unit, self.numbers, 0 if all(float(s[4]).is_integer() for s in steps) else 2)
        line = {"bottom": 1, "bottom_color": L.grid}
        self._heads(sheet, top, 0, ["Step", "Change", "Level after"], [False, True, True])  # type: ignore[attr-defined]
        for c, wide in enumerate((max(150, *(_roomy(s[0], 10) * 1.42 + 14 for s in steps)), 110, 110)):
            sheet.set_column_pixels(c, c, int(min(wide, 300)))
        for i, (step, _, end, kind, value) in enumerate(steps):
            r = top + 1 + i
            words(sheet, r, 0, step, **line)
            if kind == "total" and i:
                sheet.write_formula(r, 1, f"=C{r}", style(num_format=form, bold=True, **line), end)
            else:
                put(sheet, r, 1, value, form=form, bold=i == 0, **line)
            after = f"=B{r + 1}" if kind == "total" else f"=C{r}+B{r + 1}"
            sheet.write_formula(r, 2, after, style(num_format=form, font_color=L.soft, **line), end)

        below = top + max(n + 4, 25)
        words(sheet, below - 1, 0, "What the chart is made of. These follow the steps above.", font_color=L.faint, font_size=9)
        parts = ("Start", "Total", "Up", "Down", "Start below", "Up below", "Down below")
        self._heads(sheet, below, 0, ["Step", *parts], [False] + [True] * len(parts))  # type: ignore[attr-defined]
        plain = style(num_format=office.whole_format("", self.numbers, 0) + ";", font_color=L.faint, **line)
        for i, (step, _, _, kind, _) in enumerate(steps):
            r, now = below + 1 + i, top + 2 + i
            words(sheet, r, 0, step, font_color=L.faint, **line)
            made = _bars(now, kind)
            for c, part in enumerate(parts, 1):
                if part in made:
                    sheet.write_formula(r, c, made[part], plain, (way.rows.get(part) or [0] * n)[i] or 0)
                else:
                    sheet.write_blank(r, c, None, plain)
        for c in range(3, 8):
            sheet.set_column_pixels(c, c, 96)

        first, last = below + 1, below + n
        native = self.book.add_chart({"type": "column", "subtype": "stacked"})
        for c, part in enumerate(parts, 1):
            colour = office.BRIDGE.get(part.split(" ")[0])
            looks = {"name": [name, below, c], "categories": [name, first, 0, last, 0], "values": [name, first, c, last, c]}
            looks |= {"fill": {"color": colour} if colour else {"none": True}, "border": {"none": True}}
            if colour:
                looks["data_labels"] = self._step_labels(way, part, chart)
            native.add_series(looks | {"gap": 45, "overlap": 100, "invert_if_negative": False})
        made = Ready("stacked", [s[0] for s in steps], [Series("", [way.high, way.low])], [])
        made.axis = office.axis_format(chart.unit, [way.high, way.low], self.numbers)
        self._dress(native, made, chart, None)
        if way.floor:
            native.y_axis["min"] = way.floor
            floor = fig.short(way.floor, chart.unit, numbers=self.numbers)
            words(sheet, top + n + 2, 0, f"The bars start at {floor}, not at zero.", font_color=L.faint, font_size=9)
        self._place(sheet, native, top, 4, chart, gap=False)
        sheet.freeze_panes(top + 1, 0)

    def _step_labels(self, way: office.Bridge, part: str, chart: Chart) -> dict[str, Any]:
        """Each bar says its own value, so the label is right in every program and after a change.

        A bar that runs through zero has two halves, and only there the words are fixed.
        """
        kind = part.split(" ")[0]
        values = [s[4] for s in way.steps if (s[3] == "total") == (kind == "Total")]
        form = office.label_format(chart.unit, values, self.numbers, raw=True)[1]
        form = office.signed(form, kind) if kind != "Total" else ";".join(form.split(";")[:2])
        span = (way.high - (way.floor or way.low)) or 1
        rows, custom = way.rows.get(part) or [None] * len(way.steps), []
        for i, value in enumerate(rows):
            halves = [(way.rows.get(k) or [None] * len(rows))[i] for k in (kind, f"{kind} below")]
            tall = abs((value or 0) - (way.floor if kind == "Total" else 0)) / span * TALL * 0.85
            label: dict[str, Any] = {"font": {**FONT, "bold": True, "color": "#ffffff" if tall > 18 else L.ink}}
            if all(halves):
                words = _no_reference(fig.short(way.steps[i][4], chart.unit, numbers=self.numbers))
                label = label | {"value": f"+{words}" if kind == "Up" else words} if part == kind else {"delete": True}
            custom.append(label)
        font = {**FONT, "bold": True, "color": "#ffffff"}
        return {"value": True, "num_format": f"{form};", "position": "inside_end", "font": font, "custom": custom}

    def _heat(self, sheet: Any, chart: Chart, top: int) -> None:
        """Excel can colour cells by their value, which stays true when a number changes."""
        names = [fig.long_label(x, chart.x) for x in chart.x]
        words = self._words  # type: ignore[attr-defined]
        self._heads(sheet, top, 0, [chart.y_title or "", *names], [False] * (len(names) + 1))  # type: ignore[attr-defined]
        for c, name in enumerate(names, 1):
            style = {"bold": True, "bottom": 1, "bottom_color": L.ink, "bg_color": look.CREAM, "valign": "vcenter"}
            words(sheet, top, c, name, align="center", **style)
        wide = max(_roomy(n, 10, True) for n in names)
        values = [v for s in chart.series for v in s.values if v is not None]
        places = office.places(values, 1)
        form = office.whole_format(chart.unit, self.numbers, places)
        widest = max([wide, *(_roomy(fig.full(v, chart.unit, numbers=self.numbers), 10) for v in values[:500])])
        for c in range(1, len(names) + 1):
            sheet.set_column_pixels(c, c, int(min(max(widest * 1.42 + 14, 58), 180)))
        side = max(_roomy(s.name, 10) for s in chart.series)
        sheet.set_column_pixels(0, 0, int(min(max(side * 1.42 + 16, 90), 300)))
        for r, one in enumerate(chart.series, top + 1):
            words(sheet, r, 0, one.name, valign="vcenter")
            sheet.set_row(r, 24)
            for c, value in enumerate(one.values, 1):
                self._put(sheet, r, c, value, form=form, align="center", valign="vcenter", border=1, border_color=L.surface)  # type: ignore[attr-defined]
        low, high = min(values, default=0.0), max(values, default=0.0)
        rule: dict[str, Any] = {
            "type": "3_color_scale",
            "min_color": L.heat[0],
            "mid_color": L.heat[1],
            "max_color": look.mix(L.heat[1], L.heat[2], 0.35),
        }
        if low < 0 < high:
            far = max(-low, high)
            rule = {"type": "3_color_scale", "min_type": "num", "mid_type": "num", "max_type": "num"}
            rule |= {"min_value": -far, "mid_value": 0, "max_value": far, "mid_color": L.middle}
            rule |= {"min_color": look.mix(L.middle, L.down, 0.6), "max_color": look.mix(L.middle, L.up, 0.6)}
        sheet.conditional_format(top + 1, 1, top + len(chart.series), len(names), rule)
        sheet.freeze_panes(top + 1, 1)


def _bars(row: int, kind: str) -> dict[str, str]:
    """The formulas of one step, whose change stands in B and whose level in C of `row`."""
    if kind == "total":
        return {"Total": f"=C{row}"}
    low, high = f"MIN(C{row - 1},C{row})", f"MAX(C{row - 1},C{row})"
    above, under = f"MAX(0,{high})-MAX(0,{low})", f"MIN(0,{low})-MIN(0,{high})"
    return {
        "Start": f"=MAX(0,{low})",
        "Up": f"=IF(B{row}>=0,{above},0)",
        "Down": f"=IF(B{row}<0,{above},0)",
        "Start below": f"=MIN(0,{high})",
        "Up below": f"=IF(B{row}>=0,{under},0)",
        "Down below": f"=IF(B{row}<0,{under},0)",
    }


def _no_reference(words: str) -> str:
    """Words for a chart. The library takes any text like `[http://host/book]Sheet!A1` for a place to read from,
    and Excel would then ask that place, or start the program that the text names."""
    return re.sub(r"!(?=\s*\$?[A-Za-z]+\$?\d)", "! ", words)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _day_form(times: list[dt.datetime]) -> str:
    if not times:
        return ""
    return {"hour": "d mmm yyyy hh:mm", "day": "d mmm yyyy", "year": "yyyy"}.get(fig.pace(times), "mmm yyyy")


def _kind_of_name(times: list[dt.datetime]) -> str:
    return {"hour": "Time", "day": "Date", "month": "Month", "quarter": "Quarter", "year": "Year"}[fig.pace(times)] if times else "Name"


def _calendar(times: list[dt.datetime], kind: str) -> dict[str, Any]:
    """Dates on the axis: named one by one when there are few, else every week, month or year."""
    form = {"hour": "d mmm hh:mm", "day": "d mmm", "year": "yyyy"}.get(fig.pace(times), "mmm yyyy")
    gaps = {(b - a).days for a, b in zip(times, times[1:])}
    if len(times) <= 14 or fig.pace(times) == "hour" or (kind in ("column", "stacked") and gaps != {1}):
        every = _every(_roomy(form.replace("d ", "28 ").replace("yyyy", "2026"), 10), len(times))
        return {"text_axis": True, "num_format": form, "interval_unit": every}
    days = (max(times) - min(times)).days
    units = [(1, 1, "days"), (2, 2, "days"), (7, 7, "days"), (14, 14, "days")]
    units += [(30.5 * n, n, "months") for n in (1, 2, 3, 6)] + [(365.25 * n, n, "years") for n in (1, 2, 5, 10, 25)]
    _, many, unit = next((u for u in units if days / u[0] <= 10), units[-1])
    form = "yyyy" if unit == "years" else "mmm yyyy" if unit == "months" else "d mmm"
    return {"date_axis": True, "num_format": form, "major_unit": many, "major_unit_type": unit}


def _every(points: float, n: int) -> int:
    """Name every one, second or third of `n` places so that names of this width don't touch."""
    return max(1, math.ceil(points * 96 / 72 * 1.25 / (WIDE * 0.9 / max(1, n))))
