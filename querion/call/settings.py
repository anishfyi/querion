"""What `call:` in the settings says, checked before the first call.

A mistake in these settings decides who hears a company's figures, so nothing is guessed: a name that isn't
known, a code of the wrong length or a line that would be open to anybody stops the start with a plain sentence.
"""

from __future__ import annotations

import difflib
import os
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from querion.call.studio import SIZES
from querion.config import Config, ConfigError, Member

CODE = "QUERION_CALL_CODE"
CLOUD = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")
HEAR, SPEAK, VOICE = "deepgram/flux-general-multi", "cartesia/sonic-3.6", "9626c31c-bec5-4cca-baa8-f8ba9e84c8bc"
OWN = {"deepgram": "DEEPGRAM_API_KEY", "cartesia": "CARTESIA_API_KEY", "sarvam": "SARVAM_API_KEY", "elevenlabs": "ELEVEN_API_KEY"}
WAYS = ("laptop", "server")
LONGEST = 120                       # minutes; Chert's token for a call lives two hours at most

_NAMES = ("on", "code", "only", "project_id", "api_key", "picture", "minutes", "way", "webhook_secret", "hear", "speak", "voice", "keys",
          "turns", "agent", "text", "host", "port", "connector")
_CONNECTOR = ("command", "project")
_YES, _NO = ("true", "yes", "on", "1"), ("false", "no", "off", "0")


@dataclass
class Call:
    on: bool = True
    code: str = field(default="", repr=False)           # what the caller says first; empty when there is none
    open: bool = False                                  # code: false, a line that only one person uses
    only: Member | None = None                          # everybody who calls is taken for this person
    project_id: str = ""
    api_key: str = field(default="", repr=False)        # of the person's own Chert project, to look up who calls
    picture: str = "wide"
    minutes: float = 5.0
    way: str = "laptop"
    webhook_secret: str = field(default="", repr=False)
    hear: str = HEAR
    speak: str = SPEAK
    voice: str = ""
    keys: str = "livekit"                               # who bills the speech: LiveKit, or the person's own accounts
    turns: str = ""                                     # "model": LiveKit's own model decides when somebody has finished
    agent: str = ""
    text: bool = True                                   # send the caller a summary by iMessage afterwards
    host: str = "127.0.0.1"                             # where the server way listens for Chert's announcements
    port: int = 8791
    connector: dict[str, Any] = field(default_factory=dict)

    @property
    def size(self) -> tuple[int, int]:
        return SIZES[self.picture]

    @property
    def needs_code(self) -> bool:
        """No code and no word that the line is private: nobody hears figures yet."""
        return not self.code and not self.open


def read(config: Config) -> Call:
    raw = dict(config.call or {})
    for name in raw:
        if name not in _NAMES:
            close = difflib.get_close_matches(str(name), _NAMES, 1)
            raise ConfigError(f"There is no `call.{name}`. " + (f"Did you mean `{close[0]}`?" if close else f"It takes: {', '.join(_NAMES)}."))
    messages = next((c for n, c in config.channels.items() if n == "imessage"), None) or {}
    if raw.get("api_key") and not raw.get("project_id"):
        raise ConfigError("`call.api_key` needs `call.project_id` beside it, the id of the same Chert project.")
    pair = raw if raw.get("api_key") else messages
    call = Call(
        on=_switch("on", raw.get("on", True)),
        project_id=_text(pair.get("project_id")), api_key=_text(pair.get("api_key")),
        picture=_one_of("picture", raw.get("picture"), tuple(SIZES), "wide"),
        minutes=_minutes(raw.get("minutes")),
        way=_one_of("way", raw.get("way"), WAYS, "laptop"),
        webhook_secret=_text(raw.get("webhook_secret")),
        hear=_text(raw.get("hear")) or HEAR, speak=_text(raw.get("speak")) or SPEAK, voice=_text(raw.get("voice")),
        keys=_one_of("keys", raw.get("keys"), ("livekit", "own"), "livekit"),
        turns=_one_of("turns", raw.get("turns"), ("model",), ""),
        agent=_text(raw.get("agent")), text=_switch("text", raw.get("text", True)),
        host=_text(raw.get("host")) or "127.0.0.1", port=_port(raw.get("port")),
        connector=_connector(raw.get("connector")),
    )
    call.only = _only(config, raw.get("only"))
    call.code, call.open = _code(raw.get("code"))
    if call.open and not call.only:
        raise ConfigError("`call.code: false` lets everybody who reaches the number hear your figures. It is only possible together with "
                          "`call.only`, for a line that one person uses. Set a code of 4 to 6 digits, or name that person in `call.only`.")
    if call.agent and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", call.agent):
        raise ConfigError("`call.agent` takes letters, digits, - and _.")
    for name, model in (("hear", call.hear), ("speak", call.speak)):
        company = model.partition("/")[0]
        if "/" not in model:
            raise ConfigError(f"`call.{name}` takes a company and a model, such as {HEAR if name == 'hear' else SPEAK}.")
        if call.keys == "own" and company not in OWN:
            raise ConfigError(f"With `call.keys: own`, `call.{name}` can be from {', '.join(OWN)}, not from {company}.")
        if call.keys == "livekit" and company == "sarvam":
            raise ConfigError(f"LiveKit doesn't offer Sarvam, so `call.{name}: {model}` needs your own key: set `call.keys: own` and SARVAM_API_KEY.")
    return call


def lacking(config: Config, call: Call) -> list[str]:
    """What is still missing before somebody can call and hear figures."""
    out = [f"{name} has no value. It comes from your project at https://cloud.livekit.io." for name in CLOUD if not os.environ.get(name)]
    if call.needs_code:
        out.append(f"There is no code yet, so callers hear no figures. Put {CODE}= and 4 to 6 digits in the .env file beside the settings.")
    if not call.only and not (call.api_key and call.project_id):
        out.append("Querion can't see who calls, so it takes every caller for a stranger. Name yourself in `call.only`, "
                   "or set `call.project_id` and `call.api_key` from your Chert project.")
    if not call.only and not any(m.ids.get("call") for m in config.members):
        out.append("Nobody under people.members has a number under `call`, so Querion knows no caller. Add one, such as call: \"+919800000000\".")
    if call.way == "server" and not call.webhook_secret:
        out.append("`call.webhook_secret` is missing. Without it Querion can't tell whether a call was announced by Chert, so it takes none.")
    if call.way == "server" and not (call.api_key and call.project_id):
        out.append("The server way needs `call.project_id` and `call.api_key`, because only Chert can say when the caller is there.")
    if call.way == "server" and os.environ.get(CLOUD[0]) and not reachable(os.environ[CLOUD[0]]):
        out.append("Chert takes only a LIVEKIT_URL that starts with wss:// and has no port of its own.")
    if call.keys == "own":
        for company in dict.fromkeys(m.partition("/")[0] for m in (call.hear, call.speak)):
            if not os.environ.get(OWN[company]):
                out.append(f"{OWN[company]} has no value, and `call.keys: own` needs it.")
    return out


def reachable(url: str) -> bool:
    """Whether Chert's side can connect to this LiveKit address: wss, on the usual port, with no password in it."""
    at = urlsplit(url)
    return at.scheme == "wss" and not at.username and not at.fragment and at.port in (None, 443)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _switch(name: str, value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if _text(value).lower() in (*_YES, *_NO):
        return _text(value).lower() in _YES
    raise ConfigError(f"`call.{name}` should be true or false.")


def _one_of(name: str, value: Any, choices: tuple[str, ...], usual: str) -> str:
    found = _text(value).lower() or usual
    if found not in (*choices, usual):
        raise ConfigError(f"`call.{name}` can be {' or '.join(choices)}, not {value}.")
    return found


def _minutes(value: Any) -> float:
    if value is None or value == "":
        return 5.0
    try:
        if isinstance(value, bool) or not 1 <= (found := float(value)) <= LONGEST:
            raise ValueError
    except (TypeError, ValueError):
        raise ConfigError(f"`call.minutes` is how long one call may last, from 1 to {LONGEST}.") from None
    return found


def _port(value: Any) -> int:
    text = _text(value) or "8791"
    if isinstance(value, bool) or not text.isdigit() or not 0 < int(text) < 65536:
        raise ConfigError("`call.port` should be a port number, such as 8791.")
    return int(text)


def _only(config: Config, value: Any) -> Member | None:
    name = _text(value)
    if not name:
        return None
    found = [m for m in config.members if m.name.strip().lower() == name.lower()]
    if len(found) == 1:
        return found[0]
    if found:
        raise ConfigError(f"`call.only` names {name}, and {len(found)} people under people.members have that name. Give them different names.")
    raise ConfigError(f"`call.only` names {name}, who isn't listed under people.members.")


def _code(value: Any) -> tuple[str, bool]:
    """The code, and whether the owner said that there shall be none. No message repeats what was written."""
    if value is None:
        value = os.environ.get(CODE, "")
    if value is False or (isinstance(value, str) and value.strip().lower() in ("false", "off", "no")):
        return "", True
    if not isinstance(value, str):
        raise ConfigError("Write the code in quotes or put it in .env. Without quotes, YAML changes a number such as 0481.")
    code = value.strip()
    if not code:
        return "", False
    if not re.fullmatch(r"[0-9]{4,6}", code):
        raise ConfigError(f"The code for calls needs 4 to 6 digits and nothing else. It comes from `call.code` or {CODE}.")
    if len(set(code)) == 1 or code in "0123456789" or code in "9876543210":
        raise ConfigError("The code for calls is easy to guess. Choose one that isn't a row or one digit repeated.")
    return code, False


def _connector(value: Any) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, dict) or (extra := set(value) - set(_CONNECTOR)):
        raise ConfigError(f"`call.connector` takes: {', '.join(_CONNECTOR)}." if not isinstance(value, dict) else
                          f"There is no `call.connector.{sorted(map(str, extra))[0]}`. It takes: {', '.join(_CONNECTOR)}.")
    return dict(value)
