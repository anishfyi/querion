"""Who may hear figures on a call.

A phone number is not proof: Chert says so itself, and numbers can be faked. So a known number only tells who
claims to call, and a code that the caller says decides. The code is compared in constant time, three times in a
call at most, and wrong ones are counted over all calls. It never leaves this module: `scrub` takes it out of
everything that is shown, kept or sent on.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from querion.call.digits import runs, spoken
from querion.call.settings import Call
from querion.types import Person

log = logging.getLogger("querion")

TRIES = 3                       # wrong codes in one call
FROM_ONE = 9                    # wrong codes from one caller in a day, and then the door stays shut for them
FROM_ALL = 30                   # and from everybody together
DAY = 24 * 3600.0

Heard = Literal["open", "wrong", "closed", "more", "nothing"]
Way = Literal["open", "code", "no code", "stranger", "shut"]


class Tries:
    """Wrong codes over all calls. The file holds times and scrambled numbers, never a code."""

    _lock = threading.Lock()                # calls run in threads of their own

    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self.path, self.clock = path, clock

    def allowed(self, caller: str) -> bool:
        with self._lock:
            try:
                kept = self._read()
            except (OSError, ValueError) as exc:
                log.error("%s can't be read (%s), so no code is taken on calls. Delete the file to start afresh.", self.path, type(exc).__name__)
                return False
            return self._free(kept, caller)

    def spend(self, caller: str) -> bool:
        """Count one before the code is compared, so that hanging up early gives nothing away. False when none is left."""
        with self._lock:
            try:
                kept = self._read()
                if not self._free(kept, caller):
                    return False
                kept["wrong"].append([self.clock(), self._mark(kept, caller)])
                self._write(kept)
            except (OSError, ValueError) as exc:
                log.error("%s can't be written (%s), so no code is taken on calls.", self.path, type(exc).__name__)
                return False
            return True

    def right(self, caller: str) -> None:
        """The code was right, so the last one counted wasn't a wrong one, and this caller starts afresh.

        The others stay in the count over everybody. Else somebody who fakes the owner's number would get new tries
        each time the owner calls."""
        with self._lock, contextlib.suppress(OSError, ValueError):
            kept = self._read()
            mark = self._mark(kept, caller)
            mine = [i for i, w in enumerate(kept["wrong"]) if w[1] == mark]
            kept["wrong"] = [[at, "" if who == mark else who] for i, (at, who) in enumerate(kept["wrong"]) if i not in mine[-1:]]
            self._write(kept)

    def _free(self, kept: dict[str, Any], caller: str) -> bool:
        mark = self._mark(kept, caller)
        return len(kept["wrong"]) < FROM_ALL and sum(w[1] == mark for w in kept["wrong"]) < FROM_ONE

    @staticmethod
    def _mark(kept: dict[str, Any], caller: str) -> str:
        return hashlib.sha256(f"{kept['salt']}{caller}".encode()).hexdigest()[:16]

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"salt": secrets.token_hex(16), "wrong": []}
        kept = json.loads(self.path.read_text())
        if not isinstance(kept, dict) or not isinstance(kept.get("salt"), str) or not isinstance(kept.get("wrong"), list):
            raise ValueError("not a list of tries")
        since = self.clock() - DAY
        try:
            kept["wrong"] = [[float(at), str(who)] for at, who in kept["wrong"] if float(at) > since]
        except TypeError:
            raise ValueError("not a list of tries") from None
        return kept

    def _write(self, kept: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fresh = self.path.with_name(f".{self.path.name}.{secrets.token_hex(4)}")
        try:
            with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
                json.dump(kept, file)
            os.replace(fresh, self.path)
        finally:
            with contextlib.suppress(FileNotFoundError):
                fresh.unlink()


class Door:
    """One call's door. `way` says what happens at it; `hear` takes what the caller says while it is closed."""

    def __init__(self, call: Call, person: Person | None, tries: Tries, number: str = "") -> None:
        self._code, self._tries = call.code, tries
        self.person = person
        self._caller = number or (person.id if person else "")
        self._held = ""
        self._left = TRIES
        self.way: Way
        if person is None:
            self.way = "stranger"
        elif call.open:
            self.way = "open"
        elif not call.code:
            self.way = "no code"
        else:
            self.way = "code" if tries.allowed(self._caller) else "shut"

    def hear(self, words: str) -> Heard:
        if self.way != "code":
            return "open" if self.way == "open" else "closed"
        digits = spoken(words)
        if not digits:
            return "nothing"
        self._held = (self._held + digits)[-64:]
        if len(self._held) < len(self._code):
            return "more"
        said, self._held = self._held[-len(self._code):], ""
        if not self._tries.spend(self._caller):
            self.way = "shut"
            return "closed"
        self._left -= 1
        if hmac.compare_digest(said.encode(), self._code.encode()):
            self._tries.right(self._caller)
            self.way = "open"
            return "open"
        if self._left <= 0:
            self.way = "shut"
            return "closed"
        return "wrong"

    def again(self) -> None:
        """Forget a code that was begun and not finished."""
        self._held = ""


def scrub(words: str, code: str) -> str:
    """The words without the code, if somebody says it once more after the door is open."""
    if not code:
        return words
    out, at = "", 0
    for digits, start, end in runs(words):
        if code in digits:
            out, at = f"{out}{words[at:start].rstrip()} ", end
    return (out + words[at:].lstrip()).strip() if at else words
