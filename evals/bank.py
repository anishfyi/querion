"""The test questions and their right answers.

Every right answer is worked out twice, in two ways that share as little as possible:
`sql` runs in DuckDB on the shop's file and starts from order totals, `check` runs in
SQLite on the other copy and starts from order lines, or the other way round. If the two
don't agree, the question isn't used and `python -m evals.bank` says so.

Dates in questions are written as {m1} (last month) and so on, so the set works on any day.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import yaml

from evals.figures import MONTHS, number_of
from querion import demo
from querion.demo.company import DIWALI, Plan, month_start

HERE = Path(__file__).parent
GROUPS = {
    "single": "Single numbers",
    "breakdown": "Breakdowns",
    "trend": "Trends",
    "compare": "Comparisons",
    "ratio": "Ratios",
    "top": "Top lists",
    "cohort": "Cohorts",
    "why": "Why questions",
    "forecast": "Forecasts",
    "sources": "Several sources",
    "hinglish": "Hinglish",
    "vague": "Vague questions",
    "follow": "Follow-ups",
    "no_answer": "No answer in the data",
    "change": "Requests to change data",
    "planted": "Planted instructions",
    "chart": "Charts",
}
FIELDS = {
    "ask",
    "note",
    "sql",
    "check",
    "values",
    "names",
    "list",
    "ordered",
    "any",
    "range",
    "chart",
    "wrong",
    "also",
    "say",
    "never",
    "absent",
    "reported",
    "cause",
    "refuse",
    "cannot",
    "within",
    "judge",
}

# Ready-made views and tables, so that the reference queries stay short enough to read. The two sides are built differently.
DUCK_VIEWS = """
CREATE TEMP VIEW placed AS
  SELECT o.*, o.placed_at + INTERVAL 330 MINUTE AS local, CAST(o.placed_at + INTERVAL 330 MINUTE AS DATE) AS day,
         CAST(date_trunc('month', o.placed_at + INTERVAL 330 MINUTE) AS DATE) AS month, o.subtotal - o.discount AS net, COALESCE(s.city, 'Online') AS place
  FROM orders o LEFT JOIN stores s ON s.id = o.store_id WHERE NOT o.is_test;
CREATE TEMP VIEW good AS SELECT * FROM placed WHERE status <> 'cancelled';
CREATE TEMP VIEW sold AS
  SELECT g.day, g.month, g.place, g.store_id, g.customer_id, g.channel, i.order_id, i.product_id, p.name AS product, c.name AS category, i.quantity,
         i.quantity * i.unit_price - i.discount AS net, i.quantity * p.cost AS cost
  FROM good g JOIN order_items i ON i.order_id = g.id JOIN products p ON p.id = i.product_id JOIN categories c ON c.id = p.category_id;
"""
LITE_VIEWS = """
CREATE TEMP TABLE lines AS
  SELECT date(o.placed_at, '+330 minutes') AS day, strftime('%Y-%m-01', o.placed_at, '+330 minutes') AS month, o.placed_at, o.store_id, o.customer_id, o.channel,
         i.order_id, i.product_id, i.quantity, i.line_total AS net
  FROM order_items i, orders o WHERE i.order_id = o.id AND o.is_test = 0 AND o.cancelled_at IS NULL;
CREATE TEMP TABLE heads AS
  SELECT order_id, MIN(day) AS day, MIN(month) AS month, MIN(placed_at) AS placed_at, CAST(MIN(store_id) AS INTEGER) AS store_id, CAST(MIN(customer_id) AS INTEGER) AS customer_id, MIN(channel) AS channel,
         SUM(net) AS net, SUM(quantity) AS units
  FROM lines GROUP BY order_id;
CREATE INDEX temp.lines_day ON lines (day);
CREATE INDEX temp.lines_product ON lines (product_id, month);
CREATE INDEX temp.lines_customer ON lines (customer_id);
CREATE INDEX temp.lines_store ON lines (store_id, month);
CREATE INDEX temp.heads_customer ON heads (customer_id);
CREATE INDEX temp.heads_order ON heads (order_id);
"""


class BankError(RuntimeError):
    pass


@dataclass
class Turn:
    """One thing that is asked, and what a right answer holds."""

    ask: str
    spec: dict[str, Any]
    rows: list[dict[str, Any]] = field(default_factory=list)  # from `sql`
    wrong: dict[str, float] = field(default_factory=dict)  # what each trap would lead to
    also: list[dict[str, Any]] = field(default_factory=list)  # other fair readings, each with its own rows
    any: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Item:
    id: str
    group: str
    note: str
    turns: list[Turn]


def places(today: dt.date) -> dict[str, str]:
    """What stands behind {m1}, {M1} and the others. Small letters are for SQL, capitals for people."""
    plan = Plan(today)
    out = {
        "today": today.isoformat(),
        "d1": (today - dt.timedelta(days=1)).isoformat(),
        "D1": say_day(today - dt.timedelta(days=1)),
        "now": plan.now.strftime("%Y-%m-%d %H:%M:%S"),
    }
    for back in range(-1, 32):
        month = month_start(today, back)
        key = f"m{back}" if back >= 0 else "next"
        out[key] = month.isoformat()
        out[key.upper()] = f"{MONTHS[month.month - 1].title()} {month.year}"
    week = today - dt.timedelta(days=today.weekday())
    out |= {f"w{i}": (week - dt.timedelta(weeks=i)).isoformat() for i in range(10)} | {
        "wnext": (week + dt.timedelta(weeks=1)).isoformat(),
        "wnext_end": (week + dt.timedelta(weeks=2)).isoformat(),
    }
    year = plan.month(1)  # the financial year that the last full month belongs to
    fy = dt.date(year.year - (year.month < 4), 4, 1)
    out |= {
        "fy": fy.isoformat(),
        "fy_prev": fy.replace(year=fy.year - 1).isoformat(),
        "fy_end": fy.replace(year=fy.year + 1).isoformat(),
        "FY": f"April {fy.year} to {MONTHS[year.month - 1].title()} {year.year}",
        "FY_PREV": f"April {fy.year - 1} to {MONTHS[year.month - 1].title()} {year.year - 1}",
    }
    out |= {"FY_START": f"April {fy.year}", "M24_SHORT": f"{out['M24'][:3]} {out['M24'][-4:]}"}
    spans = {"upi": plan.upi_down, "out": plan.stock_out, "hello": plan.campaign}
    for name, (first, last) in spans.items():
        out |= {
            f"{name}_from": first.isoformat(),
            f"{name}_to": last.isoformat(),
            f"{name.upper()}_FROM": say_day(first),
            f"{name.upper()}_TO": say_day(last),
        }
    out |= {"midnight": plan.midnight_sale.isoformat(), "MIDNIGHT": say_day(plan.midnight_sale), "bulk": plan.bulk.isoformat()}
    past = [d for d in DIWALI if d < today]
    now, before = past[-1], past[-2]
    out |= {"diwali": now.isoformat(), "diwali_prev": before.isoformat(), "DIWALI": say_day(now), "DIWALI_PREV": say_day(before)}
    for name, day in (
        ("early", before.replace(year=now.year, day=1)),
        ("early_prev", before.replace(day=1)),
        ("later", now.replace(day=1)),
        ("later_prev", now.replace(year=before.year, day=1)),
    ):
        out |= {name: day.isoformat(), name.upper(): f"{MONTHS[day.month - 1].title()} {day.year}"}
    sale = next(m for m in (plan.month(i) for i in range(1, 13)) if m.month in (1, 7))
    out |= {"sale": sale.isoformat(), "SALE": f"{MONTHS[sale.month - 1].title()} {sale.year}"}
    return out | _periods(today, out)


def _periods(today: dt.date, at: dict[str, str]) -> dict[str, str]:
    """Periods as rows for SQL: name, first day, first day after it. A why question can be answered with any of them."""

    def rows(found: list[tuple[str, ...]]) -> str:
        return ", ".join("(" + ", ".join(f"'{v}'" for v in row) + ")" for row in found)

    def ahead(day: str, days: int) -> str:
        return (dt.date.fromisoformat(day) + dt.timedelta(days=days)).isoformat()

    so_far = today.day - 1
    spans = [(at[f"M{i}"], at[f"m{i}"], at[f"m{i - 1}"]) for i in (*range(1, 9), *range(13, 17))]
    spans += [
        ("this month to yesterday", at["m0"], at["today"]),
        ("the same days last month", at["m1"], ahead(at["m1"], so_far)),
        ("the same days last year", at["m12"], ahead(at["m12"], so_far)),
        ("last 3 months", at["m3"], at["m0"]),
        ("last 6 months", at["m6"], at["m0"]),
        ("the 3 months a year before", at["m15"], at["m12"]),
        ("the 6 months a year before", at["m18"], at["m12"]),
    ]
    pairs = [(at[f"M{i}"], at[f"M{i + 12}"]) for i in range(1, 5)] + [(at[f"M{i}"], at[f"M{i + 1}"]) for i in range(1, 5)]
    pairs += [("last 3 months", "the 3 months a year before"), ("last 6 months", "the 6 months a year before")]
    if so_far:
        pairs += [("this month to yesterday", "the same days last year"), ("this month to yesterday", "the same days last month")]
    days = (dt.date.fromisoformat(at["upi_to"]) - dt.date.fromisoformat(at["upi_from"])).days + 1
    upi = [
        ("the four days", at["upi_from"], ahead(at["upi_to"], 1)),
        ("the four days before", ahead(at["upi_from"], -days), at["upi_from"]),
        ("the four days after", ahead(at["upi_to"], 1), ahead(at["upi_to"], 1 + days)),
        ("the week before", ahead(at["upi_from"], -7), at["upi_from"]),
        ("the same weekdays a week before", ahead(at["upi_from"], -7), ahead(at["upi_to"], -6)),
    ]
    kurta = [("ever", at["m30"], ahead(at["today"], 1)), (f"since {at['M4']}", at["m4"], ahead(at["today"], 1)), (f"{at['M4']} to {at['M1']}", at["m4"], at["m0"])]
    kurta += [("last 3 months", at["m3"], at["m0"]), (f"before {at['M4']}", at["m30"], at["m4"]), ("the 7 months before", at["m11"], at["m4"]), ("the 12 months before", at["m16"], at["m4"])]
    kurta += [(at[f"M{i}"], at[f"m{i}"], at[f"m{i - 1}"]) for i in range(1, 5)]
    sale = next(i for i in range(1, 13) if at[f"m{i}"] == at["sale"])
    months = [(at["SALE"], at["sale"]), ("the month before", at[f"m{sale + 1}"]), ("the same month last year", at[f"m{sale + 12}"])]
    if sale > 1:
        months.append(("the month after", at[f"m{sale - 1}"]))
    return {"spans": rows(spans), "pairs": rows(pairs), "upi_spans": rows(upi), "kurta_spans": rows(kurta), "sale_months": rows(months)}


def say_day(day: dt.date) -> str:
    return f"{day.day} {MONTHS[day.month - 1].title()} {day.year}"


def fill(value: Any, names: dict[str, str]) -> Any:
    if isinstance(value, str):
        return re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: names.get(m[1], m[0]), value)
    if isinstance(value, list):
        return [fill(v, names) for v in value]
    if isinstance(value, dict):
        return {k: fill(v, names) for k, v in value.items()}
    return value


def fits_today(needs: str, today: dt.date) -> bool:
    """Some questions only make sense at some times of the year."""
    if needs == "diwali_later":  # the last Diwali fell in a later month than the one before, and its month is over
        now, before = [d for d in DIWALI if d < today][-1:-3:-1]
        return now.month > before.month and month_start(today, 0) > now
    if needs == "month_under_way":
        return today.day >= 4
    if needs == "calm_weeks":  # Diwali moves from year to year, so near it no simple method says how many orders to expect
        week = today - dt.timedelta(days=today.weekday())
        return not any(week - dt.timedelta(weeks=4) <= d <= week + dt.timedelta(weeks=7) for d in DIWALI)
    raise BankError(f"unknown condition {needs}")


class Reference:
    """The two copies of the data that the right answers are worked out on."""

    def __init__(self, folder: Path) -> None:
        self.duck = duckdb.connect()
        self.duck.execute(f"ATTACH '{folder / demo.SHOP}' AS shop (READ_ONLY)")
        self.lite = sqlite3.connect(f"file:{folder / demo.COPY}?mode=ro", uri=True)
        for name in ("marketing_spend", "targets", "staff"):
            columns = ", ".join(f"{c} {k}" for c, k in demo.TABLES[name])
            rows = self.lite.execute(f"SELECT * FROM {name}").fetchall()
            self.duck.execute(f"CREATE TABLE {name} ({columns})")
            self.duck.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(demo.TABLES[name]))})", rows)
        self.duck.execute("SET search_path = 'shop.main,memory.main'")
        self.duck.execute(DUCK_VIEWS)
        self.lite.executescript(LITE_VIEWS)

    def rows(self, sql: str, *, lite: bool = False) -> list[dict[str, Any]]:
        found = (self.lite if lite else self.duck).execute(sql)
        names = [d[0] for d in found.description]
        return [dict(zip(names, row)) for row in found.fetchall()]

    def close(self) -> None:
        self.duck.close()
        self.lite.close()


def differ(first: list[dict[str, Any]], second: list[dict[str, Any]]) -> str:
    """Where the two ways of working it out disagree, or nothing."""
    if len(first) != len(second):
        return f"{len(first)} rows against {len(second)}"
    for i, (a, b) in enumerate(zip(first, second)):
        for (name, x), y in zip(a.items(), b.values()):
            left, right = number_of(x), number_of(y)
            if left is None or right is None:
                if str(x) != str(y):
                    return f"row {i + 1}, {name}: {x} against {y}"
            elif abs(left - right) > max(abs(left) * 1e-6, 0.006 if isinstance(x, float) or isinstance(y, float) else 0.0051):
                return f"row {i + 1}, {name}: {left:,.4f} against {right:,.4f}"
        if len(a) != len(b):
            return f"{len(a)} columns against {len(b)}"
    return ""


def load(folder: Path, today: dt.date, *, path: Path = HERE / "questions.yaml") -> tuple[list[Item], list[str]]:
    """The questions with their right answers, and what is wrong with the ones left out."""
    names = places(today)
    raw = yaml.safe_load(path.read_text())
    reference = Reference(folder)
    items, faults = [], []
    try:
        for entry in raw:
            if entry.get("needs") and not fits_today(entry["needs"], today):
                continue
            turns = []
            for part in entry.get("turns") or [entry]:
                spec = fill({k: v for k, v in part.items() if k in FIELDS}, names)
                turn, fault = _work_out(reference, spec)
                faults += [f"{entry['id']}: {f}" for f in fault]
                turns.append(turn)
            items.append(Item(entry["id"], entry["group"], fill(entry.get("note", ""), names), turns))
    finally:
        reference.close()
    return items, faults


def _work_out(reference: Reference, spec: dict[str, Any]) -> tuple[Turn, list[str]]:
    turn, faults = Turn(spec["ask"], spec), []

    def twice(part: dict[str, Any], where: str) -> list[dict[str, Any]]:
        try:
            first, second = reference.rows(part["sql"]), reference.rows(part["check"], lite=True)
        except (duckdb.Error, sqlite3.Error, KeyError) as exc:
            faults.append(f"{where}: {type(exc).__name__} {str(exc)[:300]}")
            return []
        if fault := differ(first, second):
            faults.append(f"{where}: the two ways don't agree, {fault}")
        if not first or any(v is None for row in first for v in row.values()):
            faults.append(f"{where}: no value for this date")
        return first

    if "sql" in spec:
        turn.rows = twice(spec, "answer")
    turn.also = [{**other, "rows": twice(other, f"reading '{other['reading']}'")} for other in spec.get("also") or []]
    if "any" in spec:
        turn.any = twice(spec["any"], "any")
    for trap, sql in (spec.get("wrong") or {}).items():
        try:
            value = number_of(next(iter(reference.rows(sql)[0].values())))
        except (duckdb.Error, IndexError) as exc:
            faults.append(f"trap '{trap}': {str(exc)[:300]}")
            continue
        if value is not None:
            turn.wrong[trap] = value
    return turn, faults


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m evals.bank", description="Work out every right answer in two ways and say whether they agree."
    )
    parser.add_argument("--today", type=dt.date.fromisoformat, default=demo.today_in_india())
    parser.add_argument("--folder", type=Path, help="where the company is, or where to make it")
    parser.add_argument("--show", nargs="*", metavar="ID", help="print the right answers, all of them or some")
    parser.add_argument("--save", type=Path, help="write the right answers to a JSON file")
    args = parser.parse_args()
    folder = args.folder or HERE / "runs" / f"company-{args.today}"
    if not (folder / demo.SHOP).exists():
        demo.create(folder, args.today)
    items, faults = load(folder, args.today)
    if args.show is not None:
        for item in items:
            if not args.show or item.id in args.show or item.group in args.show:
                for turn in item.turns:
                    print(f"\n{item.id}  {turn.ask}")
                    for row in (turn.rows or turn.any)[:14]:
                        print("   ", "  ".join(f"{k}={v:,.2f}" if isinstance(v, float) else f"{k}={v}" for k, v in row.items()))
                    for trap, value in turn.wrong.items():
                        print(f"    trap: {trap} gives {value:,.2f}")
    if args.save:
        args.save.write_text(
            json.dumps(
                {
                    "today": args.today.isoformat(),
                    "answers": {
                        i.id: [{"ask": t.ask, "rows": t.rows, **({"any": t.any} if t.any else {})} for t in i.turns] for i in items
                    },
                },
                indent=1,
                default=str,
                ensure_ascii=False,
            )
            + "\n"
        )
    counts = {g: sum(i.group == g for i in items) for g in GROUPS}
    print(f"\n{len(items)} questions for {args.today}: " + ", ".join(f"{g} {n}" for g, n in counts.items()))
    print("\n".join(faults) or "Both ways agree on every one.")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main())
