"""What every call shares, tried without a room."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from querion.call.line import Caller, Line, Notes
from querion.call.settings import read
from querion.testing import sample_answer, sample_chart
from querion.types import Answer, Person, Question
from tests.call.brain import ASHA, CODE, RAVI, STRANGER, Brain, settings

BY_NUMBER = {"code": CODE, "project_id": "p", "api_key": "k"}


class Book:
    def __init__(self, number: str = "", error: Exception | None = None, slow: float = 0.0) -> None:
        self.number, self.error, self.slow = number, error, slow
        self.ended: list[str] = []

    async def caller(self, call_id: str) -> str:
        await asyncio.sleep(self.slow)
        if self.error:
            raise self.error
        return self.number

    async def hang_up(self, call_id: str) -> None:
        self.ended.append(call_id)
        if self.error:
            raise self.error


def line(tmp_path: Path, call: dict[str, Any] | None = None, *, book: Any = None, **more: Any) -> Line:
    config = settings(tmp_path / "home", call, **more)
    return Line(Brain(config), config, read(config), book=book)


@pytest.mark.parametrize(("number", "name", "role"), [(ASHA, "Asha", "owner"), (RAVI, "Ravi", "viewer"), (STRANGER, None, None), ("", None, None)])
async def test_who_calls(tmp_path: Path, number: str, name: str | None, role: str | None) -> None:
    it = line(tmp_path, BY_NUMBER, book=Book(number))
    person = (await it.caller("room", "c1")).person
    assert (person and person.name, person and person.role) == (name, role)
    assert it.door(await it.caller("room", "c1")).way == ("code" if name else "stranger")


async def test_a_number_that_cant_be_read_is_a_strangers(tmp_path: Path) -> None:
    it = line(tmp_path, BY_NUMBER, book=Book(ASHA, RuntimeError("down")))
    assert it.door(await it.caller("room", "c1")).way == "stranger"
    assert it.door(await line(tmp_path, {"code": CODE}).caller("room", "c1")).way == "stranger"


async def test_a_line_of_one_person_still_asks_for_the_code(tmp_path: Path) -> None:
    it = line(tmp_path, {"only": "Asha", "code": CODE})
    caller = await it.caller("room", "c1")
    assert caller.person and caller.person.name == "Asha" and it.door(caller).way == "code"
    without = line(tmp_path, {"only": "Asha"})
    assert without.door(await without.caller("room", "c1")).way == "no code"
    private = line(tmp_path, {"only": "Asha", "code": False})
    assert private.door(await private.caller("room", "c1")).way == "open"


async def test_only_rooms_of_this_computer_have_no_door(tmp_path: Path) -> None:
    it = line(tmp_path)
    it.here["mine"] = Caller(person=Person("call", "x", "Asha", "owner"), trusted=True)
    assert it.door(await it.caller("mine", "c1")).way == "open"
    assert it.door(await it.caller("other", "c1")).way == "code"


async def test_the_signal_before_and_after_somebody_waits(tmp_path: Path) -> None:
    it, came = line(tmp_path), []
    it.when_ready("c1", lambda: came.append("c1"))
    it.ready("c2")
    assert came == []
    it.ready("c1")
    it.when_ready("c2", lambda: came.append("c2"))
    it.ready("c1")
    assert came == ["c1", "c2"]


async def asked(it: Line, person: Person, text: str = "How was revenue?") -> list[Any]:
    came: list[Any] = []
    await asyncio.wrap_future(it.ask(Question(text, person, thread="call:c1", channel="call", spoken=True), came.append))
    return came


async def test_a_question_and_its_events(tmp_path: Path) -> None:
    came = await asked(line(tmp_path), Person("call", ASHA, "Asha", "owner"))
    assert [getattr(e, "kind", "answer") for e in came][:2] == ["status", "chart"] and isinstance(came[-1], Answer)


async def test_the_limit_of_questions_counts_for_calls(tmp_path: Path) -> None:
    it = line(tmp_path, None, limits={"per_day": 1})
    it.app.before = 0.2
    person = Person("call", ASHA, "Asha", "owner")
    first, second = await asyncio.gather(asked(it, person), asked(it, person))
    assert sorted((first[-1].status, second[-1].status)) == ["done", "refused"] and len(it.app.asked) == 1


async def test_an_error_becomes_a_sentence(tmp_path: Path) -> None:
    it = line(tmp_path)

    async def broken(*_: Any) -> Answer:
        raise RuntimeError("password=hunter2")

    it.app.ask = broken
    answer = (await asked(it, Person("call", ASHA, "Asha", "owner")))[-1]
    assert answer.status == "error" and "hunter2" not in answer.text


class Post:
    """The running gateway's part that sends."""

    def __init__(self, ids: list[str]) -> None:
        self.sent: list[tuple[str, str, Answer]] = []
        self.people = SimpleNamespace(ids=self._ids)
        self._known = ids

    async def _ids(self, channel: str) -> list[str]:
        return self._known

    async def send(self, channel: str, to: str, answer: Answer) -> None:
        self.sent.append((channel, to, answer))


MESSAGES = {"imessage": {"project_id": "p", "api_key": "k"}}


@pytest.mark.parametrize(("call", "number", "ids", "to"), [
    ({"only": "Asha", "code": CODE}, "", [], ASHA), (BY_NUMBER, ASHA, [RAVI, ASHA], ASHA), (BY_NUMBER, STRANGER, [ASHA], None),
    (BY_NUMBER, "", [ASHA], None), ({**BY_NUMBER, "text": False}, ASHA, [ASHA], None)])
async def test_the_message_after_a_call(tmp_path: Path, call: dict, number: str, ids: list[str], to: str | None) -> None:
    it = line(tmp_path, call, channels=MESSAGES)
    post = Post(ids)
    it.app.scheduler = SimpleNamespace(gateway=post)
    caller = Caller(number, Person("call", number, "Asha", "owner"))
    await asyncio.wrap_future(it.after(caller, Notes([sample_answer().headline], [sample_chart()])))
    assert [t for _, t, _ in post.sent] == ([to] if to else [])
    if to:
        answer = post.sent[0][2]
        assert answer.headline in answer.text and len(answer.charts) == 1 and CODE not in answer.text


async def test_no_message_without_an_answer_or_a_person(tmp_path: Path) -> None:
    it = line(tmp_path, channels=MESSAGES)
    post = Post([ASHA])
    it.app.scheduler = SimpleNamespace(gateway=post)
    await asyncio.wrap_future(it.after(Caller(ASHA, Person("call", ASHA, "Asha", "owner")), Notes()))
    await asyncio.wrap_future(it.after(Caller(ASHA, None), Notes(["x"])))
    await asyncio.wrap_future(it.after(Caller("", Person("call", "here", "", "owner"), trusted=True), Notes(["x"])))
    assert post.sent == []


async def test_hanging_up_is_tried_and_never_breaks(tmp_path: Path) -> None:
    book = Book(error=RuntimeError("403"))
    it = line(tmp_path, BY_NUMBER, book=book)
    it.hang_up("c1")
    await it.close()
    assert book.ended == ["c1"]


async def test_after_a_call_nothing_of_it_is_left(tmp_path: Path) -> None:
    it, tidied = line(tmp_path), []

    async def tidy(call_id: str) -> None:
        tidied.append(call_id)

    it.ended = tidy
    it.busy.add("c1")
    it.ready("c1")
    it.over("c1")
    await it.close()
    assert tidied == ["c1"] and not it.busy and not it._ready
