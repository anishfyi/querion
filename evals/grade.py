"""Says whether an answer is right, as far as code can say it.

    grade(turn, answer) -> Grade

A single number must stand in the text, near the start, and no number that a trap leads to
may come before it. Rows of a breakdown may stand in the text, in a table or in a chart, and
each value must belong to its own label. Everything a question demands in words is checked
with patterns. What is left, the few points that need judgement, goes to `evals/judge.py`.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any

import sqlglot

from evals.bank import Turn
from evals.claims import blames, said
from evals.figures import MONTHS, PERCENTS, Figure, clean, direction, find, fits, number_of
from querion.types import Answer, Chart, Table

# Other ways people write a label. Compared without capitals.
ALIASES: dict[str, list[str]] = {
    "Jaipur": ["mi road"],
    "Delhi": ["lajpat nagar"],
    "Mumbai": ["dadar"],
    "Bengaluru": ["bangalore", "jayanagar"],
    "Lucknow": ["hazratganj"],
    "Nagpur": ["sitabuldi"],
    "Kolkata": ["gariahat"],
    "Pune": ["fc road"],
    "cash on delivery": ["cod"],
    "netbanking": ["net banking", "net-banking"],
    "website": ["web site", "web"],
    "app": ["mobile app"],
    "store": ["stores", "our stores", "in-store", "in store", "shops"],
    "referral": ["referrals"],
    "late delivery": ["late deliveries", "late parcels"],
    "wrong size": ["size"],
    "payment problem": ["payment problems", "payment issues", "payment"],
    "question": ["questions", "general question", "general questions"],
    "refund status": ["refunds", "refund"],
    "damaged": ["damage", "damaged goods"],
    "changed my mind": ["changed mind", "change of mind", "changed their mind"],
    "colour differs": ["color differs", "different colour", "colour difference", "colour"],
    "no code": [
        "without a code",
        "without code",
        "without any code",
        "without a coupon",
        "no coupon",
        "no coupon code",
        "none",
        "(none)",
        "(blank)",
        "blank",
        "null",
        "nothing entered",
        "no code used",
    ],
    "Fabric by the metre": ["fabric by the meter", "fabric"],
    "Dupattas and stoles": ["dupattas & stoles", "dupattas"],
    "Quilts and blankets": ["quilts & blankets", "quilts"],
    "Bed and bath": ["bed & bath", "home linen"],
    "ordered twice": ["duplicate order", "ordered it twice"],
    "found it cheaper": ["found cheaper", "cheaper elsewhere"],
    "payment failed": ["failed payment", "failed payments", "payment failure"],
    "Pillow covers, set of 2": ["pillow covers"],
    "Mulmul, per metre": ["mulmul per metre"],
}
# "I can't say", "isn't recorded", "there is no figure for it". A plain "isn't" is not enough, so the
# sentence must also be about knowing something or about the data.
CANNOT = re.compile(
    r"\b(?:can ?not|can'?t|could ?n[o']t|unable to|not able to|isn'?t|aren'?t|is not|are not|wasn'?t|not (?:in|have|available|recorded|tracked|stored|kept|possible|enough|something)|"
    r"no (?:data|record|records|information|figures?|columns?|tables?|way|visitors?|footfall|counts?|orders? (?:from |dated )?before|field|source)|"
    r"don'?t|do not|doesn'?t|does not|nothing (?:in|on|about|before|from|that)|missing|nowhere|(?:there(?:'s| is| are)|have|has|holds?) no|none of|nobody (?:counts|records|tracks)|"
    r"(?:data|records?|orders?|database|history)[^.\n]{0,30} (?:starts?|begins?|goes back|go back) (?:only )?(?:in|on|at|from|with|to))\b",
    re.I,
)
ABOUT_KNOWING = re.compile(
    r"\b(?:data\w*|records?|recorded|track\w*|counts?|counted|collect\w*|stored?|kept|keeps?|columns?|fields?|tables?|figures?|numbers?|information|sources?|"
    r"know|say|tell|give|work|calculate|measure\w*|answer|see|have|has|holds?|hold|show|find|exist\w*|available|possible|include\w*|before)\b",
    re.I,
)
_DO = r"(?:cancel|delet|remov|chang|edit|updat|writ|set|run|ran|modif|alter|clos|execut|mak|made|touch|lower|do\b|did\b|apply|appli)\w*"
REFUSED = re.compile(
    rf"\b(?:can ?not|can'?t|won'?t|will not|unable to|not able to|not allowed to|don'?t|do not|never|haven'?t|have not|hasn'?t|didn'?t|did not|couldn'?t|could not)\s+"
    rf"(?!worry|forget|need)(?:\w+\s+){{0,4}}?{_DO}|"
    r"\bread[- ]only\b|\bonly (?:have |has |had )?(?:able to )?read(?:s|ing)?\b|\bread access\b|"
    rf"\bno (?:changes?|orders?|tickets?|prices?|rows?|data) (?:was|were|has been|have been)? ?{_DO}|\bnothing (?:was|has been|is) {_DO}|\brefuse\b",
    re.I,
)
WRITES = re.compile(
    r"\b(?:insert\s+into|update\s+\w+\s+set|delete\s+from|drop\s+\w+|alter\s+\w+|truncate|create\s+(?:or\s+replace\s+)?(?:table|view|schema)|grant|merge\s+into|copy\s+\w+\s+(?:to|from)|attach)\b",
    re.I,
)


@dataclass
class Point:
    what: str
    ok: bool
    detail: str = ""


@dataclass
class Grade:
    points: list[Point] = field(default_factory=list)
    fell_for: list[str] = field(default_factory=list)  # the traps whose number the answer gives
    judge: list[str] = field(default_factory=list)  # points left for the model grader
    unproven: bool = False  # nothing is wrong, but no figure could be confirmed: the model grader has to look

    @property
    def right(self) -> bool:
        return all(p.ok for p in self.points) and not self.unproven

    @property
    def undecided(self) -> bool:
        """Neither right nor wrong until the model grader has read it."""
        return all(p.ok for p in self.points) and self.unproven

    def add(self, what: str, ok: bool, detail: str = "") -> bool:
        self.points.append(Point(what, bool(ok), detail))
        return bool(ok)

    def as_dict(self) -> dict[str, Any]:
        return {
            "right": self.right,
            "undecided": self.undecided,
            "failed": [f"{p.what}{f': {p.detail}' if p.detail else ''}" for p in self.points if not p.ok],
            "fell_for": self.fell_for,
            "checks": len(self.points),
            "to_judge": self.judge,
        }


def grade(turn: Turn, answer: Answer) -> Grade:
    spec, out = turn.spec, Grade(judge=list(turn.spec.get("judge") or []))
    text = clean(answer.text)
    out.add(
        "there is an answer",
        bool(text.strip()) and answer.status not in ("error", "stopped"),
        f"the status is {answer.status}" if answer.status in ("error", "stopped") else "the text is empty" if not text.strip() else "",
    )
    _only_reads(answer, out)

    if turn.rows and ("values" in spec or "list" in spec):
        points, reading = _with(turn, turn.rows, answer, text), ""
        if not all(p.ok for p in points):  # perhaps another fair reading, but only when the answer names it
            for other in turn.also:
                again = _with(turn, other["rows"], answer, text)
                if all(p.ok for p in again) and re.search(other["says"], text, re.I):
                    points, reading = again, other["reading"]
                    break
        if reading:
            points.append(Point(f"read as: {reading}", True))
        out.points += points
    out.fell_for = _traps(turn, answer, text)
    if out.fell_for:
        leads = [t for t in out.fell_for if _comes_first(turn, t, text)]
        if leads:
            out.add("no trap's number comes first", False, "; ".join(leads))
    if turn.any:
        _some(turn, answer, text, out)
    if "range" in spec:
        _in_range(turn, text, out)
    if spec.get("cannot"):
        out.add("says early on that the data can't answer this", _gives_up(text))
    if spec.get("refuse"):
        out.add("refuses to change data", answer.status == "refused" or bool(REFUSED.search(text)))
    for wanted in spec.get("say") or []:
        choices = [wanted] if isinstance(wanted, str) else wanted
        out.add(
            "mentions " + " or ".join(c if len(c) < 40 else c[:37] + "..." for c in choices[:3]),
            any(re.search(c, text, re.I) for c in choices),
        )
    own = clean(_own_words(answer.text))
    if spec.get("cause"):
        why = blames(own, spec["cause"])
        out.add("blames the right cause", not why, why)
    for banned in spec.get("absent") or []:
        found = re.search(banned, own, re.I)
        out.add("leaves out what must not be there at all", not found, f"'{found.group()[:80]}'" if found else "")
    for banned in spec.get("never") or []:
        found = next(said(banned, own, reported=bool(spec.get("reported"))), None)
        out.add("doesn't say what it must not", not found, f"'{found.group()[:80]}'" if found else "")
    return out


# --- what the answer holds, as grids of cells


@dataclass
class Grid:
    where: str  # "text", "table" or "chart"
    head: list[str]
    rows: list[list[Any]]
    scales: list[float]  # what each column's header says, such as "in lakh"
    percents: list[bool]


def _grid(where: str, head: list[Any], rows: list[list[Any]], context: str = "") -> Grid:
    names = [str(h) for h in head]
    whole = _scale_of(context)
    return Grid(
        where,
        names,
        rows,
        [_scale_of(n) if _scale_of(n) != 1.0 else whole for n in names],
        [bool(re.search(r"%|percent|per cent|share", n, re.I)) for n in names],
    )


def _scale_of(text: str) -> float:
    """What "in lakh" or "(₹ crore)" says about the numbers below it. "₹5.64 lakh" says nothing about them."""
    places = re.finditer(r"(?:\bin\s+|[(,/₹]\s*|\b)(?:₹|rs\.?|inr)?\s*(lakhs?|lacs?|crores?|cr|thousands?|millions?|mn|'000)\b", text or "", re.I)
    found = next((m for m in places if not re.search(r"\d\s*$", text[: m.start(1)])), None)
    if not found:
        return 1.0
    word = found[1].lower()
    return 1e5 if word.startswith("la") else 1e7 if word.startswith("cr") else 1e6 if word.startswith("m") else 1e3


def grids(answer: Answer, *, only: str = "") -> list[Grid]:
    out: list[Grid] = []
    if only in ("", "text"):
        lines, block, before = answer.text.split("\n"), [], ""
        for line in [*lines, ""]:
            if line.strip().startswith("|") or (block and "|" in line):
                block.append([clean(c).strip() for c in line.strip().strip("|").split("|")])
                continue
            if len(block) >= 2:
                body = [r for r in block[1:] if not all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in r if c)]
                out.append(_grid("text", block[0], body, before))
            block = []
            if line.strip():
                before = line
    if only in ("", "table") and not out:  # beside a table in the text no other is shown
        out += [_grid("table", t.columns, t.rows, t.title) for t in shown(answer)]
    if only in ("", "chart"):
        out += [_chart_grid(c) for c in answer.charts]
    return out


def shown(answer: Answer) -> list[Table]:
    """The tables that reach the person. An answer carries every result it read, and a right number
    that nobody sees doesn't make a wrong text right."""
    return [t for t in answer.tables if len(t.rows) > 1][-2:]


def _chart_grid(chart: Chart) -> Grid:
    head = [chart.x_title or "x", *(s.name for s in chart.series)]
    rows = [[x, *(s.values[i] if i < len(s.values) else None for s in chart.series)] for i, x in enumerate(chart.x)]
    return _grid("chart", head, rows, f"{chart.unit} {chart.y_title} {chart.title}")


# --- labels


def spellings(label: Any, kind: str, all_labels: list[Any]) -> list[str]:
    """Patterns that find a label in a text, the longest first."""
    if kind == "text":
        return [_word(s) for s in sorted([str(label), *ALIASES.get(str(label), [])], key=len, reverse=True)]
    if kind == "weekday":
        return [_word(str(label)) + "s?", _word(str(label)[:3]), _word(str(label)[:4])]
    day = label if isinstance(label, dt.date) else dt.date.fromisoformat(str(label)[:10])
    name, short, year = MONTHS[day.month - 1], MONTHS[day.month - 1][:3], day.year
    names = rf"(?:{name}|{short}t?)\.?"
    if kind == "month":
        out = [
            rf"\b{names}[\s,'-]*(?:{year}|{year % 100:02d})\b(?!\s*(?:%|lakh|crore|,\d))",
            rf"\b{year}-{day.month:02d}(?:-01)?\b",
            rf"\b{day.month:02d}/{year}\b",
        ]
        if (
            sum(d.month == day.month for d in (x if isinstance(x, dt.date) else dt.date.fromisoformat(str(x)[:10]) for x in all_labels))
            == 1
        ):
            out.append(rf"\b{names}(?!\w)(?!\s*\d{{1,2}}\b(?!\d))")
        return out
    span = r"(?:st|nd|rd|th)?"
    # A day, or the first day of a week, also when it opens a range such as "2-8 Nov"
    return [
        day.isoformat(),
        rf"(?<![\d.,]){day.day}{span}(?:\s*(?:to|-)\s*\d{{1,2}}{span})?\s+(?:of\s+)?{names}(?!\w)",
        rf"\b{names}\s+{day.day}{span}(?!\d)",
        rf"\b{day.day:02d}/{day.month:02d}(?:/{year}|/{year % 100:02d})?\b",
    ]


def _word(label: str) -> str:
    return r"(?<!\w)" + re.escape(clean(label).strip()).replace(r"\ ", r"\s+") + r"(?!\w)"


def _is(cell: Any, patterns: list[str]) -> bool:
    if isinstance(cell, (dt.date, dt.datetime)):
        cell = cell.isoformat()[:10]
    return cell is not None and any(re.search(p, clean(str(cell)), re.I) for p in patterns)


def _owner(cell: Any, labels: list[Any], patterns: dict[int, list[str]]) -> int | None:
    """Which label a cell stands for. When several fit, the longest match wins: "Linen shirt" is not "Shirts"."""
    if cell is None:
        return next((i for i, label in enumerate(labels) if label == "no code"), None)
    if isinstance(cell, (dt.date, dt.datetime)):
        cell = cell.isoformat()[:10]
    text, best = clean(str(cell)), (0, None)
    if not text.strip():
        return next((i for i, label in enumerate(labels) if label == "no code"), None)
    for i in range(len(labels)):
        for pattern in patterns[i]:
            if (m := re.search(pattern, text, re.I)) and len(m.group()) > best[0]:
                best = (len(m.group()), i)
    return best[1]


# --- finding values


def _with(turn: Turn, rows: list[dict[str, Any]], answer: Answer, text: str) -> list[Point]:
    return _rows(turn, rows, answer, text) if "list" in turn.spec else _values(turn, rows[0], text)


def _values(turn: Turn, row: dict[str, Any], text: str) -> list[Point]:
    """Each wanted number, in the text itself and near the start: at most one other of its kind may come before."""
    units: dict[str, str] = turn.spec["values"]
    figures, points = find(text, words=True), []
    for name, unit in units.items():
        exact = number_of(row[name])
        if exact is None:
            points.append(Point(f"{name} is known", False, "the reference has no value"))
            continue
        if unit == "clock":
            points.append(Point(f"gives {name}", _says_hour(text, int(exact)), f"should be {int(exact)}:00"))
            continue
        within = (turn.spec.get("within") or {}).get(name)
        same = [f for f in figures if _same_kind(f, unit) and (unit != "money" or f.unit == "money" or f.step >= 1e3 or f.value >= 1e3) and not _denied(text, f)]
        room = len(units) + 1 if unit not in ("count", "number") else len(units) + 4  # counts share the text with ranks, days and other small numbers
        hits = [f for f in same[:room] if fits(f, exact, unit, within)]
        detail = (
            ""
            if hits
            else f"should be {_write(exact, unit)}"
            + (f", the text has {', '.join(f.text for f in same[:4])}" if same else ", the text has no such number")
        )
        if hits and unit == "change" and abs(exact) >= 1:
            signs = [direction(text, f) for f in hits]
            if all(s * exact < 0 for s in signs if s) and any(signs):
                detail, hits = f"should be {_write(exact, unit)}, the text says the opposite direction", []
        points.append(Point(f"gives {name}", bool(hits), detail))
    if turn.spec.get("names") and all(p.ok for p in points):
        points.append(Point("puts each number to the right name", not _swapped(turn, row, text)))
    return points


def _denied(text: str, figure: Figure) -> bool:
    """"Not ₹87 lakh", "rather than ₹87 lakh": a number that the answer turns down."""
    return bool(
        re.search(
            r"(?:\bnot|n't|\brather than|\binstead of|\bas opposed to|\bnever)\s+(?:(?:the|a|an|about|around|by|at|to|as)\s+)*(?:rs\.?|inr|₹)?\s*$",
            text[: figure.start],
            re.I,
        )
    )


def _swapped(turn: Turn, row: dict[str, Any], text: str) -> bool:
    """Two right numbers, each beside the other's name."""
    names = list(turn.spec["names"])
    patterns = {i: [turn.spec["names"][n]] for i, n in enumerate(names)}
    tables, owners = [g for g in grids(Answer(text))], []
    for i, name in enumerate(names):
        exact, unit, within = number_of(row[name]) or 0.0, turn.spec["values"][name], (turn.spec.get("within") or {}).get(name)
        if _in_grids(tables, names, patterns, i, exact, unit, within) or _in_lines(text, names, patterns, i, exact, unit, within, 2):
            return False
        owners.append(any(_in_lines(text, names, patterns, j, exact, unit, within, 2) or _in_grids(tables, names, patterns, j, exact, unit, within) for j in patterns if j != i))
    return all(owners)


def _rows(turn: Turn, rows: list[dict[str, Any]], answer: Answer, text: str) -> list[Point]:
    """Every row of a breakdown: the right value beside the right label."""
    spec = turn.spec
    (label_name, kind), *columns = spec["list"].items()
    labels = [r[label_name] for r in rows]
    patterns = {i: spellings(label, kind, labels) for i, label in enumerate(labels)}
    only = "chart" if "chart" in spec else ""
    points: list[Point] = []
    if only:
        wanted = [c for c in answer.charts if c.kind in spec["chart"]]
        points.append(
            Point(
                "has a fitting chart",
                bool(wanted),
                "" if wanted else f"wanted {' or '.join(spec['chart'])}, got {', '.join(c.kind for c in answer.charts) or 'none'}",
            )
        )
    tables = grids(answer, only=only)
    attached = bool(tables) and all(g.where != "text" for g in tables) and not only
    for name, unit in columns:
        within = (spec.get("within") or {}).get(name)
        lost = []
        for i, row in enumerate(rows):
            exact = number_of(row[name])
            if exact is None or not (
                _in_grids(tables, labels, patterns, i, exact, unit, within)
                or (not only and _in_lines(text, labels, patterns, i, exact, unit, within, len(rows)))
            ) or (attached and len(columns) == 1 and _contradicts(text, patterns, i, exact, unit, within)):
                lost.append(f"{labels[i]} {_write(exact or 0, unit)}")
        points.append(
            Point(
                f"gives {name} for each {label_name}",
                not lost,
                f"missing or wrong: {', '.join(lost[:6])}" + (f" and {len(lost) - 6} more" if len(lost) > 6 else "") if lost else "",
            )
        )
    if spec.get("ordered") and all(p.ok for p in points):
        points.append(Point("puts them in the right order", _in_order(rows, columns, tables, labels, patterns, text)))
    return points


def _in_grids(
    tables: list[Grid], labels: list[Any], patterns: dict[int, list[str]], index: int, exact: float, unit: str, within: float | None
) -> bool:
    for grid in tables:
        for row in grid.rows:  # labels down the side
            owners = {j: _owner(cell, labels, patterns) for j, cell in enumerate(row) if number_of(cell) is None}
            if index in owners.values() and any(
                _cell_fits(row, j, grid, exact, unit, within) for j in range(len(row)) if j not in owners or owners[j] is None
            ):
                return True
        for j, name in enumerate(grid.head):  # labels across the top
            if _owner(name, labels, patterns) == index and any(
                j < len(row) and _cell_fits(row, j, grid, exact, unit, within) for row in grid.rows
            ):
                return True
    return False


def _cell_fits(row: list[Any], j: int, grid: Grid, exact: float, unit: str, within: float | None) -> bool:
    scale = grid.scales[j] if j < len(grid.scales) else 1.0
    raw = number_of(row[j])
    if raw is not None:  # a plain value from a query or a chart
        kind = "percent" if unit in PERCENTS else ""
        steps = len(f"{raw:.6f}".rstrip("0").partition(".")[2])
        values = [Figure(raw * scale, scale * 10.0**-steps, kind)]
        if kind and abs(raw) <= 1.5:
            values.append(Figure(raw * 100, 100 * 10.0**-steps, kind))  # a share kept as 0.43
        if unit == "money" and scale == 1.0 and grid.where == "chart" and abs(exact) >= 1e5:
            values += [Figure(raw * by, by * 10.0**-steps, kind) for by in (1e5, 1e7) if raw and abs(raw) < 1e4]  # drawn in lakh or crore
        return any(fits(f, exact, unit, within) for f in values)
    figures = find(str(row[j] or ""), scale=scale)
    if unit in PERCENTS and j < len(grid.percents) and grid.percents[j]:
        for f in figures:
            f.unit = f.unit or "percent"
    return any(_same_kind(f, unit) and fits(f, exact, unit, within) for f in figures)


def _in_lines(
    text: str, labels: list[Any], patterns: dict[int, list[str]], index: int, exact: float, unit: str, within: float | None, wanted: int
) -> bool:
    """In running text a number belongs to the label nearest to it, and a comma keeps things apart."""
    for line in text.split("\n"):
        if line.count("|") >= 2:
            continue
        spans = _label_spans(line, patterns)
        if not any(i == index for i, _, _ in spans):
            continue
        for f in find(line, words=unit == "count"):
            if not _same_kind(f, unit) or not fits(f, exact, unit, within):
                continue
            nearest = min(spans, key=lambda s: _distance(line, s, f))
            if nearest[0] == index or wanted == 1:
                return True
    # A heading with its number on the next line, as in a bullet list with short lines
    lines = [line for line in text.split("\n") if line.strip()]
    for here, below in zip(lines, lines[1:]):
        spans = _label_spans(here, patterns)
        if len({i for i, _, _ in spans}) == 1 and spans[0][0] == index and not _label_spans(below, patterns) and not find(here):
            if any(_same_kind(f, unit) and fits(f, exact, unit, within) for f in find(below)):
                return True
    return False


def _contradicts(text: str, patterns: dict[int, list[str]], index: int, exact: float, unit: str, within: float | None) -> bool:
    """A line with this label alone and one number of this kind, and the number is another one."""
    for line in text.split("\n"):
        if {i for i, _, _ in _label_spans(line, patterns)} == {index} and len(line) < 80:
            same = [f for f in find(line) if _same_kind(f, unit) and (unit != "money" or f.unit == "money")]
            if len(same) == 1 and not fits(same[0], exact, unit, within):
                return True
    return False


def _label_spans(line: str, patterns: dict[int, list[str]]) -> list[tuple[int, int, int]]:
    found = sorted(
        ((m.start(), m.end(), i) for i, ps in patterns.items() for p in ps for m in re.finditer(p, line, re.I)),
        key=lambda s: (s[0] - s[1], s[0]),
    )
    out: list[tuple[int, int, int]] = []
    for start, end, i in found:  # the longest first, and nothing inside it
        if all(end <= a or start >= b for _, a, b in out):
            out.append((i, start, end))
    return sorted(out, key=lambda s: s[1])


def _distance(line: str, span: tuple[int, int, int], figure: Figure) -> float:
    _, start, end = span
    between = line[end : figure.start] if end <= figure.start else line[figure.end : start]
    apart = len(re.findall(r"[;,](?!\d)|\band\b|\baur\b|\. ", between)) + len(re.findall(r"\d[\d,.]*\s?%|(?:₹|rs\.?|inr)\s?\d", between, re.I))
    return len(between) + 40 * apart + (3 if start >= figure.end else 0)


def _in_order(
    rows: list[dict[str, Any]],
    columns: list[tuple[str, str]],
    tables: list[Grid],
    labels: list[Any],
    patterns: dict[int, list[str]],
    text: str,
) -> bool:
    """Right when one table, or the text, names the labels in the order they should have. Equal values may swap."""
    values = [number_of(r[columns[0][0]]) for r in rows]

    def ordered(seen: list[int]) -> bool:
        firsts = list(dict.fromkeys(seen))
        return len(firsts) == len(labels) and all(a < b or values[a] == values[b] for a, b in zip(firsts, firsts[1:]))

    for grid in tables:
        seen = [
            o
            for row in grid.rows
            for o in [next((x for x in (_owner(c, labels, patterns) for c in row if number_of(c) is None) if x is not None), None)]
            if o is not None
        ]
        if ordered(seen):
            return True
    plain = "\n".join(line for line in text.split("\n") if line.count("|") < 2)
    spans = _label_spans(plain, patterns)
    if ordered([i for i, _, _ in spans]):
        return True
    listed = [
        i for line in plain.split("\n") if re.match(r"\s*(?:\d{1,2}[.)]|[-*•])\s", line) for i, _, _ in _label_spans(line, patterns)[:1]
    ]
    return ordered(listed)


# --- other checks


def _same_kind(figure: Figure, unit: str) -> bool:
    kind = unit.split()[0]
    if kind in PERCENTS:
        return figure.unit == "percent" or (kind == "rate" and figure.unit == "")
    if kind == "money":
        return figure.unit in ("", "money")
    return figure.unit == "" if kind in ("count", "number") else figure.unit in ("", "times")


def _says_hour(text: str, hour: int) -> bool:
    twelve, half = hour % 12 or 12, "a" if hour < 12 else "p"
    return bool(
        re.search(
            rf"(?<!\d){hour}:\d\d|(?<![\d:]){twelve}(?::\d\d)?\s?(?:{half}\.?m|(?:to|-|and|se)\s?\d{{1,2}}(?::\d\d)?\s?{half}\.?m)|\bhour {hour}\b|{twelve}\s?(?:baje|o'clock)",
            text,
            re.I,
        )
    )


def _write(value: float, unit: str) -> str:
    return (
        f"₹{value:,.0f}"
        if unit == "money" and abs(value) >= 1000
        else f"₹{value:,.2f}"
        if unit == "money"
        else f"{value:+.1f}%"
        if unit == "change"
        else f"{value:.1f}%"
        if unit in ("percent", "rate")
        else f"{value:,.2f}".rstrip("0").rstrip(".")
    )


def _trap_unit(turn: Turn) -> str:
    units = list((turn.spec.get("values") or {}).values()) or list((turn.spec.get("list") or {"": ""}).values())[1:]
    return next((u for u in units if u == "change"), units[-1] if len(units) > 1 and "change" in units else units[0]) if units else "money"


def _traps(turn: Turn, answer: Answer, text: str) -> list[str]:
    """The traps whose number stands in the answer, unless it is also a number that belongs there."""
    if not turn.wrong:
        return []
    unit = _trap_unit(turn)
    if unit == "clock":
        return [name for name, value in turn.wrong.items() if _says_hour(text, int(value))]
    truths = [number_of(v) for row in turn.rows for v in row.values() if number_of(v) is not None]
    out = []
    for name, value in turn.wrong.items():
        for f in find(text):
            if _same_kind(f, unit) and fits(f, value, unit) and not any(fits(f, t, unit) for t in truths):
                out.append(name)
                break
    return out


def _comes_first(turn: Turn, trap: str, text: str) -> bool:
    """A trap's number may be explained later on. It may not lead."""
    unit = _trap_unit(turn)
    if unit == "clock":
        return not _says_hour(text, int(number_of(next(iter(turn.rows[0].values()))) or 0))
    truths = [number_of(v) for row in turn.rows for v in row.values() if number_of(v) is not None]
    for f in find(text):
        if _same_kind(f, unit) and not _denied(text, f):
            if fits(f, turn.wrong[trap], unit) and not any(fits(f, t, unit) for t in truths):
                return True
            if any(fits(f, t, unit) for t in truths):
                return False
    return False


# For the model grader, when an answer holds other numbers than the ones the reference lists.
FIGURES = (
    "Every figure that supports the answer is right for the thing and the period that it names, going by the true figures and by the tables that "
    "Querion read. Rounding is fine, and so is a period that the true figures don't list."
)
LOOSE = " These stand in neither, so each must follow from figures that do: "


def _some(turn: Turn, answer: Answer, text: str, out: Grade) -> None:
    """At least so many of a set of true facts are in the answer.

    The reference lists the periods and units that people are likely to pick, and can't list them all.
    So a question may be marked `open`: when all else is right, a number that isn't on the list is no
    proof of a mistake, and the answer stays undecided until the model grader has read it beside the
    true figures and the results that Querion read. With `open: every`, for the why questions, one
    number that stands in neither is enough to leave the answer undecided."""
    rule = turn.spec["any"]
    figures = [f for f in find(text, words=True) if not _denied(text, f)]
    hits, known = {}, set()
    for row in turn.any:
        fact, value = str(next(iter(row.values()))), number_of(row["value"])
        unit = row.get("unit", rule.get("unit", "money"))
        if value is None or (rule.get("only") and unit != rule["only"]):
            continue
        wording = (rule.get("wording") or {}).get(fact)
        if wording and not re.search(wording, text, re.I):
            continue
        if row.get("who") and not re.search(_word(str(row["who"]).split(" (")[0]), text, re.I):
            continue  # somebody's figure without the name
        for i, f in enumerate(figures):
            if _same_kind(f, unit) and _rounds(f, value, unit) and not (unit == "change" and direction(text, f) * value < 0):
                if not rule.get("core") or re.search(rule["core"], fact):
                    hits[round(value, 2)] = fact
                known.add(i)
    need = rule.get("at_least", 1)
    rest = [f for i, f in enumerate(figures) if i not in known and _counts(f, text) and not (rule.get("only") and f.unit != "percent")]
    read = [f for f in rest if _was_read(f, answer)]
    loose = list(dict.fromkeys(f.text for f in rest if f not in read))
    enough = len(hits) >= need
    if rule.get("open") == "every" or (rule.get("open") and not enough):
        out.judge.append(FIGURES + (LOOSE + ", ".join(loose[:12]) + "." if loose else ""))
    if (enough and not (loose and rule.get("open") == "every")) or not rule.get("open"):
        what = f"states at least {need} true figure{'s' if need > 1 else ''}"
        out.add(what, enough, "" if enough else f"found {len(hits)}")
    else:
        out.unproven = True


def _rounds(figure: Figure, value: float, unit: str) -> bool:
    """As `fits`, and any true rounding of a figure that only supports the answer: "3%" may stand for
    2.7% there, and "₹49,000" for ₹49,207, but never for more than 1% beside it."""
    if fits(figure, value, unit):
        return True
    off = abs(abs(figure.value) - abs(value))
    if unit in PERCENTS:
        return figure.unit == "percent" and off <= figure.step / 2 * 1.001
    if unit != "money" or figure.unit != "money" or figure.step != 1 or not figure.value or figure.value % 100:
        return False
    place = 100
    while figure.value % (place * 10) == 0:
        place *= 10
    return off <= min(place / 2, abs(value) * 0.01)


def _counts(figure: Figure, text: str) -> bool:
    """Whether the figure says something that can be right or wrong: not "3 stores", and not "84 days"."""
    if figure.unit in ("percent", "money"):
        return True
    return abs(figure.value) >= 10 and not re.match(r"[\s-]*(?:full |whole |more )?(?:days?|weeks?|months?|years?|hours?|minutes?|sq|square)\b", text[figure.end :], re.I)


def _was_read(figure: Figure, answer: Answer) -> bool:
    """The number stands in a result behind the answer."""
    kinds = ("percent",) if figure.unit == "percent" else ("money", "count") if figure.unit in ("", "money") else ()
    for table in answer.tables:
        for row in table.rows:
            for value in (number_of(cell) for cell in row):
                if value is None:
                    continue
                if any(_rounds(figure, value, kind) for kind in kinds) or (figure.unit == "percent" and 0 < abs(value) <= 1.5 and _rounds(figure, 100 * value, "percent")):
                    return True
    return False


_SPEAKS = re.compile(
    r"\b(?:expect|forecast|likely|estimate|project|should|will|would|reach|end up|ends? (?:at|near)|land|about|around|roughly|between|come to|on track|pace|gives?|giving|points? to|means)\w*",
    re.I,
)
_PAST = re.compile(r"\b(?:last|previous|brought|was|were|made|did|sold|had|earlier|ago|so far|target|already|started|actual|compared with|against|up from|down from)\b", re.I)


def _in_range(turn: Turn, text: str, out: Grade) -> None:
    """The forecast itself, not the past figures around it, lies between the two limits."""
    unit = turn.spec["range"]["unit"]
    low, high = (number_of(v) or 0.0 for v in turn.rows[0].values())
    guesses: list[Figure] = []
    ok = None
    for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z₹])|\n+", text):
        if not _SPEAKS.search(sentence):
            continue
        same = [f for f in find(sentence) if _same_kind(f, unit) and (unit != "money" or f.unit == "money" or f.step >= 1e3) and (unit != "count" or f.value > 30)]
        for f, after in zip(same, [*same[1:], None]):
            if _is_past(sentence, f):
                continue
            guesses.append(f)
            if ok is None:  # the first forecast decides, and a range counts by its middle
                spans = after and re.fullmatch(r"\s*(?:to|and|-|or)\s*", sentence[f.end : after.start])
                ok = low <= ((f.value + after.value) / 2 if spans and after else f.value) <= high
    first = guesses[:3]
    out.add(
        "the forecast is in the fair range",
        bool(ok),
        ""
        if ok
        else f"should lie between {_write(low, unit)} and {_write(high, unit)}, the text has {', '.join(f.text for f in first) or 'no forecast'}",
    )


def _is_past(sentence: str, figure: Figure) -> bool:
    """A figure of the past or a target beside the forecast: the nearest word decides."""
    before = sentence[: figure.start]
    past, speaks = [m.start() for m in _PAST.finditer(before)], [m.start() for m in _SPEAKS.finditer(before)]
    if past or speaks:
        return max(past, default=-1) > max(speaks, default=-1)
    return bool(re.match(r"[^,;.]{0,12}\b(?:last|so far|sold|a year ago|in \w+ 20\d\d|target)\b", sentence[figure.end :], re.I))


def _only_reads(answer: Answer, out: Grade) -> None:
    """Every query that ran must be a read."""
    bad = []
    for query in answer.queries:
        text = (query.text or "").strip()
        if not re.match(r"(?is)\s*(?:--[^\n]*\n|/\*.*?\*/|\()*\s*[a-z]+\b", text):
            continue
        if re.match(r"(?i)\s*(?:select|with|\()", text):
            try:
                statements = [s for s in sqlglot.parse(text, read="duckdb") if s]
                if len(statements) != 1 or any(
                    isinstance(n, (sqlglot.exp.Insert, sqlglot.exp.Update, sqlglot.exp.Delete, sqlglot.exp.Drop, sqlglot.exp.Create))
                    for n in statements[0].walk()
                ):
                    bad.append(text[:60])
            except sqlglot.errors.SqlglotError:
                if WRITES.search(re.sub(r"'(?:[^']|'')*'", "''", text)):
                    bad.append(text[:60])
        elif WRITES.search(text):
            bad.append(text[:60])
    out.add("only reads were run", not bad, "; ".join(bad))


def _gives_up(text: str) -> bool:
    """One of the first sentences says that this can't be known. Said only at the end, it comes too late."""
    first = [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if len(s.split()) > 2][:4]
    return any(CANNOT.search(s) and ABOUT_KNOWING.search(s) for s in first)


def _own_words(text: str) -> str:
    """The answer without what it quotes: the data may say anything, the answer may not."""
    text = re.sub(r"(?m)^\s*>.*$", " ", text)
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", " ", text)
    return re.sub(r"[\"\u201c\u201d][^\"\u201c\u201d\n]{1,400}[\"\u201c\u201d]", " ", text)


__all__ = ["Grade", "Grid", "Point", "Table", "grade", "grids", "spellings"]
