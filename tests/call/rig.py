"""A real LiveKit server on this computer, a caller who talks and listens, and stand-ins for the speech companies.

Nothing here makes a sound: the caller's sentences are files that macOS writes with `say -o`, and what comes back is
measured, not played.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import secrets
import shutil
import socket
import subprocess
import sys
import time
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from livekit import api, rtc
from livekit.agents import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions, stt, tts, utils
from livekit.agents.language import LanguageCode

from querion.call.agent import Talk, entry
from querion.call.line import Line
from querion.call.speech import Speech, voice_activity
from querion.call.worker import Worker

KEY, SECRET = "querion-test", secrets.token_hex(24)
RATE = 16000


def why_not() -> str:
    """Why the tests with a real server can't run here, or nothing."""
    if not shutil.which("livekit-server"):
        return "livekit-server isn't installed here (brew install livekit, or https://docs.livekit.io/home/self-hosting/local/)"
    if sys.platform != "darwin" or not shutil.which("say"):
        return "the caller's sentences are made with `say`, which only macOS has"
    return ""


def free_port(kind: int = socket.SOCK_STREAM) -> int:
    with socket.socket(socket.AF_INET, kind) as found:
        found.bind(("127.0.0.1", 0))
        return int(found.getsockname()[1])


@contextlib.contextmanager
def server(folder: Path) -> Any:
    """LiveKit's own server, only on this computer, on ports that nobody uses."""
    port = free_port()
    settings = {"port": port, "bind_addresses": ["127.0.0.1"], "keys": {KEY: SECRET}, "logging": {"level": "warn"},
                "rtc": {"udp_port": free_port(socket.SOCK_DGRAM), "tcp_port": free_port(), "node_ip": "127.0.0.1", "use_external_ip": False,
                        "enable_loopback_candidate": True, "stun_servers": ["127.0.0.1:9"]}}
    with (folder / "livekit.log").open("w") as log:
        running = subprocess.Popen(["livekit-server", "--config-body", json.dumps(settings)], stdout=log, stderr=log)  # noqa: S607
    try:
        until = time.monotonic() + 20
        while True:
            with contextlib.suppress(httpx.HTTPError):
                if httpx.get(f"http://127.0.0.1:{port}").status_code == 200:
                    break
            if running.poll() is not None or time.monotonic() > until:
                raise RuntimeError((folder / "livekit.log").read_text()[-2000:])
            time.sleep(0.1)
        yield f"ws://127.0.0.1:{port}"
    finally:
        running.terminate()
        try:
            running.wait(5)
        except subprocess.TimeoutExpired:           # it waits for rooms that a failed test has left
            running.kill()
            running.wait(5)


class Recordings:
    """Sentences as sound, and which sentence a sound is."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.known: dict[str, np.ndarray] = {}

    def make(self, text: str, voice: str = "") -> np.ndarray:
        if text not in self.known:
            path = self.folder / f"{len(self.known)}.wav"
            subprocess.run(["say", *(["-v", voice] if voice else []), "-o", str(path), f"--data-format=LEI16@{RATE}", text],  # noqa: S603, S607
                           check=True, timeout=60)
            with wave.open(str(path)) as file:
                sound = np.frombuffer(file.readframes(file.getnframes()), np.int16)
            loud = np.flatnonzero(np.abs(sound) > 200)
            self.known[text] = sound[loud[0]:loud[-1] + 1]
        return self.known[text]

    def which(self, sound: np.ndarray) -> str:
        """The sentence whose rise and fall is most like this sound's. Nothing, when none is."""
        heard, scores = _shape(sound), {}
        for text, own in self.known.items():
            shape = _shape(own)
            for shift in range(-15, 16):
                a, b = (heard[shift:], shape) if shift >= 0 else (heard, shape[-shift:])
                n = min(len(a), len(b))
                if n < 0.7 * max(len(heard), len(shape)) or n < 5:
                    continue
                scores[text] = max(scores.get(text, 0.0), float(np.corrcoef(a[:n], b[:n])[0, 1]))
        best = max(scores, key=lambda t: scores[t], default="")
        return best if best and scores[best] > 0.6 else ""


def _shape(sound: np.ndarray) -> np.ndarray:
    """How loud it is in each 25 ms, from the first loud one to the last. The trip changes the level, so the root evens it out."""
    step = RATE // 40
    n = len(sound) // step
    loud = np.sqrt(np.mean(np.square(sound[:n * step].reshape(n, step).astype(np.float32)), axis=1))
    speech = np.flatnonzero(loud > loud.max() * 0.08) if n else []
    return np.sqrt(loud[speech[0]:speech[-1] + 1]) if len(speech) else loud


class Listens(stt.STT):
    """Speech to text that only knows its recordings. It hears them after the trip through the server."""

    def __init__(self, recordings: Recordings, delay: float = 0.1) -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))
        self.recordings, self.delay = recordings, delay
        self.heard: list[str] = []

    async def _recognize_impl(self, buffer: Any, *, language: Any = None, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS) -> stt.SpeechEvent:
        frame = rtc.combine_audio_frames(buffer)
        sound = np.frombuffer(frame.data, np.int16)
        if frame.sample_rate != RATE:
            sound = sound[np.linspace(0, len(sound) - 1, int(len(sound) * RATE / frame.sample_rate)).astype(int)]
        await asyncio.sleep(self.delay)
        text = self.recordings.which(sound)
        self.heard.append(text)
        return stt.SpeechEvent(type=stt.SpeechEventType.FINAL_TRANSCRIPT, alternatives=[stt.SpeechData(language=LanguageCode("en"), text=text)])


class Streams(stt.STT):
    """An engine that listens all the time and says itself when a sentence is over, as Flux does. It guesses half of the words early."""

    def __init__(self, recordings: Recordings, delay: float = 0.1) -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=True, interim_results=True))
        self.recordings, self.delay = recordings, delay
        self.heard: list[str] = []

    async def _recognize_impl(self, buffer: Any, **_: Any) -> stt.SpeechEvent:
        raise NotImplementedError

    def stream(self, *, language: Any = None, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS) -> stt.RecognizeStream:
        return _Stream(stt=self, conn_options=conn_options, sample_rate=RATE)


class _Stream(stt.RecognizeStream):
    async def _run(self) -> None:
        engine: Any = self._stt
        kept: list[np.ndarray] = []
        quiet, speaking, guessed = 0.0, False, False
        async for item in self._input_ch:
            if not isinstance(item, rtc.AudioFrame):
                continue
            sound = np.frombuffer(item.data, np.int16)
            loud = float(np.sqrt(np.mean(sound.astype(np.float32) ** 2))) > 150
            quiet = 0.0 if loud else quiet + item.duration
            if loud and not speaking:
                speaking, guessed, kept = True, False, []
                self._event_ch.send_nowait(stt.SpeechEvent(type=stt.SpeechEventType.START_OF_SPEECH))
            if not speaking:
                continue
            kept.append(sound)
            if not guessed and sum(map(len, kept)) > RATE * 0.6:
                guessed = True
                self._tell(stt.SpeechEventType.INTERIM_TRANSCRIPT, "four eight one")
            if quiet > 0.35:
                speaking = False
                await asyncio.sleep(engine.delay)
                text = engine.recordings.which(np.concatenate(kept))
                engine.heard.append(text)
                if text:
                    self._tell(stt.SpeechEventType.FINAL_TRANSCRIPT, text)
                self._event_ch.send_nowait(stt.SpeechEvent(type=stt.SpeechEventType.END_OF_SPEECH))

    def _tell(self, kind: stt.SpeechEventType, text: str) -> None:
        self._event_ch.send_nowait(stt.SpeechEvent(type=kind, alternatives=[stt.SpeechData(language=LanguageCode("en"), text=text)]))


class Speaks(tts.TTS):
    """Text to speech that hums for as long as the words would take."""

    def __init__(self, delay: float = 0.1, per_letter: float = 0.02) -> None:
        super().__init__(capabilities=tts.TTSCapabilities(streaming=False), sample_rate=24000, num_channels=1)
        self.delay, self.per_letter = delay, per_letter
        self.said: list[tuple[float, str]] = []

    @property
    def words(self) -> str:
        return " ".join(text for _, text in self.said)

    def synthesize(self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS) -> tts.ChunkedStream:
        self.said.append((time.monotonic(), text))
        return _Hum(tts=self, input_text=text, conn_options=conn_options)


class _Hum(tts.ChunkedStream):
    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        engine: Any = self._tts
        await asyncio.sleep(engine.delay)
        output_emitter.initialize(request_id=utils.shortuuid(), sample_rate=24000, num_channels=1, mime_type="audio/pcm")
        at = np.arange(int(24000 * max(0.3, len(self.input_text) * engine.per_letter))) / 24000
        output_emitter.push((np.sin(at * 2 * np.pi * 300) * (0.6 + 0.4 * np.sin(at * 2 * np.pi * 4)) * 9000).astype(np.int16).tobytes())
        output_emitter.flush()


class Person:
    """Somebody on the phone: Chert's bridge in the room, as its guide describes it."""

    def __init__(self, url: str, room: str, call_id: str, *, identity: str = "") -> None:
        self.url, self.name, self.call_id = url, room, call_id
        self.identity = identity or f"chert-bridge-{call_id}"
        self.room = rtc.Room()
        self.sound: list[tuple[float, float]] = []          # when, and how loud
        self.pictures: list[tuple[float, int, int]] = []
        self.last_picture: rtc.VideoFrame | None = None
        self.publishers: dict[str, set[str]] = {}
        self._source = rtc.AudioSource(RATE, 1, queue_size_ms=100)
        self._say: asyncio.Queue[np.ndarray] = asyncio.Queue()
        self._tasks: set[asyncio.Task[Any]] = set()
        self.spoke = 0.0                                    # when the last sentence ended
        self._quiet = asyncio.Event()
        self._quiet.set()

    async def join(self, token: str = "") -> None:
        token = token or (api.AccessToken(KEY, SECRET).with_identity(self.identity)
                 .with_grants(api.VideoGrants(room_join=True, room=self.name, can_publish=True, can_subscribe=True)).to_jwt())
        self.room.on("track_subscribed", self._track)
        await self.room.connect(self.url, token)
        track = rtc.LocalAudioTrack.create_audio_track("facetime-remote-audio", self._source)
        await self.room.local_participant.publish_track(track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
        self._start(self._talk())

    def _start(self, work: Any) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)

    def _track(self, track: rtc.Track, _: Any, who: rtc.RemoteParticipant) -> None:
        self.publishers.setdefault(who.identity, set()).add("audio" if track.kind == rtc.TrackKind.KIND_AUDIO else "video")
        self._start(self._listen(track) if track.kind == rtc.TrackKind.KIND_AUDIO else self._watch(track))

    async def _listen(self, track: rtc.Track) -> None:
        async for event in rtc.AudioStream(track, sample_rate=RATE, num_channels=1, frame_size_ms=20):
            data = np.frombuffer(event.frame.data, np.int16).astype(np.float32)
            self.sound.append((time.monotonic(), float(np.sqrt(np.mean(data * data)))))

    async def _watch(self, track: rtc.Track) -> None:
        async for event in rtc.VideoStream(track):
            self.pictures.append((time.monotonic(), event.frame.width, event.frame.height))
            self.last_picture = event.frame

    async def _talk(self) -> None:
        """A phone never stops sending, also when nobody speaks."""
        step = RATE // 50
        rng = np.random.default_rng(1)
        while True:
            try:
                sound = self._say.get_nowait()
            except asyncio.QueueEmpty:
                sound = rng.normal(0, 4, step).astype(np.int16)
                speech = False
            else:
                speech = True
            for at in range(0, len(sound), step):
                part = sound[at:at + step]
                part = np.pad(part, (0, step - len(part)))
                await self._source.capture_frame(rtc.AudioFrame(part.astype(np.int16).tobytes(), RATE, 1, step))
            if speech:
                self.spoke = time.monotonic() + self._source.queued_duration
                self._quiet.set()

    async def say(self, sound: np.ndarray) -> float:
        """Speak, and return when the last sound has left."""
        self._quiet.clear()
        self._say.put_nowait(sound)
        await self._quiet.wait()
        return self.spoke

    async def hears(self, since: float, within: float) -> float | None:
        """When sound first came back after a moment, or None."""
        until = time.monotonic() + within
        while time.monotonic() < until:
            found = next((at for at, loud in self.sound if at >= since and loud > 200), None)
            if found is not None:
                return found
            await asyncio.sleep(0.01)
        return None

    async def silence(self, for_seconds: float = 0.7, within: float = 20.0) -> float:
        """Wait until nothing has been heard for a while. Returns when the last sound was."""
        until = time.monotonic() + within
        while time.monotonic() < until:
            last = next((at for at, loud in reversed(self.sound) if loud > 200), 0.0)
            if time.monotonic() - last > for_seconds:
                return last
            await asyncio.sleep(0.02)
        raise AssertionError("Querion doesn't stop talking")

    async def leave(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.room.disconnect()


class House:
    """A worker with stand-in engines on a real server, and the rooms that calls come in."""

    def __init__(self, url: str, line: Line, recordings: Recordings, *, hear: Any = None, speak: Any = None) -> None:
        self.url, self.line = url, line
        self.hear, self.speak = hear or Listens(recordings), speak or Speaks()
        self.engines = 0
        self.talks: list[Talk] = []
        self.worker = Worker(f"querion-test-{secrets.token_hex(3)}", entry(line, self._make, self.talks.append), url=url, key=KEY, secret=SECRET)
        self.api = api.LiveKitAPI(url.replace("ws", "http", 1), KEY, SECRET)
        self._running: asyncio.Task[None] | None = None
        self._people: list[Person] = []

    def _make(self, call: Any, language: str) -> Speech:
        self.engines += 1
        return Speech(self.hear, self.speak, voice_activity(), "stt" if self.hear.capabilities.streaming else "vad")

    async def __aenter__(self) -> House:
        voice_activity()
        self._running = asyncio.create_task(self.worker.run())
        await asyncio.wait_for(self.worker.up.wait(), 20)
        return self

    async def __aexit__(self, *_: Any) -> None:
        for person in self._people:
            await person.leave()
        assert self._running is not None
        await self.line.leave()
        self._running.cancel()
        await asyncio.gather(self._running, return_exceptions=True)
        await self.line.close()
        await self.api.aclose()

    async def room(self) -> str:
        """An empty room with Querion inside, as the connector keeps one warm."""
        name = f"warm-{secrets.token_hex(4)}"
        await self.api.room.create_room(api.CreateRoomRequest(name=name, empty_timeout=60))
        await self.api.agent_dispatch.create_dispatch(
            api.CreateAgentDispatchRequest(agent_name=self.worker.name, room=name, metadata='{"chert_warm":true}'))
        until = time.monotonic() + 15
        while not (await self.api.room.list_participants(api.ListParticipantsRequest(room=name))).participants:
            assert time.monotonic() < until, "Querion didn't come into the room"
            await asyncio.sleep(0.05)
        return name

    async def rings(self, room: str = "", call_id: str = "") -> Person:
        room = room or await self.room()
        person = Person(self.url, room, call_id or secrets.token_hex(8))
        self._people.append(person)
        await person.join()
        return person

    async def there(self, person: Person) -> float:
        """Chert's word that the caller is on the line, the way the connector puts it into the room."""
        said = {"chert_call": person.call_id, "chert_bridge_ready": True, "at": dt.datetime.now(dt.UTC).isoformat()}
        at = time.monotonic()
        await self.api.room.update_room_metadata(api.UpdateRoomMetadataRequest(room=person.name, metadata=json.dumps(said)))
        return at


async def until(true: Any, within: float = 10.0, why: str = "") -> None:
    end = time.monotonic() + within
    while not true():
        assert time.monotonic() < end, why or "it didn't happen in time"
        await asyncio.sleep(0.02)


async def pieces(*parts: str) -> AsyncIterator[str]:
    for part in parts:
        yield part
