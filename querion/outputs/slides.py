"""A report as a PowerPoint deck that people can go on working with.

Every chart is a native one with its numbers behind it, so it can be edited in PowerPoint,
Keynote and Google Slides. One idea a slide: the finding is the title, the source and the
period stand in small print, and the queries are on the last slide. Titles are real titles,
colours and fonts sit in the theme, and each chart carries its description for screen readers.

The deck is set in Arial. Our own two fonts are on few machines, and a preview on a phone puts
Times in their place. A company that has other fonts everywhere can name them in the settings.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from lxml import etree
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from querion.outputs import figures as fig
from querion.outputs import look, prose, shape
from querion.outputs.dashboard import file_name, label
from querion.outputs.slides_charts import Charts
from querion.outputs.slides_words import CODE, EDGE, FOOT, WIDE, D, L, _colour, _cut, _roomy, _size
from querion.types import Chart, File, Query, Report, Section, Table

proof = "Our tests read each deck back with a program. They don't open it in PowerPoint"

MEDIA = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
ROWS, COLUMNS = 12, 7


def build(
    report: Report,
    folder: Path,
    *,
    numbers: str = "",
    heading_font: str = "Arial",
    body_font: str = "Arial",
    name: str = "",
) -> File:
    """Write the deck. A company can put its own fonts in with `heading_font` and `body_font`."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name or file_name(report.title, 'report')}.pptx"
    _Deck(report, fig.grouping(numbers), heading_font, body_font).save(path)
    return File(path.name, path, MEDIA)


class _Deck(Charts):
    def __init__(self, report: Report, numbers: str, heading: str, body: str) -> None:
        self.report, self.numbers, self.heading, self.body = report, numbers, heading, body
        self.deck = Presentation()
        self.deck.slide_width, self.deck.slide_height = Inches(13.333), Inches(7.5)
        core = self.deck.core_properties
        core.title, core.subject = prose.clean(report.title)[:250], prose.clean(report.subtitle)[:250]
        core.author, core.keywords = prose.clean(report.company or "Querion")[:250], "Querion"
        if report.as_of:
            core.created = core.modified = report.as_of.replace(tzinfo=None)
        self._theme()
        self._layouts()
        self.count, self.top = 0, 1.72  # the top is where the content starts, under one or two lines of title

    def save(self, path: Path) -> None:
        self._cover()
        figures = [s for s in self.report.sections if s.chart and self._is_figure(s.chart)]
        for i in range(0, len(figures), 4):
            self._figures(figures[i : i + 4])
        for section in self.report.sections:
            if section in figures:
                continue
            if section.chart:
                self._chart_slide(section, section.chart)
            elif section.table and section.table.columns:
                self._table_slide(section, section.table)
            elif section.heading or section.text:
                self._words_slide(section)
        self._queries()
        self.deck.save(str(path))

    def _theme(self) -> None:
        """Our colours and fonts in the theme, so that what people add later matches."""
        part = self.deck.slide_master.part.part_related_by(RT.THEME)
        root = etree.fromstring(part.blob)
        space = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
        root.set("name", "Querion")
        colours = dict(zip(("dk1", "lt1", "dk2", "lt2"), (look.BLACK, look.PAPER, L.soft, look.CREAM)))
        colours |= {f"accent{i + 1}": c for i, c in enumerate(L.series[:6])} | {"hlink": look.DEEP_GOLD, "folHlink": L.soft}
        scheme = root.find(".//a:clrScheme", space)
        scheme.set("name", "Querion")
        for name, colour in colours.items():
            slot = scheme.find(f"a:{name}", space)
            for old in list(slot):
                slot.remove(old)
            etree.SubElement(slot, qn("a:srgbClr")).set("val", colour[1:].upper())
        root.find(".//a:fontScheme", space).set("name", "Querion")
        for which, font in (("majorFont", self.heading), ("minorFont", self.body)):
            root.find(f".//a:{which}/a:latin", space).set("typeface", font)
        part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

    def _layouts(self) -> None:
        """Two layouts of our own from the plain ones: a dark cover, and a finding with its title."""
        master = self.deck.slide_master
        layouts = list(self.deck.slide_layouts)
        self.cover, self.finding = layouts[0], layouts[5]
        for layout in layouts:
            if layout not in (self.cover, self.finding):
                self.deck.slide_layouts.remove(layout)
        self.cover.name, self.finding.name = "Cover", "Finding"
        styles = master._element.find(qn("p:txStyles")).find(qn("p:titleStyle"))
        level = styles.find(qn("a:lvl1pPr"))
        level.set("algn", "l")
        spacing = level.find(qn("a:lnSpc"))
        if spacing is None:
            spacing = etree.SubElement(level, qn("a:lnSpc"))
            level.insert(0, spacing)
        for old in list(spacing):
            spacing.remove(old)
        etree.SubElement(spacing, qn("a:spcPct")).set("val", "92000")
        level.find(qn("a:defRPr")).set("sz", "3600")
        for holder in (master, self.cover, self.finding):
            for item in list(holder.placeholders):
                kind = item.placeholder_format.type
                if kind is not None and kind.name in ("DATE", "FOOTER", "SLIDE_NUMBER"):
                    item._element.getparent().remove(item._element)
        for holder in (master, self.finding):
            title = next(p for p in holder.placeholders if p.placeholder_format.type.name in ("TITLE", "CENTER_TITLE"))
            self._place(title, EDGE, 0.5, WIDE, 1.12)
            title.text_frame.vertical_anchor = MSO_ANCHOR.TOP
            self._tight(title.text_frame)
        self.cover.background.fill.solid()
        self.cover.background.fill.fore_color.rgb = _colour(look.BLACK)
        for item in self.cover.placeholders:
            first = item.placeholder_format.type.name in ("TITLE", "CENTER_TITLE")
            self._place(item, EDGE, 1.7 if first else 4.05, 10.6, 2.2 if first else 0.9)
            item.text_frame.vertical_anchor = MSO_ANCHOR.BOTTOM if first else MSO_ANCHOR.TOP
            self._tight(item.text_frame)

    def _new(self, title: str, notes: str = "", dark: bool = False) -> Any:
        slide = self.deck.slides.add_slide(self.finding)
        self.count += 1
        words = " ".join(prose.clean(title).split())
        frame = slide.shapes.title.text_frame
        run = frame.paragraphs[0].add_run()
        run.text = words
        size = _size(words, WIDE * 72, 2, 34, 20)
        self.top = 1.72 if _roomy(words, size, True) > WIDE * 72 * 0.97 else 1.36
        run.font.size, run.font.bold = Pt(size), True
        run._r.get_or_add_rPr().set("spc", "-30")
        run.font.color.rgb = _colour(look.CREAM if dark else look.BLACK)
        if dark:
            slide.background.fill.solid()
            slide.background.fill.fore_color.rgb = _colour(look.BLACK)
        if notes:
            slide.notes_slide.notes_text_frame.text = prose.clean(notes)
        return slide

    @staticmethod
    def _rule(slide: Any, x: float, y: float, w: float, colour: str) -> None:
        line = slide.shapes.add_connector(1, Inches(x), Inches(y), Inches(x + w), Inches(y))
        line.line.color.rgb, line.line.width = _colour(colour), Pt(0.75)
        line.name = "Rule"
        style = line._element.find(qn("p:style"))  # it would bring a shadow with it
        if style is not None:
            line._element.remove(style)

    def _small_print(self, slide: Any, words: str, dark: bool = False) -> None:
        """The source and the period at the foot, and the number of the slide."""
        theme = D if dark else L
        self._rule(slide, EDGE, 6.84, WIDE, theme.grid)
        words = " ".join(words.split())
        self._line(self._text(slide, EDGE, 6.94, WIDE - 1, 0.3), _cut(words, (WIDE - 1.6) * 72, 10.5), 10.5, theme.faint, first=True)
        frame = self._text(slide, EDGE + WIDE - 0.9, 6.94, 0.9, 0.3)
        paragraph = frame.paragraphs[0]
        paragraph.alignment = PP_ALIGN.RIGHT
        field = etree.SubElement(paragraph._p, qn("a:fld"))
        field.set("id", "{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}")
        field.set("type", "slidenum")
        style = etree.SubElement(field, qn("a:rPr"))
        style.set("lang", "en-GB")
        style.set("sz", "1050")
        fill = etree.SubElement(etree.SubElement(style, qn("a:solidFill")), qn("a:srgbClr"))
        fill.set("val", theme.faint[1:].upper())
        etree.SubElement(field, qn("a:t")).text = str(self.count)

    def _origin(self, section: Section) -> str:
        """Source and period of one slide."""
        ids = {i for i in ((section.table.id if section.table else ""), (section.chart.table if section.chart else "")) if i}
        named = [q.source for q in self.report.queries if q.table in ids and q.source]
        if section.table and section.table.source:
            named.append(section.table.source)
        names = list(dict.fromkeys(named)) or list(dict.fromkeys(q.source for q in self.report.queries if q.source))
        parts = [f"Source: {', '.join(names)}" if names else "", (section.chart.note if section.chart else "") or self.report.subtitle]
        if self.report.as_of:
            parts.append(f"Read on {fig.moment(self.report.as_of)}")
        return ". ".join(p.strip().rstrip(".") for p in parts if p.strip()) + "."

    def _notes(self, section: Section) -> str:
        ids = {i for i in ((section.table.id if section.table else ""), (section.chart.table if section.chart else "")) if i}
        queries = [q.text for q in self.report.queries if q.table in ids]
        if section.table and section.table.query and section.table.query not in queries:
            queries.append(section.table.query)
        return "\n\n".join(p for p in (prose.plain(section.text), *(f"Query:\n{q}" for q in queries)) if p)

    def _cover(self) -> None:
        slide = self.deck.slides.add_slide(self.cover)
        self.count += 1
        report = self.report
        title = " ".join(prose.clean(report.title).split())
        run = slide.shapes.title.text_frame.paragraphs[0].add_run()
        run.text = title
        size = 66
        while size > 24 and -(-_roomy(title, size, True) // (10.6 * 72 * 0.88)) * size * 0.95 > 2.2 * 72:
            size -= 2
        run.font.size, run.font.color.rgb, run.font.bold = Pt(size), _colour(look.CREAM), True
        run._r.get_or_add_rPr().set("spc", "-100")
        under = next(p for p in slide.placeholders if p.placeholder_format.idx == 1)
        if report.subtitle:
            paragraph = under.text_frame.paragraphs[0]
            paragraph.alignment = PP_ALIGN.LEFT
            run = paragraph.add_run()
            run.text = prose.clean(report.subtitle)
            run.font.size, run.font.color.rgb = Pt(22), _colour(D.soft)
        else:
            under._element.getparent().remove(under._element)
        if report.company:
            self._line(self._text(slide, EDGE, 0.62, 9, 0.4), report.company, 16, look.CREAM, bold=True, first=True)
        self._skyline(slide)
        if report.as_of:
            self._line(
                self._text(slide, EDGE + WIDE - 5, 0.65, 5, 0.4),
                f"Numbers as of {fig.moment(report.as_of)}",
                13,
                look.GOLD,
                align=PP_ALIGN.RIGHT,
                first=True,
            )

    def _skyline(self, slide: Any) -> None:
        """The first series of the report as a quiet row of bars along the foot of the cover."""
        for section in self.report.sections:
            chart = shape.tidy(section.chart) if section.chart else None
            if chart and chart.kind in ("column", "line", "area", "bar", "stacked") and chart.series:
                values = [max(0.0, v or 0.0) for v in chart.series[0].values][:40]
                if len(values) >= 4 and max(values) > 0:
                    break
        else:
            return
        slot = 13.333 / len(values)
        for i, value in enumerate(values):
            tall = 1.75 * value / max(values)
            bar = slide.shapes.add_shape(
                MSO_SHAPE.RECTANGLE, Inches(slot * i + slot * 0.14), Inches(7.5 - tall), Inches(slot * 0.72), Inches(tall)
            )
            bar.fill.solid()
            bar.fill.fore_color.rgb = _colour(look.GOLD if i == len(values) - 1 else "#2b261b")
            bar.line.fill.background()
            bar.shadow.inherit = False
            bar._element.nvSpPr.cNvPr.set("descr", "")
            bar.name = "Decoration"

    def _is_figure(self, chart: Chart) -> bool:
        data = shape.tidy(chart)
        return chart.kind == "number" or (len(data.series) == 1 and len(data.x) == 1 and chart.kind != "heatmap")

    def _figures(self, sections: list[Section]) -> None:
        """Up to four big numbers on black."""
        one = len(sections) == 1
        title = sections[0].heading or sections[0].chart.title if one else "At a glance"  # type: ignore[union-attr]
        slide = self._new(title, "\n\n".join(filter(None, (self._notes(s) for s in sections))), dark=True)
        each = WIDE / len(sections)
        room, y, most = (each - 0.35) * 72, 2.35, 130 if one else 54
        found = []
        for section in sections:
            chart = shape.tidy(section.chart)  # type: ignore[arg-type]
            values = chart.series[0].values if chart.series else []
            at = next((k for k, v in enumerate(values) if v is not None), 0)
            value = values[at] if values else None
            whole = fig.full(value, chart.unit, numbers=self.numbers) or "No value"
            big = whole if _roomy(whole, 80 if one else 44, True) <= room else fig.short(value, chart.unit, numbers=self.numbers)
            found.append((section, chart, values, at, whole, big))
        size = min(_size(f[5], room, 1, most, 28) for f in found)
        for i, (section, chart, values, at, whole, big) in enumerate(found):
            x, word = EDGE + each * i, fig.split_unit(chart.unit)[2]
            if not one:
                name = self._text(slide, x, y, each - 0.35, 0.6, anchor=MSO_ANCHOR.BOTTOM)
                self._line(name, section.heading or chart.title, 17, D.soft, bold=True, first=True)
                self._rule(slide, x, y + 0.78, each - 0.35, D.axis)
            tall = size * 1.12 / 72
            frame = self._text(slide, x, y + (0.0 if one else 0.95), each - 0.35, tall, wrap=False)
            self._line(frame, big, size, look.CREAM, bold=True, font="+mj-lt", first=True)
            frame = self._text(slide, x, y + (0.2 if one else 1.05) + tall, each - 0.35, 2)
            lines = []
            if word:
                lines.append((word, 16, look.CREAM))
            if big != whole:
                lines.append((whole, 15, D.soft))
            if chart.note:
                lines.append((chart.note, 14, D.faint))
            for x_value, v in list(zip(chart.x, values))[at + 1 :][:3]:
                if v is not None and x_value not in ("", None):
                    lines.append((f"{fig.long_label(x_value)}: {fig.full(v, chart.unit, numbers=self.numbers)}", 14, D.soft))
            for k, (words, points, colour) in enumerate(lines):
                self._line(frame, words, points, colour, first=k == 0, after=5)
            if one and section.text:
                self._blocks(frame, prose.blocks(section.text)[:3], 17, D.soft, start=not lines, strong=look.CREAM)
        self._small_print(slide, self._origin(sections[0] if one else Section("")), dark=True)

    def _chart_slide(self, section: Section, chart: Chart) -> None:
        data = shape.tidy(chart)
        slide = self._new(section.heading or chart.title or "Untitled", self._notes(section))
        x, w = EDGE, WIDE
        y = self.top
        blocks = prose.blocks(section.text)
        if blocks:
            shown = self._fitting(blocks, 3.35 * 72, (FOOT - self.top) * 72, 16)
            self._blocks(self._text(slide, EDGE, self.top + 0.02, 3.35, FOOT - self.top), shown, 16, L.soft, start=True, strong=L.ink)
            x, w = EDGE + 3.85, WIDE - 3.85
        caption = chart.title if section.heading and _bare(chart.title) != _bare(section.heading) else ""
        unit = data.y_title or fig.split_unit(data.unit)[2]
        ring = data.kind == "pie" and data.series and all((v or 0) >= 0 for v in data.series[0].values) and any(data.series[0].values)
        if caption or (unit and not ring):
            frame = self._text(slide, x, y, w, 0.32)
            spans = [prose.Span(caption, "bold")] if caption else []
            if unit:
                spans.append(prose.Span(f", {unit}" if caption else unit[:1].upper() + unit[1:]))
            self._line(frame, spans, 13, L.faint, first=True)
            y += 0.42
        if not data.series or not data.x:
            self._line(self._text(slide, x, y + 1, w, 0.5), "There is nothing to draw for this.", 18, L.faint, first=True)
        elif data.kind == "heatmap":
            self._heat(slide, data, x, y, w, FOOT - y)
        elif ring:
            self._pie(slide, data, x, y, w, FOOT - y)
        else:
            self._native(slide, data, x, y, w, FOOT - y)
        self._small_print(slide, self._origin(section))

    def _words_slide(self, section: Section) -> None:
        blocks = self._pieces(prose.blocks(section.text), 9.2 * 72, (FOOT - 1.72) * 72, 21)
        first = True
        while blocks or first:
            slide = self._new(section.heading or self.report.title, self._notes(section) if first else "")
            shown = self._fitting(blocks, 9.2 * 72, (FOOT - self.top) * 72, 21)
            if shown:
                self._blocks(self._text(slide, EDGE, self.top + 0.05, 9.2, FOOT - self.top), shown, 21, L.soft, start=True, strong=L.ink)
            blocks = blocks[len(shown) :]
            self._small_print(slide, self._origin(section))
            first = False

    def _table_slide(self, section: Section, table: Table) -> None:
        slide = self._new(section.heading or table.title or "Table", self._notes(section))
        y = self.top
        blocks = self._fitting(prose.blocks(section.text), WIDE * 72, 60, 15)
        if blocks:
            self._blocks(self._text(slide, EDGE, y, WIDE, 0.7), blocks, 15, L.soft, start=True, strong=L.ink)
            y += 0.42 * len(blocks) + 0.12
        columns, rows = table.columns[:COLUMNS], table.rows
        most = min(ROWS, int((FOOT - y - 0.3) / 0.37) - 1)
        shown = rows[:most]
        tall = min(0.42, (FOOT - y - 0.3) / (len(shown) + 1))
        frame = self._grid(slide, len(shown) + 1, len(columns), EDGE, y, WIDE, tall * (len(shown) + 1))
        frame._element.nvGraphicFramePr.cNvPr.set("descr", prose.clean(section.heading or table.title or "Table"))
        frame.table._tbl.tblPr.set("firstRow", "1")
        words = [[fig.cell(v, name, numbers=self.numbers) for v, name in zip(row, columns)] for row in shown]
        words = [[*row, *[""] * (len(columns) - len(row))] for row in words]
        right = [c < len(table.kinds) and table.kinds[c] == "number" and not fig.is_name(name) for c, name in enumerate(columns)]
        lead = [0.3 if c and right[c - 1] and not right[c] else 0.0 for c in range(len(columns))]  # keep words off the number before them
        widths = [max(_roomy(label(name), 13, True), *(_roomy(row[c], 13) for row in words), 0) for c, name in enumerate(columns)]
        widths = [min(max(v + 16, 50), 260) + lead[c] * 72 for c, v in enumerate(widths)]
        for c, name in enumerate(columns):
            wide = WIDE * widths[c] / sum(widths)
            frame.table.columns[c].width = Inches(wide)
            side, room = PP_ALIGN.RIGHT if right[c] else PP_ALIGN.LEFT, (wide - lead[c]) * 72 - 12
            head = _cut(label(name), room, 13, True)
            self._cell(frame.table.cell(0, c), head, 13, L.ink, bold=True, align=side, rule=L.axis, lead=lead[c])
            for i, row in enumerate(words):
                self._cell(frame.table.cell(i + 1, c), _cut(row[c], room, 13), 13, L.soft, align=side, rule=L.grid, lead=lead[c])
        cut = []
        if len(rows) > len(shown):
            cut.append(f"The first {len(shown)} of {fig.full(len(rows))} rows.")
        if len(table.columns) > COLUMNS:
            cut.append(f"The first {COLUMNS} of {len(table.columns)} columns.")
        if cut:
            self._line(self._text(slide, EDGE, FOOT - 0.18, WIDE, 0.26), " ".join(cut), 10.5, L.faint, first=True)
        self._small_print(slide, self._origin(section))

    def _queries(self) -> None:
        queries = list(self.report.queries)
        for section in self.report.sections:
            table = section.table
            if table and table.query and not any(q.text == table.query for q in queries):
                queries.append(Query(table.source, table.query, len(table.rows), table.seconds, table.id))
        if not queries:
            return
        size, across = 13.0, WIDE
        columns = _columns(queries, int(across * 72 / (size * 0.602)), most := int((FOOT - 1.36) * 72 / (size * 1.25)))
        if len(columns) > 1 or sum(map(len, columns)) > most:
            size, across = 10.0, (WIDE - 0.5) / 2
            columns = _columns(queries, int(across * 72 / (size * 0.602)), int((FOOT - 1.36) * 72 / (size * 1.25)))
        for i in range(0, len(columns), 2):
            notes = "\n\n".join(f"{q.source}:\n{q.text}" for q in queries) if i == 0 else ""
            slide = self._new("The queries behind these numbers" if i == 0 else "The queries, continued", notes)
            for k, column in enumerate(columns[i : i + 2]):
                frame = self._text(slide, EDGE + (across + 0.5) * k, self.top, across, FOOT - self.top)
                for r, (words, head) in enumerate(column):
                    ink, big = (L.ink, size + 1) if head else (L.soft, size)
                    self._line(frame, words, big, ink, bold=head, font="" if head else CODE, first=r == 0)
            when = f"Read on {fig.moment(self.report.as_of)}. " if self.report.as_of else ""
            self._small_print(slide, f"{when}Querion only reads. It never changes data.")


def _bare(words: str) -> str:
    return " ".join(words.split()).rstrip(".").lower()


def _columns(queries: Sequence[Query], letters: int, most: int) -> list[list[tuple[str, bool]]]:
    """The queries as lines (words, is it a heading) in columns that fit on a slide."""
    columns: list[list[tuple[str, bool]]] = [[]]
    for i, query in enumerate(queries, 1):
        rows = "1 row" if query.rows == 1 else f"{fig.full(query.rows)} rows"
        lines = [(f"{i}. {query.source or 'Source'}, {rows}", True)]
        for line in prose.clean(query.text).expandtabs(2).splitlines():
            indent = re.match(r"\s*", line)[0][:12]  # type: ignore[index]
            while len(line) > letters:
                cut = line.rfind(" ", len(indent) + 10, letters)
                cut = cut if cut > 0 else letters
                lines.append((line[:cut], False))
                line = indent + "  " + line[cut:].strip()
            lines.append((line, False))
        if len(lines) > most * 2:
            lines = [*lines[: most * 2 - 1], ("The rest of this query is in the notes.", True)]
        if columns[-1] and len(columns[-1]) + len(lines) + 1 > most:
            columns.append([])
        elif columns[-1]:
            columns[-1].append(("", False))
        for line in lines:
            if len(columns[-1]) >= most:
                columns.append([])
            columns[-1].append(line)
    return columns
