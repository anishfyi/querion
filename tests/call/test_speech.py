"""Which companies hear a call, and that LiveKit's own turn model stays out unless it is asked for."""

from __future__ import annotations

import logging
import subprocess
import sys
from typing import Any

import pytest

pytest.importorskip("livekit.plugins.silero", reason="the packages for calls aren't installed")

import numpy as np
from livekit import rtc

from querion.call.settings import Call
from querion.call.sound import QUIET, Captions, loudness, pointed_at
from querion.call.speech import companies, engines
from querion.call.worker import discreet
from querion.testing import sample_chart

KEYS = {"LIVEKIT_URL": "wss://x.livekit.cloud", "LIVEKIT_API_KEY": "APIx", "LIVEKIT_API_SECRET": "s" * 32, "DEEPGRAM_API_KEY": "d",
        "CARTESIA_API_KEY": "c", "SARVAM_API_KEY": "s", "ELEVEN_API_KEY": "e"}


@pytest.fixture(autouse=True)
def keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)


async def test_the_usual_engines() -> None:
    made = engines(Call())
    assert made.turns == "stt", "Flux says itself when somebody has finished"
    assert made.hear.capabilities.streaming and made.speak.capabilities.streaming
    assert companies(Call()) == ["LiveKit", "Deepgram", "Cartesia"]
    options: Any = made.speak
    assert "'fallback': []" in repr(vars(options._opts)) or not options._opts.fallback, "no company that nobody chose gets the words"


async def test_hindi_comes_first_when_it_is_the_language() -> None:
    hint = [engines(Call(), language).hear._opts.extra_kwargs["language_hint"] for language in ("", "hindi")]     # type: ignore[attr-defined]
    assert hint == [["en", "hi"], ["hi", "en"]]


async def test_the_voice_follows_the_language_of_the_words() -> None:
    made = engines(Call())
    made.language_of("नमस्ते")
    assert str(made.speak._opts.language) == "hi"                                                                 # type: ignore[attr-defined]
    made.language_of("Hello")
    assert str(made.speak._opts.language) == "en"                                                                 # type: ignore[attr-defined]


@pytest.mark.parametrize(("hear", "speak", "turns"), [
    ("deepgram/nova-3", "cartesia/sonic-3.6", "vad"), ("deepgram/flux-general-multi", "elevenlabs/eleven_flash_v2_5", "stt"),
    ("sarvam/saaras:v4", "sarvam/bulbul:v3", "vad"), ("cartesia/ink-2", "deepgram/aura-2-andromeda-en", "stt")])
async def test_engines_with_the_persons_own_keys(hear: str, speak: str, turns: str) -> None:
    for model in (hear, speak):
        pytest.importorskip(f"livekit.plugins.{model.partition('/')[0]}")
    made = engines(Call(keys="own", hear=hear, speak=speak))
    assert made.turns == turns and "inference" not in type(made.hear).__module__ + type(made.speak).__module__


def test_livekits_turn_model_is_never_loaded_unless_it_is_asked_for() -> None:
    """Its weights have a licence of their own. A fresh program makes a session as a call does, and then with the setting."""
    script = """
import asyncio, os, sys
import livekit.agents.inference_runner as runners
import querion.call.worker                                  # sets what LiveKit reads when it is loaded
import livekit.local_inference as local
loaded = []
local.init_eot = lambda *a, **k: loaded.append("init_eot")
class Watched:
    def __init__(self, *a, **k): loaded.append("EOT")
if hasattr(local, "EOT"): local.EOT = Watched
from livekit.agents import AgentSession
from querion.call.settings import Call
from querion.call.speech import engines, voice_activity
from querion.call.agent import _Mind

async def main():
    voice_activity()
    made = engines(Call())
    session = AgentSession(stt=made.hear, tts=made.speak, vad=made.voice_activity, llm=_Mind(), turn_handling={"turn_detection": made.turns})
    assert made.turns == "stt" and session.turn_detection == "stt", session.turn_detection
    assert engines(Call(hear="deepgram/nova-3")).turns == "vad"
    assert not loaded, loaded
    asked = engines(Call(turns="model"))
    assert "TurnDetector" in type(asked.turns).__name__

asyncio.run(main())
assert os.environ["LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE"] == "0"
assert not [m for m in sys.modules if m.startswith(("livekit.plugins.turn_detector", "transformers"))]
print("clean")
"""
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120, cwd=str(__import__("pathlib").Path(__file__).parents[2]))
    assert done.stdout.strip().endswith("clean"), done.stderr[-2000:]


def test_what_livekit_says_about_words_stays_out_of_the_logs(caplog: pytest.LogCaptureFixture) -> None:
    for name in ("livekit.agents", "livekit"):
        logging.getLogger(name).setLevel(logging.DEBUG)
    discreet()
    caplog.set_level(logging.DEBUG)
    log = logging.getLogger("livekit.agents")
    log.warning("heard", extra={"lk.pii.user_transcript": "four eight one two"})
    log.debug("received user transcript", extra={"lk.pii.user_transcript": "4812"})
    log.info("received user transcript", extra={"lk.pii.user_transcript": "4812"})
    logging.getLogger("livekit").error("libwebrtc: something")
    assert [r.message for r in caplog.records] == ["heard"] and "four eight" not in repr([vars(r) for r in caplog.records])


def test_how_loud_something_is() -> None:
    at = np.arange(1600) / 16000
    loud, soft = ((np.sin(at * 2 * np.pi * 300) * level).astype(np.int16).tobytes() for level in (12000, 1200))
    assert loudness(b"") == loudness(bytes(3200)) == 0.0 and 0 < loudness(soft) < loudness(loud) <= 1.0
    frame = rtc.AudioFrame(loud, 16000, 1, 1600)
    assert loudness(frame.data) == loudness(loud)


async def test_words_that_the_picture_shows_already_arent_written_twice() -> None:
    written: list[str] = []
    captions = Captions(written.append)
    for text in (f"{QUIET}Reading orders.", " by week"):
        await captions.capture_text(text)
    captions.flush()
    await captions.capture_text("Revenue rose.")
    assert written == ["Revenue rose."]


def test_the_value_that_is_being_named() -> None:
    chart = sample_chart()
    assert pointed_at(chart, "The best week was 2 November.") == chart.x[1]
    assert pointed_at(chart, "The best week was 2 November, then November 9") == chart.x[2]
    assert pointed_at(chart, "Nothing here") is None
