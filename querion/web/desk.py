"""What the page shows besides answers: metrics, schedules, people who wait, and sources.

These live in other parts of Querion. When a part isn't running, its page says so
instead of showing an empty list that looks like the truth.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import hmac
import inspect
import json
import logging
import time
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from typing import TYPE_CHECKING, Any

from querion.guard.access import Access
from querion.mind.reads import sight
from querion.sources.base import SourceError
from querion.types import Person, Query, Table

if TYPE_CHECKING:
    from querion.web.hall import Hall

log = logging.getLogger("querion.web")


class Missing(RuntimeError):
    """This part of Querion isn't running."""


async def result(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


# Reading, under the rules of the person who looks

async def read(app: Any, query: Query, person: Person) -> Table:
    """Runs a saved query again as `person`. The library checks the query and what this role may see."""
    library = getattr(app, "library", None)
    if library is None:
        raise Missing("Querion isn't connected to its sources.")
    return await library.read(Access.of(person, app.config), query.source, query.text)


def takes_sql(app: Any, source: str) -> bool:
    """Only a query on one database can be run again. A result that was combined from others can't."""
    shelf = getattr(getattr(app, "library", None), "shelves", {}).get(source)
    return bool(shelf and shelf.source.dialect)


# Metrics and words

def meaning(app: Any) -> Any:
    found = getattr(getattr(app, "mind", None), "meaning", None) or getattr(app, "meaning", None)
    if found is None:
        raise Missing("Querion hasn't learned your metrics yet. Run: querion learn")
    return found


def items(value: Any) -> list[Any]:
    return list(value.values()) if isinstance(value, dict) else list(value or [])


def _may(app: Any, access: Access) -> Callable[[Any], Any]:
    """What this role may know of. A role without limits also sees a definition that doesn't work, since somebody has to repair it."""
    role = access.role
    return sight(app, access) if role.sources or role.tables or role.hide else lambda entry: entry


def metrics(app: Any, access: Access) -> dict[str, Any]:
    known, may = fresh(app), _may(app, access)
    out = {part: [_plain(m) for m in map(may, items(getattr(known, part, []))) if m is not None] for part in ("metrics", "terms", "approved")}
    for m in out["metrics"]:
        m["hash"] = content("metric", m)
    return out


def fresh(app: Any) -> Any:
    """What is known, with the changes that somebody made in the file by hand."""
    found = meaning(app)
    if hasattr(found, "refresh"):
        found.refresh()
    return found


def _plain(value: Any) -> dict[str, Any]:
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    return dict(value)


EDITABLE = {
    "about": str, "sql": str, "unit": str, "time_column": str, "good": str, "source": str, "dimensions": list, "synonyms": list, "confirmed": bool,
}


class Changed(RuntimeError):
    """It isn't what the person saw any more."""

    def __init__(self) -> None:
        super().__init__("This was changed after you opened it. Read it again before you confirm it.")


def content(kind: str, item: dict[str, Any]) -> str:
    """A mark for exactly this content. Whoever confirms something sends the mark of what they saw, so nothing else can be confirmed."""
    whole = {k: v for k, v in item.items() if k != "hash"}
    return hashlib.sha256(json.dumps([kind, whole], sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def change_metric(app: Any, name: str, changes: dict[str, Any], seen: str) -> dict[str, Any]:
    known = fresh(app)
    found = next((m for m in items(known.metrics) if m.name == name), None)
    if found is None:
        raise KeyError(name)
    for key, value in changes.items():
        kind = EDITABLE.get(key)
        if kind is None or not isinstance(value, kind) or (kind is list and not all(isinstance(v, str) for v in value)):
            raise ValueError(f"'{key}' can't be set to that.")
        if key == "good" and value not in ("up", "down", ""):
            raise ValueError("'good' is up, down or empty.")
    if not hmac.compare_digest(content("metric", _plain(found)), seen):
        raise Changed
    for key, value in changes.items():
        setattr(found, key, value)
    made = _plain(found)
    known.save()
    return {**made, "hash": content("metric", made)}


def remove_metric(app: Any, name: str) -> bool:
    known = fresh(app)
    before = items(known.metrics)
    after = [m for m in before if m.name != name]
    if len(after) == len(before):
        return False
    known.metrics = {k: m for k, m in known.metrics.items() if m.name != name} if isinstance(known.metrics, dict) else after
    known.save()
    return True


# What waits until somebody who manages Querion says that it is right: drafts of `querion learn`, and what people said in a chat

SECTIONS = {
    "metric": ("metrics", "name"), "term": ("terms", "word"), "approved": ("approved", "question"),
    "join": ("joins", "join"), "table": ("tables", "name"),
}


def drafts(app: Any, access: Access, by: str) -> list[dict[str, Any]]:
    """Each with all that would be stored, as it would be stored, and what it would replace."""
    known, may, out = fresh(app), _may(app, access), []
    for proposal in items(getattr(known, "proposed", [])):
        section, id_name = SECTIONS[proposal.kind]
        stored = copy.deepcopy(known).accept(proposal.id, by=by)                 # tried on a copy, so this is really what comes out
        name = str(getattr(stored, id_name))
        old = next((i for i in items(getattr(known, section)) if str(getattr(i, id_name)).lower() == name.lower()), None)
        if may(stored) != stored or (old is not None and may(old) != old):       # who can't see all of it can't say that it is right
            continue
        out.append(_draft(proposal.id, proposal.kind, name, stored, old, by=proposal.by, said=proposal.said, day=proposal.at))
    for kind, (section, id_name) in SECTIONS.items():
        for at, item in enumerate(items(getattr(known, section, []))):
            if getattr(item, "confirmed", True) is False and may(item) == item:
                out.append(_draft(f"{kind}.{at}", kind, str(getattr(item, id_name)), item, None))
    return out


def _draft(id: str, kind: str, name: str, item: Any, old: Any, **told: str) -> dict[str, Any]:
    stored = {k: v for k, v in _plain(item).items() if k != "confirmed"}
    before = {k: v for k, v in _plain(old).items() if k != "confirmed"} if old is not None else None
    return {
        "id": id, "kind": kind, "name": visible(name), "item": visible(stored), "old": visible(before) if before and before != stored else None,
        "hash": content(kind, stored), **{k: visible(v) for k, v in told.items()},
    }


def visible(value: Any, key: str = "") -> Any:
    """Text with its hidden signs written out. One of them can turn the order of the letters around, and then people confirm what they didn't read."""
    if isinstance(value, dict):
        return {k: visible(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [visible(v, key) for v in value]
    if not isinstance(value, str):
        return value
    fine = "\n\t" if key == "sql" else "\n\t\u200c\u200d"                       # Hindi needs the last two, and SQL doesn't
    return "".join(c if c in fine or unicodedata.category(c) not in ("Cc", "Cf", "Cn", "Co", "Cs") else f"[U+{ord(c):04X}]" for c in value)


def settle(app: Any, access: Access, id: str, seen: str, keep: bool, by: str) -> dict[str, Any]:
    """Puts a draft into use, or away. Nothing is awaited here, so what was compared is what is stored."""
    found = next((d for d in drafts(app, access, by) if d["id"] == id), None)
    if found is None:
        raise KeyError(id)
    if not hmac.compare_digest(found["hash"], seen):
        raise Changed
    known = meaning(app)
    section, _ = SECTIONS[found["kind"]]
    if any(p.id == id for p in items(getattr(known, "proposed", []))):
        known.accept(id, by=by) if keep else known.reject(id)
    else:
        at, held = int(id.rpartition(".")[2]), items(getattr(known, section))
        if keep:
            held[at].confirmed = True
        else:
            setattr(known, section, held[:at] + held[at + 1:])
    known.save()
    return found


# Sources

def _shelves(app: Any) -> dict[str, Any]:
    return getattr(getattr(app, "library", None), "shelves", None) or {}


async def sources(app: Any, checks: dict[str, dict[str, Any]], access: Access, manage: bool) -> list[dict[str, Any]]:
    """The sources of this role. What a server said about a fault can name hosts and tables, so that is for owners."""
    out = []
    for item in app.config.sources:
        shelf, check = _shelves(app).get(item.name), checks.get(item.name)
        if not access.source(item.name):
            continue
        fault, tables = shelf.fault if shelf else "", access.tables(item.name, shelf.tables) if shelf else []
        if not manage:
            fault = fault and "Querion can't reach it at the moment."
            check = check and {"ok": check["ok"], "at": check["at"]}
        out.append({
            "name": item.name, "kind": item.kind, "about": (item.settings.get("about") or "")[:400], "open": shelf is not None,
            "fault": fault, "tables": len(tables), "proven": _proven(shelf.source if shelf else None, item.kind), "check": check,
        })
    return out


def _proven(source: Any, kind: str) -> str:
    """How this kind of source was tested before release, as its own part states it."""
    import querion.sources as registry
    return str(getattr(source, "proof", "") or (getattr(registry, "PROOF", None) or {}).get(kind, ""))


async def check_source(app: Any, name: str) -> dict[str, Any]:
    shelf = _shelves(app).get(name)
    if shelf is None:
        raise Missing(f"{name} isn't open. Restart Querion to connect to it.")
    began = time.monotonic()
    try:
        found = await asyncio.wait_for(shelf.source.check(), 30)
        ok, detail, can_write = found.ok, found.detail, found.can_write
    except TimeoutError:
        ok, detail, can_write = False, "It didn't answer in 30 seconds.", None
    except SourceError as exc:              # written for people, and never with a credential
        ok, detail, can_write = False, str(exc)[:300], None
    except Exception as exc:
        log.warning("The check of %s failed: %s", name, type(exc).__name__)
        ok, detail, can_write = False, "The check failed. Run querion doctor on the server for the reason.", None
    return {"ok": ok, "detail": detail, "can_write": can_write, "seconds": round(time.monotonic() - began, 2), "at": time.time()}


# People who wait to be let in on a chat app

def _people(hall: Hall) -> Any:
    found = getattr(hall.gateway, "people", None)
    if found is None:
        raise Missing("No chat app is switched on. Add one with: querion setup --chat")
    return found


async def waiting(hall: Hall) -> dict[str, Any]:
    known = _people(hall)
    let_in = await result(hall.gateway.store.people()) or []
    return {
        "waiting": [{"id": w.code, "name": w.name, "channel": w.channel, "until": w.expires} for w in await known.waiting()],
        "roles": known.choices(),
        "people": [{k: p[k] for k in ("channel", "name", "role", "id")} for p in let_in],
    }


async def decide(hall: Hall, code: str, allow: bool, role: str, by: str) -> dict[str, Any]:
    known = _people(hall)
    person = await (known.approve(code, role, by) if allow else known.refuse(code, by))
    return {"name": person.name, "channel": person.channel, "in": allow}


def choices(hall: Hall) -> list[str]:
    """The roles an owner can give, the same ones as in the chat apps."""
    return [r.name for r in hall.config.roles.values() if not r.manage and "+" not in r.name] or ["member"]


# Reports that go out by themselves

def _scheduler(hall: Hall) -> Any:
    return getattr(hall.gateway, "scheduler", None)


async def schedules(hall: Hall, who: Any) -> dict[str, Any]:
    """The reports in the settings file, and those that people asked for in a chat. Without the right to manage,
    a person sees their own, and those that show what their own role may see."""
    fixed = [{
        "id": "", "what": str(s.get("name") or s.get("ask") or s.get("question") or "Report"), "when": str(s.get("when") or s.get("cron") or ""),
        "to": str(s.get("to") or ""), "on": s.get("on") is not False, "fixed": True,
    } for s in hall.config.schedules if who.manage or (s.get("role") or "owner") == who.person.role]
    running = _scheduler(hall)
    others = await result(running.shown(who.person, who.manage)) if hasattr(running, "shown") else []
    return {"schedules": [*others, *fixed], "running": running is not None}


async def change_schedule(hall: Hall, who: Any, id: str, on: bool | None) -> dict[str, Any]:
    """Turns a report on or off, or deletes it when `on` is None."""
    running = _scheduler(hall)
    if not hasattr(running, "change"):
        raise Missing("Schedules are not running. Start everything with: querion gateway")
    if not await result(running.change(id, on, who.person, who.manage)):
        raise KeyError(id)
    return {"id": id, "on": on, "removed": on is None}
