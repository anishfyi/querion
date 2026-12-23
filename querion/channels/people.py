"""Who may ask, and what they may see.

Three ways in: listed under `people.members`, approved with a code, or, in an app
that only colleagues can reach, the role under `everyone`. Codes are made here,
live for an hour, and only an owner can use one.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import fnmatch
import hmac
import inspect
import logging
import re
import secrets
import sqlite3
import time
import weakref
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from querion.channels.kit import ChannelError
from querion.config import Config, Role
from querion.types import Person

log = logging.getLogger("querion.channels.people")

LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # nothing that looks like something else
CODE_LIFE = 3600.0
ASK_AGAIN = 600.0                                  # one reply to a stranger in this many seconds
MOST_WAITING = 20                                  # codes at one time in one app
TRIES = 5
MOST_BACK = 5                                      # failed questions a day that don't count. The work may have cost something all the same
LOCKED = 900.0
NOTHING = "(nothing)"                              # an empty list means everything, so "nothing" needs a word

_OPEN = {"telegram", "whatsapp", "imessage", "discord"}      # anybody in the world can write to Querion there
_PHONES = {"whatsapp", "imessage", "call"}


class Store(Protocol):
    """The part of querion.mind.store.Store that this file and the gateway use."""

    def used_today(self, person: Any) -> Any: ...
    def log(self, kind: str, **fields: Any) -> Any: ...
    def codes(self) -> Any: ...
    def save_code(self, code: dict[str, Any]) -> Any: ...
    def drop_code(self, code: str) -> Any: ...
    def people(self) -> Any: ...
    def save_person(self, person: dict[str, Any]) -> Any: ...
    def drop_person(self, channel: str, id: str) -> Any: ...


async def now(value: Any) -> Any:
    """The store may answer at once or later."""
    return await value if inspect.isawaitable(value) else value


@dataclass
class Known:
    name: str
    role: str


@dataclass
class Waiting:
    """Someone who asked to come in."""

    code: str
    channel: str
    id: str
    name: str
    expires: float
    role: str = ""               # what the person was given, once approved

    @property
    def person(self) -> Person:
        return Person(self.channel, self.id, self.name, self.role)


def same_id(channel: str, one: str, other: str) -> bool:
    """Phone numbers are the same with or without spaces and a plus."""
    if channel in _PHONES and re.fullmatch(r"\+?[\d\s().\-]+", one) and re.fullmatch(r"\+?[\d\s().\-]+", other):
        return re.sub(r"\D", "", one) == re.sub(r"\D", "", other)
    return one.strip().lower() == other.strip().lower() if channel == "teams" else one.strip() == other.strip()


def everywhere(config: Config, person: Person) -> list[Person]:
    """The same person on every app, as the settings file lists them, this one first. Names that only look alike don't count."""
    listed = next((m for m in config.members if m.ids.get(person.channel) and same_id(person.channel, m.ids[person.channel], person.id)), None)
    others = [Person(c, i, person.name, person.role) for c, i in listed.ids.items() if c != person.channel and i] if listed else []
    return [person, *others]


@dataclass
class Tally:
    """What the store's count of questions doesn't know yet: it counts a question when its answer is written down.

    There is one for each store, so the chat apps and the web page see the same.
    """

    zone: str = "UTC"
    running: dict[str, tuple[str, str]] = field(default_factory=dict)          # question id -> channel and id of who asked
    given_back: Counter[tuple[str, str, str]] = field(default_factory=Counter)

    @staticmethod
    def of(store: Any) -> Tally:
        return _tallies.setdefault(store, Tally())

    def day(self) -> str:
        return today(self.zone)

    def begin(self, question: str, person: Person) -> None:
        self.running[question] = (person.channel, person.id)

    def end(self, question: str, *, give_back: bool = False) -> None:
        """The store has it now, or it never ran. `give_back` is for one that is in the store and failed through no fault of the person."""
        who = self.running.pop(question, None)
        if give_back and who:
            for old in [k for k in self.given_back if k[0] != self.day()]:
                del self.given_back[old]
            if self.given_back[self.day(), *who] < MOST_BACK:
                self.given_back[self.day(), *who] += 1


_tallies: weakref.WeakKeyDictionary[Any, Tally] = weakref.WeakKeyDictionary()


def today(zone: str) -> str:
    """The date on the company's calendar."""
    try:
        return dt.datetime.now(ZoneInfo(zone)).date().isoformat()
    except (ZoneInfoNotFoundError, ValueError):
        return dt.datetime.now(dt.UTC).date().isoformat()


async def asked_today(store: Any, people: Iterable[Person]) -> int:
    """How many questions these had today in every app, with those still being answered.

    Nothing is awaited after the last look at the running ones, so whoever counts right after this call can't be overtaken.
    """
    people = list(people)
    who, tally = {(p.channel, p.id) for p in people}, Tally.of(store)
    before = {q for q, p in tally.running.items() if p in who}                   # one may move into the store while it is read
    kept = sum([int(await now(store.used_today(p)) or 0) for p in people])
    after = {q for q, p in tally.running.items() if p in who}
    back = sum(n for (day, *p), n in tally.given_back.items() if day == tally.day() and tuple(p) in who)
    return max(0, kept + len(before | after) - back)


def _reader(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=1)


def asked_on_the_page(config: Config, id: str) -> int:
    """The web page's own count for one person. It counts a question as it starts, so it is ahead of the store."""
    path = config.home / "web.db"
    if not path.is_file():
        return 0
    try:
        with contextlib.closing(_reader(path)) as db:
            row = db.execute("SELECT questions FROM asked WHERE person = ? AND day = ?", (id, today(config.timezone))).fetchone()
        return int(row[0]) if row else 0
    except sqlite3.Error:                             # an older page without that table
        return 0


def check_roles(config: Config) -> None:
    """Whether the chat apps name only roles that exist and that may be given to everybody."""
    for channel, settings in config.channels.items():
        for role in [*People._group_roles(settings or {}).values(), [str((settings or {}).get("everyone") or "")]]:
            for name in role:
                if name == "member":                    # needs no line in the settings: it sees everything and manages nothing
                    config.roles.setdefault("member", Role("member"))
                if name and name not in config.roles:
                    raise ChannelError(f"channels.{channel} uses the role '{name}', which isn't described under people.roles.")
        open_to = str((settings or {}).get("everyone") or "")
        if open_to and channel in _OPEN:
            raise ChannelError(f"channels.{channel}.everyone isn't possible, because anybody can write to Querion there. "
                               "Approve people with a code.")
        if open_to and config.roles[open_to].manage:
            raise ChannelError(f"channels.{channel}.everyone can't be '{open_to}', because that role may approve people.")


class People:
    def __init__(self, config: Config, store: Store, clock: Callable[[], float] = time.time) -> None:
        self.config = config
        self.store = store
        self.clock = clock
        self._told: dict[tuple[str, str], float] = {}
        self._wrong: dict[str, list[float]] = {}
        Tally.of(store).zone = config.timezone
        check_roles(config)

    # Coming in

    async def find(self, channel: str, ids: Iterable[str], *, outsider: bool = False) -> Known | None:
        ids = [i for i in ids if i]
        for member in self.config.members:
            if any(same_id(channel, member.ids.get(channel, ""), i) for i in ids if member.ids.get(channel)):
                return Known(member.name, member.role)
        for person in await self.approved():
            if person["channel"] == channel and any(same_id(channel, person["id"], i) for i in ids):
                return Known(person["name"], person["role"])
        everyone = str((self.config.channels.get(channel) or {}).get("everyone") or "")
        return Known("", everyone) if everyone and not outsider else None

    async def approved(self) -> list[dict[str, Any]]:
        """Those who came in with a code. A role that was taken out of the settings no longer lets anybody in."""
        return self._able(await now(self.store.people()) or [])

    def _able(self, people: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        people = list(people)
        if any(p["role"] == "member" for p in people):
            self.config.roles.setdefault("member", Role("member"))
        return [p for p in people if p["role"] in self.config.roles]

    async def ids(self, channel: str) -> list[str]:
        """Everybody who may ask in one app."""
        return list(self._roles(channel, await self.approved()))

    def _roles(self, channel: str, approved: Iterable[dict[str, Any]]) -> dict[str, str]:
        """The role of everybody who is known on one app, by their id there. The settings file comes first, as in `find`."""
        found = {m.ids[channel]: m.role for m in self.config.members if m.ids.get(channel)}
        for person in approved:
            if person["channel"] == channel and person["role"] in self.config.roles and not any(same_id(channel, person["id"], i) for i in found):
                found[person["id"]] = person["role"]
        return found

    def owners(self, channel: str = "") -> list[tuple[str, str]]:
        """Where the people who may approve can be reached, on this app first."""
        found = [(c, i) for m in self.config.members if self.config.roles[m.role].manage
                 for c, i in m.ids.items() if c in self.config.channels]
        here = [f for f in found if f[0] == channel]
        return here or found[:1]

    async def ask(self, channel: str, id: str, name: str) -> tuple[Waiting | None, bool]:
        """A code for a stranger, and whether to answer them at all this time."""
        at = self.clock()
        told = self._told.get((channel, id), 0.0)
        waiting = await self.waiting()
        mine = next((w for w in waiting if w.channel == channel and w.id == id), None)
        if at - told < ASK_AGAIN and mine:
            return mine, False
        if mine is None:
            if sum(w.channel == channel for w in waiting) >= MOST_WAITING:
                return None, False
            mine = Waiting("".join(secrets.choice(LETTERS) for _ in range(8)), channel, id, name[:80] or "Someone", at + CODE_LIFE)
            await now(self.store.save_code(asdict(mine)))
        if len(self._told) > 5000:
            self._told.clear()
        self._told[channel, id] = at
        return mine, True

    async def waiting(self) -> list[Waiting]:
        out = []
        for row in await now(self.store.codes()) or []:
            if row["expires"] > self.clock():
                out.append(Waiting(**{k: row[k] for k in ("code", "channel", "id", "name", "expires")}))
            else:
                await now(self.store.drop_code(row["code"]))
        return out

    # Approving

    def choices(self) -> list[str]:
        """The roles an owner can pick for a newcomer."""
        return [r.name for r in self.config.roles.values() if not r.manage and "+" not in r.name] or ["member"]

    async def approve(self, code: str, role: str = "", by: str = "") -> Waiting:
        """Let the person with this code in. `by` is who approves, to limit wrong tries."""
        person = await self._use(code, by)
        choices = self.choices()
        role = role.strip().lower() if role.strip().lower() in {r.lower() for r in self.config.roles} | {"member"} else role.strip()
        role = next((r for r in self.config.roles if r.lower() == role.lower()), role)
        if not role and len(choices) > 1:
            raise ChannelError(f"Say which role {person.name} gets: approve {person.code} as {' or '.join(choices)}.")
        role = role or choices[0]
        if role == "member":
            self.config.roles.setdefault("member", Role("member"))
        if role not in self.config.roles:
            raise ChannelError(f"There is no role '{role}'. The roles are {', '.join(self.config.roles)}.")
        await now(self.store.save_person({"channel": person.channel, "id": person.id, "name": person.name, "role": role}))
        await now(self.store.drop_code(person.code))
        await now(self.store.log("approved", person=by, channel=person.channel, text=f"{person.name} ({person.id}) as {role}"))
        person.role = role
        return person

    async def refuse(self, code: str, by: str = "") -> Waiting:
        person = await self._use(code, by)
        await now(self.store.drop_code(person.code))
        await now(self.store.log("refused", person=by, channel=person.channel, text=f"{person.name} ({person.id})"))
        return person

    async def remove(self, name: str, by: str = "") -> int:
        """Take back what a code gave. People in the settings file are removed there."""
        gone = [p for p in await now(self.store.people()) or [] if p["name"].lower() == name.strip().lower() or p["id"] == name.strip()]
        for person in gone:
            await now(self.store.drop_person(person["channel"], person["id"]))
            await now(self.store.log("removed", person=by, channel=person["channel"], text=f"{person['name']} ({person['id']})"))
        return len(gone)

    async def _use(self, code: str, by: str) -> Waiting:
        at = self.clock()
        wrong = [t for t in self._wrong.get(by, []) if at - t < LOCKED]
        if len(wrong) >= TRIES:
            raise ChannelError("Too many wrong codes. Try again in 15 minutes.")
        code = re.sub(r"[^A-Z0-9]", "", code.upper())
        for person in await self.waiting():
            if hmac.compare_digest(person.code.encode(), code.encode()):
                self._wrong.pop(by, None)
                return person
        self._wrong[by] = [*wrong, at]
        raise ChannelError("That code isn't waiting. Codes work for one hour. Ask the person to write to Querion again.")

    # Groups

    @staticmethod
    def _group_roles(settings: dict[str, Any]) -> dict[str, list[str]]:
        groups = settings.get("groups") or {}
        if not isinstance(groups, dict):
            raise ChannelError("`groups` should name a role for each group, for example  C0123: sales")
        return {str(k): [str(r) for r in v] if isinstance(v, list) else [str(v)] for k, v in groups.items()}

    async def group_role(self, role: str, channel: str, chat: str, there: Collection[str] | None = None) -> str:
        """Everybody in a group reads the answer, so it shows only what all the people there may see.

        `there` has the ids of the known people who are in the group. None means that the app can't say, and then
        everybody who is known on this app counts. A role that the settings give to the group narrows it further.
        It never widens it: somebody with less may have been let in after that line was written.
        """
        known = self._roles(channel, await self.approved())
        return self._narrowest(role, channel, chat, [r for i, r in known.items() if there is None or i in there])

    def _narrowest(self, role: str, channel: str, chat: str, present: list[str]) -> str:
        settings = self.config.channels.get(channel) or {}
        groups = self._group_roles(settings)
        named = groups.get(chat) or groups.get("*") or [str(settings.get("everyone") or "")]
        result = self.config.roles[role]
        for name in dict.fromkeys([*named, *present]):
            if name:
                result = both(result, self.config.roles[name])
        return self._keep(result)

    def _keep(self, role: Role) -> str:
        if "+" in role.name:                          # a mixed role is made again each time, so that it follows the settings
            self.config.roles[role.name] = role
        return role.name


def sees_nothing(role: Role) -> bool:
    return role.sources == [NOTHING] or role.tables == [NOTHING]


def both(one: Role, other: Role) -> Role:
    """What two roles may both see."""
    if one.name == other.name:
        return one
    sources, tables = _overlap(one.sources, other.sources), _overlap(one.tables, other.tables)
    hide = list(dict.fromkeys([*one.hide, *other.hide]))
    for role in (one, other):
        if (set(sources), set(tables), set(hide)) == (set(role.sources), set(role.tables), set(role.hide)) \
                and role.manage <= (one.manage and other.manage):
            return role
    names = sorted({*one.name.split("+"), *other.name.split("+")})
    return Role("+".join(names), sources, tables, hide, one.manage and other.manage)


def _overlap(one: list[str], other: list[str]) -> list[str]:
    if not one or not other:
        return list(one or other)
    found = []
    for a in one:
        for b in other:
            if _inside(b, a):
                found.append(b)
            elif _inside(a, b):
                found.append(a)
    return list(dict.fromkeys(found)) or [NOTHING]


def _inside(narrow: str, wide: str) -> bool:
    """Whether all that one pattern matches is matched by the other too. When that isn't certain, no: `shop.order*` isn't inside `shop.order?`."""
    narrow, wide = narrow.lower(), wide.lower()
    if narrow == wide:
        return True
    if re.search(r"[*?\[]", narrow) and ("[" in narrow or re.search(r"[?\[]", wide)):
        return False
    return fnmatch.fnmatchcase(narrow, wide)
