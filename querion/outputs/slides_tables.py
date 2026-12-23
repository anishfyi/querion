"""Tables on a slide, and the heat map, which PowerPoint can only show as a table."""

from __future__ import annotations

from typing import Any

from lxml import etree
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

from querion.outputs import figures as fig
from querion.outputs import look, office, prose, shape
from querion.outputs.draw import alt
from querion.outputs.slides_words import L, Words, _colour, _roomy
from querion.types import Chart


class Tables(Words):
    numbers: str

    def _describe(self, frame: Any, chart: Chart) -> None:
        """What a screen reader says, and a name for the list of objects."""
        item = frame._element.nvGraphicFramePr.cNvPr
        item.set("descr", prose.clean(alt(chart, self.numbers)))
        item.set("name", prose.clean(chart.title)[:60] or "Chart")

    def _grid(self, slide: Any, rows: int, columns: int, x: float, y: float, w: float, h: float) -> Any:
        frame = slide.shapes.add_table(rows, columns, Inches(x), Inches(y), Inches(w), Inches(h))
        table = frame.table
        style = table._tbl.tblPr
        for flag in ("bandRow", "firstRow"):
            style.set(flag, "0")
        for old in style.findall(qn("a:tableStyleId")):
            old.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # no style, no grid
        for row in table.rows:
            row.height = Emu(int(Inches(h) / rows))
        return frame

    def _cell(
        self,
        cell: Any,
        words: str,
        size: float,
        colour: str,
        *,
        bold: bool = False,
        align: Any = PP_ALIGN.LEFT,
        fill: str = "",
        rule: str = "",
        inset: float = 0.0,
        lead: float = 0.0,
    ) -> None:
        cell.margin_left, cell.margin_right = Inches(lead or inset), Inches(inset or 0.14)
        cell.margin_top = cell.margin_bottom = Inches(0.03)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        frame = cell.text_frame
        frame.word_wrap = True
        self._line(frame, words, size, colour, bold=bold, align=align, first=True)
        if fill:
            cell.fill.solid()
            cell.fill.fore_color.rgb = _colour(fill)
        style = cell._tc.get_or_add_tcPr()
        if rule:
            line = etree.Element(qn("a:lnB"))
            line.set("w", str(Pt(0.75)))
            etree.SubElement(etree.SubElement(line, qn("a:solidFill")), qn("a:srgbClr")).set("val", rule[1:].upper())
            style.insert(0, line)

    @staticmethod
    def _gaps(cell: Any) -> None:
        """Thin lines in the colour of the page, so that cells stand apart."""
        style = cell._tc.get_or_add_tcPr()
        for k, side in enumerate(("a:lnL", "a:lnR", "a:lnT", "a:lnB")):
            line = etree.Element(qn(side))
            line.set("w", str(Pt(1.5)))
            etree.SubElement(etree.SubElement(line, qn("a:solidFill")), qn("a:srgbClr")).set("val", L.surface[1:].upper())
            style.insert(k, line)

    def _heat(self, slide: Any, chart: Chart, x: float, y: float, w: float, h: float) -> None:
        """PowerPoint has no heat map, so this is a table with coloured cells, and still editable."""
        rows, note = list(chart.series), ""
        if len(rows) > 14:
            rows, _ = shape.fold(rows, 13)
            note = f"The 13 largest of {len(chart.series)} rows are shown."
        columns = list(range(len(chart.x)))
        if len(columns) > 16:
            columns = columns[-16:]
            note = " ".join(p for p in (note, f"The last 16 of {len(chart.x)} columns are shown.") if p)
        if note:
            self._line(self._text(slide, x, y + h - 0.24, w, 0.26), note, 10.5, L.faint, first=True)
            h -= 0.34
        known = [s.values[i] for s in rows for i in columns if s.values[i] is not None]
        low, high = min(known, default=0.0), max(known, default=0.0)
        both, far = low < 0 < high, max(abs(low), abs(high)) or 1
        tall = min(h / (len(rows) + 1), 0.62)
        frame = self._grid(slide, len(rows) + 1, len(columns) + 1, x, y, w, tall * (len(rows) + 1))
        self._describe(frame, chart)
        table = frame.table
        names = [s.name or f"Row {i + 1}" for i, s in enumerate(rows)]
        first = min(w * 0.3, max(1.0, max(_roomy(n, 12) for n in names) / 72 + 0.2))
        table.columns[0].width = Inches(first)
        for i in range(len(columns)):
            table.columns[i + 1].width = Inches((w - first) / len(columns))
        size = 12 if (w - first) / len(columns) > 0.62 else 9
        heads = office.names_of(chart)
        crowded = (w - first) / len(columns) < 0.8  # two figures are enough where there is no room
        self._cell(table.cell(0, 0), "", size, L.faint)
        for c, i in enumerate(columns):
            self._cell(table.cell(0, c + 1), heads[i], size, L.soft, align=PP_ALIGN.CENTER, inset=0.02)
        for r, one in enumerate(rows):
            self._cell(table.cell(r + 1, 0), names[r], 12, L.soft)
            for c, i in enumerate(columns):
                value = one.values[i]
                fill, ink = "", L.faint
                if value is not None and both:
                    share = round(abs(value) / far * 4) / 4
                    fill, ink = look.mix(L.middle, L.up if value >= 0 else L.down, share), L.ink if share < 0.75 else "#ffffff"
                elif value is not None:
                    step = round((value - low) / ((high - low) or 1) * 8) / 8
                    fill = look.mix(L.heat[0], L.heat[1], step * 2) if step <= 0.5 else look.mix(L.heat[1], L.heat[2], step * 2 - 1)
                    ink = L.on_heat[0 if step <= 0.45 else 1 if step < 0.7 else 2]
                self._cell(
                    table.cell(r + 1, c + 1),
                    fig.short(_two(value) if crowded else value, chart.unit, numbers=self.numbers),
                    size,
                    ink,
                    align=PP_ALIGN.CENTER,
                    fill=fill,
                    inset=0.02,
                )
                if fill:
                    self._gaps(table.cell(r + 1, c + 1))


def _two(value: float | None) -> float | None:
    """The value to two figures."""
    return value if not value else float(f"{value:.1e}")
