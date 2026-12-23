"""What every request shares: the analyst, the gateway to the chat apps, and the web app's own memory."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
from collections import Counter
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from querion.channels.people import asked_today, everywhere
from querion.config import Config, Role
from querion.types import Answer, File, Person, Question
from querion.web import lock, makers, shapes
from querion.web.keep import Keep
from querion.web.runs import Runs

log = logging.getLogger("querion.web")

OWNER = lock.OWNER
AT_ONCE = 4                 # answers one person may have in the making


class Hall:
    def __init__(self, app: Any, gateway: Any = None) -> None:
        self.app = app
        self.gateway = gateway
        self.config: Config = app.config
        self.door = lock.Door.of(self.config)
        self.secret = lock.read_secret(self.config.home)
        self.keep = Keep(self.config.home)
        self.tries = lock.Tries()
        self.hashing = lock.Hashing()
        self.building = asyncio.Semaphore(2)            # slides and spreadsheets in the making, for everybody together
        self.incoming: Counter[str] = Counter()         # uploads on their way, by person
        self.runs = Runs(app, self.finish)
        secure = self.door.address.startswith("https://")
        # On one computer several programs share the name 127.0.0.1, so the port is part of the cookie's name.
        self.cookie = "__Host-querion" if secure else f"querion-{lock.port_of(self.config)}"
        self.secure = secure

    # People

    def person(self, id: str) -> Person | None:
        """Who an account is today. A role that no longer exists lets nobody in."""
        if id == OWNER:
            return Person("web", OWNER, makers.owner_name(self.config), self.owner_role)
        kept = self.keep.person(id)
        if not kept or not kept["password"]:
            return None
        role = next((m.role for m in self.config.members if m.ids.get("web") == id), kept["role"])
        if role == "member":                # needs no line in the settings: it sees everything and manages nothing
            self.config.roles.setdefault("member", Role("member"))
        return Person("web", id, kept["name"], role) if role in self.config.roles else None

    @property
    def owner_role(self) -> str:
        return makers.owner_role(self.config)

    def manages(self, person: Person) -> bool:
        role = self.config.roles.get(person.role)
        return bool(role and role.manage)

    # Questions

    async def elsewhere(self, person: Person) -> int:
        """What this person asked today in other apps, when the settings say that it is the same person."""
        store = getattr(self.app, "store", None) or getattr(self.gateway, "store", None)
        return await asked_today(store, everywhere(self.config, person)[1:]) if store else 0

    async def left(self, person: Person) -> int | None:
        """The questions this person still has today, or None without a limit."""
        limit = self.config.limits.per_day
        return max(0, limit - self.keep.asked(person.id, self.today()) - await self.elsewhere(person)) if limit else None

    def today(self) -> str:
        try:
            zone: dt.tzinfo = ZoneInfo(self.config.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            zone = dt.UTC
        return dt.datetime.now(zone).date().isoformat()

    def finish(self, question: Question, answer: Answer) -> dict[str, Any]:
        """Keeps a finished answer, and gives it back as the page shows it."""
        person = question.person.id
        files = [self.offer(person, question.thread, f) for f in answer.files if Path(f.path).is_file()]
        body = shapes.answer(answer, files)
        self.keep.finish_answer(question.id, answer.status, body)
        kept = self.keep.answer(person, question.id)
        return kept or {**body, "id": question.id, "thread": question.thread, "question": question.text}

    def offer(self, person: str, thread: str, file: File) -> dict[str, Any]:
        """Makes a file ready to download by the person it was made for, and by nobody else.

        The link serves these bytes and no others: the file moves to a folder of its own, where a later one
        with the same title can't take its place.
        """
        own = makers.set_apart(file, self.keep.made)
        return self.keep.add_file(person, safe_name(file.name), own, file.media_type, sent=False, thread=thread)

    async def close(self) -> None:
        await self.runs.close()
        self.keep.close()


def safe_name(name: str) -> str:
    """A file name without a path, control characters or signs that a file system refuses."""
    name = " ".join(re.sub(r"[\x00-\x1f\x7f<>:\"/\\|?*]+", " ", name.replace("\\", "/").rpartition("/")[2]).split()).strip(" .")
    stem, dot, end = name.rpartition(".")
    return f"{stem[:100]}{dot}{end[:10]}" if dot and stem else name[:110] or "file"
