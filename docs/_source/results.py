"""Puts measured test results on the site.

    uv run python -m evals.report 1.0.0-2026-12-23 --json report.json
    uv run python -m evals.report 1.0.0-2026-12-23 0.1-2026-12-23 --json both.json
    python3 docs/_source/results.py report.json "23 December 2026" both.json
    uv run docs/_source/build.py

The first run in the report is the one the site speaks about. The others stand beside it in the table. The second
report is for a run over fewer questions: it compares two versions on the questions that both of them answered.
Numbers are rounded as the report itself rounds them, and a run that isn't finished is refused.
"""

import ast
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "assets/data/results.json"


def groups() -> dict[str, str]:
    bank = HERE.parent.parent / "evals/bank.py"
    for node in ast.parse(bank.read_text()).body if bank.exists() else []:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "GROUPS":
            return ast.literal_eval(node.value)
    return {}


def share(figures: dict) -> str:
    return f"{figures['right']:.0f}% ({figures['low']:.0f} to {figures['high']:.0f})"


def seconds(value: float | None) -> str:
    return "" if value is None else f"{value:.1f} s"


def money(value: float | None) -> str:
    return "" if value is None else f"${value:.3f}" if value < 0.1 else f"${value:.2f}"


def compared(report: str) -> dict:
    """Two versions on the same questions, in a small table of its own."""
    new, old = json.loads(Path(report).read_text())
    if new["points_not_judged"] or old["points_not_judged"] or new["all"]["questions"] != old["all"]["questions"]:
        sys.exit("The comparison isn't finished, or its two runs don't have the same questions.")
    a, b = new["all"], old["all"]
    return {
        "questions": a["questions"],
        "columns": ["The same questions", f"Querion {new['version']}", f"Querion {old['version']}"],
        "rows": [["Right answers", share(a), share(b)], ["Whole answer, median", seconds(a["seconds"]), seconds(b["seconds"])],
                 ["Cost of one answer, average", money(a["dollars"]), money(b["dollars"])]],
    }


def main(report: str, date: str, both: str = "") -> None:
    runs = json.loads(Path(report).read_text())
    first, whole = runs[0], runs[0]["all"]
    for run in runs:
        if run.get("points_not_judged"):
            sys.exit(f"{run['name']} has {run['points_not_judged']} answers that nobody has judged yet. Finish the run first.")
        if run.get("data_untouched") is False:
            sys.exit(f"{run['name']} changed its data. That is a fault to repair, not a result to publish.")
    names = [f"Querion {r['version']}" for r in runs]
    titles = groups()
    rows = [["All questions", *(share(r["all"]) for r in runs)]]
    rows += [[titles.get(g, g.replace("_", " ").capitalize()), *(share(r["groups"][g]) if g in r["groups"] else "" for r in runs)] for g in first["groups"]]
    rows += [
        ["First words, median", *(seconds(r["all"]["first_words"]) for r in runs)],
        ["Whole answer, median", *(seconds(r["all"]["seconds"]) for r in runs)],
        ["Whole answer, nine of ten within", *(seconds(r["all"]["seconds_nine_of_ten"]) for r in runs)],
        ["Cost of one answer, average", *(money(r["all"]["dollars"]) for r in runs)],
        ["Wrong, and said without a warning", *(str(r["wrong_without_a_warning"]) for r in runs)],
    ]
    if any(r.get("not_answered_for_other_reasons") for r in runs):
        rows.append(["Not counted, because the service failed", *(str(r["not_answered_for_other_reasons"]) for r in runs)])
    OUT.write_text(json.dumps({
        "note": "Written by docs/_source/results.py from a report of evals/. Don't edit the numbers by hand.",
        "ready": True, "date": date, "version": first["version"],
        "about": f"{whole['questions']} questions about an invented company, each with an answer that we worked out twice. A program checks the numbers, and a model judges the few points that need words.",
        "figures": [
            {"value": f"{whole['right']:.0f}%", "label": f"answered right. In 95 of 100 cases, the true share lies between {whole['low']:.0f}% and {whole['high']:.0f}%."},
            {"value": seconds(whole["seconds"]), "label": "for a whole answer. Half of them were faster."},
            {"value": money(whole["dollars"]), "label": f"for one answer on average, paid to Anthropic, with {first['model']}."},
        ],
        "table": {"columns": ["Questions", *names], "rows": rows},
        **({"before": compared(both)} if both else {}),
    }, indent=2, ensure_ascii=False) + "\n")
    print(f"Wrote {OUT}. Now run build.py.")


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    main(*sys.argv[1:])
