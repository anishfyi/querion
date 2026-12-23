"""The numbers that get quoted."""

import json

import pytest

from evals import record, report


def line(name, right, repeat=1, group="single", seconds=10.0, fell_for=(), status="done", first=2.0, undecided=False):
    grade = {"right": right, "undecided": undecided, "failed": [], "fell_for": list(fell_for), "checks": 2, "to_judge": []}
    answer = {"text": "x", "status": status, "queries": [1, 2]}
    return {"id": name, "group": group, "repeat": repeat, "right": right, "dollars": 0.1, "seconds": seconds, "tokens": {"read": 5, "cached": 1, "written": 2},
            "turns": [{"ask": "?", "answer": answer, "grade": grade, "first_words": first, "seconds": seconds}]}


def a_run(folder, lines, **head):
    folder.mkdir()
    record.write(folder / "run.jsonl", {"name": folder.name, "version": "1.0", "commit": "abc", "model": "m", "effort": "medium", "meaning": True, "today": "2026-12-23", **head}, lines)
    return folder


@pytest.mark.parametrize("share, n, low, high", [(1.0, 10, 0.722, 1.0), (0.0, 10, 0.0, 0.278), (0.9, 120, 0.833, 0.942), (0.5, 4, 0.150, 0.850)])
def test_the_95_percent_range(share, n, low, high):
    assert record.likely(share, n) == pytest.approx((low, high), abs=0.001)


def test_a_question_asked_five_times_counts_once(tmp_path):
    folder = a_run(tmp_path / "a", [line("a", True, n) for n in range(1, 6)] + [line("b", False, n) for n in range(1, 6)])
    found = report.summary(folder)["all"]
    assert (found["questions"], found["answers"], found["right"]) == (2, 10, 50.0)
    assert found["low"] < 10 and found["high"] > 90


def test_two_runs_are_compared_on_the_questions_that_both_answered(tmp_path):
    new = a_run(tmp_path / "new", [line("a", True), line("b", True), line("c", False)])
    old = a_run(tmp_path / "old", [line("a", True), line("b", False, seconds=40.0, fell_for=["tax counted"])], version="0.1", effort="")
    runs = report.together([new, old])
    assert [r["all"]["questions"] for r in runs] == [2, 2] and [r["all"]["right"] for r in runs] == [100.0, 50.0]
    assert runs[1]["fell_for_a_trap"] == 1 and runs[1]["wrong_without_a_warning"] == 1
    table = report.markdown(runs)
    assert "| | Querion 1.0 | Querion 0.1 |" in table and "**100% (34 to 100)**" in table and "commit abc" in table
    assert "\u2013" not in table and "\u2014" not in table


def test_what_a_reader_must_know_is_in_the_table(tmp_path):
    folder = a_run(tmp_path / "a", [line("a", True)], meaning=False)
    record.add(folder / "errors.jsonl", {"id": "z", "group": "single", "repeat": 1, "attempt": 3, "error": "down", "dollars": 0.2})
    report.note_data(folder, False)
    report.note_data(folder, True)
    table = report.markdown([report.summary(folder)])
    assert "without meanings" in table and "1 answers missing" in table and "THE DATA WAS CHANGED" in table
    saved = json.loads(report.save(folder).read_text())
    assert saved["dollars"] == pytest.approx(0.3) and saved["data_untouched"] is False


def test_the_wait_is_shown_as_a_median_and_as_the_slowest_tenth(tmp_path):
    folder = a_run(tmp_path / "a", [line(f"q{n}", True, first=float(n), seconds=2.0 * n) for n in range(11)])
    found = report.summary(folder)["all"]
    assert (found["first_words"], found["first_words_nine_of_ten"], found["seconds"], found["seconds_nine_of_ten"]) == (5.0, 9.0, 10.0, 18.0)
    table = report.markdown([report.summary(folder)])
    assert "| First words, median | 5.0 s |" in table and "| First words, nine of ten within | 9.0 s |" in table and "| Whole answer, nine of ten within | 18.0 s |" in table


def test_an_undecided_answer_counts_as_not_right_and_not_as_wrong(tmp_path):
    folder = a_run(tmp_path / "a", [line("a", True), line("b", False, undecided=True), line("c", False)])
    found = report.summary(folder)
    assert found["all"]["right"] == pytest.approx(33.3) and found["wrong"] == ["c"] and found["undecided"] == ["b"]
    assert "1 answer is undecided and counts as not right" in report.markdown([found])


def test_a_run_without_answers(tmp_path):
    assert "no answers yet" in report.markdown([report.summary(a_run(tmp_path / "a", []))])
