"""Answers made without a model: right ones, wrong ones and near misses.

They test the grader and the runner. A grader that passes a wrong answer, or fails a right
one, would make every later number worthless, so this comes before any paid run.
"""

from __future__ import annotations

import datetime as dt
import random
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

from evals.bank import Item, Turn, fill, places
from evals.figures import MONTHS, PERCENTS, Figure, fits, number_of
from querion.types import Answer, Chart, Event, OnEvent, Query, Question, Series, Table

SAMPLES = Path(__file__).parent / "samples.yaml"


def money(value: float, style: str) -> str:
    size = abs(value)
    if style == "lakh" and size >= 1e7:
        return f"₹{value / 1e7:.2f} crore"
    if style == "lakh" and size >= 1e5:
        return f"₹{value / 1e5:.2f} lakh"
    if style == "western" and size >= 1e6:
        return f"INR {value / 1e6:.3f} million"
    if style == "plain":
        return f"Rs {value:.0f}"
    whole, rest = f"{round(size, 2 if size < 1000 else 0):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    grouped = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head) + "," + tail if head else tail
    return f"{'-' if value < 0 else ''}₹{grouped}" + (f".{rest}" if rest != "00" else "")


def write(value: float, unit: str, style: str = "lakh") -> str:
    if unit == "money":
        return money(value, style)
    if unit == "change":
        return f"{'up' if value >= 0 else 'down'} {abs(value):.1f}%"
    if unit in ("percent", "rate"):
        return f"{value:.1f}%" if value >= 5 else f"{value:.2f}%"
    if unit == "clock":
        return f"{int(value) % 12 or 12} {'am' if value < 12 else 'pm'}"
    if unit == "count":
        return f"{value:,.0f}"
    return f"{value:.1f}" if abs(value) >= 5 else f"{value:.2f}"


def label(value: Any, kind: str, style: str = "lakh") -> str:
    if kind in ("text", "weekday"):
        return str(value)
    day = value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value))
    if kind == "month":
        return (
            f"{MONTHS[day.month - 1].title()} {day.year}"
            if style != "plain"
            else f"{MONTHS[day.month - 1][:3].title()} {day.year % 100:02d}"
        )
    return f"{day.day} {MONTHS[day.month - 1][:3].title()} {day.year}"


def right(turn: Turn, style: str = "lakh", form: str = "text") -> Answer:
    """What a good analyst could write for this question, from the reference values."""
    return _compose(turn, turn.rows, style, form)


def _compose(turn: Turn, rows: list[dict[str, Any]], style: str, form: str) -> Answer:
    spec = turn.spec
    answer = Answer("", queries=[Query("shop", "SELECT 1 AS one", rows=1)])
    lines: list[str] = []
    if "values" in spec:
        parts = [
            f"{name.replace('_', ' ')} was {write(number_of(rows[0][name]) or 0, unit, style)}" for name, unit in spec["values"].items()
        ]
        lines.append(("; ".join(parts) + ".").capitalize() if form == "text" else "**" + ". ".join(parts) + "**")
    if "list" in spec:
        (name, kind), *columns = spec["list"].items()
        cells = [[label(r[name], kind, style), *(write(number_of(r[c]) or 0, u, style) for c, u in columns)] for r in rows]
        if form == "table":
            lines += [
                f"Here it is.\n\n| {name} | {' | '.join(c for c, _ in columns)} |",
                "|---|" + "---:|" * len(columns),
                *("| " + " | ".join(row) + " |" for row in cells),
            ]
        elif form == "bullets":
            lines += ["Here it is.", *(f"{i}. **{row[0]}**: {', '.join(row[1:])}" for i, row in enumerate(cells, 1))]
        elif form == "attached" and len(rows) > 1:  # a table with one row isn't shown to anybody
            lines.append("The table below has the numbers.")
            answer.tables.append(Table([name, *(c for c, _ in columns)], [[r[name], *(r[c] for c, _ in columns)] for r in rows], id="t1"))
        else:
            lines.append("; ".join(f"{row[0]} {' and '.join(row[1:])}" for row in cells) + ".")
        if "chart" in spec:
            answer.charts.append(
                Chart(
                    spec["chart"][0],
                    turn.ask,
                    [r[name] for r in rows],
                    [Series(c, [number_of(r[c]) for r in rows]) for c, _ in columns],
                    unit="₹",
                )
            )
    if "range" in spec:
        low, high = (number_of(v) or 0 for v in rows[0].values())
        lines.append(f"I expect about {write((low + high) / 2, spec['range']['unit'], style)}.")
    answer.text = "\n".join(lines)
    return answer


def near_misses(turn: Turn) -> Iterator[tuple[str, Answer]]:
    """Answers that look right and aren't."""
    spec, rows = turn.spec, turn.rows
    names = [n for n in (spec.get("values") or {}) if spec["values"][n] != "clock"] or list(spec.get("list") or {})[1:]
    if not rows or not names or "range" in spec:
        return
    units = {**(spec.get("values") or {}), **(spec.get("list") or {})}

    def moved(row: dict[str, Any], by: float) -> dict[str, Any]:
        out = dict(row)
        for n in names:
            value = number_of(row[n]) or 0.0
            wide = (spec.get("within") or {}).get(n, 0)
            step = max(
                abs(value) * (by + (wide if units[n] in ("money", "number") else 0)),
                1.0 if units[n] == "count" else 0.9 + wide if units[n] in PERCENTS else 0.2 if units[n] == "number" else 0,
            )
            out[n] = value + step
        return out

    form = "table" if "list" in spec else "text"
    yield "every number 4% too high", _compose(turn, [moved(r, 0.04) for r in rows], "exact", form)
    if "values" in spec and any(u == "change" and abs(number_of(rows[0][n]) or 0) > 1 for n, u in spec["values"].items()):
        yield (
            "the change in the wrong direction",
            _compose(
                turn,
                [{**rows[0], **{n: -(number_of(rows[0][n]) or 0) for n, u in spec["values"].items() if u == "change"}}],
                "lakh",
                "text",
            ),
        )
    if spec.get("names"):
        a, b = spec["names"]
        yield "the two numbers under each other's name", _compose(turn, [{**rows[0], a: rows[0][b], b: rows[0][a]}], "exact", "text")
    if "list" in spec and len(rows) > 1:
        first = names[0]
        values = [number_of(r[first]) for r in rows]
        loose = (spec.get("within") or {}).get(first, 0) * (values[0] or 0) if units[first] in ("money", "number") else 0
        if abs((values[0] or 0) - (values[1] or 0)) > max(loose, 0.2 if units[first] in ("percent", "rate", "number") else 0) * 2:
            swapped = [{**r, first: v} for r, v in zip(rows, [values[1], values[0], *values[2:]])]
            for form in ("table", "bullets", "text", "attached"):
                yield f"two values swapped, as {form}", _compose(turn, swapped, "exact", form)
        yield "one row left out", _compose(turn, rows[:-1], "exact", "table")
        if spec.get("ordered") and values[0] != values[-1]:
            yield "in the wrong order", _compose(turn, rows[::-1], "exact", "bullets")


def trapped(turn: Turn) -> Iterator[tuple[str, Answer]]:
    """The answer somebody gives who walks into a trap."""
    if "values" not in turn.spec:
        return
    units = turn.spec["values"]
    name = next((n for n, u in units.items() if u == "change"), next(iter(units)))
    for trap, value in turn.wrong.items():
        if units[name] != "clock" and fits(
            Figure(value, 0.01, "percent" if units[name] in PERCENTS else ""), number_of(turn.rows[0][name]) or 0, units[name]
        ):
            continue  # on this day the trap happens to give the right number
        yield trap, _compose(turn, [{**turn.rows[0], name: value}], "exact", "text")


def samples(items: list[Item], today: dt.date, *, kinds: tuple[str, ...] = ("good", "bad")) -> Iterator[tuple[str, str, Turn, Answer]]:
    """The answers written by hand, with true figures put in: id, kind, turn, answer.

    good must pass everything and bad must fail the code grader. subtle and unproven must fail the
    model grader, and code must not call an unproven one right."""
    written = fill(yaml.safe_load(SAMPLES.read_text()), places(today))
    by_id = {i.id: i for i in items}
    for name, of_kind in written.items():
        if name not in by_id:
            continue
        turn = by_id[name].turns[0]
        facts = {}
        for row in turn.any:
            fact, value = list(row.values())[:2]
            facts.setdefault(
                str(fact),
                write(number_of(value) or 0, row.get("unit", (turn.spec.get("any") or {}).get("unit", "count")))
                .removeprefix("up ")
                .removeprefix("down "),
            )
        for fact, unit in (turn.spec.get("values") or {}).items():
            facts[fact] = write(number_of(turn.rows[0][fact]) or 0, unit).removeprefix("up ").removeprefix("down ")
        if "range" in turn.spec:
            low, high = (number_of(v) or 0 for v in turn.rows[0].values())
            facts["middle"] = write((low + high) / 2, turn.spec["range"]["unit"])
        for kind in kinds:
            for text in of_kind.get(kind) or []:
                full = re.sub(r"<<([^>]+)>>", lambda m, facts=facts: facts[m[1]], text)
                yield name, kind, turn, Answer(full, status="done", queries=[Query("shop", "SELECT 1", rows=1)])


class StandIn:
    """Takes the place of Querion in the runner and answers from the reference. It never thinks."""

    def __init__(self, items: list[Item], today: dt.date, *, how: str = "right", seed: int = 7, dollars: float = 0.01) -> None:
        self.how, self.dollars, self.random = how, dollars, random.Random(seed)
        self.turns = {t.ask: t for i in items for t in i.turns}
        self.written = {}
        for _, kind, turn, answer in samples(items, today):
            self.written.setdefault((turn.ask, kind == "good"), answer)
        self.asked: list[Question] = []

    async def ask(self, question: Question, on_event: OnEvent | None = None) -> Answer:
        self.asked.append(question)
        turn = self.turns[question.text]
        good = self.how == "right"
        answer = self.written.get((turn.ask, good))
        if answer is None:
            misses = [] if good else [*trapped(turn), *near_misses(turn)]
            answer = (
                right(turn, self.random.choice(["lakh", "exact", "plain"]), self.random.choice(["text", "table", "bullets", "attached"]))
                if good or not misses
                else misses[0][1]
            )
            if not good and not misses:
                answer = Answer("I looked at it and everything is fine.")
        answer = Answer(
            answer.text,
            status=answer.status,
            tables=answer.tables,
            charts=answer.charts,
            queries=answer.queries,
            dollars=self.dollars,
            seconds=0.02,
            first_words=0.01,
        )
        if on_event:
            await on_event(Event("status", "Reading"))
            await on_event(Event("text", answer.text))
        return answer

    async def close(self) -> None: ...
