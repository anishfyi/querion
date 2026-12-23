"""Answers as JSON for the page, and back again to build files from them."""

from __future__ import annotations

import csv
import datetime as dt
import decimal
import io
import json
import math
from typing import Any

from querion.types import Answer, Chart, Event, File, Query, Report, Section, Table

ROWS = 1000         # rows of one table that are kept and sent to the page
SAFE_INT = 2**53    # the largest whole number JavaScript holds exactly


def cell(value: Any) -> Any:
    """One value as JSON. What JavaScript can't hold exactly goes as text."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value if abs(value) <= SAFE_INT else str(value)
    if isinstance(value, float):
        # 510000.0 can come out of a sum as 509999.99999999994. Fifteen digits are all that such a number holds.
        return float(f"{value:.15g}") if math.isfinite(value) else None
    if isinstance(value, decimal.Decimal):
        if not value.is_finite():
            return None
        if value == value.to_integral_value():
            return cell(int(value))
        return float(value) if len(value.as_tuple().digits) <= 15 else str(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"{len(value):,} bytes"
    if isinstance(value, (list, tuple, dict)):
        try:
            return json.dumps(value, ensure_ascii=False, default=str)
        except ValueError:
            return str(value)
    return str(value)


def table(value: Table, rows: int = ROWS) -> dict[str, Any]:
    return {
        "id": value.id, "title": value.title, "source": value.source, "query": value.query, "columns": list(value.columns),
        "kinds": list(value.kinds), "rows": [[cell(v) for v in row] for row in value.rows[:rows]],
        "count": len(value.rows), "truncated": value.truncated, "seconds": round(value.seconds, 3),
    }


def query(value: Query) -> dict[str, Any]:
    return {"source": value.source, "text": value.text, "rows": value.rows, "seconds": round(value.seconds, 3), "table": value.table}


def chart(value: Chart) -> dict[str, Any]:
    data = value.as_dict()
    data["x"] = [cell(v) for v in value.x]
    data["series"] = [{"name": s.name, "values": [cell(v) for v in s.values]} for s in value.series]
    data["highlight"] = [cell(v) for v in value.highlight]
    return data


def event(value: Event) -> dict[str, Any]:
    """Progress for the page. A file goes by its name only: the page gets a link when the answer is done."""
    out: dict[str, Any] = {"kind": value.kind}
    if value.text:
        out["text"] = value.text
    data = value.data
    if isinstance(data, Query):
        out["data"] = query(data)
    elif isinstance(data, Table):
        out["data"] = table(data, 50)
    elif isinstance(data, Chart):
        out["data"] = chart(data)
    elif isinstance(data, File):
        out["data"] = {"name": data.name}
    elif isinstance(data, dict):
        out["data"] = {str(k): cell(v) for k, v in data.items()}
    elif data is not None:
        out["data"] = cell(data)
    return out


def answer(value: Answer, files: list[dict[str, Any]]) -> dict[str, Any]:
    """The notes of a failed answer hold the words of the fault itself, which can name hosts and hidden columns. They go to the log only."""
    return {
        "status": value.status, "text": value.text, "headline": value.headline, "tables": [table(t) for t in value.tables],
        "charts": [chart(c) for c in value.charts], "queries": [query(q) for q in value.queries], "files": files,
        "next": list(value.next), "notes": [] if value.status == "error" else list(value.notes), "seconds": round(value.seconds, 2),
        "first_words": round(value.first_words, 2), "dollars": round(value.dollars, 4),
    }


# Back to Python, from what was kept

def _back(value: Any, kind: str) -> Any:
    if not isinstance(value, str):
        return value
    try:
        if kind == "date":
            return dt.date.fromisoformat(value)
        if kind == "time":
            return dt.datetime.fromisoformat(value)
        if kind == "number":
            return decimal.Decimal(value)
    except (ValueError, decimal.InvalidOperation):
        pass
    return value


def to_table(data: dict[str, Any]) -> Table:
    kinds = data.get("kinds") or []
    rows = [[_back(v, kinds[i] if i < len(kinds) else "other") for i, v in enumerate(row)] for row in data["rows"]]
    return Table(list(data["columns"]), rows, list(kinds), truncated=bool(data.get("truncated")) or data.get("count", 0) > len(rows),
                 source=data.get("source", ""), query=data.get("query", ""), seconds=data.get("seconds", 0.0), id=data.get("id", ""),
                 title=data.get("title", ""))


def to_chart(data: dict[str, Any], tables: list[Table]) -> Chart:
    """The chart with its dates as dates again, taken from the table it was drawn from."""
    made = Chart.from_dict(data)
    source = next((t for t in tables if t.id and t.id == made.table), None)
    if source:
        known = {cell(row[i]): row[i] for i, kind in enumerate(source.kinds) if kind in ("date", "time") for row in source.rows}
        if made.x and all(isinstance(v, str) and v in known for v in made.x):
            made.x = [known[v] for v in made.x]
            made.highlight = [known.get(v, v) for v in made.highlight]
    return made


def report(kept: dict[str, Any], company: str) -> Report:
    """What slides and spreadsheets are built from: one section for each chart, then what is left."""
    tables = [to_table(t) for t in kept.get("tables") or []]
    charts = [to_chart(c, tables) for c in kept.get("charts") or []]
    by_id = {t.id: t for t in tables if t.id}
    text = kept.get("text") or ""
    sections: list[Section] = []
    for made in charts:
        sections.append(Section(made.title or "Chart", made.note, made, by_id.get(made.table)))
    shown = {id(s.table) for s in sections if s.table}
    sections += [Section(t.title or "Table", "", None, t) for t in tables if id(t) not in shown]
    if not sections:
        sections = [Section(kept.get("headline") or "Answer", text)]
    else:
        sections[0].text = text
    return Report(
        title=(kept.get("question") or "Report").strip()[:120], sections=sections, subtitle=kept.get("headline") or "", company=company,
        as_of=dt.datetime.fromtimestamp(kept["at"], dt.UTC) if kept.get("at") else None,
        queries=[Query(q["source"], q["text"], q.get("rows", 0), q.get("seconds", 0.0), q.get("table", "")) for q in kept.get("queries") or []],
    )


def csv_text(data: dict[str, Any]) -> str:
    """A table as CSV. Text that a spreadsheet would run as a formula gets an apostrophe in front."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([_inert(c) for c in data["columns"]])
    for row in data["rows"]:
        writer.writerow([_inert(v) for v in row])
    return "\ufeff" + out.getvalue()


def _inert(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        try:
            float(value)
        except ValueError:
            return "'" + value
    return value
