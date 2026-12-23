"""One call, from the first ring to the goodbye.

A room can wait for minutes before anybody calls, and somebody who has joined a room isn't on the phone yet. So a
call costs nothing and says nothing until Chert reports that the caller is there. Then the door comes first
(`door.py`), then questions. The thinking is Querion's own: its sentences are spoken as they are written, its
charts go on the picture, and when the caller speaks, it stops.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterable, AsyncIterator, Callable
from typing import Any

from livekit import rtc
from livekit.agents import Agent, AgentSession, AutoSubscribe, JobContext, StopResponse, llm
from livekit.agents.types import FlushSentinel
from livekit.agents.voice import ModelSettings, room_io
from livekit.agents.voice.agent_session import RecordingOptions
from livekit.agents.voice.transcription.synchronizer import TranscriptSynchronizer

from querion.call import ear
from querion.call.door import Door, scrub
from querion.call.line import Caller, Line, Notes
from querion.call.phrases import doing, hindi, say
from querion.call.picture import Painter
from querion.call.sound import QUIET, Captions, Meter, loudness, pointed_at
from querion.call.speech import Speech, engines
from querion.config import ConfigError
from querion.types import Answer, Chart, Event, Question

log = logging.getLogger("querion")

BRIDGE = "chert-bridge-"                    # Chert's guide: the caller joins as chert-bridge-<call id>
STILL = 2.5                                 # seconds without a word before Querion says what it is looking at
AGAIN = 7.0                                 # and before it says the next thing
LAST = 45.0                                 # seconds before the end when it says that the call ends soon
BYE = 6.0                                   # seconds kept for the goodbye
RANG = 8.0                                  # and for what passed before the greeting, which Chert may count too
DOOR = 75.0                                 # seconds that the door waits for a code
_STOP = {"stop", "ruko", "bas", "रुको", "बस", "रुकिए", "wait"}

Engines = Callable[[Any, str], Speech]


def signal(metadata: str) -> str:
    """The id of the call whose caller is on the line now, from the room's metadata, or nothing."""
    try:
        said = json.loads(metadata or "")
    except ValueError:
        return ""
    if not isinstance(said, dict) or said.get("chert_bridge_ready") is not True:
        return ""
    return str(said.get("chert_call") or "")


class _Mind(llm.LLM):
    """LiveKit answers nobody without a model of its own. This one only stands there: the words come from Querion."""

    def chat(self, **_: Any) -> Any:
        raise RuntimeError("Querion answers by itself.")


class Voice(Agent):
    def __init__(self, talk: Talk) -> None:
        super().__init__(instructions="")
        self.talk = talk

    async def on_user_turn_completed(self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage) -> None:
        said = new_message.text_content or ""
        words = self.talk.heard_all(said)
        new_message.content = [words]
        if not words:
            raise StopResponse

    async def stt_node(self, audio: AsyncIterable[rtc.AudioFrame], model_settings: ModelSettings) -> AsyncIterator[Any]:     # type: ignore[override]
        async def listened() -> AsyncIterator[rtc.AudioFrame]:
            async for frame in audio:
                self.talk.ear = loudness(frame.data)
                yield frame

        async for event in Agent.default.stt_node(self, listened(), model_settings):
            yield event

    async def llm_node(self, chat_ctx: llm.ChatContext, tools: list[Any], model_settings: ModelSettings) -> AsyncIterator[Any]:  # type: ignore[override]
        async with contextlib.aclosing(self.talk.answer()) as pieces:
            async for piece in pieces:
                yield piece

    async def tts_node(self, text: AsyncIterable[str], model_settings: ModelSettings) -> AsyncIterator[rtc.AudioFrame]:      # type: ignore[override]
        sentences = ear.sentences(text)
        first = await anext(sentences, None)
        if first is None:
            return
        in_hindi = ear.in_hindi(first)
        self.talk.speech.language_of(first)

        async def spoken() -> AsyncIterator[str]:
            yield ear.spoken(first.replace(QUIET, ""), hindi=in_hindi) + " "
            async for sentence in sentences:
                yield ear.spoken(sentence.replace(QUIET, ""), hindi=in_hindi) + " "

        async for frame in Agent.default.tts_node(self, spoken(), model_settings):
            yield frame


class Talk:
    """One call. Lives in the loop of its own job; everything from Querion comes through the Line."""

    def __init__(self, line: Line, ctx: JobContext, make: Engines = engines) -> None:
        self.line, self.ctx, self.room, self.make = line, ctx, ctx.room, make
        self.config, self.language = line.config, line.config.language
        self.loop = asyncio.get_running_loop()
        self.painter = Painter(*line.call.size, numbers=str(line.config.outputs.get("numbers") or ""))
        self.notes = Notes()
        self.call_id = ""
        self.ear = 0.0
        self.session: AgentSession | None = None
        self.speech: Speech
        self.door: Door
        self.caller = Caller()
        self.times: list[dict[str, float]] = []         # for the tests that measure: when each answer was asked and begun
        self._there: asyncio.Future[rtc.RemoteParticipant] = self.loop.create_future()
        self._ready = asyncio.Event()
        self._gone = asyncio.Event()
        self._meter: Meter | None = None
        self._question = ""                             # the words that the next answer is for
        self._unanswered = ""                           # a question that was cut off before Querion said anything
        self._chart: Chart | None = None
        self._sentence = ""                             # what is being said now, to light the value it names
        self._silences = 0
        self._over = False
        self._tasks: set[asyncio.Task[Any]] = set()
        self._again: asyncio.TimerHandle | None = None

    # From the ring to the end

    async def run(self) -> None:
        room = self.room
        self.loop.set_exception_handler(_aside)
        room.on("participant_connected", lambda who: self._came())
        room.on("participant_disconnected", self._left)
        room.on("disconnected", lambda *_: self._gone.set())
        room.on("room_metadata_changed", lambda *_: self._look())
        self.ctx.add_shutdown_callback(self._shut)
        left = self.line.inside(self._leave)
        try:
            await self.ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
            self._came()
            who = await self._until(self._there)
            if who is None:
                return                                  # the room was closed before anybody called
            self.call_id = who.identity.removeprefix(BRIDGE)
            self.line.when_ready(self.call_id, lambda: self.loop.call_soon_threadsafe(self._ready.set))
            finding = asyncio.create_task(self._find())
            self.painter.levels = self._levels
            self.painter.start()
            showing = asyncio.create_task(self._show())
            self._tasks |= {finding, showing}
            self._look()
            if await self._until(asyncio.ensure_future(self._ready.wait())) is None:
                return
            began = time.monotonic()
            self.line.busy.add(self.call_id)
            log.info("A call has begun")
            self.caller = await finding
            await self._talk(who.identity, began)
        finally:
            await self._close()
            left()

    def _leave(self) -> None:
        """Querion stops. Called from its own loop."""
        with contextlib.suppress(RuntimeError):         # this call's loop has ended already
            self.loop.call_soon_threadsafe(self._gone.set)

    def _came(self) -> None:
        found = next((p for p in self.room.remote_participants.values() if p.kind != rtc.ParticipantKind.PARTICIPANT_KIND_AGENT), None)
        if found is not None and not self._there.done():
            self._there.set_result(found)

    def _left(self, who: rtc.RemoteParticipant) -> None:
        if self._there.done() and self._there.result().identity == who.identity:
            self._gone.set()

    def _look(self) -> None:
        if self.call_id and signal(self.room.metadata) == self.call_id:
            self._ready.set()

    async def _find(self) -> Caller:
        try:
            return await asyncio.wrap_future(self.line.run(self.line.caller(self.room.name, self.call_id)))
        except Exception as exc:
            log.error("Querion couldn't look up who calls: %s", type(exc).__name__)
            return Caller()

    async def _show(self) -> None:
        track, options = self.painter.track()
        await self.room.local_participant.publish_track(track, options)

    async def _until(self, waited: asyncio.Future[Any]) -> Any:
        """What was waited for, or None when the caller or the room is gone first."""
        gone = asyncio.ensure_future(self._gone.wait())
        try:
            await asyncio.wait({waited, gone}, return_when=asyncio.FIRST_COMPLETED)
            return waited.result() if waited.done() and not waited.cancelled() else None
        finally:
            gone.cancel()
            if not waited.done():
                waited.cancel()

    async def _talk(self, identity: str, began: float) -> None:
        self.door = self.line.door(self.caller)
        self.speech = self.make(self.line.call, self.language)
        quick = self.speech.turns == "stt"
        self.session = session = AgentSession(
            stt=self.speech.hear, tts=self.speech.speak, vad=self.speech.voice_activity, llm=_Mind(),
            turn_handling={
                "turn_detection": self.speech.turns,                    # always named, or LiveKit takes a model of its own
                "endpointing": {"min_delay": 0.05 if quick else 0.45, "max_delay": 2.5},
                "interruption": {"mode": "vad", "min_duration": 0.35, "resume_false_interruption": True, "false_interruption_timeout": 1.5},
                "preemptive_generation": {"enabled": False},
            },
            stt_context_options={"forward_chat_context": False},        # the answers stay out of what the listening company gets
            tts_text_transforms=None, aec_warmup_duration=None, user_away_timeout=None, max_tool_steps=1,
            session_close_transcript_timeout=0.2,
        )
        session.on("user_input_transcribed", self._heard)
        session.on("agent_state_changed", self._changed)
        session.on("close", self._closed)
        session.on("error", self._failed)
        await session.start(
            Voice(self), room=self.room, record=False, session_host=False,          # nothing is kept at LiveKit, and nobody steers from the room
            room_options=room_io.RoomOptions(text_input=False, text_output=False, video_input=False, participant_identity=identity,
                                             audio_input=room_io.AudioInputOptions(sample_rate=16000, pre_connect_audio=False)),
        )
        assert session.output.audio is not None
        following = TranscriptSynchronizer(next_in_chain_audio=session.output.audio, next_in_chain_text=Captions(self._caption))
        self._meter = Meter(following.audio_output)
        session.output.audio = self._meter
        session.output.transcription = following.text_output
        watch = asyncio.create_task(self._watch(began))
        self._tasks.add(watch)
        self._greet()
        await self._gone.wait()

    async def _close(self) -> None:
        """Leave no answer running and nothing paid open."""
        self._over = True
        if self._again:
            self._again.cancel()
        for task in self._tasks:
            task.cancel()
        if self.session:
            with contextlib.suppress(Exception):
                await self.session.aclose()
        self.painter.stop()
        if self.call_id in self.line.busy:
            log.info("The call is over")
            self.line.after(self.caller, self.notes)
        if self.call_id:
            self.line.over(self.call_id)
        self.ctx.shutdown("the call is over")

    async def _shut(self, *_: Any) -> None:
        self._gone.set()

    # The door

    def _greet(self) -> None:
        name = self.caller.person.name if self.caller.person else ""
        if self.door.way == "open":
            self.painter.state("speaking")
            self._say(say("hello", self.language, name=name))
        elif self.door.way == "code":
            self._at_door("ask code")
            self._tasks.add(asyncio.create_task(self._wait_for_code()))
        else:
            self._refuse({"stranger": "stranger", "no code": "no code"}.get(self.door.way, "shut"))

    async def _wait_for_code(self) -> None:
        await asyncio.sleep(DOOR)
        if self.door.way == "code":
            self._refuse("shut")

    def _at_door(self, phrase: str) -> None:
        words = say(phrase, self.language)
        self.painter.state("door", words)
        self._say(words)

    def _refuse(self, phrase: str) -> None:
        if self._over:
            return
        self._over = True
        words = say(phrase, self.language)
        self.painter.state("door", words)
        self._tasks.add(asyncio.create_task(self._bye(words)))

    def _knocked(self, said: str) -> None:
        """What was said while the door is closed. It goes nowhere else."""
        if self._again:
            self._again.cancel()
            self._again = None
        found = self.door.hear(said)
        if found == "open":
            self.painter.state("speaking")
            self._say(say("in", self.language, name=self.caller.person.name if self.caller.person else ""))
        elif found == "wrong":
            self._at_door("wrong")
        elif found == "closed":
            self._refuse("wrong last" if self.door.way == "shut" else "shut")
        elif found == "more":
            self._again = self.loop.call_later(4.0, self._not_whole)
        else:
            self._silences += 1
            if self._silences > 4:
                self._refuse("shut")
            else:
                self._at_door("ask code")

    def _not_whole(self) -> None:
        self.door.again()
        if not self._over and self.door.way == "code":
            self._at_door("again")

    # Listening

    def heard_all(self, said: str) -> str:
        """The caller has finished a sentence. Returns the words to answer, or nothing."""
        self.ear = 0.0
        if self._over:
            return ""
        if self.door.way != "open":
            self._knocked(said)
            return ""
        words = scrub(said, self.line.call.code).strip()
        if not words or words.strip(" .!?।,").lower() in _STOP:
            self._unanswered = ""
            return ""
        self._question = f"{self._unanswered} {words}".strip()
        self._unanswered = ""
        return words

    def _heard(self, event: Any) -> None:
        if not self._over and self.session is not None and self.door.way == "open":
            self.painter.heard(scrub(event.transcript, self.line.call.code))

    def _changed(self, event: Any) -> None:
        if self._over or self.door.way != "open":
            return
        if event.new_state == "listening":
            self.painter.state("listening")
            self._sentence = ""

    def _closed(self, event: Any) -> None:
        self._gone.set()

    def _failed(self, event: Any) -> None:
        error = getattr(event.error, "error", event.error)
        lasting = not getattr(event.error, "recoverable", True)
        log.warning("The speech on a call failed (%s)%s", type(error).__name__, "." if lasting else ", trying again.")
        if lasting:                                     # there may be no voice left to say it with
            self.painter.state("speaking", say("failed", self.language))

    # Answering

    async def answer(self) -> AsyncIterator[str | FlushSentinel]:
        """The words of the answer as they come. What takes long is said too: what Querion is looking at, never a filler."""
        words, self._question = self._question, ""
        if not words or self.caller.person is None or self.door.way != "open":
            return
        in_hindi = hindi(self.language) or ear.in_hindi(words)
        question = Question(words, self.caller.person, thread=f"call:{self.call_id}", channel="call", spoken=True, language=self.language)
        came: asyncio.Queue[Event | Answer] = asyncio.Queue()
        self.painter.state("thinking")
        self._unanswered = words
        begun = {"asked": time.monotonic()}
        self.times.append(begun)

        def tell(item: Event | Answer) -> None:
            with contextlib.suppress(RuntimeError):     # the call has ended, and its loop with it
                self.loop.call_soon_threadsafe(came.put_nowait, item)

        asked = self.line.ask(question, tell)
        started, looking, told = False, "", {""}
        speak_at = self.loop.time() + STILL
        held = ""
        try:
            while True:
                try:
                    item = await asyncio.wait_for(came.get(), None if started else max(0.01, speak_at - self.loop.time()))
                except TimeoutError:
                    line = doing(looking, in_hindi)
                    if line in told:
                        speak_at = self.loop.time() + 0.5
                        continue
                    told.add(line)
                    speak_at = self.loop.time() + AGAIN
                    yield f"{QUIET}{line} "
                    yield FlushSentinel()
                    continue
                if isinstance(item, Answer):
                    break
                if item.kind == "status" and item.text and not started:
                    looking = item.text
                    self.painter.state("thinking", doing(looking, in_hindi) or looking)
                elif item.kind == "chart" and item.data is not None:
                    self._draw(item.data)
                elif item.kind == "text" and item.text:
                    held += item.text
                    if ready := _whole(held):
                        held = held[len(ready):]
                        yield ear.unmarked(ready).strip() + " "
                        if not started:
                            started, self._unanswered = True, ""
                            begun["written"] = time.monotonic()
                            yield FlushSentinel()       # the first sentence is spoken while the second is written
            if held.strip():
                started, self._unanswered = True, ""
                yield ear.unmarked(held).strip() + " "
            self._unanswered = ""
            if item.status != "stopped" and (not started or item.status == "error"):
                yield ear.unmarked(item.text).strip() + " "
            self._note(item)
        finally:
            self.line.stop(question, asked)

    def _draw(self, chart: Chart) -> None:
        self._chart = chart
        self.painter.show(chart)

    def _note(self, answer: Answer) -> None:
        if answer.status in ("done", "unsure"):
            self.notes.headlines.append((answer.headline or answer.text).strip())
            self.notes.charts += answer.charts

    def _caption(self, text: str) -> None:
        """Words that are being spoken now."""
        if self._over or self.door.way != "open":
            return                                      # the door shows its own words
        self.painter.caption(text)
        self._sentence = (self._sentence + text)[-160:]
        if self._chart is not None and (x := pointed_at(self._chart, self._sentence)) is not None:
            self.painter.light(x)

    def _levels(self) -> tuple[float, float]:
        return self._meter.now() if self._meter else 0.0, self.ear

    # Speaking by itself, and the clock

    def _say(self, words: str, *, firm: bool = False) -> Any:
        assert self.session is not None
        return self.session.say(words, allow_interruptions=not firm, add_to_chat_ctx=False)

    async def _watch(self, began: float) -> None:
        """Warn before the time is up, and say goodbye while there is still time for it."""
        length = self.line.call.minutes * 60
        end = began + length - min(RANG, length / 20)
        await asyncio.sleep(max(0.0, end - min(60.0, length / 2) - time.monotonic()))
        warned = False
        while (left := end - time.monotonic()) > BYE:
            self.painter.left(left)
            if left <= min(LAST, length / 2.5) and not warned:
                warned = True
                if self.door.way == "open" and not self._over:
                    self._say(say("soon", self.language))               # after what is being said now
            await asyncio.sleep(min(0.5, max(0.05, left - BYE)))
        if not self._over:
            self._over = True
            await self._bye(say("over", self.language))

    async def _bye(self, words: str) -> None:
        """The last words. Then nobody pays for this call any longer."""
        assert self.session is not None
        with contextlib.suppress(Exception):
            async with asyncio.timeout(20):
                await self.session.interrupt(force=True)
                self.painter.state("goodbye", words)
                await self._say(words, firm=True).wait_for_playout()
        await asyncio.sleep(0.3)
        self.line.hang_up(self.call_id)
        self._gone.set()


def _aside(loop: asyncio.AbstractEventLoop, what: dict[str, Any]) -> None:
    """A task of LiveKit's that failed and that nobody asked about. What matters of it has come as an event of the session."""
    log.debug("Something beside a call failed: %s", type(what.get("exception")).__name__)


def _whole(text: str) -> str:
    """The part that ends with a whole sentence. Querion sends whole sentences, but an answer from elsewhere may not."""
    if text.rstrip().endswith((".", "!", "?", "।")):
        return text
    cut = 0
    while (more := ear.cut(text[cut:])) is not None:
        cut += more
    return text[:cut]


def entry(line: Line, make: Engines = engines, talks: Callable[[Talk], None] | None = None) -> Callable[[JobContext], Any]:
    """What the worker runs for each room."""
    async def answer_call(ctx: JobContext) -> None:
        # Said before anything else. In a project that records its agents, LiveKit collects the log of this whole program from
        # the start of a job, and would send it to its cloud after each room in which nobody called.
        ctx.init_recording(RecordingOptions(audio=False, traces=False, logs=False, transcript=False))
        try:
            talk = Talk(line, ctx, make)
            if talks:
                talks(talk)
            await talk.run()
        except ConfigError as exc:
            log.error("%s", exc)
            ctx.shutdown("the settings are wrong")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.error("A call failed: %s: %s", type(exc).__name__, str(exc)[:300])
            ctx.shutdown("the call failed")

    return answer_call
