"""What a run leaves on disk: one JSON line for each question, and a first line about the run.

Answers are kept whole, so they can be graded again after the grader has changed without
paying for them again, and anybody can read why an answer passed or failed.
"""

from __future__ import annotations

import datetime as dt
import decimal
import hashlib
import json
import math
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from evals.bank import HERE, Item, Turn
from querion.types import Answer, Chart, Query, Table

RUNS = HERE / "runs"
_ROWS = 500  # rows of one table that are kept


def plain(value: Any) -> Any:
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value if value is None or isinstance(value, (str, int, float, bool)) else str(value)


def pack(answer: Answer) -> dict[str, Any]:
    return {
        "status": answer.status,
        "text": answer.text,
        "tables": [
            {
                "title": t.title,
                "columns": t.columns,
                "kinds": list(t.kinds),
                "rows": plain(t.rows[:_ROWS]),
                "cut": len(t.rows) > _ROWS or t.truncated,
                "query": t.query,
            }
            for t in answer.tables
        ],
        "charts": [plain(c.as_dict()) for c in answer.charts],
        "files": [f.name for f in answer.files],
        "queries": [{"source": q.source, "text": q.text, "rows": q.rows, "seconds": round(q.seconds, 3)} for q in answer.queries],
        "notes": answer.notes,
        "next": answer.next,
    }


def unpack(data: dict[str, Any]) -> Answer:
    return Answer(
        data["text"],
        data["status"],
        tables=[
            Table(t["columns"], t["rows"], t["kinds"], t["cut"], query=t["query"], id=f"t{i}", title=t["title"])
            for i, t in enumerate(data["tables"], 1)
        ],
        charts=[Chart.from_dict(c) for c in data["charts"]],
        queries=[Query(q["source"], q["text"], q["rows"], q["seconds"]) for q in data["queries"]],
        notes=data["notes"],
        next=data["next"],
    )


def truth(turn: Turn) -> dict[str, Any]:
    """The right values, kept beside the answer for whoever reads the run, and for the model grader."""
    out: dict[str, Any] = {}
    if turn.spec.get("note"):
        out["note"] = turn.spec["note"]
    if turn.rows:
        out["rows"] = plain(turn.rows)
    if turn.any:
        out["facts"] = plain(turn.any)
    if turn.also:
        out["also right"] = {o["reading"]: plain(o["rows"]) for o in turn.also}
    if turn.wrong:
        out["traps"] = {k: round(v, 2) for k, v in turn.wrong.items()}
    return out


def read(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The first line, and the lines after it. A last line that was cut off by a crash is left out."""
    lines = []
    for line in path.read_text().splitlines():
        try:
            lines.append(json.loads(line))
        except ValueError:
            continue
    if not lines or "run" not in lines[0]:
        raise ValueError(f"{path} isn't a run: its first line should say which run it is.")
    return lines[0]["run"], lines[1:]


def add(path: Path, line: dict[str, Any]) -> None:
    broken = path.exists() and path.stat().st_size > 0 and not path.read_bytes()[-1:] == b"\n"
    with path.open("a") as out:
        out.write(("\n" if broken else "") + json.dumps(line, ensure_ascii=False, allow_nan=False) + "\n")


def write(path: Path, head: dict[str, Any], lines: Iterable[dict[str, Any]]) -> None:
    fresh = path.with_suffix(".new")
    fresh.unlink(missing_ok=True)
    for line in ({"run": head}, *lines):
        add(fresh, line)
    fresh.replace(path)


def load(folder: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A whole run: its answers, with the verdicts of the model grader put in where there are any."""
    head, lines = read(folder / "run.jsonl")
    known = verdicts(folder)
    for line in lines:
        for i, turn in enumerate(line["turns"]):
            points = turn["grade"]["to_judge"]
            turn["judged"] = known.get(key(line, i)) if points else []
        states = [state(t) for t in line["turns"]]
        line["right"], line["undecided"] = all(s == "right" for s in states), "wrong" not in states and "undecided" in states
        line["open"] = sum(waits(t) for t in line["turns"])
    return head, lines


def state(turn: dict[str, Any]) -> str:
    """right, wrong or undecided, with the model grader's verdict where there is one."""
    grade, judged = turn["grade"], turn.get("judged")
    if any(not p["ok"] for p in judged or []):
        return "wrong"
    if grade.get("undecided"):
        return "right" if judged else "undecided"
    return "right" if grade["right"] else "wrong"


def waits(turn: dict[str, Any]) -> bool:
    """Code found nothing wrong, and the model grader still has to look."""
    return turn.get("judged") is None and (turn["grade"]["right"] or bool(turn["grade"].get("undecided")))


def key(line: dict[str, Any], turn: int) -> str:
    """A verdict belongs to exactly this answer and these points."""
    part = line["turns"][turn]
    return hashlib.sha256(json.dumps([part["ask"], part["answer"]["text"], part["grade"]["to_judge"]]).encode()).hexdigest()[:24]


def verdicts(folder: Path) -> dict[str, list[dict[str, Any]]]:
    path = folder / "judged.jsonl"
    if not path.exists():
        return {}
    found = (json.loads(line) for line in path.read_text().splitlines() if line.strip())
    return {line["key"]: line["points"] for line in found if "key" in line}


def digest(paths: Iterable[Path]) -> str:
    out = hashlib.sha256()
    for path in sorted(paths):
        out.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return out.hexdigest()[:16]


def spread(items: list[Item], *, seed: int = 11) -> list[Item]:
    """The order in which questions are asked: the first N always cover the groups evenly,
    and a longer run begins with the questions of a shorter one."""
    places: dict[str, list[Item]] = {}
    for item in items:
        places.setdefault(item.group, []).append(item)
    ranked = []
    for group in places.values():
        group.sort(key=lambda i: hashlib.sha256(f"{seed}:{i.id}".encode()).digest())
        ranked += [(n / len(group), item) for n, item in enumerate(group)]
    order = {name: i for i, name in enumerate(places)}
    return [item for _, item in sorted(ranked, key=lambda pair: (pair[0], order[pair[1].group]))]


def likely(share: float, n: int) -> tuple[float, float]:
    """The range that holds the true share in 95 of 100 cases (Wilson's formula), from 0 to 1."""
    if not n:
        return 0.0, 1.0
    z = 1.959964
    middle = share + z * z / (2 * n)
    reach = z * math.sqrt(share * (1 - share) / n + z * z / (4 * n * n))
    low, high = (middle - reach) / (1 + z * z / n), (middle + reach) / (1 + z * z / n)
    return max(0.0, low), min(1.0, high)


def middle(values: Iterable[float | None], share: float = 0.5) -> float | None:
    """The median, or with 0.9 the value that nine of ten stay under."""
    found = sorted(v for v in values if v is not None)
    if not found:
        return None
    at = share * (len(found) - 1)
    low = int(at)
    return found[low] + (found[min(low + 1, len(found) - 1)] - found[low]) * (at - low)


def by_question(lines: Iterable[dict[str, Any]]) -> Iterator[tuple[str, str, list[dict[str, Any]]]]:
    found: dict[str, list[dict[str, Any]]] = {}
    for line in lines:
        found.setdefault(line["id"], []).append(line)
    for name, of in found.items():
        yield name, of[0]["group"], of
