"""The charts as Power BI's own visuals, in the PBIR format.

Shapes and property names follow Microsoft's schemas and the examples in its powerbi-authoring
notes (github.com/microsoft/skills-for-fabric, MIT), read in December 2026.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from typing import Any

from querion.outputs import figures as fig
from querion.outputs import look, office, shape
from querion.outputs.pbi import text
from querion.outputs.pbi.data import ROW, Bound, adds, order_of
from querion.outputs.pbi.model import FIGURES, Column, Measure, ModelTable
from querion.types import Chart, Series

SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.5.0/schema.json"
FONT, STRONG = "Segoe UI", "Segoe UI Semibold"
AUTO, WHOLE = 0, 1  # display units: 1.2M, or the number as its format says
Box = tuple[float, float, float, float]


# ---- small pieces of JSON


def literal(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        words = "true" if value else "false"
    elif isinstance(value, int):
        words = f"{value}L"
    elif isinstance(value, float):
        words = f"{value:g}D"
    elif isinstance(value, dt.datetime):
        words = f"datetime'{value.isoformat(timespec='seconds')}'"
    else:
        words = "'" + str(value).replace("'", "''") + "'"
    return {"Literal": {"Value": words}}


def expr(value: Any) -> dict[str, Any]:
    return {"expr": literal(value)}


def fill(colour: str) -> dict[str, Any]:
    return {"solid": {"color": expr(colour)}}


def rule(selector: dict[str, Any] | None = None, **properties: Any) -> dict[str, Any]:
    """One entry of a formatting object. Plain values become literals."""
    made = {k: v if isinstance(v, dict | list) else expr(v) for k, v in properties.items()}
    return {"properties": made} | ({"selector": selector} if selector else {})


def of_column(table: str, column: str) -> dict[str, Any]:
    return {"Column": {"Expression": {"SourceRef": {"Entity": table}}, "Property": column}}


def of_measure(measure: Measure) -> dict[str, Any]:
    return {"Measure": {"Expression": {"SourceRef": {"Entity": FIGURES}}, "Property": measure.name}}


def shown(table: str, column: str, active: bool = False) -> dict[str, Any]:
    out = {"field": of_column(table, column), "queryRef": f"{table}.{column}", "nativeQueryRef": column}
    return out | ({"active": True} if active else {})


def counted(measure: Measure, words: str = "") -> dict[str, Any]:
    out = {"field": of_measure(measure), "queryRef": f"{FIGURES}.{measure.name}", "nativeQueryRef": measure.name}
    return out | ({"displayName": words} if words and words != measure.name else {})


def one_of(table: str, column: Column, value: Any) -> dict[str, Any]:
    """The selector for one value of a column, for example the slice called UPI."""
    if column.type == "dateTime":
        value = fig.as_time(value) or value
    left, right = of_column(table, column.name), literal(value)
    return {"data": [{"scopeId": {"Comparison": {"ComparisonKind": 0, "Left": left, "Right": right}}}]}


def container(name: str, box: Box, order: int, visual: dict[str, Any]) -> dict[str, Any]:
    x, y, w, h = (round(v, 2) for v in box)
    place = {"x": x, "y": y, "z": order * 1000, "height": h, "width": w, "tabOrder": order * 1000}
    return {"$schema": SCHEMA, "name": name, "position": place, "visual": visual}


# ---- words and marks


def words(paragraphs: Sequence[dict[str, Any]], alt: str = "") -> dict[str, Any]:
    """A text box without a frame."""
    bare = {
        "background": [rule(show=False)],
        "border": [rule(show=False)],
        "padding": [rule(top=0.0, bottom=0.0, left=0.0, right=0.0)],
    }
    if alt:
        bare["general"] = [rule(altText=alt)]
    general = [{"properties": {"paragraphs": list(paragraphs)}}]
    return {"visualType": "textbox", "objects": {"general": general}, "visualContainerObjects": bare}


def run(value: str, size: float, colour: str, *, style: str = "", font: str = FONT) -> dict[str, Any]:
    looks: dict[str, Any] = {"fontFamily": "Consolas" if style == "code" else font, "fontSize": f"{size:g}pt", "color": colour}
    looks |= {"bold": {"fontWeight": "bold"}, "italic": {"fontStyle": "italic"}}.get(style, {})
    return {"value": value, "textStyle": looks}


def bar(colour: str) -> dict[str, Any]:
    """A thin mark in one colour."""
    ours = {"id": "default"}
    return {
        "visualType": "shape",
        "objects": {
            "shape": [rule(tileShape="rectangle")],
            "fill": [rule(ours, fillColor=fill(colour), transparency=0.0)],
            "outline": [rule(ours, show=False)],
        },
        "visualContainerObjects": {
            "background": [rule(show=False)],
            "border": [rule(show=False)],
            "padding": [rule(top=0.0, bottom=0.0, left=0.0, right=0.0)],
        },
    }


# ---- charts


def kind_of(chart: Chart) -> str:
    """The kind that shows these numbers truthfully, which is nearly always the one that was asked for."""
    kind = chart.kind
    if kind == "pie":
        values = [v for v in chart.series[0].values if v]
        return "pie" if len(chart.series) == 1 and values and min(values) > 0 else "bar"
    if kind == "scatter" and any(fig.clean(x) is None for x in chart.x):
        return "column"
    if kind == "area" and len(chart.series) > 1:
        return "line"  # areas in front of each other hide one another
    if kind == "column" and not fig.in_order(chart.x) and max((len(fig.word(x)) for x in chart.x), default=0) * len(chart.x) > 110:
        return "bar"
    return kind


TYPES = {
    "bar": "clusteredBarChart",
    "column": "clusteredColumnChart",
    "line": "lineChart",
    "area": "areaChart",
    "stacked": "columnChart",
    "pie": "donutChart",
    "scatter": "scatterChart",
    "waterfall": "waterfallChart",
    "heatmap": "pivotTable",
}


def chart_visual(chart: Chart, kind: str, bound: Bound, theme: look.Theme, *, title: str, note: str, alt: str) -> dict[str, Any]:
    table, measures = bound.table.name, bound.measures
    units = WHOLE if any(m.dynamic for m in measures) else AUTO
    x = bound.table.column(bound.x)
    axis = shown(table, bound.x, active=True)
    values = [counted(m, m.at[1] if bound.split else n) for m, n in zip(measures, bound.names)]
    state: dict[str, Any] = {"Category": {"projections": [axis]}, "Y": {"projections": values}}
    objects: dict[str, Any] = {}
    if kind == "heatmap":
        rows = shown(table, bound.split) if bound.split else shown(table, bound.x)
        state = {"Rows": {"projections": [rows]}, "Values": {"projections": values[:1]}}
        if bound.split:
            state["Columns"] = {"projections": [shown(table, bound.x)]}
        objects = _heat(chart, measures[0], theme)
    elif kind == "scatter":
        state = {
            "Category": {"projections": [axis]},
            "X": {"projections": [counted(measures[0])]},
            "Y": {"projections": [counted(measures[1])]},
        }
        objects = _axes(theme, units, titles=True) | {"legend": [rule(show=bool(bound.split))]}
    else:
        few = len(chart.x) <= (14 if kind == "bar" else 12) and len(chart.series) == 1
        objects = _axes(theme, units, values=not (few and kind in ("bar", "column", "waterfall")), lines=kind != "waterfall")
        if kind in ("bar", "column", "waterfall", "stacked"):
            objects["labels"] = [rule(show=few, fontSize=11.0, color=fill(theme.ink), labelDisplayUnits=float(units))]
        if kind == "pie":
            objects = {
                "legend": [rule(show=False)],
                "slices": [rule(innerRadiusRatio=66)],
                "labels": [
                    rule(
                        show=True,
                        labelStyle="Category, percent of total" if shape.adds_up(chart.unit) else "Both",
                        fontSize=11.0,
                        color=fill(theme.ink),
                        labelDisplayUnits=float(units),
                        position="outside",
                    )
                ],
            }
        elif kind == "waterfall":
            colours = {"increaseFill": theme.up, "decreaseFill": theme.down, "totalFill": theme.total, "otherFill": theme.other}
            objects["sentimentColors"] = [rule(**{k: fill(v) for k, v in colours.items()})]
            objects["legend"] = [rule(show=False)]
        elif kind in ("line", "area"):
            if x.type == "dateTime":
                objects["categoryAxis"][0]["properties"]["axisType"] = expr("Scalar")
            objects["lineStyles"] = [rule(strokeWidth=2.5, showMarker=len(chart.x) == 1)]
        elif x.type == "dateTime":
            objects["categoryAxis"][0]["properties"]["axisType"] = expr("Categorical")
    if bound.split and kind != "heatmap":
        state["Series"] = {"projections": [shown(table, bound.split)]}
    if kind not in ("heatmap", "waterfall"):
        objects["dataPoint"] = _colours(chart, kind, bound, x, theme)
    if len(chart.series) > 1 and kind in ("line", "column", "bar", "stacked"):
        ends = kind == "line" and len(chart.series) <= 6
        objects["legend"] = [rule(show=not ends, position="Top", showTitle=False, labelColor=fill(theme.soft), fontSize=11.0)]
        if ends:  # each name stands at the end of its line, so nobody has to match colours
            objects["seriesLabels"] = [rule(show=True, seriesPosition="Right", textSize=11.0)]
    query: dict[str, Any] = {"queryState": state}
    if kind != "heatmap":
        by, up = bound.sort
        field = of_measure(measures[0]) if by == "value" else of_column(table, bound.x)
        query["sortDefinition"] = {"sort": [{"field": field, "direction": "Ascending" if up else "Descending"}], "isDefaultSort": False}
    return {
        "visualType": TYPES[kind],
        "query": query,
        "objects": objects,
        "visualContainerObjects": heading(title, note, alt),
        "drillFilterOtherVisuals": True,
    }


def heading(title: str, note: str, alt: str) -> dict[str, Any]:
    return {
        "title": [rule(show=True, text=title) if title else rule(show=False)],
        "subTitle": [rule(show=True, text=note) if note else rule(show=False)],
        "general": [rule(altText=alt)],
    }


def _axes(theme: look.Theme, units: int, *, values: bool = True, titles: bool = False, lines: bool = True) -> dict[str, Any]:
    text_of = {"fontSize": 11.0, "labelColor": fill(theme.faint), "showAxisTitle": titles, "titleColor": fill(theme.soft)}
    return {
        "categoryAxis": [rule(show=True, **({"gridlineShow": False} if lines else {}), **text_of)],
        "valueAxis": [rule(show=values, gridlineShow=values, gridlineColor=fill(theme.grid), labelDisplayUnits=float(units), **text_of)],
    }


def _colours(chart: Chart, kind: str, bound: Bound, x: Column, theme: look.Theme) -> list[dict[str, Any]]:
    """Colours in our fixed order. A colour belongs to a name, so it stays when a filter takes others away."""
    table = bound.table.name

    def pick(names: Sequence[str]) -> list[str]:
        out, slot = [], 0
        for name in names:
            other = shape.is_other(name) or slot >= len(theme.series)
            out.append(theme.other if other else theme.series[slot])
            slot += not other
        return out

    if kind == "pie":
        return [rule(one_of(table, x, name), fill=fill(c)) for name, c in zip(bound.labels, pick(bound.labels))]
    if bound.split:
        split = bound.table.column(bound.split)
        return [rule(one_of(table, split, name), fill=fill(c)) for name, c in zip(bound.names, pick(bound.names))]
    if len(bound.measures) > 1 and kind != "scatter":
        pairs = zip(bound.measures, pick(bound.names))
        return [rule({"metadata": f"{FIGURES}.{m.name}"}, fill=fill(c)) for m, c in pairs]
    hits = [i for i, v in enumerate(chart.x) if any(fig.same(v, p) for p in chart.highlight)]
    if hits and kind in ("bar", "column", "stacked"):
        rows = bound.labels or chart.x
        return [
            rule(defaultColor=fill(theme.rest)),
            *[rule(one_of(table, x, rows[i]), fill=fill(theme.one)) for i in hits if i < len(rows)],
        ]
    return [rule(defaultColor=fill(theme.one))]


def _heat(chart: Chart, measure: Measure, theme: look.Theme) -> dict[str, Any]:
    """A matrix whose cells get darker with the number. The darkest still carries dark text."""
    known = [v for s in chart.series for v in s.values if v is not None]
    ways = bool(known) and min(known) < 0 < max(known)
    name = f"{FIGURES}.{measure.name}"
    least, most = theme.heat[0], theme.heat[1]

    def stop(colour: str, value: float | None = None) -> dict[str, Any]:
        return {"color": literal(colour)} | ({"value": literal(value)} if value is not None else {})

    blank = {"nullColoringStrategy": {"strategy": literal("noColor")}}
    if ways:
        far = max(-min(known), max(known))
        low, high = look.mix(theme.surface, theme.down, 0.55), look.mix(theme.surface, theme.up, 0.55)
        ramp = {"linearGradient3": {"min": stop(low, -float(far)), "mid": stop(theme.middle, 0.0), "max": stop(high, float(far)), **blank}}
    else:
        ramp = {"linearGradient2": {"min": stop(least), "max": stop(most), **blank}}
    colour = {"solid": {"color": {"expr": {"FillRule": {"Input": {"SelectRef": {"ExpressionName": name}}, "FillRule": ramp}}}}}
    every = {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": name}
    head = {"fontColor": fill(theme.soft), "backColor": fill(theme.surface), "fontSize": 11.0}
    return {
        "columnHeaders": [rule(columnAdjustment="growToFit", autoSizeColumnWidth=True, alignment="Center", **head)],
        "rowHeaders": [rule(**head)],
        "values": [
            rule(fontColorPrimary=fill(theme.ink), fontColorSecondary=fill(theme.ink), fontSize=12.0),
            rule(every, backColor=colour),
        ],
        "subTotals": [rule(rowSubtotals=False, columnSubtotals=False)],
        "grid": [rule(rowPadding=9, gridHorizontal=False, gridVertical=False)],
    }


def card(measure: Measure, theme: look.Theme, *, title: str, note: str, alt: str) -> dict[str, Any]:
    ours = {"id": "default"}
    units = WHOLE if measure.dynamic else AUTO
    return {
        "visualType": "cardVisual",
        "query": {"queryState": {"Data": {"projections": [counted(measure)]}}},
        "objects": {
            "value": [rule(ours, fontSize=30.0, fontColor=fill(theme.ink), horizontalAlignment="left", labelDisplayUnits=float(units))],
            "label": [rule(ours, show=False)],
            "layout": [rule(ours, paddingUniform=0.0)],
            "padding": [rule(ours, paddingUniform=0.0)],
            "outline": [rule(ours, show=False)],
            "fillCustom": [rule(ours, show=False)],
        },
        "visualContainerObjects": heading(title, note, alt),
        "drillFilterOtherVisuals": True,
    }


def table_visual(
    table: ModelTable, theme: look.Theme, *, title: str = "", note: str = "", alt: str = "", wide: dict[str, float] | None = None
) -> dict[str, Any]:
    """The rows as they are. Columns that add up get a total, and the others don't."""
    seen = [c for c in table.columns if not c.hidden and c.name != ROW]
    numbered = next((c for c in table.columns if c.name == ROW), None)
    projections, total = [], False
    for column in ([numbered] if numbered else []) + seen:
        if adds(column) and not wide:
            total = True
            name = f"Sum({table.name}.{column.name})"
            field = {"Aggregation": {"Expression": of_column(table.name, column.name), "Function": 0}}
            projections.append({"field": field, "queryRef": name, "nativeQueryRef": f"Sum of {column.name}", "displayName": column.name})
        else:
            projections.append(shown(table.name, column.name))
    order = (numbered, True) if numbered else order_of(seen)
    query: dict[str, Any] = {"queryState": {"Values": {"projections": projections}}}
    if order:
        column, up = order
        field = of_column(table.name, column.name)
        if adds(column) and not wide:
            field = {"Aggregation": {"Expression": field, "Function": 0}}
        query["sortDefinition"] = {"sort": [{"field": field, "direction": "Ascending" if up else "Descending"}], "isDefaultSort": False}
    head: dict[str, Any] = {
        "fontColor": fill(theme.soft),
        "backColor": fill(theme.surface),
        "fontSize": 11.0,
        "bold": True,
        "wordWrap": True,
    }
    if not wide:
        head |= {"columnAdjustment": "growToFit", "autoSizeColumnWidth": True}
    objects = {
        "columnHeaders": [rule(**head)],
        "values": [rule(fontSize=11.0, wordWrap=bool(wide))],
        "total": [rule(totals=total)],
        "grid": [rule(rowPadding=5, gridVertical=False, gridHorizontal=True, gridHorizontalColor=fill(theme.grid))],
    }
    if wide:
        objects["columnWidth"] = [rule({"metadata": f"{table.name}.{name}"}, value=width) for name, width in wide.items()]
    return {
        "visualType": "tableEx",
        "query": query,
        "objects": objects,
        "visualContainerObjects": heading(title, note, alt),
        "drillFilterOtherVisuals": True,
    }


def fewer(chart: Chart, kind: str) -> tuple[list[Series], str]:
    """At most eight series, except in a heat map, where each is a row."""
    if kind == "heatmap":
        return chart.series, ""
    return office.fewer(chart.series, kind == "stacked" or (kind in ("column", "bar") and shape.adds_up(chart.unit)))


def key(*parts: object) -> str:
    return text.short_key(*parts)
