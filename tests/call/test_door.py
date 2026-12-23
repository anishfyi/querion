"""Who may hear figures. Everything here is about people who shouldn't."""

from __future__ import annotations

import json
import logging
import stat
from pathlib import Path

import pytest

from querion.call.digits import spoken
from querion.call.door import FROM_ALL, FROM_ONE, Door, Tries, scrub
from querion.call.settings import Call
from querion.types import Person

ASHA = Person("call", "+919800000001", "Asha", "owner")
CODED = Call(code="4812")


class Clock:
    now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def door(tmp_path: Path, call: Call = CODED, person: Person | None = ASHA, number: str = "+919800000001", clock: Clock | None = None) -> Door:
    return Door(call, person, Tries(tmp_path / "tries.json", clock or Clock()), number)


@pytest.mark.parametrize("said", [
    "4812", "4 8 1 2", "4, 8, 1, 2.", "four eight one two", "forty eight twelve", "My code is four ate one to.", "It's 4812", "4-8-1-2",
    "चार आठ एक दो", "अड़तालीस बारह", "char aath ek do", "४८१२", "Oh, 4 8 1 3, sorry, 4 8 1 2"])
def test_the_code_in_the_ways_people_say_it(tmp_path: Path, said: str) -> None:
    assert door(tmp_path).hear(said) == "open"


@pytest.mark.parametrize(("said", "digits"), [("double five one two", "5512"), ("oh seven one nine", "0719"), ("ज़ीरो चार", "04"),
                                              ("for last week", ""), ("how was revenue", ""), ("twenty zero one", "2001")])
def test_spoken_digits(said: str, digits: str) -> None:
    assert spoken(said) == digits


def test_three_tries_and_then_it_is_shut(tmp_path: Path) -> None:
    it = door(tmp_path)
    assert [it.hear(w) for w in ("4813", "one one one one", "4821", "4812")] == ["wrong", "wrong", "closed", "closed"]
    assert it.way == "shut"


def test_a_code_in_two_breaths(tmp_path: Path) -> None:
    it = door(tmp_path)
    assert it.hear("four eight") == "more" and it.hear("one two") == "open"
    it = door(tmp_path)
    assert it.hear("nine nine") == "more"
    it.again()
    assert it.hear("4812") == "open"


def test_words_without_digits_cost_no_try(tmp_path: Path) -> None:
    it = door(tmp_path)
    assert [it.hear("hello?") for _ in range(10)] == ["nothing"] * 10
    assert it.hear("4812") == "open"


def test_a_long_row_of_digits_is_one_try_and_not_many(tmp_path: Path) -> None:
    """Otherwise somebody could read all codes aloud in one breath."""
    assert door(tmp_path).hear("4812 0000") == "wrong"
    assert door(tmp_path).hear("0000 4812 9999 1234") == "wrong"


def test_the_limit_over_calls(tmp_path: Path) -> None:
    clock = Clock()
    for _ in range(FROM_ONE // 3):
        it = door(tmp_path, clock=clock)
        for _ in range(3):
            it.hear("0000")
    assert door(tmp_path, clock=clock).way == "shut"
    assert door(tmp_path, clock=clock, number="+919800000002").way == "code", "one caller must not shut out another"
    clock.now += 25 * 3600
    assert door(tmp_path, clock=clock).way == "code"


def test_the_limit_over_everybody(tmp_path: Path) -> None:
    for i in range(FROM_ALL):
        door(tmp_path, number=f"+91980000{i:04}").hear("0000")
    assert door(tmp_path, number="+919812345678").way == "shut"


def test_the_owner_calling_gives_nobody_new_tries(tmp_path: Path) -> None:
    clock = Clock()
    for i in range(FROM_ALL):
        door(tmp_path, number="+919800000001", clock=clock).hear("4812" if i % 2 else "0000")
    kept = json.loads((tmp_path / "tries.json").read_text())
    assert len(kept["wrong"]) == FROM_ALL / 2
    assert door(tmp_path, clock=clock).way == "code", "a right code starts this caller afresh"


def test_hanging_up_in_the_middle_costs_a_try(tmp_path: Path) -> None:
    tries = Tries(tmp_path / "tries.json", Clock())
    assert tries.spend("x")                                 # counted before anything is compared
    assert len(json.loads((tmp_path / "tries.json").read_text())["wrong"]) == 1


def test_strangers_and_lines_without_a_code(tmp_path: Path) -> None:
    assert door(tmp_path, person=None).way == "stranger"
    assert door(tmp_path, person=None).hear("4812") == "closed"
    assert door(tmp_path, call=Call(open=True), person=None).way == "stranger", "an open line is open for one person, not for everybody"
    assert door(tmp_path, call=Call()).way == "no code" and door(tmp_path, call=Call()).hear("4812") == "closed"
    assert door(tmp_path, call=Call(open=True)).way == "open"


@pytest.mark.parametrize("content", ["not json", "[]", '{"salt": "x", "wrong": 3}', '{"salt": "x", "wrong": [5]}', '{"wrong": []}'])
def test_a_broken_count_shuts_the_door(tmp_path: Path, content: str) -> None:
    (tmp_path / "tries.json").write_text(content)
    assert door(tmp_path).way == "shut"


def test_the_file_holds_no_code_and_no_number(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    it = door(tmp_path)
    for said in ("9753", "4812"):
        it.hear(said)
    path = tmp_path / "tries.json"
    text = path.read_text()
    assert "4812" not in text and "9753" not in text and "9800000001" not in text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "4812" not in caplog.text and "4812" not in repr(it.__dict__.get("person"))


@pytest.mark.parametrize(("said", "left"), [
    ("My code is 4812 and how was revenue?", "My code is and how was revenue?"), ("four eight one two, sales please", ", sales please"),
    ("चार आठ एक दो", ""), ("Revenue in 2024 for 12 shops", "Revenue in 2024 for 12 shops"), ("14812 orders", "orders")])
def test_the_code_is_taken_out_of_later_words(said: str, left: str) -> None:
    assert scrub(said, "4812") == left
    assert scrub(said, "") == said
