"""Native charts on a slide: PowerPoint draws them, and the numbers behind them can be edited."""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from functools import cached_property
from typing import Any

from lxml import etree
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.chart.xlsx import CategoryWorkbookWriter, XyWorkbookWriter
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE, XL_TICK_LABEL_POSITION, XL_TICK_MARK
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt
from xlsxwriter import Workbook

from querion.outputs import figures as fig
from querion.outputs import look, office
from querion.outputs.office import Ready
from querion.outputs.slides_tables import Tables
from querion.outputs.slides_words import L, _colour, _cut, _roomy, _size
from querion.types import Chart, Series

KINDS = {
    "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
    "bar": XL_CHART_TYPE.BAR_CLUSTERED,
    "stacked": XL_CHART_TYPE.COLUMN_STACKED,
    "line": XL_CHART_TYPE.LINE_MARKERS,
    "area": XL_CHART_TYPE.AREA,
    "scatter": XL_CHART_TYPE.XY_SCATTER,
}


class _Safe:
    """A chart's own workbook where text stays text.

    The library writes a name that starts with "=" as a formula, and names come from data.
    """

    @contextmanager
    def _open_worksheet(self, file: Any) -> Iterator[Any]:
        plain = {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False, "strings_to_numbers": False}
        with Workbook(file, plain) as book:
            yield book, book.add_worksheet()


class _CategoryBook(_Safe, CategoryWorkbookWriter):
    pass


class _XyBook(_Safe, XyWorkbookWriter):
    pass


class CategoryData(CategoryChartData):
    @cached_property
    def _workbook_writer(self) -> Any:
        return _CategoryBook(self)


class XyData(XyChartData):
    @cached_property
    def _workbook_writer(self) -> Any:
        return _XyBook(self)


def _fill(item: Any, colour: str) -> None:
    item.format.fill.solid()
    item.format.fill.fore_color.rgb = _colour(colour)


def _stroke(item: Any, colour: str, points: float) -> None:
    item.format.line.color.rgb, item.format.line.width = _colour(colour), Pt(points)


def _node(parent: Any, tag: str, value: str, before: tuple[str, ...]) -> None:
    """Set `<tag val=value>`, in front of the elements that the schema wants after it."""
    for old in parent.findall(qn(tag)):
        parent.remove(old)
    made = etree.Element(qn(tag))
    made.set("val", value)
    at = next((i for i, child in enumerate(parent) if child.tag in {qn(b) for b in before}), len(parent))
    parent.insert(at, made)


class Charts(Tables):
    def _small(self, slide: Any, words: str, x: float, y: float, w: float) -> None:
        self._line(self._text(slide, x, y, w, 0.26), words, 10.5, L.faint, first=True)

    def _native(self, slide: Any, chart: Chart, x: float, y: float, w: float, h: float) -> None:
        if chart.kind == "waterfall":
            self._waterfall(slide, chart, x, y, w, h)
            return
        made = office.ready(chart, self.numbers, room=w * 72 / max(1, len(chart.x)) * 2.4 / 6.6)
        if made.note:
            self._small(slide, made.note, x, y + h - 0.24, w)
            h -= 0.32
        frame = slide.shapes.add_chart(KINDS[made.kind], Inches(x), Inches(y), Inches(w), Inches(h), self._data(made, chart))
        self._describe(frame, chart)
        native = frame.chart
        ends = made.kind == "line" and 1 < len(made.series) <= 7 and self._apart(made, h)
        self._plain(native, legend=len(made.series) > 1 and not ends)
        if made.kind in ("column", "bar", "stacked"):
            printed = self._bars(native, made)
        else:
            printed = False
            for one, colour in zip(native.plots[0].series, made.colours):
                if made.kind == "scatter":
                    one.format.line.fill.background()
                    self._dot(one, colour)
                elif made.kind == "area":
                    _fill(one, look.mix(L.surface, colour, 0.5))
                    one.format.line.fill.background()
                else:
                    self._drawn_line(one, colour, made, ends)
        self._axes(native, made, chart, printed, w)
        if ends:
            self._room_at_end(native, made, w, h)

    def _data(self, made: Ready, chart: Chart) -> Any:
        unit = f" ({fig.split_unit(chart.unit)[0]}{'crore' if made.by == 1e7 else 'lakh'})" if made.by != 1 else ""
        if made.kind == "scatter":
            points = XyData(number_format=made.form)
            for one in made.series:
                row = points.add_series((one.name or chart.title or "Value") + unit)
                for at, value in zip(chart.x, one.values):
                    if value is not None:
                        row.add_data_point(fig.clean(at), value / made.by)
            return points
        data = CategoryData(number_format=made.form)
        days = self._days(made, chart)
        data.categories = days or made.names
        for one in made.series:
            values = [None if v is None else v / made.by for v in one.values]
            data.add_series((one.name or chart.title or "Value") + unit, values)
        return data

    @staticmethod
    def _days(made: Ready, chart: Chart) -> list[date]:
        """The days of a long line, so that Office spaces them truly and picks the ones to name."""
        if made.kind not in ("line", "area", "column", "stacked") or len(chart.x) <= 14:
            return []
        days = [v.date() for v in map(fig.as_time, chart.x) if v is not None]
        gaps = {(b - a).days for a, b in zip(days, days[1:])}
        whole = len(days) == len(chart.x) and min(gaps) > 0
        return days if whole and (made.kind in ("line", "area") or gaps == {1}) else []  # bars need every day to be there

    # -- marks

    def _bars(self, native: Any, made: Ready) -> bool:
        """Colour the bars, and print the values when there is room. True if they are printed."""
        plot, n, many = native.plots[0], len(made.names), len(made.series) > 1
        plot.gap_width = 55 if n > 3 else 120
        plot.overlap = 100 if made.kind == "stacked" else (-6 if many else 0)
        plot.vary_by_categories = False
        printed = made.kind != "stacked" and n * len(made.series) <= (20 if made.kind == "bar" else 14)
        if printed:
            self._labels(plot, made.form, XL_LABEL_POSITION.OUTSIDE_END)
        for one, colour in zip(plot.series, made.colours):
            _fill(one, colour)
            one.invert_if_negative = False
            if made.kind == "stacked":
                _stroke(one, L.surface, 1.25)
            if made.pointed and not many:
                for i, hit in enumerate(made.pointed):
                    self._bar_point(one, i, L.one if hit else L.rest)
            elif made.other and not many:
                self._bar_point(one, n - 1, L.other)
        return printed

    @staticmethod
    def _bar_point(one: Any, i: int, colour: str) -> None:
        point = one.points[i]
        _fill(point, colour)
        for node in one._element.findall(qn("c:dPt")):
            if node.find(qn("c:idx")).get("val") == str(i):
                _node(node, "c:invertIfNegative", "0", ("c:marker", "c:bubble3D", "c:explosion", "c:spPr", "c:pictureOptions"))

    @staticmethod
    def _dot(item: Any, colour: str) -> None:
        item.marker.style, item.marker.size = XL_MARKER_STYLE.CIRCLE, 8
        item.marker.format.fill.solid()
        item.marker.format.fill.fore_color.rgb = _colour(colour)
        item.marker.format.line.color.rgb = _colour(L.surface)

    def _drawn_line(self, one: Any, colour: str, made: Ready, ends: bool) -> None:
        """A line with a dot at its end and at the points that matter."""
        one.smooth = False
        _stroke(one, colour, 2.5)
        one.marker.style = XL_MARKER_STYLE.NONE
        known = [i for i, v in enumerate(one.values) if v is not None]
        marked = {i for i, hit in enumerate(made.pointed) if hit and i in known} | set(known[-1:])
        for i in marked:
            _stroke(one.points[i], colour, 2.5)
            self._dot(one.points[i], colour)
            if ends and i == known[-1]:
                self._point_label(one, i, "", XL_LABEL_POSITION.RIGHT)
            elif len(made.series) == 1:
                self._point_label(one, i, made.form, XL_LABEL_POSITION.ABOVE)

    def _point_label(self, one: Any, i: int, form: str, where: Any) -> None:
        """The value of one point, or without a format the name of its line. It follows the data."""
        label = one.points[i].data_label
        label.position = where
        label.font.size, label.font.bold = Pt(13), True
        label.font.color.rgb = _colour(L.ink)
        node = label._get_or_add_dLbl()
        shows = {"showLegendKey": 0, "showVal": int(bool(form)), "showCatName": 0, "showSerName": int(not form), "showPercent": 0}
        for tag, value in (shows | {"showBubbleSize": 0}).items():
            node.find(qn(f"c:{tag}")).set("val", str(value))
        if form:
            _node(node, "c:numFmt", "", ("c:spPr", "c:txPr", "c:dLblPos", "c:showLegendKey"))
            shown = node.find(qn("c:numFmt"))
            del shown.attrib["val"]
            shown.set("formatCode", form)
            shown.set("sourceLinked", "0")

    @staticmethod
    def _apart(made: Ready, h: float) -> bool:
        """Do the lines end far enough from each other to write their names there?"""
        lasts = sorted(next((v for v in reversed(s.values) if v is not None), 0.0) for s in made.series)
        known = [v for s in made.series for v in s.values if v is not None]
        span = max(known) - min(0.0, *known) if known else 0
        return span > 0 and all((b - a) / span * (h - 0.6) * 72 >= 17 for a, b in zip(lasts, lasts[1:]))

    # -- what stands around the marks

    def _plain(self, native: Any, legend: bool) -> None:
        native.has_title = False
        native.font.size, native.font.color.rgb = Pt(12), _colour(L.soft)
        native.has_legend = legend
        if legend:
            native.legend.include_in_layout = False
            native.legend.font.size, native.legend.font.color.rgb = Pt(12), _colour(L.soft)
            native.legend.position = XL_LEGEND_POSITION.TOP
        _node(native._chartSpace, "c:roundedCorners", "0", ("c:style", "c:clrMapOvr", "c:pivotSource", "c:protection", "c:chart"))
        for node in native._chartSpace.iter(qn("c:axId"), qn("c:crossAx")):  # the standard wants them above zero
            node.set("val", node.get("val").lstrip("-"))

    def _labels(self, plot: Any, form: str, where: Any, colour: str = "", size: float = 12) -> None:
        """Values on every mark. `plot` is a plot or one of its series."""
        if hasattr(plot, "has_data_labels"):
            plot.has_data_labels = True
        labels = plot.data_labels
        labels.show_value, labels.position = True, where
        labels.number_format, labels.number_format_is_linked = form, False
        labels.font.size, labels.font.bold = Pt(size), True
        labels.font.color.rgb = _colour(colour or L.ink)

    def _axes(self, native: Any, made: Ready, chart: Chart, printed: bool, w: float) -> None:
        names, values = native.category_axis, native.value_axis
        _stroke(names, L.axis, 0.75)
        names.major_tick_mark = names.minor_tick_mark = XL_TICK_MARK.NONE
        names.tick_label_position = XL_TICK_LABEL_POSITION.LOW
        names.tick_labels.font.size, names.tick_labels.font.color.rgb = Pt(12), _colour(L.soft)
        names.has_major_gridlines = False
        values.format.line.fill.background()
        values.major_tick_mark = values.minor_tick_mark = XL_TICK_MARK.NONE
        values.has_major_gridlines = not printed
        if printed:
            values.visible = False
        else:
            _stroke(values.major_gridlines, L.grid, 0.75)
            values.tick_labels.number_format, values.tick_labels.number_format_is_linked = made.axis, False
            values.tick_labels.font.size, values.tick_labels.font.color.rgb = Pt(11), _colour(L.faint)
        known = made.values
        low, high = min(known, default=0.0), max(known, default=0.0)
        if low >= 0 and (made.kind != "line" or low < high * 0.8):
            values.minimum_scale = 0
        if made.kind == "stacked" and chart.unit.strip() == "%" and high <= 100.5:
            values.maximum_scale = 100
        if made.kind == "bar":
            names.reverse_order = True
        elif made.kind == "scatter":
            names.tick_labels.number_format, names.tick_labels.number_format_is_linked = "General", False
            if title := " ".join(chart.x_title.split()):
                names.has_title = True
                names.axis_title.text_frame.text = title
                font = names.axis_title.text_frame.paragraphs[0].runs[0].font
                font.size, font.bold = Pt(12), False
                font.color.rgb = _colour(L.faint)
        elif names._element.tag == qn("c:dateAx"):
            self._calendar(names, chart)
        else:
            self._thin(names, made.names, w)

    @staticmethod
    def _calendar(axis: Any, chart: Chart) -> None:
        """Name every day, week, month or year of a time axis, about ten times at most."""
        first, last = fig.as_time(chart.x[0]), fig.as_time(chart.x[-1])
        days = (last - first).days if first and last else 1
        units = [(1, 1, "days"), (2, 2, "days"), (7, 7, "days"), (14, 14, "days")]
        units += [(30.5 * n, n, "months") for n in (1, 2, 3, 6)] + [(365.25 * n, n, "years") for n in (1, 2, 5, 10, 25)]
        size, many, unit = next((u for u in units if days / u[0] <= 10), units[-1])
        axis.tick_labels.number_format = "yyyy" if unit == "years" else "mmm yyyy" if unit == "months" else "d mmm"
        axis.tick_labels.number_format_is_linked = False
        for tag, value in (("c:majorUnit", str(many)), ("c:majorTimeUnit", unit)):
            _node(axis._element, tag, value, ("c:majorTimeUnit", "c:minorUnit", "c:minorTimeUnit", "c:extLst"))

    @staticmethod
    def _thin(axis: Any, names: list[str], w: float) -> None:
        """Leave names out rather than turn them on their side."""
        if len(names) > 8:
            words = max(_roomy(part, 12) for n in names for part in n.split(" ")[:2])
            each = (w - 0.9) * 72 / len(names)
            skip = max(1, math.ceil(max(words, _roomy(names[len(names) // 2], 12)) * 1.25 / each)) if len(names) > 14 else 1
            for tag in ("c:tickLblSkip", "c:tickMarkSkip"):
                _node(
                    axis._element,
                    tag,
                    str(skip),
                    ("c:tickMarkSkip", "c:noMultiLvlLbl", "c:extLst") if "Lbl" in tag else ("c:noMultiLvlLbl", "c:extLst"),
                )
            if skip > 1:
                return
        for node in axis._element.findall(f"{qn('c:txPr')}/{qn('a:bodyPr')}"):
            node.set("rot", "0")
            node.set("vert", "horz")

    @staticmethod
    def _room_at_end(native: Any, made: Ready, w: float, h: float) -> None:
        """Keep a strip on the right free for the names of the lines."""
        name = min(0.3, (max(_roomy(s.name, 13, True) for s in made.series) + 16) / (w * 72))
        ticks = max(_roomy(fig.full(v), 11) for v in (max(made.values), min(made.values))) if made.axis[0] != "[" else 44
        left = (ticks + _roomy(made.axis.split('"')[1] if '"' in made.axis else "", 11) + 12) / (w * 72)
        top, foot = 0.03, 36 / (h * 72)
        plot = native._chartSpace.find(f"{qn('c:chart')}/{qn('c:plotArea')}")
        for old in plot.findall(qn("c:layout")):
            plot.remove(old)
        layout = etree.Element(qn("c:layout"))
        manual = etree.SubElement(layout, qn("c:manualLayout"))
        room = {"x": left, "y": top, "w": 1 - left - name, "h": 1 - top - foot}
        for tag, value in ({"layoutTarget": "inner", "xMode": "edge", "yMode": "edge"} | {k: f"{v:.4f}" for k, v in room.items()}).items():
            etree.SubElement(manual, qn(f"c:{tag}")).set("val", value)
        plot.insert(0, layout)

    # -- waterfall and shares

    def _waterfall(self, slide: Any, chart: Chart, x: float, y: float, w: float, h: float) -> None:
        way = office.bridge(chart)
        by, form = office.label_format(chart.unit, [v for s in way.steps for v in (s[1], s[2], s[4])], self.numbers)
        change = office.label_format(chart.unit, [s[4] for s in way.steps if s[3] != "total"], self.numbers)
        change_form = change[1] if change[0] == by else form
        data = CategoryData(number_format=form)
        data.categories = [s[0] for s in way.steps]
        for name, values in way.rows.items():
            data.add_series(name, [None if v is None else v / by for v in values])
        if way.floor:
            self._small(
                slide, f"The bars start at {fig.short(way.floor, chart.unit, numbers=self.numbers)}, not at zero.", x, y + h - 0.24, w
            )
            h -= 0.32
        frame = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, Inches(x), Inches(y), Inches(w), Inches(h), data)
        self._describe(frame, chart)
        native = frame.chart
        self._plain(native, legend=False)
        plot = native.plots[0]
        plot.gap_width, plot.overlap, plot.vary_by_categories = 45, 100, False
        self._axes(native, Ready("stacked", list(data.categories), [], [], by, form, form), chart, True, w)
        bottom = way.floor or way.low
        span = (way.high - bottom) or 1
        native.value_axis.minimum_scale = (way.floor or (way.low - span * 0.08 if way.low < 0 else 0)) / by
        native.value_axis.maximum_scale = (way.high + span * 0.08) / by
        for one in plot.series:
            kind, _, below = one.name.partition(" ")
            one.invert_if_negative = False
            if kind == "Start":
                one.format.fill.background()
                one.format.line.fill.background()
                continue
            _fill(one, office.BRIDGE[kind])
            self._labels(one, form if kind == "Total" else office.signed(change_form, kind), XL_LABEL_POSITION.INSIDE_END, "#ffffff", 13)
            for i, step in enumerate(way.steps):
                value = way.rows[one.name][i]
                if value is not None:
                    split = f"{kind} below" in way.rows and way.rows[kind][i] is not None and way.rows[f"{kind} below"][i] is not None
                    tall = abs(value - (way.floor if kind == "Total" else 0)) / span * h * 72
                    self._step_label(plot, one, i, step, chart.unit, tall, split and bool(below), split)

    def _step_label(self, plot: Any, one: Any, i: int, step: Any, unit: str, tall: float, hidden: bool, split: bool) -> None:
        """A thin bar gets its value just under it, and a bar through zero gets the whole change once."""
        if tall > 24 and not split:
            return
        words = "" if hidden else fig.short(step[4], unit, numbers=self.numbers)
        words = f"+{words}" if step[3] == "up" and words else words
        under = next((s for s in plot.series if s.name == "Start" and i < len(s.values) and s.values[i]), None)
        if tall <= 24 and words and under is not None:
            self._fixed(one, i, "", L.ink, XL_LABEL_POSITION.INSIDE_END)
            self._fixed(under, i, words, L.ink, XL_LABEL_POSITION.INSIDE_END)
        else:
            self._fixed(
                one,
                i,
                words,
                "#ffffff" if tall > 24 else L.ink,
                XL_LABEL_POSITION.INSIDE_END if tall > 24 else XL_LABEL_POSITION.INSIDE_BASE,
            )

    @staticmethod
    def _fixed(one: Any, i: int, words: str, colour: str, where: Any) -> None:
        label = one.points[i].data_label
        if not words:
            node = label._get_or_add_dLbl()
            for child in list(node):
                if child.tag != qn("c:idx"):
                    node.remove(child)
            etree.SubElement(node, qn("c:delete")).set("val", "1")
            return
        label.text_frame.text = words
        font = label.text_frame.paragraphs[0].runs[0].font
        font.size, font.bold = Pt(13), True
        font.color.rgb = _colour(colour)
        label.position = where

    def _pie(self, slide: Any, chart: Chart, x: float, y: float, w: float, h: float) -> None:
        """A ring with its names and shares in a list, so that nothing is written on thin slices."""
        parts = office.parts(chart)
        whole = math.fsum(p[1] for p in parts)
        by, form = office.label_format(chart.unit, [p[1] for p in parts], self.numbers)
        data = CategoryData(number_format=form)
        data.categories = [p[0] for p in parts]
        data.add_series(chart.series[0].name or chart.title or "Value", [p[1] / by for p in parts])
        across = min(h, w * 0.46)
        frame = slide.shapes.add_chart(
            XL_CHART_TYPE.DOUGHNUT, Inches(x), Inches(y + (h - across) / 2), Inches(across), Inches(across), data
        )
        self._describe(frame, chart)
        native = frame.chart
        self._plain(native, legend=False)
        ring = native.plots[0]
        ring.vary_by_categories = True
        _node(ring._element, "c:holeSize", "64", ("c:extLst",))
        colours = office.colours([Series(p[0], []) for p in parts])
        for i, colour in enumerate(colours):
            _fill(ring.series[0].points[i], colour)
            _stroke(ring.series[0].points[i], L.surface, 2)
        percent = chart.unit.strip() == "%"
        if not percent:
            words = fig.short(whole, chart.unit, numbers=self.numbers)
            middle = self._text(slide, x + across * 0.27, y + h / 2 - 0.5, across * 0.46, 1.0, anchor=MSO_ANCHOR.MIDDLE)
            size = _size(words, across * 0.44 * 72, 1, 34, 16)
            self._line(middle, words, size, L.ink, bold=True, font="+mj-lt", align=PP_ALIGN.CENTER, first=True)
            self._line(middle, fig.split_unit(chart.unit)[2] or "in total", 12, L.faint, align=PP_ALIGN.CENTER)
        left = x + across + 0.6
        room, tall = min(x + w - left, 5.6), 0.5
        columns = 3 if percent else 4
        table = self._grid(slide, len(parts), columns, left, y + (h - tall * len(parts)) / 2, room, tall * len(parts)).table
        widths = [0.3, room - 0.3 - 0.95 - (0 if percent else 1.05), 0.95, 1.05][:columns]
        for column, wide in zip(table.columns, widths):
            column.width = Inches(wide)
        for r, ((name, value), colour) in enumerate(zip(parts, colours)):
            rule = L.grid if r < len(parts) - 1 else ""
            share = fig.short(value / whole * 100, "%")
            self._cell(table.cell(r, 0), "\u25a0", 15, colour, rule=rule)
            self._cell(table.cell(r, 1), _cut(name, widths[1] * 72 - 12, 14), 14, L.soft, rule=rule)
            self._cell(table.cell(r, 2), share, 14, L.ink, bold=True, align=PP_ALIGN.RIGHT, rule=rule)
            if not percent:
                words = fig.short(value, chart.unit, numbers=self.numbers)
                self._cell(table.cell(r, 3), words, 14, L.faint, align=PP_ALIGN.RIGHT, rule=rule)
