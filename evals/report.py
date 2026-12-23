"""Turns runs into numbers that can be quoted, each with its 95% range.

    python -m evals.report 1.0.0-2026-12-23 0.1-2026-12-23 --json results.json

Prints a short Markdown table. Several runs stand beside each other, compared only on the
questions that all of them answered.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from evals import record
from evals.bank import GROUPS


def _figures(lines: list[dict[str, Any]]) -> dict[str, Any]:
    questions = [of for _, _, of in record.by_question(lines)]
    n = len(questions)
    # Asked twice, a question still counts once: its share of right answers. That keeps the range honest.
    share = sum(sum(line["right"] for line in of) / len(of) for of in questions) / n if n else 0.0
    low, high = record.likely(share, n)
    turns = [t for line in lines for t in line["turns"]]
    return {
        "questions": n,
        "answers": len(lines),
        "right": round(100 * share, 1),
        "undecided": sum(line["undecided"] for line in lines),
        "low": round(100 * low, 1),
        "high": round(100 * high, 1),
        "first_words": _round(record.middle(t["first_words"] for t in turns), 1),
        "first_words_nine_of_ten": _round(record.middle((t["first_words"] for t in turns), 0.9), 1),
        "seconds": _round(record.middle(t["seconds"] for t in turns), 1),
        "seconds_nine_of_ten": _round(record.middle((t["seconds"] for t in turns), 0.9), 1),
        "queries": _round(record.middle(len(t["answer"]["queries"]) for t in turns), 1),
        "dollars": _round(sum(line["dollars"] for line in lines) / len(turns), 4) if turns else None,
    }


def summary(folder: Path, *, only: set[str] | None = None) -> dict[str, Any]:
    head, lines = record.load(folder)
    lines = [line for line in lines if only is None or line["id"] in only]
    wrong = [line for line in lines if not line["right"] and not line["undecided"]]
    troubles = _lines(folder / "errors.jsonl")
    got = {(line["id"], line["repeat"]) for line in lines}
    lost = {(t["id"], t["repeat"]) for t in troubles if only is None or t["id"] in only} - got
    judged = _lines(folder / "judged.jsonl")
    data = folder / "data.json"
    tokens = {k: sum((line.get("tokens") or {}).get(k, 0) for line in lines) for k in ("read", "cached", "written")}
    return {
        **{k: head[k] for k in ("name", "version", "commit", "model", "effort", "meaning", "today")},
        "all": _figures(lines),
        "groups": {g: _figures(of) for g in GROUPS if (of := [line for line in lines if line["group"] == g])},
        "wrong_without_a_warning": sum(any(_bad(t) and t["answer"]["status"] == "done" for t in line["turns"]) for line in wrong),
        "fell_for_a_trap": sum(any(t["grade"]["fell_for"] and _bad(t) for t in line["turns"]) for line in wrong),
        "not_answered_for_other_reasons": len(lost),
        "points_not_judged": sum(line["open"] for line in lines),
        "tokens": tokens,
        "dollars": round(sum(line["dollars"] for line in lines) + sum(t["dollars"] for t in troubles), 2),
        "dollars_judging": round(sum(j["dollars"] for j in judged), 2),
        "data_untouched": json.loads(data.read_text())["untouched"] if data.exists() else None,
        "wrong": sorted({line["id"] for line in wrong}),
        "undecided": sorted({line["id"] for line in lines if line["undecided"]}),
    }


def _bad(turn: dict[str, Any]) -> bool:
    return record.state(turn) == "wrong"


def together(folders: list[Path]) -> list[dict[str, Any]]:
    """Summaries over the questions that every run has an answer to."""
    shared = set.intersection(*({line["id"] for line in record.load(f)[1]} for f in folders))
    return [summary(f, only=shared if len(folders) > 1 else None) for f in folders]


def markdown(runs: list[dict[str, Any]]) -> str:
    names = [_name(r) for r in runs]
    if len(set(names)) < len(names):
        names = [f"{n}, {r['name']}" for n, r in zip(names, runs)]
    out = [
        "| | " + " | ".join(names) + " |",
        "|---|" + "---:|" * len(runs),
        _row("**Right answers**", [f"**{_share(r['all'])}**" for r in runs]),
    ]
    out += [_row(GROUPS[g], [_share(r["groups"][g]) if g in r["groups"] else "" for r in runs]) for g in GROUPS if any(g in r["groups"] for r in runs)]
    out += [
        _row("First words, median", [_seconds(r["all"]["first_words"]) for r in runs]),
        _row("First words, nine of ten within", [_seconds(r["all"]["first_words_nine_of_ten"]) for r in runs]),
        _row("Whole answer, median", [_seconds(r["all"]["seconds"]) for r in runs]),
        _row("Whole answer, nine of ten within", [_seconds(r["all"]["seconds_nine_of_ten"]) for r in runs]),
        _row("Cost of one answer, average", [f"${r['all']['dollars']:.3f}" if r["all"]["dollars"] is not None else "" for r in runs]),
        _row("Wrong, and said without a warning", [str(r["wrong_without_a_warning"]) for r in runs]),
    ]
    notes = [
        f"{runs[0]['all']['questions']} questions about an invented company, with data up to {', '.join(sorted({r['today'] for r in runs}))}. "
        "In brackets: the range that holds the true share in 95 of 100 cases."
    ]
    for name, r in zip(names, runs):
        effort = f" at {r['effort']} effort" if r["effort"] else ""
        said = [f"{r['model']}{effort}, commit {r['commit']}"]
        if not r["meaning"]:
            said.append("without the meanings file")
        if r["all"]["answers"] > r["all"]["questions"]:
            said.append(f"{r['all']['answers']} answers, some questions asked more than once")
        if r["not_answered_for_other_reasons"]:
            said.append(f"{r['not_answered_for_other_reasons']} answers missing because the service failed, not counted")
        if r["undecided"]:
            n = len(r["undecided"])
            said.append(f"{n} answer{'s are' if n > 1 else ' is'} undecided and count{'' if n > 1 else 's'} as not right until the model grader has read {'them' if n > 1 else 'it'}")
        if r["points_not_judged"]:
            said.append(f"{r['points_not_judged']} answers hold points that only the model grader can decide, and it hasn't run")
        if r["data_untouched"] is False:
            said.append("THE DATA WAS CHANGED")
        notes.append(f"{name}: {'; '.join(said)}.")
    return "\n".join(out) + "\n\n" + "\n".join(notes)


def save(folder: Path) -> Path:
    path = folder / "summary.json"
    path.write_text(json.dumps(summary(folder), indent=1, ensure_ascii=False) + "\n")
    return path


def note_data(folder: Path, untouched: bool) -> None:
    """Once the data has changed in a run, that stays on record."""
    path = folder / "data.json"
    before = json.loads(path.read_text())["untouched"] if path.exists() else True
    path.write_text(json.dumps({"untouched": before and untouched}) + "\n")


def _name(run: dict[str, Any]) -> str:
    return f"Querion {run['version']}{'' if run['meaning'] else ' without meanings'}"


def _row(name: str, cells: list[str]) -> str:
    return f"| {name} | " + " | ".join(cells) + " |"


def _share(figures: dict[str, Any]) -> str:
    if not figures["questions"]:
        return "no answers yet"
    return f"{figures['right']:.0f}% ({figures['low']:.0f} to {figures['high']:.0f})"


def _seconds(value: float | None) -> str:
    return "" if value is None else f"{value:.1f} s"


def _round(value: float | None, places: int) -> float | None:
    return None if value is None else round(value, places)


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def main(argv: list[str] | None = None) -> int:
    top = argparse.ArgumentParser(prog="python -m evals.report", description="Put the numbers of one or more runs in a table.")
    top.add_argument("names", nargs="+", metavar="NAME", help="folders under evals/runs, or paths")
    top.add_argument("--json", type=Path, help="write the numbers here too")
    args = top.parse_args(argv)
    runs = together([Path(n) if Path(n).is_absolute() else record.RUNS / n for n in args.names])
    print(markdown(runs))
    if args.json:
        args.json.write_text(json.dumps(runs, indent=1, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
