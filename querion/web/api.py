"""The addresses that the page and programs call. Everything here needs a known person: see `gate.py`."""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import secrets
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from querion import __version__
from querion.guard.access import Access
from querion.guard.sql import Refused
from querion.mind.reads import runs
from querion.sources.base import SourceError
from querion.types import File, Query, Question, new_id
from querion.web import desk, lock, makers, shapes, tiles, uploads
from querion.web.gate import Visitor, visitor
from querion.web.hall import AT_ONCE, OWNER, Hall, safe_name
from querion.web.runs import because

log = logging.getLogger("querion.web")

LONGEST_QUESTION = 8000
Handler = Callable[[Request, Hall, Visitor], Awaitable[Response | dict[str, Any] | list[Any]]]


def fail(status: int, words: str) -> HTTPException:
    return HTTPException(status, words)


def endpoint(handler: Handler, *, manage: bool = False, page: bool = False) -> Callable[[Request], Awaitable[Response]]:
    """manage: only for people whose role may manage. page: only from the page, never with a key."""

    @functools.wraps(handler)
    async def run(request: Request) -> Response:
        who, hall = visitor(request), request.app.state.hall
        if manage and not who.manage:
            raise fail(403, "Only an owner can do this." if who.session else "A key can't do this. Use the page.")
        if page and not who.session:
            raise fail(403, "A key can't do this. Use the page.")
        try:
            made = await handler(request, hall, who)
        except desk.Missing as exc:
            raise fail(503, str(exc)) from exc
        return made if isinstance(made, Response) else JSONResponse(made)

    run.manage, run.page = manage, page        # type: ignore[attr-defined]  # the tests read these
    return run


async def body(request: Request, **kinds: type) -> dict[str, Any]:
    """The JSON of a request, with only the fields and types it may have."""
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise fail(415, "Send JSON.")
    try:
        given = json.loads(await request.body() or b"{}")
    except ValueError as exc:
        raise fail(400, "That isn't valid JSON.") from exc
    if not isinstance(given, dict):
        raise fail(400, "Send a JSON object.")
    for key, value in given.items():
        if key not in kinds:
            raise fail(400, f"'{key[:40]}' isn't something that can be set here.")
        if not isinstance(value, kinds[key]) or (kinds[key] is int and isinstance(value, bool)):
            raise fail(400, f"'{key}' has the wrong type.")
    return given


# Who is here

async def me(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    config = hall.config
    return {
        "person": {"id": who.person.id, "name": who.person.name, "role": who.person.role}, "manage": who.manage, "csrf": who.csrf,
        "company": config.company, "currency": config.currency, "timezone": config.timezone, "version": __version__,
        "numbers": "indian" if config.outputs.get("numbers") == "indian" else "western", "here_only": hall.door.here_only,
        "left": await hall.left(who.person),
        "makes": [*(k for k in makers.KINDS if k != "dashboard" and makers.can(k)), "dashboard"],
        "roles": [*desk.choices(hall), OWNER] if who.manage else [], "week_starts": config.week_starts,
        "sources": [s.name for s in config.sources if Access.of(who.person, config).source(s.name)],
        "starters": [str(s)[:200] for s in config.web.get("starters") or []][:6],
        "uploads": {"kinds": list(uploads.KINDS), "size": uploads.LIMIT, "count": uploads.AT_ONCE},
    }


# Asking

async def ask(request: Request, hall: Hall, who: Visitor) -> Response | dict[str, Any]:
    """Starts an answer. The page follows it by its id; a program may wait for it or have it streamed."""
    given = await body(request, question=str, thread=str, files=list, wait=bool)
    text, person = given.get("question", "").strip(), who.person
    if not text:
        raise fail(400, "Write a question first.")
    if len(text) > LONGEST_QUESTION:
        raise fail(413, f"That question is too long. Use at most {LONGEST_QUESTION:,} characters.")
    limit = hall.config.limits.per_day
    most = limit - await hall.elsewhere(person) if limit else None
    if hall.runs.of_person(person.id) >= AT_ONCE:
        raise fail(429, f"Querion is already working on {AT_ONCE} of your questions. Wait for one of them, or stop it.")
    files, records = [], []
    for id in given.get("files", []):
        kept = hall.keep.file(person.id, id) if isinstance(id, str) else None
        if not kept or not kept["sent"] or not Path(kept["path"]).is_file():      # noqa: ASYNC240
            raise fail(400, "One of the files is no longer here. Add it again.")
        files.append(File(kept["name"], Path(kept["path"]), kept["media_type"]))
        records.append({"id": kept["id"], "name": kept["name"], "size": kept["size"]})
    if len(files) > uploads.AT_ONCE:
        raise fail(400, f"Add at most {uploads.AT_ONCE} files to one question.")
    thread = given.get("thread", "")
    if thread:
        if not hall.keep.thread(person.id, thread):
            raise fail(404, "That conversation is no longer here.")
        if hall.runs.of_thread(thread):
            raise fail(409, "Querion is still on your last question here. Wait for it, or stop it.")
    if not hall.keep.count_question(person.id, hall.today(), most):         # the last check, so a question that isn't taken doesn't count
        raise fail(429, f"You have used your {limit} questions for today. They start again at midnight, {hall.config.timezone} time.")
    if not thread:
        thread = hall.keep.start_thread(person.id, " ".join(text.split()))
    question = Question(text, person, thread=thread, channel="web", files=files, language=hall.config.language, id=new_id("q_") + new_id())
    hall.keep.start_answer(question.id, thread, person.id, text, records)
    for record in records:
        hall.keep.attach(person.id, record["id"], thread)
    run = hall.runs.start(question)
    if "text/event-stream" in request.headers.get("accept", ""):
        return _stream(run.follow())
    if given.get("wait"):
        async for _ in run.follow():
            pass
        return hall.keep.answer(person.id, run.id) or {}
    return {"id": run.id, "thread": thread}


def _stream(pieces: Any) -> StreamingResponse:
    return StreamingResponse(pieces, media_type="text/event-stream", headers={"cache-control": "no-store", "x-accel-buffering": "no"})


async def follow(request: Request, hall: Hall, who: Visitor) -> Response:
    """The events of one answer, from where the page left off."""
    id = request.path_params["id"]
    run = hall.runs.get(id, who.person.id)
    if run:
        last = request.headers.get("last-event-id") or request.query_params.get("after") or "0"
        return _stream(run.follow(int(last) if last.isdigit() else 0))
    kept = hall.keep.answer(who.person.id, id)
    if not kept:
        raise fail(404, "That answer is no longer here.")

    async def once() -> Any:
        yield f"data: {json.dumps({'kind': 'answer', 'data': kept}, ensure_ascii=False)}\n\n"
    return _stream(once())


async def one_answer(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    return _kept(request, hall, who)


def _kept(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    kept = hall.keep.answer(who.person.id, request.path_params["id"])
    if not kept:
        raise fail(404, "That answer is no longer here.")
    return kept


async def stop(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    run = hall.runs.get(request.path_params["id"], who.person.id)
    if run and not run.over:
        await hall.runs.stop(run)
        return {"stopped": True}
    return {"stopped": False}


async def one_table(request: Request, hall: Hall, who: Visitor) -> Response:
    kept, wanted = _kept(request, hall, who), request.path_params["table"]
    found = next((t for i, t in enumerate(kept.get("tables") or []) if wanted in (t.get("id"), str(i))), None)
    if not found:
        raise fail(404, "That table is no longer here.")
    return Response(shapes.csv_text(found), media_type="text/csv; charset=utf-8",
                    headers={"content-disposition": _attachment(safe_name(f"{found.get('title') or kept['question'][:60] or 'table'}.csv"))})


async def make(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    """Builds a file from an answer that is already here, so it needs no new question."""
    given = await body(request, kind=str)
    kind, kept = given.get("kind", ""), _kept(request, hall, who)
    if kept["status"] == "working":
        raise fail(409, "Wait until the answer is done.")
    if kind == "dashboard":
        found = tiles.from_answer(kept, lambda source: desk.takes_sql(hall.app, source))
        if not found:
            raise fail(400, "A dashboard needs a result that comes from one database. This one was combined from several, or came from a file.")
        id = hall.keep.add_dashboard(who.person.id, kept["question"], found)
        return {"dashboard": id, "url": f"/d/{id}"}
    if kind not in makers.KINDS:
        raise fail(400, "Querion can make slides, excel, powerbi or a dashboard.")
    if not (kept.get("charts") or kept.get("tables") or kept.get("text")):
        raise fail(400, "This answer has nothing to put in a file.")
    words, report = makers.KINDS[kind].words, shapes.report(kept, hall.config.company)
    try:
        async with hall.building:
            with tempfile.TemporaryDirectory(dir=hall.keep.made, prefix="new_") as folder:
                made = await makers.build(kind, report, Path(folder), **makers.options(kind, hall.app, who.person))
                record = await asyncio.to_thread(hall.offer, who.person.id, kept["thread"], made)
    except desk.Missing:
        raise
    except Exception as exc:
        log.error("Could not make %s: %s", words, because(exc))
        raise fail(500, f"Querion couldn't make {words} from this answer. The owner can find the reason in the log.") from exc
    kept_files = [*(kept.get("files") or []), record]
    fields = {k: v for k, v in kept.items() if k not in ("id", "thread", "question", "sent", "status", "at")}
    hall.keep.finish_answer(kept["id"], kept["status"], {**fields, "files": kept_files})
    return {"file": record}


async def approve(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    """An owner says that an answer is right. The same question then starts from this query."""
    kept = _kept(request, hall, who)
    known, queries = desk.fresh(hall.app), kept.get("queries") or []
    if len(queries) != 1:
        raise fail(400, "Only an answer that came from one query can be approved. Ask for one number at a time.")
    made = known.approve(kept["question"], queries[0]["source"], queries[0]["text"], chart=(kept.get("charts") or [""])[0], by=who.person.name)
    known.save()
    await _note(hall, who, "confirmed", f"answer {kept['question']}: {made.sql}")
    return {"approved": True}


# Conversations

async def threads(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    working = {r.thread for r in hall.runs.runs.values() if r.person == who.person.id and not r.over}
    found = hall.keep.threads(who.person.id, request.query_params.get("q", "")[:200].strip())
    return {"threads": [{**t, "working": t["id"] in working} for t in found]}


async def one_thread(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    id, person = request.path_params["id"], who.person.id
    found = hall.keep.thread(person, id)
    if not found:
        raise fail(404, "That conversation is no longer here.")
    if request.method == "PATCH":
        title = (await body(request, title=str)).get("title", "").strip()
        if not title:
            raise fail(400, "Give the conversation a name.")
        hall.keep.rename_thread(person, id, title)
        return {**found, "title": title[:200]}
    if request.method == "DELETE":
        run = hall.runs.of_thread(id)
        if run:
            await hall.runs.stop(run)
        hall.keep.remove_thread(person, id)
        await desk.result(hall.app.forget(id))
        return {"removed": True}
    return {**found, "answers": hall.keep.answers(person, id)}


# Files

async def add_file(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    person = who.person.id
    others = hall.incoming[person]
    if others >= uploads.AT_ONCE:
        raise fail(429, f"Send at most {uploads.AT_ONCE} files at the same time.")
    room = uploads.EACH_PERSON - hall.keep.sent_bytes(person) - others * uploads.LIMIT        # what is still on its way counts in full
    hall.incoming[person] += 1
    try:
        name, path, media_type = await uploads.take(
            hall.keep.uploads / new_id(), request.query_params.get("name", ""), request.stream(), room)
    except uploads.UploadError as exc:
        raise fail(exc.status, str(exc)) from exc
    else:
        return hall.keep.add_file(person, name, path, media_type, sent=True)
    finally:
        hall.incoming[person] -= 1


async def get_file(request: Request, hall: Hall, who: Visitor) -> Response:
    kept = hall.keep.file(who.person.id, request.path_params["id"])
    if not kept or not Path(kept["path"]).is_file():       # noqa: ASYNC240
        raise fail(404, "That file is no longer here.")
    return FileResponse(kept["path"], media_type=kept["media_type"], headers={"content-disposition": _attachment(kept["name"])})


def _attachment(name: str) -> str:
    plain = name.encode("ascii", "ignore").decode().replace('"', "").replace("\\", "") or "file"
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


# Dashboards

async def dashboards(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    return {"dashboards": [{**{k: v for k, v in d.items() if k != "tiles"}, "tiles": len(d["tiles"]), "by": _name(hall, d["by"])}
                           for d in hall.keep.dashboards(who.person.id)]}


def _name(hall: Hall, id: str) -> str:
    person = hall.person(id)
    return person.name if person else "Someone who left"


def _dashboard(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    found = hall.keep.dashboard(who.person.id, request.path_params["id"])
    if not found:
        raise fail(404, "There is no dashboard here that you can open.")
    return found


async def one_dashboard(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    """The frame of a dashboard. Queries stay out: a viewer gets one with its rows, if their role allows it."""
    found = _dashboard(request, hall, who)
    if request.method == "GET":
        access = Access.of(who.person, hall.config)
        shown = [{"title": _title(hall, access, found, t), "chart": bool(t["chart"])} for t in found["tiles"]]
        return {**found, "by": _name(hall, found["by"]), "tiles": shown}
    if not found["mine"]:
        raise fail(403, "Only the person who made this dashboard can change it.")
    if request.method == "DELETE":
        hall.keep.remove_dashboard(who.person.id, found["id"])
        return {"removed": True}
    given = await body(request, title=str, shared=bool, tiles=list)
    kept, order = found["tiles"], given.get("tiles")
    if order is not None:                   # the page sends the places of the tiles it wants to keep, in order
        if not order or not all(isinstance(i, int) and 0 <= i < len(kept) for i in order) or len(set(order)) != len(order):
            raise fail(400, "Those tiles aren't on this dashboard.")
        kept = [kept[i] for i in order]
    title = given.get("title", found["title"]).strip() or found["title"]
    hall.keep.change_dashboard(who.person.id, found["id"], title, given.get("shared", found["shared"]), kept)
    return {"title": title, "shared": given.get("shared", found["shared"]), "tiles": len(kept)}


def _title(hall: Hall, access: Access, found: dict[str, Any], tile: dict[str, Any]) -> str:
    """What a tile is called, for those who may see what is in it. "Salary of each manager" already tells something."""
    return tile["title"] if found["mine"] or runs(hall.app, access, tile["source"], tile["query"]) else "Not for your role"


async def one_tile(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    """Runs one saved query again, as the person who looks and never as the person who saved it."""
    found, at = _dashboard(request, hall, who), request.path_params["tile"]
    if at >= len(found["tiles"]):
        raise fail(404, "That tile is no longer on this dashboard.")
    tile = found["tiles"][at]
    try:
        table = await desk.read(hall.app, Query(tile["source"], tile["query"]), who.person)
    except Refused as exc:                  # the reason names tables, so only the person who saved the query gets it
        log.info("A tile of %s was refused for %s", found["id"], who.person.id)
        error = str(exc)[:300] if found["mine"] else "Your role can't see this data. Ask an owner for access."
        return {"title": tile["title"] if found["mine"] else "Not for your role", "error": error}
    except SourceError as exc:              # a database names columns in its errors
        title = _title(hall, Access.of(who.person, hall.config), found, tile)
        return {"title": title, "error": str(exc)[:300] if found["mine"] else "This can't be read at the moment."}
    chart = tiles.draw(tile["chart"], tile["how"], table) if tile["chart"] and tile["how"] else None
    return {"title": tile["title"], "table": shapes.table(table), "chart": shapes.chart(chart) if chart else None, "at": time.time()}


# Metrics

async def metrics(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    access = Access.of(who.person, hall.config)
    found = desk.metrics(hall.app, access)
    if who.manage:
        return {**found, "drafts": desk.drafts(hall.app, access, who.person.name)}
    # A query names tables and columns, so people who don't manage get the meaning without it.
    return {**found, "metrics": [{k: v for k, v in m.items() if k not in ("sql", "hash")} for m in found["metrics"]], "approved": [], "drafts": []}


async def one_metric(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    name = request.path_params["name"]
    if request.method == "DELETE":
        if not desk.remove_metric(hall.app, name):
            raise fail(404, "There is no metric with that name.")
        await _note(hall, who, "removed", f"metric {name}")
        return {"removed": True}
    given = await body(request, hash=str, **desk.EDITABLE)
    try:
        made = desk.change_metric(hall.app, name, given, given.pop("hash", ""))
    except KeyError as exc:
        raise fail(404, "There is no metric with that name.") from exc
    except desk.Changed as exc:
        raise fail(409, str(exc)) from exc
    except ValueError as exc:
        raise fail(400, str(exc)) from exc
    await _note(hall, who, "confirmed" if made["confirmed"] else "changed", f"metric {name}: {made['sql']}")
    return made


async def draft(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    """An owner read this exact text, and says that it is right or that it isn't."""
    given = await body(request, hash=str, keep=bool)
    if "keep" not in given:
        raise fail(400, "Say whether to keep it.")
    access, id = Access.of(who.person, hall.config), request.path_params["id"]
    try:
        found = desk.settle(hall.app, access, id, given.get("hash", ""), given["keep"], who.person.name)
    except KeyError as exc:
        raise fail(404, "That draft is no longer waiting.") from exc
    except desk.Changed as exc:
        raise fail(409, str(exc)) from exc
    except ValueError as exc:               # the file was broken by hand meanwhile
        raise fail(400, str(exc)) from exc
    words = found["item"].get("sql") or found["item"].get("means") or ""
    await _note(hall, who, "confirmed" if given["keep"] else "refused", f"{found['kind']} {found['name']}: {words}")
    return {"kept": given["keep"]}


async def _note(hall: Hall, who: Visitor, what: str, text: str) -> None:
    """A line in Querion's log, so that a wrong definition can be traced to the moment it came in."""
    store = getattr(hall.app, "store", None)
    if store:
        await store.log(what, person=who.person, text=text)


# Schedules, people who wait, sources

async def schedules(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    return await desk.schedules(hall, who)


async def one_schedule(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    on = None if request.method == "DELETE" else bool((await body(request, on=bool)).get("on"))
    try:
        return await desk.change_schedule(hall, who, request.path_params["id"], on)
    except KeyError as exc:
        raise fail(404, "There is no schedule here that you can change.") from exc


async def waiting(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    return await desk.waiting(hall) if getattr(hall.gateway, "people", None) else {"off": True}


async def decide(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    given = await body(request, allow=bool, role=str)
    try:
        return await desk.decide(hall, request.path_params["id"], bool(given.get("allow")), given.get("role", ""), f"web:{who.person.id}")
    except desk.Missing:
        raise
    except RuntimeError as exc:             # the gateway says in plain words why a code doesn't work
        raise fail(400, str(exc)) from exc


async def sources(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    return {"sources": await desk.sources(hall.app, request.app.state.checks, Access.of(who.person, hall.config), who.manage)}


async def check_source(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    name = request.path_params["name"]
    if name not in {s.name for s in hall.config.sources}:
        raise fail(404, "There is no source with that name.")
    request.app.state.checks[name] = found = await desk.check_source(hall.app, name)
    return found


# People, passwords and keys

async def people(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    owner = hall.person(OWNER)
    first = {"id": OWNER, "name": owner.name if owner else "Owner", "role": hall.owner_role, "joined": True, "you": who.person.id == OWNER}
    return {"people": [first, *({**p, "joined": bool(p["joined"]), "you": p["id"] == who.person.id} for p in hall.keep.people())]}


async def invite(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    """Makes a link that lets one person choose a password. It works once, for seven days."""
    if hall.door.here_only:
        raise fail(409, "Querion is only open on this computer. To let others in, run querion setup --page on it.")
    given = await body(request, id=str, name=str, role=str)
    id, name, role = given.get("id", "").strip().lower(), given.get("name", "").strip()[:100], given.get("role", "")
    if not id or len(id) > 100 or any(c.isspace() for c in id) or id == OWNER:
        raise fail(400, "Give the person a sign-in name without spaces, for example their email address.")
    if role not in [*desk.choices(hall), hall.owner_role]:
        raise fail(400, "Choose one of the roles in the settings file.")
    unique = secrets.token_urlsafe(18)
    ticket = lock.seal(hall.secret, "join", f"{int(time.time()) + lock.INVITE_SECONDS}.{unique}")
    hall.keep.invite(id, name or id, role, unique)
    base = hall.door.address or f"{request.url.scheme}://{request.headers.get('host', '')}"
    return {"id": id, "link": f"{base}/join?key={ticket}"}


async def remove_person(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    id = request.path_params["id"]
    if id in (OWNER, who.person.id):
        raise fail(400, "You can't remove the owner or yourself.")
    if not hall.keep.remove_person(id):
        raise fail(404, "There is no such person.")
    return {"removed": True}


async def password(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    """Changes your own password, and signs out your other devices."""
    given, person = await body(request, old=str, new=str), who.person.id
    if person == OWNER:
        raise fail(409, "The owner's password is set on the computer that runs Querion: querion setup --password")
    if reason := lock.weak(given.get("new", "")):
        raise fail(400, reason)
    kept, tries = hall.keep.person(person), f"name:{person}"
    if wait := hall.tries.begin(tries):
        raise fail(429, f"Too many wrong tries. Try again in {wait} seconds.")
    try:
        if not kept or not await hall.hashing.check(given.get("old", ""), kept["password"]):
            raise fail(403, "That isn't your present password.")
        hall.tries.passed(tries)
        hall.keep.run("UPDATE people SET password = ? WHERE id = ?", await hall.hashing.make(given["new"]), person)
    except lock.Busy as exc:
        raise fail(503, str(exc)) from exc
    hall.keep.end_sessions(person, but=who.session)
    return {"changed": True}


async def keys(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    return {"keys": hall.keep.keys(who.person.id)}


async def add_key(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    name = (await body(request, name=str)).get("name", "").strip()[:60]
    if not name:
        raise fail(400, "Give the key a name, so that you know later what uses it.")
    if len(hall.keep.keys(who.person.id)) >= 20:
        raise fail(400, "You have 20 keys. Remove one first.")
    key, hash = lock.new_key()
    id = hall.keep.add_key(who.person.id, name, hash, key[-4:])
    return {"id": id, "key": key}


async def remove_key(request: Request, hall: Hall, who: Visitor) -> dict[str, Any]:
    if not hall.keep.run("DELETE FROM keys WHERE id = ? AND person = ?", request.path_params["id"], who.person.id):
        raise fail(404, "There is no such key.")
    return {"removed": True}


def routes() -> list[Route]:
    def r(path: str, method: str | list[str], handler: Handler, **kinds: bool) -> Route:
        return Route(path, endpoint(handler, **kinds), methods=[method] if isinstance(method, str) else method)
    owner = {"manage": True, "page": True}
    return [
        r("/api/me", "GET", me),
        r("/api/ask", "POST", ask),
        r("/api/answers/{id}", "GET", one_answer),
        r("/api/answers/{id}/events", "GET", follow),
        r("/api/answers/{id}/stop", "POST", stop),
        r("/api/answers/{id}/make", "POST", make),
        r("/api/answers/{id}/approve", "POST", approve, **owner),
        r("/api/answers/{id}/tables/{table}.csv", "GET", one_table),
        r("/api/threads", "GET", threads),
        r("/api/threads/{id}", ["GET", "PATCH", "DELETE"], one_thread),
        r("/api/files", "POST", add_file),
        r("/files/{id}", "GET", get_file),
        r("/api/dashboards", "GET", dashboards),
        r("/api/dashboards/{id}", ["GET", "PATCH", "DELETE"], one_dashboard),
        r("/api/dashboards/{id}/tiles/{tile:int}", "GET", one_tile),
        r("/api/metrics", "GET", metrics),
        r("/api/metrics/{name}", ["PATCH", "DELETE"], one_metric, **owner),
        r("/api/drafts/{id}", "POST", draft, **owner),
        r("/api/schedules", "GET", schedules),
        r("/api/schedules/{id}", ["PATCH", "DELETE"], one_schedule, page=True),
        r("/api/waiting", "GET", waiting, **owner),
        r("/api/waiting/{id}", "POST", decide, **owner),
        r("/api/sources", "GET", sources),
        r("/api/sources/{name}/check", "POST", check_source, **owner),
        r("/api/people", "GET", people, **owner),
        r("/api/people", "POST", invite, **owner),
        r("/api/people/{id}", "DELETE", remove_person, **owner),
        r("/api/password", "POST", password, page=True),
        r("/api/keys", "GET", keys, page=True),
        r("/api/keys", "POST", add_key, page=True),
        r("/api/keys/{id}", "DELETE", remove_key, page=True),
    ]
