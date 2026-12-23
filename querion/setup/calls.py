"""Calls on FaceTime: a line from Chert, a LiveKit project that carries the sound, and Querion as the one who answers."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
from typing import Any

from querion.setup import packages, page
from querion.setup.book import Book, tidy
from querion.setup.chats import phone
from querion.setup.talk import Option, Talk

CHERT = "npx --yes --prefer-online @trychert/facetime@0.1.0-beta.22"  # Chert's guide names this version
LIVEKIT = [
    ("LIVEKIT_URL", "Project URL (starts with wss://)", r"wss?://\S+", False),
    ("LIVEKIT_API_KEY", "API key", r"\S{6,}", False),
    ("LIVEKIT_API_SECRET", "API secret", r"\S{16,}", True),
]


NOT_YET = "Calls aren't in this version yet."


def ready() -> bool:
    """Whether this version has the part that answers calls. Until it has, setup and doctor don't mention them."""
    return importlib.util.find_spec("querion.call.run") is not None


async def try_livekit() -> tuple[bool, str]:
    """One question to the LiveKit project: which rooms are open."""
    try:
        from livekit import api
    except ImportError:
        return False, "The packages for calls aren't installed."
    try:
        client = api.LiveKitAPI(os.environ["LIVEKIT_URL"], os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"])
    except (KeyError, ValueError):
        return False, "LIVEKIT_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET have to be set together."
    try:
        await client.room.list_rooms(api.ListRoomsRequest())
        return True, "LiveKit accepts the key."
    except Exception as exc:  # its own text may hold the address of the project
        return False, f"LiveKit didn't accept these ({type(exc).__name__}). All three have to come from the same project."
    finally:
        await client.aclose()


def add_calls(talk: Talk, book: Book) -> bool:
    if not ready():
        raise ValueError(NOT_YET)
    talk.title("Calls on FaceTime")
    talk.say("You need two accounts, and both are yours, not Querion's:")
    talk.steps(
        [
            "Chert gives you the FaceTime number. A trial is free for 24 hours. After that a line costs from $25 a month.",
            "LiveKit carries the sound and the picture. Its free plan is enough to try it.",
        ]
    )
    talk.say()
    if not packages.has("livekit.agents") and not packages.offer(talk, "querion[call]", "Taking calls"):
        return False
    talk.say("At https://cloud.livekit.io, make a project, open Settings, API keys, and make a key.")
    while True:
        back = book.mark()
        for name, question, looks, hidden in LIVEKIT:
            book.secret(name, talk.ask(question, "" if hidden else os.environ.get(name, ""), hidden=hidden, check=_like(looks, question)))
        works, words = talk.working("Asking LiveKit", try_livekit())
        if works:
            talk.good(words)
            break
        talk.bad(words)
        after = talk.choose(
            "What now?",
            [Option("again", "Enter them again"), Option("keep", "Keep them, and fix it later"), Option("leave", "Leave calls out")],
            "again",
        )
        if after == "keep":
            break
        back()
        if after == "leave":
            return False
    page.owner_id(book, "call", talk.ask("The number you will call from, so that Querion knows you", check=phone))
    held: dict[str, Any] = dict(book.data.get("call") or {})
    book.put("call", {**held, "on": True})
    book.save()
    talk.say(
        "Now connect the line. It takes Node.js 22.12 or later, 24 or 26"
        + ("." if shutil.which("npx") else ", which isn't on this computer yet: https://nodejs.org")
    )
    talk.steps(
        [
            f"New at Chert? Run: {CHERT} onboard",
            f"Or sign in: {CHERT} login",
            f"Tie the line to Querion: {CHERT} setup --env-file {tidy(book.env_path)} --project YOUR_PROJECT_ID",
        ]
    )
    talk.say()
    talk.say("Then start Querion with: querion call")
    talk.note("To hear it first without a phone: querion call --here")
    return True


def _like(looks: str, question: str):
    def check(given: str) -> str:
        if not re.fullmatch(looks, given):
            raise ValueError(f"That doesn't look like the {question[0].lower()}{question[1:]}.")
        return given

    return check
