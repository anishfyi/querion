"""The pages of the report: the figures first, then one page for each finding, then the queries."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from querion.outputs import draw, look, office, prose, shape
from querion.outputs import figures as fig
from querion.outputs.pbi import data, text, visuals
from querion.outputs.pbi.model import Column, Model, ModelTable
from querion.outputs.pbi.source import Connection
from querion.outputs.pbi.visuals import STRONG, Box, run, words
from querion.outputs.slides_words import _roomy, _size
from querion.types import Chart, Report, Section, Series, Table

HOME = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/"
WIDE, TALL, EDGE = 1280, 720, 48
ROOM = WIDE - 2 * EDGE
TOP, FOOT = 128, 664  # where content starts and ends
CARDS = 8  # figures on one page


class Pages:
    def __init__(
        self, report: Report, model: Model, tables: Sequence[Table], connect: Mapping[str, Connection], theme: look.Theme, numbers: str
    ) -> None:
        self.report, self.model, self.connect, self.theme, self.numbers = report, model, connect, theme, numbers
        self.files: dict[str, Any] = {}
        self.order: list[str] = []
        self.names: set[str] = set()
        self.known = {t.id: t for t in [*tables, *(s.table for s in report.sections if s.table)] if t.id and t.columns}
        self.held: dict[int, ModelTable] = {}
        self.now: list[tuple[Box, dict[str, Any]]] = []

    def table(self, table: Table, name: str) -> ModelTable:
        """The model's table for this result. Two charts on one result share it."""
        found = self.held.get(id(table)) or data.add_table(self.model, table, table.title or name, self.connect)
        self.held[id(table)] = found
        return found

    def make(self) -> dict[str, Any]:
        """Every file under definition/pages, by its path."""
        figures, rest = [], []
        for section in self.report.sections:
            chart = shape.tidy(section.chart) if section.chart else None
            if chart and chart.series and (chart.kind == "number" or (len(chart.series) == 1 and len(chart.x) == 1)) and not section.table:
                figures.append((section, chart))
            else:
                rest.append((section, chart))
        self._summary(figures[:CARDS], [s for s, _ in rest])
        for i in range(CARDS, len(figures), CARDS):
            self._head("More figures")
            self._cards(figures[i : i + CARDS], TOP)
            self._end("More figures")
        for section, chart in rest:
            self._section(section, chart)
        if self.report.queries:
            self._queries()
        self.files["pages.json"] = {
            "$schema": f"{HOME}pagesMetadata/1.0.0/schema.json",
            "pageOrder": self.order,
            "activePageName": self.order[0],
        }
        return self.files

    # -- one page

    def _put(self, x: float, y: float, w: float, h: float, visual: dict[str, Any]) -> None:
        self.now.append(((x, y, w, h), visual))

    def _end(self, title: str) -> None:
        shown = text.unique(text.line(title, 46) or "Page", self.names, 50)
        name = visuals.key(self.report.title, "page", shown)
        page = {
            "$schema": f"{HOME}page/2.0.0/schema.json",
            "name": name,
            "displayName": shown,
            "displayOption": "FitToPage",
            "height": TALL,
            "width": WIDE,
            "objects": {
                part: [visuals.rule(color=visuals.fill(self.theme.surface), transparency=0.0)] for part in ("background", "outspace")
            },
        }
        self.files[f"{name}/page.json"] = page
        for i, (box, visual) in enumerate(self.now):
            own = visuals.key(name, i, visual["visualType"])
            self.files[f"{name}/visuals/{own}/visual.json"] = visuals.container(own, box, i + 1, visual)
        self.order.append(name)
        self.now = []

    def _head(self, title: str, below: str = "") -> None:
        """The finding as the title, below a short gold rule, with at most one line under it."""
        title = text.line(title)
        self._put(EDGE, 34, 44, 4, visuals.bar(look.GOLD))
        size = _size(title, ROOM * 0.75, 1, 28, 21)
        one = _roomy(title, size, True) < ROOM * 0.75 * 0.96
        size = size if one else _size(title, ROOM * 0.75, 2, 18, 12)  # a box that is too small gets a scroll bar
        lines = [_paragraph([run(title, size, self.theme.ink, font=STRONG)])]
        if below:
            lines.append(_paragraph([run(below, 12, self.theme.faint)]))
        self._put(EDGE, 44, ROOM, 104 if below else TOP - 16 - 44, words(lines, title))

    def _foot(self, parts: Sequence[str]) -> None:
        said = ". ".join(p.strip().rstrip(".") for p in parts if p.strip())
        if said:
            line = _paragraph([run(f"{said}.", 9, self.theme.faint)])
            self._put(EDGE, 676, ROOM, 30, words([line]))

    def _said(self, said: str, size: float = 12) -> list[dict[str, Any]]:
        """The text of a section as paragraphs, with its bold words and lists."""
        out = []
        count = 0
        for block in prose.blocks(said):
            count = count + 1 if block.kind == "ol" else 0
            mark = {"li": "\u2022  ", "ol": f"{count}.  "}.get(block.kind, "")
            runs = [run(mark, size, self.theme.faint)] if mark else []
            for span in block.spans:
                runs.append(run(span.text, size, self.theme.soft, style=span.style))
            out += [_paragraph(runs), _paragraph([run(" ", size / 2, self.theme.soft)])]
        return out[:-1]

    # -- the kinds of page

    def _summary(self, figures: list[tuple[Section, Chart]], rest: list[Section]) -> None:
        r = self.report
        about = [text.line(a) for a in (r.company, r.subtitle) if a.strip()]
        if r.as_of:
            about.append(f"{'as' if about else 'As'} of {fig.moment(r.as_of)}")
        self._head(r.title or "Report", ", ".join(about))
        y = self._cards(figures, 152) if figures else 152
        if rest and y < FOOT - 90:
            lines = [_paragraph([run("What this report says", 13, self.theme.ink, font=STRONG)])]
            found = [text.line(s.heading, 150) for s in rest if s.heading.strip()]
            lines += [_paragraph([run(f"{i}.  ", 12, self.theme.faint), run(one, 12, self.theme.soft)]) for i, one in enumerate(found, 1)]
            self._put(EDGE, y + 14, ROOM, FOOT - y - 14, words(lines))
        self._foot([self._sources()])
        self._end("Summary")

    def _cards(self, figures: list[tuple[Section, Chart]], y: float) -> float:
        across = min(4, len(figures)) if len(figures) != 5 else 3
        gap, tall = 20, 148
        w = (ROOM - gap * (across - 1)) / across
        for i, (section, chart) in enumerate(figures):
            row, column = divmod(i, across)
            title = text.line(section.heading or chart.title)
            measure = data.add_figure(self.model, chart, title, self.numbers)
            visual = visuals.card(measure, self.theme, title=title, note=_beside(chart, self.numbers), alt=draw.alt(chart, self.numbers))
            self._put(EDGE + column * (w + gap), y + row * (tall + gap), w, tall, visual)
        return y + ((len(figures) - 1) // across + 1) * (tall + gap)

    def _section(self, section: Section, chart: Chart | None) -> None:
        heading = section.heading or (chart.title if chart else "") or (section.table.title if section.table else "") or "Section"
        self._head(heading)
        table = section.table if section.table and section.table.columns else None
        drawn = chart if chart and chart.series else None
        said = self._said(section.text)
        x, w = float(EDGE), float(ROOM)
        if chart and not drawn:
            said.append(_paragraph([run("There were no values to draw.", 12, self.theme.faint)]))
        if said and (drawn or table):
            beside = 288.0
            self._put(EDGE, TOP + 8, beside, FOOT - TOP - 8, words(said))
            x, w = EDGE + beside + 32, ROOM - beside - 32
        elif said:
            self._put(EDGE, TOP + 8, min(ROOM, 900), FOOT - TOP - 8, words(self._said(section.text, 14) or said))
        tall = FOOT - TOP
        notes = []
        if drawn:
            h = tall * 0.56 if table else tall
            visual, note = self._chart(drawn, heading)
            notes.append(note)
            self._put(x, TOP, w, h - (12 if table else 0), visual)
            if table:
                self._rows(table, heading, x, TOP + h, w, tall - h)
        elif table:
            self._rows(table, heading, x, TOP, w, tall)
        origin = table.source if table else self._source_of(drawn)
        when = f"As of {fig.moment(self.report.as_of)}" if self.report.as_of else ""
        self._foot([f"Source: {text.line(origin)}" if origin else self._sources(), when, *notes])
        self._end(heading)

    def _rows(self, table: Table, heading: str, x: float, y: float, w: float, h: float) -> None:
        held = self.table(table, heading)
        title = "" if text.line(table.title) in ("", text.line(heading)) else text.line(table.title)
        alt = f"Table. {title or heading}. {fig.full(len(table.rows))} rows."
        self._put(x, y, w, h, visuals.table_visual(held, self.theme, title=title, alt=alt))

    def _chart(self, chart: Chart, heading: str) -> tuple[dict[str, Any], str]:
        kind = visuals.kind_of(chart)
        series, note = visuals.fewer(chart, kind)
        chart = Chart(**{**vars(chart), "series": series})
        if kind == "waterfall":
            steps = [s for i, s in enumerate(shape.steps(chart)) if i == 0 or s[3] != "total"]
            chart.x, chart.series = [s[0] for s in steps], [Series(chart.series[0].name or "Change", [s[4] for s in steps])]
        elif kind == "pie":
            parts = office.parts(chart)
            chart.x, chart.series = [p[0] for p in parts], [Series(chart.series[0].name, [p[1] for p in parts])]
        bound = self._bind(chart, kind, heading)
        title = "" if text.line(chart.title).casefold() == text.line(heading).casefold() else text.line(chart.title)
        under = ", ".join(p for p in (fig.split_unit(chart.unit)[2].capitalize(), text.line(chart.note)) if p)
        alt = draw.alt(chart, self.numbers)
        return visuals.chart_visual(chart, kind, bound, self.theme, title=title, note=under, alt=alt), note

    def _bind(self, chart: Chart, kind: str, heading: str) -> data.Bound:
        """On the table that the chart came from if it holds the same numbers, else on a table of its own."""
        name = text.line(chart.title) or heading
        if kind == "scatter":
            return data.add_points(self.model, chart, name, self.numbers)
        came = self.known.get(chart.table)
        if came and kind not in ("waterfall", "pie"):
            found = data.fit(chart, data.columns_of(came))
            if found:
                return data.bind(self.model, chart, self.table(came, name), found, self.numbers)
        words = [s.name for s in chart.series if s.name]
        times = fig.times(chart.x)
        if len(chart.series) == 1 and words and (chart.x_title or times):
            name = f"{words[0]} by {(chart.x_title or data.rhythm(times or [])).lower()}"
        return data.add_chart(self.model, chart, name, self.numbers)

    def _queries(self) -> None:
        """Every query, so that a person can check each number."""
        self._head("The queries behind these numbers")
        rows = [[i, q.source, q.text.strip()[:30_000], q.rows, round(q.seconds, 2)] for i, q in enumerate(self.report.queries, 1)]
        table = _plain_table("Queries", ["No", "Source", "Query", "Rows", "Seconds"], rows, "What Querion read for this report.")
        self.model.add(table)
        widths = {"No": 50.0, "Source": 130.0, "Query": 820.0, "Rows": 80.0, "Seconds": 80.0}
        self._put(
            EDGE, TOP - 16, ROOM, FOOT - TOP + 16, visuals.table_visual(table, self.theme, alt=f"Table. {len(rows)} queries.", wide=widths)
        )
        self._foot(["Querion only reads. It never changes data"])
        self._end("Queries")

    # -- small print

    def _source_of(self, chart: Chart | None) -> str:
        if not chart or not chart.table:
            return ""
        held = self.known.get(chart.table)
        return held.source if held else next((q.source for q in self.report.queries if q.table == chart.table), "")

    def _sources(self) -> str:
        names = list(dict.fromkeys(text.line(q.source) for q in self.report.queries if q.source))
        return f"Source: {', '.join(names)}" if names else ""


def _paragraph(runs: list[dict[str, Any]]) -> dict[str, Any]:
    return {"textRuns": runs, "horizontalTextAlignment": "left"}


def _plain_table(name: str, heads: Sequence[str], rows: Sequence[Sequence[Any]], about: str) -> ModelTable:
    columns = []
    for i, head in enumerate(heads):
        kind, values, _ = data.typed([row[i] for row in rows], head)
        columns.append(Column(head, type=kind, form={"int64": "#,0", "double": "#,0.00"}.get(kind, ""), values=values))
    return ModelTable(name, columns, data.rows_in_file(columns), about)


def _beside(chart: Chart, numbers: str) -> str:
    """The line below a figure: how it changed, and the period."""
    values = [(x, v) for x, v in zip(chart.x, chart.series[0].values) if v is not None]
    said = ""
    if len(values) > 1 and chart.kind == "number":
        (_, now), (then_x, then) = values[0], values[1]
        name = fig.long_label(then_x)
        name = name[:1].lower() + name[1:] if name[1:2].islower() or name[1:2] == " " else name  # "the 8 weeks before", but "Q3"
        before = fig.full(then, chart.unit, numbers=numbers) + (f", {name}" if name else "")
        if chart.unit.strip() == "%":
            change = f"{fig.full(abs(round(now - then, 1)))} points"
        elif then:
            change = fig.short(abs(now - then) / abs(then) * 100, "%")
        else:
            change = ""
        way = "Up" if now > then else "Down"
        said = f"No change from {before}" if now == then else f"{way} {change} from {before}" if change else f"Before: {before}"
    return ". ".join(p for p in (said, text.line(chart.note)) if p)
