"""A report as one web page that needs nothing else.

Fonts, styles, script and data are inside the file, so it opens from a mail, a phone or a
folder and asks nobody for anything. The charts are the same drawing as everywhere else,
in two sizes; the page shows the one that fits. With `refresh_url` the page can ask that
address for fresh numbers, which is `fresh(report)` as JSON.
"""

from __future__ import annotations

import base64
import datetime as dt
import decimal
import hashlib
import json
import re
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from querion.outputs import draw, look, prose
from querion.outputs import figures as fig
from querion.types import Chart, File, Query, Report, Section, Table

proof = "Our tests open the page in a real browser"

PAGE = Path(__file__).with_name("page")
FONTS = Path(__file__).with_name("fonts")
ROWS = 1000  # more rows than this belong in a spreadsheet
WIDE, HALF, PHONE = (740, 400), (560, 350), (350, 310)


def build(
    report: Report, folder: Path, *, refresh_url: str = "", refresh_seconds: int = 0, theme: str = "", numbers: str = "", name: str = ""
) -> File:
    """Write the page. `theme` is light, dark, or empty to follow the reader's own setting."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name or file_name(report.title, 'dashboard')}.html"
    path.write_text(page(report, refresh_url=refresh_url, refresh_seconds=refresh_seconds, theme=theme, numbers=numbers), encoding="utf-8")
    return File(path.name, path, "text/html")


def file_name(title: str, otherwise: str) -> str:
    """A safe name for a file, made from the title."""
    words = re.sub(r"[^\w]+", "-", title.lower(), flags=re.UNICODE).strip("-")
    return words[:60].strip("-") or otherwise


def fresh(report: Report, *, numbers: str = "") -> dict[str, Any]:
    """What a refresh brings: the words, the drawings and what each point says."""
    made = _Page(report, numbers)
    return {"title": prose.clean(report.title), "as_of": fig.moment(report.as_of), "main": made.main(), "charts": made.charts}


def page(report: Report, *, refresh_url: str = "", refresh_seconds: int = 0, theme: str = "", numbers: str = "") -> str:
    reach = _reach(refresh_url)
    if theme:
        look.theme(theme)
    now = fresh(report, numbers=numbers)
    data = {"charts": now["charts"], "refresh": refresh_url, "every": max(0, int(refresh_seconds))}
    script = (PAGE / "page.js").read_text(encoding="utf-8")
    styles = _styles()
    policy = (  # nothing from outside, and only the one script and the one style sheet that are in this file
        f"default-src 'none'; script-src {_seal(script)}; style-src {_seal(styles)}; font-src data:; "
        f"connect-src {reach}; base-uri 'none'; form-action 'none'"
    )
    subtitle = f'<p class="sub">{escape(prose.clean(report.subtitle))}</p>' if report.subtitle else ""
    company = f'<p class="company">{escape(prose.clean(report.company))}</p>' if report.company else ""
    asof = f'<p class="asof">Numbers as of <time id="asof">{escape(now["as_of"])}</time></p>' if report.as_of else ""
    refresh = '<button type="button" id="refresh">Refresh</button>' if refresh_url else ""
    tools = f'{refresh}<button type="button" id="theme">Light or dark</button><button type="button" id="print">Print</button>'
    return f"""<!doctype html>
<html lang="en"{f' data-theme="{theme}"' if theme else ""}>
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta name="robots" content="noindex">
<meta name="color-scheme" content="light dark">
<meta name="format-detection" content="telephone=no, date=no, address=no, email=no, url=no">
<title>{escape(prose.clean(report.title))}</title>
<style>{styles}</style>
</head>
<body>
<a class="skip" href="#main">Skip to the numbers</a>
<header><div class="wrap">
<div class="bar">{company}<div class="tools">{tools}</div></div>
<h1 id="title">{escape(prose.clean(report.title))}</h1>{subtitle}{asof}
<p id="state" role="status" aria-live="polite"></p>
</div></header>
<main id="main" class="wrap">{now["main"]}</main>
<footer class="wrap"><p>Made with Querion. It only reads your data. Every number above comes from the queries on this page.</p></footer>
<div id="tip" hidden></div><p id="said" class="hide" role="status" aria-live="polite"></p>
<script type="application/json" id="data">{_json(data)}</script>
<script>{script}</script>
</body>
</html>
"""


def _seal(words: str) -> str:
    """What the page's own policy calls a script or a style sheet, so that a browser runs no other."""
    return f"'sha256-{base64.b64encode(hashlib.sha256(words.encode()).digest()).decode()}'"


def _reach(address: str) -> str:
    """Whom the page may ask: nobody, or the one place that has fresh numbers."""
    if not address:
        return "'none'"
    parts = urlsplit(address)
    if parts.scheme not in ("", "http", "https") or bool(parts.scheme) != bool(parts.netloc):
        raise ValueError("The refresh address should start with http or https, or be a path on the same server.")
    if not parts.netloc:
        return "'self'"
    if not re.fullmatch(r"([A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(:\d{1,5})?", parts.netloc):
        raise ValueError("The refresh address should have a plain host name, without a user or a password.")
    return f"'self' {parts.scheme}://{parts.netloc}"


def _json(data: Any) -> str:
    """JSON that can sit inside a page: nothing in it can close the script element."""
    return (
        prose.clean(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _styles() -> str:
    faces = ""
    for family, file, weight in (
        ("Schibsted Grotesk", "schibsted.woff2", "400 700"),
        ("Sofia Sans Extra Condensed", "sofia-condensed.woff2", "600"),
        ("Commit Mono", "commit-mono.woff2", "400"),
    ):
        data = base64.b64encode((FONTS / file).read_bytes()).decode()
        faces += (
            f'@font-face{{font-family:"{family}";src:url(data:font/woff2;base64,{data}) format("woff2");'
            f"font-weight:{weight};font-display:block}}"
        )

    def rules(theme: look.Theme) -> str:
        return ";".join(f"{k}:{v}" for k, v in look.variables(theme).items())

    light, dark = rules(look.LIGHT), rules(look.DARK)
    colours = (
        f":root{{color-scheme:light;{light}}}"
        f"@media (prefers-color-scheme:dark){{:root:not([data-theme=light]){{color-scheme:dark;{dark}}}}}"
        f":root[data-theme=dark]{{color-scheme:dark;{dark}}}"
        f"@media print{{:root:root:root{{color-scheme:light;{light};--q-surface:#ffffff}}}}"
    )
    return faces + colours + (PAGE / "page.css").read_text(encoding="utf-8")


class _Page:
    """The body of the page, and what each chart says under the pointer."""

    def __init__(self, report: Report, numbers: str) -> None:
        self.report, self.numbers = report, numbers
        self.charts: list[dict[str, Any]] = []
        self.queries: list[Query] = list(report.queries)
        for section in report.sections:  # a table knows its own query, even when the report does not list it
            table = section.table
            if table and table.query and not any(q.text == table.query for q in self.queries):
                self.queries.append(Query(table.source, table.query, len(table.rows), table.seconds, table.id))

    def main(self) -> str:
        figures = [s for s in self.report.sections if s.chart and s.chart.kind == "number"]
        others = [s for s in self.report.sections if s not in figures]
        out = f'<section class="figures n{min(4, len(figures))}">{"".join(self._figure(s) for s in figures)}</section>' if figures else ""
        shapes = _shapes(others)
        cards = "".join(self._card(s, shape) for s, shape in zip(others, shapes))
        out += f'<div class="grid">{cards}</div>' if cards else ""
        return out + self._sources()

    def _full(self, value: float | None, chart: Chart) -> str:
        return fig.full(value, chart.unit, numbers=self.numbers)

    def _figure(self, section: Section) -> str:
        chart = draw.tidy(section.chart)  # type: ignore[arg-type]
        values = chart.series[0].values if chart.series else []
        first = next((i for i, v in enumerate(values) if v is not None), None)
        value = values[first] if first is not None else None
        whole = fig.full(value, chart.unit, numbers=self.numbers)
        shown = whole if len(whole) <= 13 else fig.short(value, chart.unit, numbers=self.numbers)
        word = fig.split_unit(chart.unit)[2]
        rest = [(fig.long_label(x), v) for x, v in list(zip(chart.x, values))[(first or 0) + 1 :] if v is not None and x not in ("", None)][
            :3
        ]
        title = section.heading or chart.title
        return (
            f"<article><h2>{_words(title)}</h2>"
            f'<p class="big" title="{escape(whole)}">{escape(shown) or "No value"}{f" <small>{_words(word)}</small>" if word else ""}</p>'
            + (f'<p class="note">{_words(chart.note)}</p>' if chart.note else "")
            + (
                f"<dl>{''.join(f'<div><dt>{_words(n)}</dt><dd>{escape(self._full(v, chart))}</dd></div>' for n, v in rest)}</dl>"
                if rest
                else ""
            )
            + (f'<div class="prose">{prose.html(section.text)}</div>' if section.text else "")
            + self._where(section)
            + "</article>"
        )

    def _card(self, section: Section, shape: str) -> str:
        heading = f"<h2>{_words(section.heading)}</h2>" if section.heading else ""
        text = f'<div class="prose">{prose.html(section.text)}</div>' if section.text else ""
        body = ""
        if section.chart:
            body += self._chart(section.chart, shape, heading=section.heading)
        if section.table and (section.table.columns or section.table.rows):
            table = self._table(section.table, folded=bool(section.chart))
            body += f'<details class="numbers"><summary>Show the numbers</summary>{table}</details>' if section.chart else table
        elif section.chart:
            body += (
                f'<details class="numbers"><summary>Show the numbers</summary>{self._table(_twin(section.chart), folded=True)}</details>'
            )
        return (
            f'<article class="{shape}"><div class="say">{heading}{text}</div><div class="show">{body}{self._where(section)}</div></article>'
        )

    def _chart(self, chart: Chart, shape: str, heading: str) -> str:
        """The drawing in two sizes, with what each point says kept beside it."""
        sizes = [WIDE if shape == "full" else HALF, PHONE]
        pictures = []
        index = len(self.charts)
        entry: dict[str, Any] = {"label": prose.clean(draw.alt(chart, self.numbers)), "sizes": []}
        for (width, height), kind in zip(sizes, ("big", "small")):
            drawing = draw.plan(chart, width, _tall(chart, width, height), theme=look.PAGE, numbers=self.numbers, framed=False)
            entry["sizes"].append(
                {
                    "guide": drawing.guide,
                    "top": round(drawing.top, 1),
                    "foot": round(getattr(drawing, "foot", drawing.bottom), 1),
                    "hits": [
                        {
                            "l": prose.clean(h.label),
                            "r": [[c, prose.clean(n), v] for c, n, v in h.rows],
                            "b": [round(v, 1) for v in h.box],
                            "p": [[round(x, 1), round(y, 1), c] for x, y, c in h.points],
                        }
                        for h in drawing.hits
                    ],
                }
            )
            pictures.append(
                f'<svg class="{kind}" viewBox="0 0 {drawing.w} {drawing.h}" data-chart="{index}" data-size="{len(pictures)}" '
                f'aria-hidden="true">'
                f'{drawing.body()}<g class="over"></g></svg>'
            )
        self.charts.append(entry)
        same = chart.title.strip().lower().rstrip(".") == heading.strip().lower().rstrip(".")
        title = f"<b>{_words(chart.title)}</b>" if chart.title and not same else ""
        note = f"<span>{_words(chart.note)}</span>" if chart.note else ""
        caption = f"<figcaption>{title}{note}</figcaption>" if title or note else ""
        return (
            f'<figure>{caption}<div class="plot" tabindex="0" role="group" aria-roledescription="chart" '
            f'aria-label="{escape(entry["label"])} Use the arrow keys to read each point." data-chart="{index}">'
            f"{''.join(pictures)}</div></figure>"
        )

    def _table(self, table: Table, folded: bool) -> str:
        shown = table.rows[:ROWS]
        kinds = [k if k in ("number", "date", "time") else "text" for k in table.kinds]
        for i, k in enumerate(kinds):
            if k == "number" and not any(isinstance(r[i], (int, float, decimal.Decimal)) for r in shown[:50] if i < len(r)):
                kinds[i] = "text"
        head = ""
        for column, kind in zip(table.columns, kinds):
            head += f'<th scope="col" class="{kind}" aria-sort="none"><button type="button">{_words(label(column))}</button></th>'
        rows = []
        for r, row in enumerate(shown):
            cells = ""
            for i, column in enumerate(table.columns):
                value = row[i] if i < len(row) else None
                kind = kinds[i] if i < len(kinds) else "text"
                key = _key(value)
                extra = f' data-v="{escape(key)}"' if kind in ("number", "date", "time") else ""
                cells += f'<td class="{kind}"{extra}>{_words(fig.cell(value, column, numbers=self.numbers))}</td>'
            rows.append(f"<tr{' class=more hidden' if r >= 12 and not folded else ''}>{cells}</tr>")
        more = f'<button type="button" class="all">Show all {fig.full(len(shown))} rows</button>' if len(shown) > 12 and not folded else ""
        cut = ""
        if len(table.rows) > ROWS:
            cut = f'<p class="note">The first {fig.full(ROWS)} of {fig.full(len(table.rows))} rows.</p>'
        elif table.truncated:
            cut = f'<p class="note">There are more rows than the {fig.full(len(table.rows))} that were read.</p>'
        name = f'<caption class="hide">{_words(table.title)}</caption>' if table.title else ""
        empty = "" if shown else '<p class="note">No rows came back.</p>'
        return (
            f'<div class="table" tabindex="0" role="region" aria-label="{escape(prose.clean(table.title or "Table"))}">'
            f"<table>{name}<thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>{empty}{more}{cut}"
        )

    def _where(self, section: Section) -> str:
        """Which queries this part of the page stands on."""
        ids = {i for i in ((section.table.id if section.table else ""), (section.chart.table if section.chart else "")) if i}
        texts = {section.table.query} if section.table and section.table.query else set()
        found = [i for i, q in enumerate(self.queries) if (q.table and q.table in ids) or q.text in texts]
        if not found:
            return ""
        parts = "".join(_query(self.queries[i]) for i in found)
        return f'<details class="where"><summary>Where this comes from</summary>{parts}</details>'

    def _sources(self) -> str:
        if not self.queries:
            return ""
        items = "".join(f"<li>{_query(q)}</li>" for q in self.queries)
        count = "one query" if len(self.queries) == 1 else f"{len(self.queries)} queries"
        fold = f"<details><summary>All numbers here come from {count}</summary><ol>{items}</ol></details>"
        return f'<section class="sources"><h2>The queries</h2>{fold}</section>'


def _words(text: Any) -> str:
    return escape(prose.clean(str(text)))


def label(column: str) -> str:
    """order_count reads better as Order count. A name with capitals or spaces is left as it is."""
    if not re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", column):
        return column
    words = [
        w.upper() if w in ("id", "sku", "gst", "gstin", "upi", "url", "vat", "aov", "arr", "mrr", "ltv", "cac") else w
        for w in column.split("_")
    ]
    return " ".join([words[0][:1].upper() + words[0][1:], *words[1:]])


def _query(query: Query) -> str:
    where = f"{_words(query.source or 'Source')}, {_count(query)}"
    return f'<p class="from">{where}</p><pre tabindex="0"><code>{_words(query.text)}</code></pre>'


def _count(query: Query) -> str:
    rows = "1 row" if query.rows == 1 else f"{fig.full(query.rows)} rows"
    if not query.seconds:
        return rows
    return f"{rows} in {fig.full(round(query.seconds, 2) if query.seconds < 10 else round(query.seconds))} s"


def _key(value: Any) -> str:
    """What a column sorts by."""
    if value is None:
        return ""
    if isinstance(value, dt.datetime):
        return value.isoformat()
    return str(value.isoformat() if isinstance(value, dt.date) else value)


def _twin(chart: Chart) -> Table:
    """The chart as a table, for people who read numbers better than shapes."""
    data = draw.tidy(chart)
    names = [s.name or ("Value" if len(data.series) == 1 else f"Series {i + 1}") for i, s in enumerate(data.series)]
    if data.kind == "heatmap":
        return Table(["", *[fig.long_label(x, data.x) for x in data.x]], [[n, *s.values] for n, s in zip(names, data.series)])
    rows = [[fig.long_label(x, data.x), *[s.values[i] for s in data.series]] for i, x in enumerate(data.x)]
    return Table([data.x_title or "", *names], rows, title=chart.title)


def _tall(chart: Chart, width: int, height: int) -> int:
    """Bars get the height that their rows need."""
    if chart.kind == "bar":
        rows = min(len(chart.x), 24) * max(1.0, len(chart.series) * 0.6)
        return int(min(max(170, rows * (34 if width > 400 else 50) + 24), height * 1.9))
    if chart.kind == "heatmap":
        return int(min(max(200, len(chart.series) * 34 + 60), height * 1.6))
    if chart.kind == "pie" and width < 400:
        return int(height * 1.45)
    return height


def _shapes(sections: list[Section]) -> list[str]:
    """Which parts take the whole width: wide charts, wide tables, long words, and any half left alone."""
    out = []
    for section in sections:
        chart, table = section.chart, section.table
        wide = False
        if chart:
            points = len(chart.x) * (len(chart.series) if chart.kind == "column" else 1)
            wide = points > 14 or (chart.kind == "heatmap" and len(chart.x) > 8)
        elif table:
            wide = len(table.columns) > 4
        else:
            wide = len(section.text) > 700
        out.append("full" if wide else "half")
    run: list[int] = []
    for i, shape in enumerate([*out, "full"]):
        if shape == "half":
            run.append(i)
            continue
        if len(run) % 2:
            out[run[0]] = "full"  # an odd half opens its run across the page
        run = []
    return out
