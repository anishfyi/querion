"""The engines that turn sound into words and words into sound, as the settings choose them.

By default LiveKit passes both on: the caller's sound to Deepgram, Querion's words to Cartesia. No other company
gets them, because the replacement that LiveKit would choose by itself is switched off. With `call.keys: own` the
sound goes straight to the companies where the person has accounts.
"""

from __future__ import annotations

import importlib
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from livekit.agents import inference, stt, tts, vad

from querion.call import ear
from querion.call.phrases import hindi
from querion.call.settings import CLOUD, OWN, VOICE, Call
from querion.config import ConfigError
from querion.setup import packages

log = logging.getLogger("querion")

_ENDS_TURNS = ("deepgram/flux", "cartesia/ink-2")       # these say themselves when somebody has finished a sentence


@dataclass
class Speech:
    hear: stt.STT
    speak: tts.TTS
    voice_activity: vad.VAD
    turns: Any = "vad"                                  # who decides that somebody has finished: "stt", "vad" or LiveKit's model
    _hindi: bool | None = None

    def language_of(self, text: str) -> None:
        """Set the voice to the language of the next words. Hindi with English words in it is read as Hindi."""
        found = ear.in_hindi(text)
        if found != self._hindi:
            self._hindi = found
            _set_language(self.speak, found)


def engines(call: Call, language: str = "", project: tuple[str, str] | None = None) -> Speech:
    """Fresh engines for one call. Nothing is sent anywhere before the first sound.

    `project` is the key and secret of the LiveKit project that passes the speech on. It is named, because the room of a
    call may be on a server on this computer, and then LiveKit's own settings hold the key for that."""
    hears, speaks = _own(call, language) if call.keys == "own" else _through_livekit(call, language, project)
    turns: Any = "stt" if call.hear.startswith(_ENDS_TURNS) else "vad"
    if call.turns == "model":
        turns = inference.TurnDetector(version="v1-mini")               # runs here, and has a licence of its own
    return Speech(hears, speaks, voice_activity(), turns)


def companies(call: Call) -> list[str]:
    """Who gets the sound of a call or the words that are spoken, for the settings page and the documentation."""
    names = [m.partition("/")[0].capitalize() for m in (call.hear, call.speak)]
    return list(dict.fromkeys(["LiveKit", *names]))


def prepare(call: Call) -> None:
    """Load what every call needs, before the first one. LiveKit takes its plugins only in the main thread."""
    voice_activity()
    if call.keys == "own":
        for model in (call.hear, call.speak):
            _plugin(model.partition("/")[0])


@lru_cache(maxsize=1)
def voice_activity() -> vad.VAD:
    """Silero's model hears whether somebody speaks. It runs here and is open (MIT)."""
    from livekit.plugins import silero

    # A short word is a word on a phone, and a click isn't.
    return silero.VAD.load(min_speech_duration=0.08, min_silence_duration=0.4, activation_threshold=0.5)


def _through_livekit(call: Call, language: str, project: tuple[str, str] | None) -> tuple[stt.STT, tts.TTS]:
    key, secret = project or (os.environ.get(CLOUD[1], ""), os.environ.get(CLOUD[2], ""))
    keys = {"api_key": key, "api_secret": secret}
    more: dict[str, Any] = {}
    if call.hear.endswith("-multi"):
        more = {"language": "multi", "extra_kwargs": {"language_hint": ["hi", "en"] if hindi(language) else ["en", "hi"]}}
    elif "flux" not in call.hear:
        more = {"language": "multi" if call.hear.startswith("deepgram/") else "hi" if hindi(language) else "en"}
    hears = inference.STT(call.hear, **more, **keys)                                    # type: ignore[call-overload]
    voice = call.voice or (VOICE if call.speak.startswith("cartesia/") else "")
    chosen: dict[str, Any] = {"voice": voice} if voice else {}
    return hears, inference.TTS(call.speak, language="hi" if hindi(language) else "en", disable_system_default_fallback=True, **chosen, **keys)


def _own(call: Call, language: str) -> tuple[stt.STT, tts.TTS]:
    company, _, model = call.hear.partition("/")
    plugin, key = _plugin(company)
    hears: stt.STT
    if company == "deepgram" and model.startswith("flux"):
        hint = {"language_hint": ["hi", "en"] if hindi(language) else ["en", "hi"]} if model.endswith("-multi") else {}
        hears = plugin.STTv2(model=model, api_key=key, mip_opt_out=True, **hint)
    elif company == "deepgram":
        hears = plugin.STT(model=model, language="multi", api_key=key, mip_opt_out=True)
    elif company == "sarvam":
        hears = plugin.STT(model=model, language="hi-IN" if hindi(language) else "en-IN", api_key=key)
    elif company == "elevenlabs":
        hears = plugin.STT(model=model, api_key=key)
    else:
        hears = plugin.STT(model=model, api_key=key)
    company, _, model = call.speak.partition("/")
    plugin, key = _plugin(company)
    speaks: tts.TTS
    if company == "sarvam":
        speaks = plugin.TTS(model=model, api_key=key, target_language_code="hi-IN" if hindi(language) else "en-IN",
                            **({"speaker": call.voice} if call.voice else {}))
    elif company == "elevenlabs":
        speaks = plugin.TTS(model=model, api_key=key, **({"voice_id": call.voice} if call.voice else {}))
    elif company == "deepgram":
        speaks = plugin.TTS(model=model, api_key=key, mip_opt_out=True)
    else:
        speaks = plugin.TTS(model=model, api_key=key, voice=call.voice or VOICE, language="hi" if hindi(language) else "en")
    return hears, speaks


def _plugin(company: str) -> tuple[Any, str]:
    try:
        plugin = importlib.import_module(f"livekit.plugins.{company}")
    except ImportError:
        raise ConfigError(f"The package for {company} isn't installed. Run: {packages.shown(f'livekit-plugins-{company}')}") from None
    return plugin, os.environ.get(OWN[company], "")


def _set_language(engine: tts.TTS, in_hindi: bool) -> None:
    kind = type(engine).__module__
    change = getattr(engine, "update_options", None)
    if change is None:
        return
    try:
        if "sarvam" in kind:
            change(target_language_code="hi-IN" if in_hindi else "en-IN")
        elif "cartesia" in kind or "inference" in kind:
            change(language="hi" if in_hindi else "en")
    except Exception as exc:                            # the voice then reads in the language it had
        log.info("The voice kept its language: %s", type(exc).__name__)
