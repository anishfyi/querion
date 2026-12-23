"""Whole calls through a real LiveKit server on this computer. Only Chert, the speech companies and Claude are stand-ins.

The times are printed with `-s`. What is asserted is far above what a laptop needs, so that a slow machine doesn't fail.
"""

from __future__ import annotations

import asyncio
import json
import logging
import statistics
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("livekit.plugins.silero", reason="the packages for calls aren't installed")

from livekit.agents import DEFAULT_API_CONNECT_OPTIONS, APIStatusError, job, tts

from querion.call import agent
from querion.call.line import Line
from querion.call.settings import read
from querion.testing import sample_answer
from querion.types import Answer
from tests.call.brain import ASHA, CODE, Brain, settings
from tests.call.rig import House, Listens, Recordings, Speaks, Streams, server, until, why_not
from tests.pace import SLOWER

pytestmark = pytest.mark.skipif(bool(why_not()), reason=why_not() or "-")

DIGITS, WRONG, REVENUE, WHY = "four eight one two", "nine nine seven seven", "How was revenue in the last eight weeks?", "Why was November low?"


@pytest.fixture(scope="module")
def folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("live")


@pytest.fixture(scope="module")
def url(folder: Path) -> Iterator[str]:
    with server(folder) as address:
        yield address


@pytest.fixture(scope="module")
def recordings(folder: Path) -> Recordings:
    made = Recordings(folder)
    for text in (DIGITS, WRONG, REVENUE, WHY):
        made.make(text)
    return made


class Call:
    """A house with one brain, and what the tests ask about it."""

    def __init__(self, house: House, brain: Brain, recordings: Recordings) -> None:
        self.house, self.brain, self.recordings = house, brain, recordings

    @property
    def words(self) -> str:
        return self.house.speak.words

    async def rings(self, *, there: bool = True) -> Any:
        person = await self.house.rings()
        if there:
            await self.house.there(person)
        return person

    async def say(self, person: Any, text: str) -> float:
        return await person.say(self.recordings.known[text])

    async def through_the_door(self) -> Any:
        person = await self.rings()
        await until(lambda: "Please say your code" in self.words, 10 * SLOWER)
        await person.silence()
        await self.say(person, DIGITS)
        await until(lambda: "Thank you, Asha" in self.words, 10 * SLOWER)
        await person.silence()
        return person


@pytest.fixture
async def make(url: str, recordings: Recordings, tmp_path: Path) -> AsyncIterator[Any]:
    houses: list[House] = []

    async def build(call: dict[str, Any] | None = None, *, speak: Any = None, hear: Any = None, book: Any = None, answer: Answer | None = None,
                    more: dict[str, Any] | None = None, **brain: Any) -> Call:
        config = settings(tmp_path / "home", call, **(more or {}))
        app = Brain(config, answer, **brain)
        house = House(url, Line(app, config, read(config), book=book), recordings, speak=speak, hear=hear)
        houses.append(house)
        await house.__aenter__()
        return Call(house, app, recordings)

    yield build
    for house in houses:
        await house.__aexit__()


async def test_nothing_is_said_or_paid_before_the_caller_is_there(make: Any) -> None:
    call = await make()
    person = await call.rings(there=False)
    await asyncio.sleep(1.5)
    assert call.house.engines == 0 and call.words == "" and max((loud for _, loud in person.sound), default=0.0) == 0.0
    other = {"chert_call": "another-call", "chert_bridge_ready": True}
    from livekit import api
    await call.house.api.room.update_room_metadata(api.UpdateRoomMetadataRequest(room=person.name, metadata=json.dumps(other)))
    await asyncio.sleep(0.5)
    assert call.house.engines == 0, "the signal was for another call"
    at = await call.house.there(person)
    first = await person.hears(at, 10 * SLOWER)
    assert first is not None and call.house.engines == 1 and call.words == "Hello. Please say your code."
    print(f"\ngreeting {first - at:.2f} s after the signal")
    assert first - at < 3 * SLOWER, "Chert ends the call after ten seconds without a sound"


async def test_the_connectors_own_word_is_the_same_signal(make: Any) -> None:
    call = await make()
    person = await call.rings(there=False)
    call.house.line.ready(person.call_id)
    assert await person.hears(0, 10 * SLOWER) and call.house.engines == 1


@pytest.mark.parametrize("engine", [Streams, Listens])
async def test_a_call_from_the_code_to_the_figures(make: Any, caplog: pytest.LogCaptureFixture, tmp_path: Path, recordings: Recordings,
                                                   engine: Any) -> None:
    """Once with an engine that says itself when a sentence is over, which is the usual one, and once with one that doesn't."""
    for name in ("livekit", "livekit.agents", "querion"):
        logging.getLogger(name).setLevel(logging.DEBUG)
    caplog.set_level(logging.DEBUG)
    call = await make(hear=engine(recordings))
    person = await call.through_the_door()
    waits = []
    for text in (REVENUE, WHY):
        end = await call.say(person, text)
        first = await person.hears(end, 10 * SLOWER)
        assert first is not None
        waits.append(first - end)
        await person.silence(within=60)
    print(f"\nfrom the end of speech to the first sound: {', '.join(f'{w:.2f}' for w in waits)} s")
    assert statistics.median(waits) < 2.5 * SLOWER
    assert [q.text for q in call.brain.asked] == [REVENUE, WHY]
    question = call.brain.asked[0]
    assert question.spoken and question.thread == f"call:{person.call_id}" and question.person.name == "Asha" and question.channel == "call"
    assert "1 million 205 thousand 730 rupees" in call.words and "**" not in call.words and "₹" not in call.words
    # One person in the room sends both, and nobody else sends anything.
    assert len(person.publishers) == 1 and next(iter(person.publishers.values())) == {"audio", "video"}
    begun = person.pictures[0][0] + 2
    frames = [at for at, *_ in person.pictures if at > begun]
    rate = (len(frames) - 1) / (frames[-1] - frames[0])
    drawn = [took for _, took in call.house.talks[-1].painter.drawn]
    print(f"{rate:.2f} frames a second at {person.pictures[-1][1]}x{person.pictures[-1][2]}, "
          f"{statistics.mean(drawn) * 1000:.1f} ms to draw one, {statistics.mean(drawn) * 15 * 100:.0f}% of a core")
    assert rate > 12 / SLOWER and person.pictures[-1][1:] == (1280, 720)
    # The code is nowhere: not with the model, not in a log at any level, not in a file.
    await call.house.__aexit__()
    usual = set(vars(logging.makeLogRecord({}))) - {"msg", "args", "exc_text"}
    records = repr([(record.getMessage(), {k: v for k, v in vars(record).items() if k not in usual}) for record in caplog.records])
    files = [path for path in (tmp_path / "home").rglob("*") if path.is_file()]
    kept = b"".join(path.read_bytes() for path in files)
    for code in (CODE, DIGITS, "4 8 1 2"):
        assert code not in records and code not in repr(call.brain.asked) and code.encode() not in kept
    assert files and "How was revenue" not in records, "nothing that somebody says is logged"


async def test_a_project_that_records_its_agents_gets_nothing(make: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """LiveKit collects the program's log as soon as a job begins, when the project asks for recordings. That job is imitated here."""
    collected: list[logging.Handler] = []
    sent: list[Any] = []

    def collect(ctx: Any) -> None:
        ctx._early_log_handler = job._BufferingHandler()
        logging.getLogger().addHandler(ctx._early_log_handler)
        collected.append(ctx._early_log_handler)

    async def send(**what: Any) -> None:
        sent.append(what)

    monkeypatch.setattr(job.JobContext, "_start_log_buffering", collect)
    monkeypatch.setattr(job, "_observability_url", lambda url: "https://127.0.0.1:9")
    monkeypatch.setattr(job, "_setup_cloud_tracer", lambda **what: sent.append(what))
    monkeypatch.setattr(job, "_upload_session_report", send)
    call = await make()
    await call.house.room()                                 # a room in which nobody ever calls
    person = await call.through_the_door()
    await until(lambda: len(collected) >= 2 and len(call.house.talks) == 2)
    assert not [h for h in logging.getLogger().handlers if h in collected]
    await person.leave()
    await until(lambda: not call.house.line.busy, 15 * SLOWER)
    await call.house.__aexit__()
    assert sent == []


async def test_three_wrong_codes_end_the_call(make: Any) -> None:
    call = await make()
    person = await call.rings()
    for answer, times in (("Please say your code", 1), ("That code isn't right. Try again.", 1), ("That code isn't right. Try again.", 2)):
        await until(lambda a=answer, n=times: call.words.count(a) == n, 10 * SLOWER)
        await person.silence()
        await call.say(person, WRONG)
    await until(lambda: "isn't right either. Goodbye." in call.words, 10 * SLOWER)
    await until(lambda: not call.house.line.busy, 15 * SLOWER)
    await until(lambda: not [p for p in person.room.remote_participants], 10 * SLOWER)
    assert call.brain.asked == [] and "Asha" not in call.words and "Example" not in call.words
    second = await call.rings()
    await until(lambda: call.words.count("Please say your code") == 2, 10 * SLOWER)
    assert second.call_id != person.call_id


async def test_strangers_and_lines_without_a_code_hear_no_figures(make: Any) -> None:
    async def nobody(call_id: str) -> str:
        return ""

    ended: list[str] = []

    async def hang_up(call_id: str) -> None:
        ended.append(call_id)

    call = await make({"code": CODE, "project_id": "p", "api_key": "k"}, book=SimpleNamespace(caller=nobody, hang_up=hang_up))
    person = await call.rings()
    await until(lambda: ended == [person.call_id], 20 * SLOWER)
    assert call.words == "Hello. This number only answers people it knows. Goodbye."
    call = await make({"only": "Asha"})
    await call.rings()
    await until(lambda: "no code yet" in call.words, 10 * SLOWER)
    await until(lambda: not call.house.line.busy, 30 * SLOWER)
    assert call.brain.asked == [] and "Asha" not in call.words


async def test_speaking_stops_the_answer(make: Any) -> None:
    long = sample_answer()
    long.text = " ".join(f"Shop {i} sold more than the week before." for i in range(1, 60))
    call = await make(answer=long, between=0.05)
    person = await call.through_the_door()
    await call.say(person, REVENUE)
    await until(lambda: "Shop 2" in call.words, 15 * SLOWER)
    begun = time.monotonic()
    await call.say(person, WHY)
    quiet = await person.silence(0.4)
    await until(lambda: call.brain.ended, 10 * SLOWER)
    print(f"\nsilent {quiet - begun:.2f} s after the caller began to speak")
    assert quiet - begun < 2.5 * SLOWER and call.brain.ended[0] == "stopped"
    await until(lambda: len(call.brain.asked) == 2, 10 * SLOWER)
    assert call.brain.asked[1].text == WHY, "the first question was being answered, so it isn't asked again"


async def test_a_question_that_was_cut_off_before_a_word_is_asked_with_the_next(make: Any) -> None:
    call = await make(before=30.0)
    person = await call.through_the_door()
    await call.say(person, REVENUE)
    await until(lambda: call.brain.asked, 10 * SLOWER)
    await asyncio.sleep(0.2)
    await call.say(person, WHY)
    await until(lambda: len(call.brain.asked) == 2, 10 * SLOWER)
    assert call.brain.asked[1].text == f"{REVENUE} {WHY}" and call.brain.ended == ["stopped"]


async def test_a_long_wait_says_what_it_looks_at(make: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent, "STILL", 0.6)
    monkeypatch.setattr(agent, "AGAIN", 1.0)
    call = await make(before=6.0, status=("Reading orders by week", "Checking the figures"))
    person = await call.through_the_door()
    before = len(call.words)
    await call.say(person, REVENUE)
    await until(lambda: "Delivered revenue" in call.words, 20 * SLOWER)
    said = call.words[before:].strip()
    assert said.startswith("Reading orders by week. Checking the figures. Delivered revenue"), said
    assert said.count("Reading orders") == 1, "nothing is said twice only to fill the time"


async def test_the_end_of_the_time_is_told_before(make: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent, "BYE", 2.0)
    call = await make({"only": "Asha", "code": False, "minutes": 1})
    call.house.line.call.minutes = 0.2
    person = await call.rings()
    await until(lambda: "less than a minute" in call.words, 20 * SLOWER)
    assert not call.house.talks[-1]._over
    await until(lambda: "The time for this call is up. Goodbye." in call.words, 20 * SLOWER)
    await until(lambda: not person.room.remote_participants, 20 * SLOWER)
    assert call.words.startswith("Hello Asha. What would you like to know?")


async def test_somebody_who_hangs_up_leaves_nothing_running(make: Any) -> None:
    call = await make(before=30.0)
    person = await call.through_the_door()
    await call.say(person, REVENUE)
    await until(lambda: call.brain.asked, 10 * SLOWER)
    at = time.monotonic()
    await person.leave()
    await until(lambda: call.brain.ended == ["stopped"] and not call.house.line.busy, 15 * SLOWER)
    print(f"\neverything stopped {time.monotonic() - at:.2f} s after the caller hung up")
    talk = call.house.talks[-1]
    await until(lambda: talk.painter._thread is not None and not talk.painter._thread.is_alive(), 5 * SLOWER)


async def test_an_upright_picture(make: Any) -> None:
    call = await make({"only": "Asha", "code": CODE, "picture": "upright"})
    person = await call.rings()
    await until(lambda: len(person.pictures) > 10, 10 * SLOWER)
    assert person.pictures[-1][1:] == (720, 1280)


async def test_a_voice_that_fails_doesnt_leave_the_caller_hanging(make: Any) -> None:
    class Broken(tts.ChunkedStream):
        async def _run(self, output_emitter: Any) -> None:
            raise APIStatusError("overloaded", status_code=400, retryable=False)

    class Mute(Speaks):
        def synthesize(self, text: str, **more: Any) -> Any:
            return Broken(tts=self, input_text=text, conn_options=DEFAULT_API_CONNECT_OPTIONS) if "weeks" in text else super().synthesize(text, **more)

    call = await make(speak=Mute())
    person = await call.through_the_door()
    await call.say(person, REVENUE)
    await until(lambda: call.brain.ended, 10 * SLOWER)
    await asyncio.sleep(1)
    await call.say(person, WHY)
    await until(lambda: len(call.brain.asked) == 2, 15 * SLOWER)


async def test_two_calls_at_the_same_time_dont_mix(make: Any) -> None:
    async def number(call_id: str) -> str:
        return ASHA

    async def hang_up(call_id: str) -> None: ...

    call = await make({"code": CODE, "project_id": "p", "api_key": "k"}, book=SimpleNamespace(caller=number, hang_up=hang_up),
                      hear=None)
    one, two = await asyncio.gather(call.rings(), call.rings())
    await until(lambda: call.words.count("Please say your code") == 2, 15 * SLOWER)
    await one.silence()
    await call.say(one, DIGITS)
    await until(lambda: "Thank you, Asha" in call.words, 10 * SLOWER)
    await two.silence()
    await call.say(two, REVENUE)
    await asyncio.sleep(1.5)
    assert call.brain.asked == [], "one caller's code opens nothing for the other"
    assert isinstance(call.house.hear, Listens)
