"""A report as an Excel workbook that people can check and go on working with.

A summary, one sheet for each chart with its numbers beside it, one sheet for each table with
real numbers, dates and totals, and a sheet with the queries. Everything that comes from data is
written as text, a number or a date, never as a formula, and stays text when somebody edits it.
"""

from __future__ import annotations

import datetime as dt
import decimal
import json
import math
import re
from pathlib import Path
from typing import Any

from xlsxwriter import Workbook
from xlsxwriter.utility import xl_col_to_name, xl_rowcol_to_cell

from querion.outputs import figures as fig
from querion.outputs import look, office, prose, shape
from querion.outputs.dashboard import file_name, label
from querion.outputs.excel_charts import Charts
from querion.outputs.slides_words import _roomy
from querion.types import Chart, File, Query, Report, Section, Table

proof = "Our tests read each workbook back with a program. They don't open it in Excel"

MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
L = look.LIGHT
ROWS, COLUMNS, LETTERS = 1_048_000, 16_000, 32_000  # what one sheet and one cell can hold
# What a spreadsheet may read as a formula or turn into a link when somebody edits the cell: = + - @ (also in
# the wide letters of East Asian keyboards), a tab or a new line, and a web, mail or network address
RISKY = re.compile(r"[\s\u200b\ufeff]*([=+\-@\uff1d\uff0b\uff0d\uff20]|\w[\w+.\-]*:[/\w]|www\.|\\\\)|[\t\r\n]|\S+@\S+\.\S+\s*$", re.I)


def build(report: Report, folder: Path, *, numbers: str = "", name: str = "") -> File:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name or file_name(report.title, 'report')}.xlsx"
    _Book(report, path, fig.grouping(numbers)).write()
    return File(path.name, path, MEDIA)


class _Book(Charts):
    def __init__(self, report: Report, path: Path, numbers: str) -> None:
        self.report, self.numbers = report, numbers
        self.book = Workbook(
            str(path),
            {
                "strings_to_formulas": False,
                "strings_to_urls": False,
                "strings_to_numbers": False,
                "nan_inf_to_errors": False,
                "remove_timezone": True,
                "default_format_properties": {"font_name": "Arial", "font_size": 10, "font_color": L.ink},
            },
        )
        details = {"title": report.title, "subject": report.subtitle, "author": report.company or "Querion"}
        made = {k: prose.clean(v)[:250] for k, v in details.items()}
        if report.as_of:
            made["created"] = report.as_of.replace(tzinfo=None)  # type: ignore[assignment]
        self.book.set_properties(made)
        self.formats: dict[tuple[Any, ...], Any] = {}
        self.names: set[str] = {"history"}

    def write(self) -> None:
        summary = self._sheet("Summary")
        figures, links = [], {}
        for i, section in enumerate(self.report.sections):
            chart = shape.tidy(section.chart) if section.chart else None
            if chart and (chart.kind == "number" or (len(chart.series) == 1 and len(chart.x) == 1)):
                figures.append((section, chart))
            elif chart and chart.series:
                links[i] = self._chart_sheet(section, chart)
            if section.table and section.table.columns:
                sheet = self._table_sheet(section, section.table)
                links.setdefault(i, sheet)
        queries = self._query_sheet()
        self._summary(summary, figures, links, queries)
        summary.activate()
        self.book.close()

    # -- cells

    def _style(self, **looks: Any) -> Any:
        key = tuple(sorted(looks.items()))
        if key not in self.formats:
            self.formats[key] = self.book.add_format(looks)
        return self.formats[key]

    def _put(self, sheet: Any, row: int, column: int, value: Any, name: str = "", form: str = "", **looks: Any) -> None:
        """Write one value as what it is. `form` is the number format, if the column has one."""
        if isinstance(value, decimal.Decimal):
            exact = value.is_finite() and len(value.as_tuple().digits) <= 15
            value = float(value) if exact or not value.is_finite() else str(value)
        if value is None or (isinstance(value, float) and not math.isfinite(value)):
            sheet.write_blank(row, column, None, self._style(**looks))
        elif isinstance(value, bool):
            sheet.write_boolean(row, column, value, self._style(**{"align": "left"} | looks))
        elif isinstance(value, (int, float)):
            if isinstance(value, int) and abs(value) >= 10**15:  # Excel keeps 15 figures, and an id has to stay whole
                sheet.write_string(row, column, str(value), self._style(**{"align": "right"} | looks))
            else:
                sheet.write_number(row, column, value, self._style(num_format=form or self._number(value, name), **looks))
        elif isinstance(value, (dt.date, dt.time)) and not (isinstance(value, dt.date) and value.year < 1900):
            if isinstance(value, dt.time):
                form = "hh:mm"
            elif isinstance(value, dt.datetime):
                value = value.replace(tzinfo=None)
                form = form or ("d mmm yyyy hh:mm" if value.time() != dt.time(0) else "d mmm yyyy")
            sheet.write_datetime(row, column, value, self._style(**{"num_format": form or "d mmm yyyy", "align": "left"} | looks))
        elif isinstance(value, dt.timedelta):
            sheet.write_datetime(row, column, value, self._style(num_format="[h]:mm:ss", **looks))
        else:
            self._words(sheet, row, column, _as_text(value), **looks)

    def _words(self, sheet: Any, row: int, column: int, text: str, **looks: Any) -> None:
        text = prose.clean(text)
        if len(text) > LETTERS:
            text = text[:LETTERS] + " (cut, the text is too long for a cell)"
        if RISKY.match(text):
            looks["quote_prefix"] = True  # so that it stays text when somebody edits the cell
        sheet.write_string(row, column, text, self._style(**looks))

    def _number(self, value: float, name: str) -> str:
        if fig.is_name(name) and float(value).is_integer():
            return "0"
        return office.whole_format("", self.numbers, 0 if float(value).is_integer() else 2)

    # -- sheets

    def _sheet(self, name: str, ending: str = "") -> Any:
        """A new sheet. Excel allows 31 letters, some signs not at all, and no name twice.
        The signs of formulas (| ! =) go too, because every reference to the sheet repeats its name."""
        words = " ".join("".join(" " if c in "[]:*?/\\|!=" else c for c in prose.clean(name)).split()).strip("' ") or "Sheet"
        most = 31 - len(ending)
        base = words if len(words) <= most else words[:most].rsplit(" ", 1)[0] if " " in words[10:most] else words[:most]
        base = (base.strip("' ") or "Sheet") + ending  # a cut may leave a quote at the end, which Excel refuses
        name, n = base, 1
        while name.lower() in self.names:
            n += 1
            name = base[: 31 - len(str(n)) - 1].rstrip("' ") + f" {n}"
        self.names.add(name.lower())
        sheet = self.book.add_worksheet(name)
        sheet.hide_gridlines(2)
        sheet.set_landscape()
        sheet.set_paper(9)
        sheet.fit_to_pages(1, 0)
        sheet.set_footer("&L&8&A&R&8&P of &N")
        return sheet

    def _head(self, sheet: Any, title: str, small: str) -> int:
        """The finding and where it comes from. Returns the row where the numbers start."""
        sheet.set_row(0, 26)
        self._words(sheet, 0, 0, title, bold=True, font_size=16, valign="vcenter")
        self._words(sheet, 1, 0, small, font_color=L.faint, font_size=9)
        return 3

    def _origin(self, table: Table | None, chart: Chart | None = None) -> str:
        ids = {i for i in ((table.id if table else ""), (chart.table if chart else "")) if i}
        named = [q.source for q in self.report.queries if q.table in ids] + ([table.source] if table else [])
        names = list(dict.fromkeys(n for n in named if n)) or list(dict.fromkeys(q.source for q in self.report.queries if q.source))
        parts = [f"Source: {', '.join(names)}" if names else "", (chart.note if chart else "") or self.report.subtitle]
        parts += [f"Read on {fig.moment(self.report.as_of)}" if self.report.as_of else ""]
        return prose.clean("".join(f"{p.strip().rstrip('.')}. " for p in parts if p.strip()).strip())

    def _table_sheet(self, section: Section, table: Table) -> Any:
        title = section.heading or table.title or "Table"
        same = section.chart is not None and (table.title or title) == title
        sheet = self._sheet((table.title or title) if section.chart else title, " rows" if same else "")
        columns, rows = table.columns[:COLUMNS], table.rows[:ROWS]
        notes = [self._origin(table)]
        if table.truncated or len(table.rows) > len(rows):
            notes.append(f"These are the first {fig.full(len(rows), numbers=self.numbers)} rows, not all of them.")
        top = self._head(sheet, title, " ".join(notes))
        kinds = [table.kinds[c] if c < len(table.kinds) else "" for c in range(len(columns))]
        forms = [
            self._column_form(name, [r[c] for r in rows if c < len(r)]) if kinds[c] == "number" else "" for c, name in enumerate(columns)
        ]
        right = [kinds[c] == "number" and not fig.is_name(name) for c, name in enumerate(columns)]
        apart = _apart(right)
        self._heads(sheet, top, 0, [label(name) for name in columns], right)
        for r, row in enumerate(rows, top + 1):
            for c, name in enumerate(columns):
                value = row[c] if c < len(row) else None
                named = apart[c] | ({"align": "left"} if kinds[c] == "number" and not right[c] else {})
                self._put(sheet, r, c, value, name, forms[c], bottom=1, bottom_color=L.grid, **named)
        last = top + len(rows)
        if rows:
            sheet.autofilter(top, 0, last, len(columns) - 1)
        self._totals(sheet, table, kinds, forms, top, last)
        sheet.freeze_panes(top + 1, 1 if len(columns) > 6 else 0)
        sheet.repeat_rows(top)
        for c, name in enumerate(columns):
            words = [fig.cell(r[c], name, numbers=self.numbers) for r in rows[:300] if c < len(r)]
            wide = max([_roomy(label(name), 10, True) + 18, *(_roomy(w[:80], 10) for w in words)])
            sheet.set_column_pixels(c, c, int(min(max(wide * 96 / 72 * 1.06 + 14, 64), 420)))
        return sheet

    def _column_form(self, name: str, values: list[Any]) -> str:
        """One format for the whole column, so that the points stand under each other."""
        known = [v for v in (fig.clean(v) for v in values) if v is not None]
        if fig.is_name(name) and all(v.is_integer() for v in map(float, known)):
            return "0"
        places = office.places(known, 4)
        return office.whole_format("", self.numbers, 2 if places == 1 else places)

    def _totals(self, sheet: Any, table: Table, kinds: list[str], forms: list[str], top: int, last: int) -> None:
        """Totals as formulas. They follow the filter, so a filtered table shows its own total."""
        summed = [c for c, name in enumerate(table.columns[: len(kinds)]) if kinds[c] == "number" and fig.sums(name)]
        if last - top < 2 or not summed:
            return
        looks = {"bold": True, "top": 1, "top_color": L.ink}
        for c in range(len(kinds)):
            if c in summed:
                column = xl_col_to_name(c)
                known = [fig.clean(r[c]) for r in table.rows[: last - top] if c < len(r)]
                value = math.fsum(v for v in known if v is not None)
                formula = f"=SUBTOTAL(109,{column}{top + 2}:{column}{last + 1})"
                sheet.write_formula(last + 1, c, formula, self._style(num_format=forms[c], **looks), value)
            else:
                sheet.write_blank(last + 1, c, None, self._style(**looks))
        if 0 not in summed:
            self._words(sheet, last + 1, 0, "Total of these rows" if table.truncated else "Total", **looks)

    def _query_sheet(self) -> Any:
        queries = list(self.report.queries)
        for section in self.report.sections:
            table = section.table
            if table and table.query and not any(q.text == table.query for q in queries):
                queries.append(Query(table.source, table.query, len(table.rows), table.seconds, table.id))
        if not queries:
            return None
        sheet = self._sheet("Queries")
        when = f"Read on {fig.moment(self.report.as_of)}. " if self.report.as_of else ""
        top = self._head(sheet, "The queries behind these numbers", f"{when}Querion only reads. It never changes data.")
        self._heads(sheet, top, 0, ["No.", "Source", "Rows", "Seconds", "Query"], [False, False, True, True, False])
        for c, wide in enumerate((44, 150, 80, 80, 780)):
            sheet.set_column_pixels(c, c, wide)
        looks = {"valign": "top", "bottom": 1, "bottom_color": L.grid}
        for i, query in enumerate(queries, 1):
            r = top + i
            self._put(sheet, r, 0, i, form="0", align="left", **looks)
            self._words(sheet, r, 1, query.source, **looks)
            self._put(sheet, r, 2, query.rows, **looks)
            self._put(sheet, r, 3, round(query.seconds, 2), form="0.00", **looks)
            lines = sum(1 + len(line) // 118 for line in query.text.splitlines()) or 1
            size = 10 if lines < 30 else 8  # Excel's tallest row is 409 points
            self._words(sheet, r, 4, query.text, font_name="Courier New", font_size=size, text_wrap=True, indent=1, **looks)
            sheet.set_row(r, min(409, 1.35 * size * lines + 6))
        sheet.freeze_panes(top + 1, 0)
        sheet.repeat_rows(top)
        return sheet

    # -- the first sheet

    def _summary(self, sheet: Any, figures: list[tuple[Section, Chart]], links: dict[int, Any], queries: Any) -> None:
        report, dark = self.report, {"bg_color": look.BLACK}
        for c, wide in enumerate((230, 150, 300, 190, 150, 110)):
            sheet.set_column_pixels(c, c, wide)
        for r, tall in enumerate((26, 40, 24, 12)):
            sheet.set_row(r, tall)
            for c in range(6):
                sheet.write_blank(r, c, None, self._style(**dark))
        self._words(sheet, 0, 0, report.company or "Querion", bold=True, font_color=look.CREAM, valign="vcenter", indent=1, **dark)
        self._words(sheet, 1, 0, report.title, bold=True, font_size=22, font_color=look.CREAM, valign="vcenter", indent=1, **dark)
        when = f"numbers as of {fig.moment(report.as_of)}" if report.as_of else ""
        small = ", ".join(p for p in (report.subtitle, when) if p)
        self._words(sheet, 2, 0, small[:1].upper() + small[1:], font_color=look.GOLD, valign="vcenter", indent=1, **dark)
        r = 5
        if figures:
            r = self._figures(sheet, r, figures) + 1
        rest = [(i, s) for i, s in enumerate(report.sections) if (s.heading or s.text) and not any(s is f[0] for f in figures)]
        if rest:
            self._heads(sheet, r, 0, ["Finding", "", "What it means", "", "", "Numbers"], [False] * 6)
            for i, section in rest:
                r += 1
                words = "\n".join(("\u2022 " if b.kind != "p" else "") + b.text for b in prose.blocks(section.text))
                looks = {"valign": "top", "text_wrap": True, "bottom": 1, "bottom_color": L.grid}
                heading = prose.clean(section.heading or "")
                sheet.merge_range(r, 0, r, 1, "", self._style(bold=True, **looks))
                self._words(sheet, r, 0, heading, bold=True, **looks)
                sheet.merge_range(r, 2, r, 4, "", self._style(**looks))
                self._words(sheet, r, 2, words, **looks)
                lines = max(_lines(words, 620), _lines(heading, 360, True))
                sheet.set_row(r, min(409, 13.5 * lines + 8))
                if i in links:
                    self._link(sheet, r, 5, links[i], "Open", **looks)
                else:
                    sheet.write_blank(r, 5, None, self._style(**looks))
            r += 2
        if queries:
            self._words(sheet, r, 0, "Each number comes from a query that you can read.", font_color=L.faint)
            self._link(sheet, r + 1, 0, queries, "Open the queries")
        sheet.freeze_panes(4, 0)
        if r < 60:
            sheet.fit_to_pages(1, 1)

    def _heads(self, sheet: Any, row: int, at: int, names: list[str], right: list[bool]) -> None:
        """The row of column names, on the side where the values stand."""
        looks = {"bold": True, "bottom": 1, "bottom_color": L.ink, "bg_color": look.CREAM, "valign": "vcenter"}
        for c, (name, side, apart) in enumerate(zip(names, right, _apart(right)), at):
            self._words(sheet, row, c, name, align="right" if side else "left", **looks, **apart)
        sheet.set_row(row, 20)

    def _link(self, sheet: Any, row: int, column: int, target: Any, words: str, **looks: Any) -> None:
        style = self._style(font_color=look.DEEP_GOLD, underline=1, **looks)
        sheet.write_url(row, column, "internal:'" + target.get_name().replace("'", "''") + "'!A1", style, words)

    def _figures(self, sheet: Any, row: int, figures: list[tuple[Section, Chart]]) -> int:
        """The big numbers, what they were before, and the change as a formula."""
        names = ["Figure", "Value", "About", "Compared with", "Value before", "Change"]
        self._heads(sheet, row, 0, names, [False, True, False, False, True, True])
        for section, chart in figures:
            row += 1
            looks = {"bottom": 1, "bottom_color": L.grid, "valign": "vcenter"}
            sheet.set_row(row, 21)
            values = chart.series[0].values if chart.series else []
            pairs = [(x, v) for x, v in zip(chart.x, values) if v is not None]
            self._words(sheet, row, 0, section.heading or chart.title, bold=True, **looks)
            first = pairs[0][1] if pairs else None
            self._put(sheet, row, 1, first, form=self._unit_form(chart, first), bold=True, font_size=12, **looks)
            about = [fig.split_unit(chart.unit)[2], chart.note]
            self._words(sheet, row, 2, ", ".join(a for a in about if a), font_color=L.soft, indent=1, **looks)
            before = pairs[1] if len(pairs) > 1 else None
            self._words(sheet, row, 3, fig.long_label(before[0]) if before else "", font_color=L.soft, **looks)
            self._put(sheet, row, 4, before[1] if before else None, form=self._unit_form(chart, before[1]) if before else "", **looks)
            style = self._style(num_format='+0.0%;"\u2212"0.0%;0.0%', **looks)
            if before and before[1] and first is not None and chart.unit.strip() != "%":
                now, then = xl_rowcol_to_cell(row, 1), xl_rowcol_to_cell(row, 4)
                sheet.write_formula(row, 5, f'=IF({then}=0,"",({now}-{then})/ABS({then}))', style, (first - before[1]) / abs(before[1]))
            elif before and first is not None and chart.unit.strip() == "%":
                now, then = xl_rowcol_to_cell(row, 1), xl_rowcol_to_cell(row, 4)
                points = self._style(num_format='+0.0" points";"\u2212"0.0" points";0.0" points"', **looks)
                sheet.write_formula(row, 5, f"={now}-{then}", points, first - before[1])
            else:
                sheet.write_blank(row, 5, None, self._style(**looks))
        return row + 1

    def _unit_form(self, chart: Chart, value: float | None) -> str:
        whole = value is None or float(value).is_integer()
        return office.whole_format(chart.unit, self.numbers, 0 if whole else 1 if chart.unit.strip() == "%" else 2)


def _apart(right: list[bool]) -> list[dict[str, int]]:
    """A small indent for words that stand beside a number, which ends at the same line."""
    return [{"indent": 1} if c and right[c - 1] and not side else {} for c, side in enumerate(right)]


def _lines(words: str, room: float, bold: bool = False) -> int:
    """Lines of 10 point text in a cell that is `room` pixels wide."""
    return sum(max(1, math.ceil(_roomy(line, 10, bold) * 96 / 72 * 1.08 / room)) for line in words.split("\n"))


def _as_text(value: Any) -> str:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"{len(bytes(value))} bytes"
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)
