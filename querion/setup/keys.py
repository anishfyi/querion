"""`querion setup --keys`: a person types the keys that the settings name, and nobody else sees them.

A coding agent can write the settings with names in place of the keys, such as ${SLACK_BOT_TOKEN}. This asks for
their values in the person's own terminal and puts them into .env, so that no key goes through a chat.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Sequence
from typing import Any

import yaml

from querion.config import _VAR, Config
from querion.setup.book import Book, tidy
from querion.setup.calls import CODE, LIVEKIT, _code
from querion.setup.chats import CHATS
from querion.setup.talk import Talk
from querion.setup.thinking import _has_profile, _key

KEY = "ANTHROPIC_API_KEY"


def missing(book: Book) -> list[str]:
    """The names without a value, the key for Claude first because nothing works without it."""
    raw = yaml.safe_load(book.text) or {}
    config = Config.from_dict(raw, path=book.path)
    names = [KEY] if config.brain.provider == "anthropic" and not os.environ.get(KEY) and not _has_profile() else []
    if config.call and config.call.get("on") is not False:
        names += [name for name, *_ in LIVEKIT if not os.environ.get(name)]
    return list(dict.fromkeys([*names, *(name for name in _named(raw) if not os.environ.get(name))]))


def without_value(config: Config, part: str, name: str) -> list[str]:
    """The names without a value in one source, one chat app, or a whole part of the settings."""
    if not config.missing or not config.path:
        return []
    raw = yaml.safe_load(config.path.read_text()) or {}
    held = raw.get(part) or {}
    entry = held.get(name) if name and isinstance(held, dict) else held
    if isinstance(held, list):
        entry = next((s for s in held if isinstance(s, dict) and s.get("name") == name), None)
    return [n for n in dict.fromkeys(_named(entry)) if n in config.missing]


def ask_keys(talk: Talk, book: Book, again: Sequence[str] = ()) -> bool:
    """Ask for every key without a value, or for those in `again`, when a service has refused them."""
    names = [name.strip().strip("${}") for name in again] or missing(book)
    used = list(dict.fromkeys([KEY, *_named(yaml.safe_load(book.text) or {})]))
    if wrong := [name for name in names if name not in (*used, CODE, *(name for name, *_ in LIVEKIT))]:
        raise ValueError(f"The settings don't use {', '.join(wrong)}. They use: {', '.join(used)}.")
    if not names:
        talk.good("Every key that the settings name has a value. Check them with: querion doctor. To type one again: querion setup --keys NAME")
        return True
    if not talk.asks:
        more = f" {' '.join(names)}" if again else ""
        raise ValueError(f"{'To type again' if again else 'Still without a value'}: {', '.join(names)}. "
                         f"A person types these in a terminal of their own: querion setup --keys{more}")
    talk.title("Your keys")
    first = "" if again else f"{'One value is' if len(names) == 1 else f'{len(names)} values are'} missing. "
    talk.say(f"{first}What you type isn't shown, and it goes only into "
             f"{tidy(book.env_path)}, which other users can't read.")
    talk.say()
    left = []
    for name in names:
        held = bool(os.environ.get(name))
        keep = "  (press Enter to keep the old one)" if held else ""
        value = talk.ask(f"{name}{_about(name)}{keep}", hidden=True, optional=True, check=_check(name))
        if value:
            book.secret(name, value)
            book.save()                             # each one is kept, also when the next one has to wait
        elif not held:
            left.append(name)
    if left:
        talk.warn(f"Still without a value: {', '.join(left)}. Come back with: querion setup --keys")
        return False
    talk.good("All keys are there. Check them with: querion doctor")
    return True


def _about(name: str) -> str:
    """What this key is, in the words of the service it comes from."""
    if name == KEY:
        return ", from https://platform.claude.com/settings/keys"
    if name == CODE:
        return ", the 4 to 6 digits that callers say"
    for key, words, *_ in LIVEKIT:
        if name == key:
            return f", LiveKit: {words}"
    for chat in CHATS.values():
        for field in chat.fields:
            if field.env == name:
                return f", {chat.title}: {field.question}"
    return ""


def _check(name: str) -> Callable[[str], str] | None:
    """What a right value looks like, where the service says so. A key pasted into the wrong place is caught here."""
    if name == KEY:
        return _key
    if name == CODE:
        return _code
    field = next((f for chat in CHATS.values() for f in chat.fields if f.env == name and f.looks), None)
    if field is None:
        return None

    def check(given: str) -> str:
        if not re.fullmatch(field.looks, given):
            raise ValueError(field.wrong or "That doesn't look right.")
        return given

    return check


def _named(value: Any) -> list[str]:
    """Every ${NAME} in the settings, in their order."""
    if isinstance(value, str):
        return [m.group(1) for m in _VAR.finditer(value)]
    inner = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return [name for item in inner for name in _named(item)]
