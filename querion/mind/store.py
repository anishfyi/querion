"""What Querion remembers: one SQLite file in its own folder, readable by this user alone.

Conversations, facts it was told, who asked what and which queries ran, people who were let
in, dashboards and schedule runs. Results of queries are never kept here. Every call is
async and runs in a thread of its own, so a slow disk doesn't hold up an answer. Writes go
through one connection in the order they came.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import re
import sqlite3
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar
from zoneinfo import ZoneInfo

from querion.mind.private import redact
from querion.types import Answer, Chart, Person, Query, Question, Report, Section, Series, Table, new_id

if TYPE_CHECKING:
    from querion.config import Config

T = TypeVar("T")
FILE = "memory.db"
KEEP_DAYS = 180          # conversations
KEEP_LOG_DAYS = 400      # who asked what, a little over a year
MOST_FACT = 2_000        # characters

# Each step is applied once, in order. Never change one that was released: add another.
_STEPS = [
    """
    CREATE TABLE turns (
        id INTEGER PRIMARY KEY, thread TEXT NOT NULL, at REAL NOT NULL, person TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT '',
        question TEXT NOT NULL, answer TEXT NOT NULL, data TEXT NOT NULL DEFAULT '{}');
    CREATE INDEX turns_thread ON turns (thread, id);
    CREATE INDEX turns_at ON turns (at);
    CREATE TABLE facts (
        id INTEGER PRIMARY KEY, text TEXT NOT NULL, about TEXT NOT NULL DEFAULT '', by TEXT NOT NULL DEFAULT '', at REAL NOT NULL);
    CREATE UNIQUE INDEX facts_text ON facts (about, text);
    CREATE VIRTUAL TABLE facts_words USING fts5 (
        text, content='facts', content_rowid='id', tokenize="porter unicode61 remove_diacritics 2 categories 'L* N* Co Mn Mc'");
    INSERT INTO facts_words (facts_words, rank) VALUES ('secure-delete', 1);
    CREATE TRIGGER facts_in AFTER INSERT ON facts BEGIN INSERT INTO facts_words (rowid, text) VALUES (new.id, new.text); END;
    CREATE TRIGGER facts_out AFTER DELETE ON facts BEGIN
        INSERT INTO facts_words (facts_words, rowid, text) VALUES ('delete', old.id, old.text); END;
    CREATE TRIGGER facts_new AFTER UPDATE OF text ON facts BEGIN
        INSERT INTO facts_words (facts_words, rowid, text) VALUES ('delete', old.id, old.text);
        INSERT INTO facts_words (rowid, text) VALUES (new.id, new.text); END;
    CREATE TABLE log (
        id INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, channel TEXT NOT NULL DEFAULT '', person TEXT NOT NULL DEFAULT '',
        name TEXT NOT NULL DEFAULT '', thread TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT '',
        seconds REAL NOT NULL DEFAULT 0, dollars REAL NOT NULL DEFAULT 0, data TEXT NOT NULL DEFAULT '{}');
    CREATE INDEX log_at ON log (at);
    CREATE INDEX log_person ON log (person, at);
    CREATE TABLE queries (
        id INTEGER PRIMARY KEY, log INTEGER NOT NULL REFERENCES log (id) ON DELETE CASCADE, source TEXT NOT NULL, text TEXT NOT NULL,
        rows INTEGER NOT NULL, seconds REAL NOT NULL);
    CREATE INDEX queries_log ON queries (log);
    CREATE TABLE counts (day TEXT NOT NULL, person TEXT NOT NULL, questions INTEGER NOT NULL, PRIMARY KEY (day, person)) WITHOUT ROWID;
    CREATE TABLE codes (
        code TEXT PRIMARY KEY, channel TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, expires REAL NOT NULL) WITHOUT ROWID;
    CREATE TABLE people (
        channel TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (channel, id)) WITHOUT ROWID;
    CREATE TABLE dashboards (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, by TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT '', body TEXT NOT NULL, at REAL NOT NULL);
    CREATE TABLE schedules (id TEXT PRIMARY KEY, body TEXT NOT NULL, at REAL NOT NULL);
    CREATE TABLE runs (
        schedule TEXT NOT NULL, due REAL NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', at REAL NOT NULL,
        PRIMARY KEY (schedule, due)) WITHOUT ROWID;
    CREATE TABLE notes (key TEXT PRIMARY KEY, value TEXT NOT NULL, at REAL NOT NULL) WITHOUT ROWID;
    """,
]

# Words that carry no meaning when looking for a fact.
_PLAIN = frozenset("""a an and are as at be by did do does for from had has have how i in is it its me my of on or our so that the their them then
    there these they this to us was we were what when where which who why will with you your please tell show give kya hai ka ke ki ko se me mein
    aur""".split())


class StoreError(RuntimeError):
    """The memory can't be used. The message says what to do."""


@dataclass
class Turn:
    question: str
    answer: str
    person: str = ""
    role: str = ""
    at: float = 0.0
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Fact:
    id: int
    text: str
    about: str = ""             # "" for everyone, or the person it belongs to
    by: str = ""
    at: float = 0.0


@dataclass
class Entry:
    """One line of the log."""

    id: int
    at: float
    kind: str
    channel: str = ""
    person: str = ""
    name: str = ""
    thread: str = ""
    text: str = ""
    status: str = ""
    seconds: float = 0.0
    dollars: float = 0.0
    data: dict[str, Any] = field(default_factory=dict)
    queries: list[Query] = field(default_factory=list)


@dataclass
class Dashboard:
    """A report without its data: what to run and how to draw it."""

    id: str
    title: str
    by: str = ""
    role: str = ""
    at: float = 0.0
    subtitle: str = ""
    company: str = ""
    queries: list[Query] = field(default_factory=list)
    sections: list[dict[str, Any]] = field(default_factory=list)

    def report(self, tables: dict[str, Table], as_of: dt.datetime | None = None) -> Report:
        """Fill it again. `tables` holds the new result of each query under the name in `Query.table`."""
        sections = []
        for s in self.sections:
            table = tables.get(s.get("table") or "")
            chart = _drawn(s["chart"], tables) if s.get("chart") else None
            sections.append(Section(s["heading"], "", chart, table if s.get("shows_table") else None))
        return Report(self.title, sections, self.subtitle, self.company, as_of, list(self.queries))


def key(person: Any) -> str:
    """One name for a person across the store: "slack:U123"."""
    if isinstance(person, Person):
        return f"{person.channel}:{person.id}"
    if isinstance(person, dict):
        return f"{person.get('channel', '')}:{person.get('id', '')}"
    return str(person or "")


class Store:
    def __init__(
        self, home: str | Path, *, timezone: str = "UTC", keep_days: int = KEEP_DAYS, keep_log_days: int = KEEP_LOG_DAYS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """keep_days, keep_log_days    0 keeps for ever"""
        self.home = Path(home)
        self.path = self.home / FILE
        self.zone = ZoneInfo(timezone)
        self.keep_days, self.keep_log_days, self.clock = keep_days, keep_log_days, clock
        self._writes = ThreadPoolExecutor(1, thread_name_prefix="querion-memory")
        self._reads = ThreadPoolExecutor(1, thread_name_prefix="querion-recall")
        self._write: sqlite3.Connection | None = None
        self._read: sqlite3.Connection | None = None
        self._opening = asyncio.Lock()

    @classmethod
    def from_config(cls, config: Config) -> Store:
        settings = dict(getattr(config, "memory", None) or {})
        return cls(config.home, timezone=config.timezone, keep_days=int(settings.get("keep_days", KEEP_DAYS)),
                   keep_log_days=int(settings.get("keep_log_days", KEEP_LOG_DAYS)))

    # Opening ------------------------------------------------------------------------------------

    async def open(self) -> Store:
        async with self._opening:
            if self._write is None:
                loop = asyncio.get_running_loop()
                self._write = await loop.run_in_executor(self._writes, self._connect)
                self._read = await loop.run_in_executor(self._reads, self._connect_to_read)
        await self.tidy()
        return self

    async def close(self) -> None:
        async with self._opening:
            loop = asyncio.get_running_loop()
            for name, pool in (("_read", self._reads), ("_write", self._writes)):
                connection = getattr(self, name)
                if connection is not None:
                    setattr(self, name, None)
                    await loop.run_in_executor(pool, connection.close)

    def _connect(self) -> sqlite3.Connection:
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Made with its final rights from the start. SQLite gives the files beside it the same ones.
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        self.path.chmod(0o600)
        connection = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA secure_delete = ON")          # what is forgotten is overwritten on the disk
            self._migrate(connection)
        except sqlite3.DatabaseError as exc:
            connection.close()
            raise StoreError(f"Querion can't read its memory at {self.path} ({exc}). Move that file away to start afresh.") from exc
        except StoreError:
            connection.close()
            raise
        return connection

    def _connect_to_read(self) -> sqlite3.Connection:
        connection = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None, check_same_thread=False, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _migrate(self, connection: sqlite3.Connection) -> None:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version > len(_STEPS):
            raise StoreError(f"The memory at {self.path} was written by a newer Querion. Update Querion to use it.")
        for number, step in enumerate(_STEPS[version:], start=version + 1):
            connection.executescript(f"BEGIN IMMEDIATE;\n{step}\nPRAGMA user_version = {number};\nCOMMIT;")

    async def _do(self, work: Callable[[sqlite3.Connection], T]) -> T:
        """Run one change. All of it happens or none of it."""
        if self._write is None:
            await self.open()

        def run() -> T:
            connection = self._write
            assert connection is not None
            connection.execute("BEGIN IMMEDIATE")
            try:
                found = work(connection)
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")
            return found
        return await asyncio.get_running_loop().run_in_executor(self._writes, run)

    async def _ask(self, sql: str, values: Sequence[Any] = ()) -> list[sqlite3.Row]:
        if self._read is None:
            await self.open()

        def run() -> list[sqlite3.Row]:
            assert self._read is not None
            return self._read.execute(sql, values).fetchall()
        return await asyncio.get_running_loop().run_in_executor(self._reads, run)

    def _day(self, at: float | None = None) -> str:
        return dt.datetime.fromtimestamp(self.clock() if at is None else at, self.zone).date().isoformat()

    # Conversations ------------------------------------------------------------------------------

    async def add_turn(
        self, thread: str, question: str, answer: str, *, person: Any = "", role: str = "", data: dict[str, Any] | None = None,
    ) -> None:
        """Keep one question with its answer. `role` is whose view the answer was made with."""
        row = (thread, self.clock(), key(person), role or getattr(person, "role", ""), redact(question), redact(answer), _json(data or {}))
        await self._do(lambda c: c.execute(
            "INSERT INTO turns (thread, at, person, role, question, answer, data) VALUES (?, ?, ?, ?, ?, ?, ?)", row))

    async def turns(self, thread: str, limit: int = 20, *, role: str | None = None) -> list[Turn]:
        """The last turns, oldest first. With `role`, only what was said to that role, so that nobody reads along through the thread."""
        also = "" if role is None else " AND role = ?"
        values = [thread, *([] if role is None else [role]), max(0, limit)]
        rows = await self._ask(f"SELECT * FROM turns WHERE thread = ?{also} ORDER BY id DESC LIMIT ?", values)
        return [Turn(r["question"], r["answer"], r["person"], r["role"], r["at"], json.loads(r["data"])) for r in reversed(rows)]

    async def threads(self, person: Any, limit: int = 50) -> list[dict[str, Any]]:
        rows = await self._ask(
            "SELECT thread, MIN(id) AS first, MAX(at) AS at, COUNT(*) AS turns FROM turns WHERE person = ? GROUP BY thread ORDER BY at DESC LIMIT ?",
            (key(person), limit))
        first = {r["id"]: r["question"] for r in await self._ask(
            f"SELECT id, question FROM turns WHERE id IN ({','.join('?' * len(rows))})", [r["first"] for r in rows])} if rows else {}
        return [{"thread": r["thread"], "title": first[r["first"]][:120], "at": r["at"], "turns": r["turns"]} for r in rows]

    async def forget(self, thread: str) -> int:
        """Drop a conversation. What was asked stays in the log until the log's own time is up."""
        gone = await self._do(lambda c: c.execute("DELETE FROM turns WHERE thread = ?", (thread,)).rowcount)
        await self._empty_wal()
        return gone

    async def forget_person(self, person: Any) -> None:
        """Drop everything one person said, was told or asked to be remembered, and their name in the log."""
        who = key(person)

        def work(c: sqlite3.Connection) -> None:
            c.execute("DELETE FROM turns WHERE person = ?", (who,))
            c.execute("DELETE FROM facts WHERE about = ? OR by = ?", (who, who))
            c.execute("DELETE FROM queries WHERE log IN (SELECT id FROM log WHERE person = ?)", (who,))
            c.execute("UPDATE log SET person = 'someone', name = '', text = '', thread = '', data = '{}' WHERE person = ?", (who,))
            c.execute("DELETE FROM counts WHERE person = ? AND day < ?", (who, self._day()))
        await self._do(work)
        await self._empty_wal()

    # Facts --------------------------------------------------------------------------------------

    async def remember(self, text: str, *, by: Any = "", about: Any = "") -> Fact:
        """Keep a fact. `about` is the person it belongs to; left empty, everyone's answers can use it."""
        text = redact(re.sub(r"\s+", " ", text).strip())[:MOST_FACT]
        if not text:
            raise ValueError("There is nothing to remember.")
        row = (text, key(about), key(by), self.clock())

        def work(c: sqlite3.Connection) -> int:
            c.execute("INSERT INTO facts (text, about, by, at) VALUES (?, ?, ?, ?) "
                      "ON CONFLICT (about, text) DO UPDATE SET at = excluded.at, by = excluded.by", row)
            return c.execute("SELECT id FROM facts WHERE about = ? AND text = ?", (row[1], row[0])).fetchone()[0]
        return Fact(await self._do(work), *row)

    async def recall(self, query: str, *, person: Any = "", limit: int = 8) -> list[Fact]:
        """Facts that share words with the query, best first: those for everyone, and this person's own."""
        found = [w for w in re.findall(r"[^\W_]+(?:[\u0900-\u097F]+)?|[\u0900-\u097F]+", query.lower()) if w not in _PLAIN]
        if not found:
            return []
        # Each word is quoted, so nothing in it can be read as a search command.
        match = " OR ".join(f'"{w}"' for w in dict.fromkeys(found[:40]))
        rows = await self._ask(
            "SELECT facts.* FROM facts_words JOIN facts ON facts.id = facts_words.rowid WHERE facts_words MATCH ? AND about IN ('', ?) "
            "ORDER BY bm25(facts_words), at DESC LIMIT ?", (match, key(person), limit))
        return [Fact(*r) for r in rows]

    async def facts(self, *, person: Any = "", limit: int = 100) -> list[Fact]:
        """The newest facts for everyone, and this person's own."""
        rows = await self._ask("SELECT * FROM facts WHERE about IN ('', ?) ORDER BY at DESC, id DESC LIMIT ?", (key(person), limit))
        return [Fact(*r) for r in rows]

    async def forget_fact(self, id: int, *, person: Any = None) -> bool:
        """With `person`, only that person's own fact goes."""
        also, values = ("", [id]) if person is None else (" AND about = ?", [id, key(person)])
        gone = await self._do(lambda c: c.execute(f"DELETE FROM facts WHERE id = ?{also}", values).rowcount)
        await self._empty_wal()
        return bool(gone)

    # Who asked what -----------------------------------------------------------------------------

    async def log(self, kind: str, **fields: Any) -> int:
        """One line about something that happened. Fields without a column of their own go into `data`."""
        return await self._do(lambda c: self._log(c, kind, fields))

    def _log(self, c: sqlite3.Connection, kind: str, fields: dict[str, Any]) -> int:
        fields = dict(fields)
        person = fields.pop("person", "")
        queries = fields.pop("queries", None) or []
        name = fields.pop("name", "") or getattr(person, "name", "")
        channel = fields.pop("channel", "") or getattr(person, "channel", "")
        columns = {k: fields.pop(k, d) or d for k, d in (("thread", ""), ("text", ""), ("status", ""), ("seconds", 0.0), ("dollars", 0.0))}
        line = c.execute(
            "INSERT INTO log (at, kind, channel, person, name, thread, text, status, seconds, dollars, data) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (self.clock(), kind, str(channel), key(person), str(name), str(columns["thread"]), redact(str(columns["text"])), str(columns["status"]),
             float(columns["seconds"]), float(columns["dollars"]), redact(_json(fields)))).lastrowid
        c.executemany("INSERT INTO queries (log, source, text, rows, seconds) VALUES (?, ?, ?, ?, ?)",
                      [(line, q.source, redact(q.text), q.rows, q.seconds) for q in queries])
        return int(line or 0)

    async def log_answer(self, question: Question, answer: Answer) -> int:
        """The question, how it ended and every query that ran for it. Also counts towards the day."""
        def work(c: sqlite3.Connection) -> int:
            self._count(c, key(question.person))
            return self._log(c, "question", {
                "person": question.person, "thread": question.thread, "text": question.text, "status": answer.status, "seconds": answer.seconds,
                "dollars": answer.dollars, "queries": answer.queries, "spoken": question.spoken, "answer": answer.id, "role": question.person.role,
            })
        return await self._do(work)

    async def entries(self, limit: int = 100, *, person: Any = None, kind: str = "", since: float = 0.0) -> list[Entry]:
        """The log, newest first, with the queries of each line."""
        where, values = ["at >= ?"], [since]
        if person is not None:
            where.append("person = ?")
            values.append(key(person))
        if kind:
            where.append("kind = ?")
            values.append(kind)
        rows = await self._ask(f"SELECT * FROM log WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", [*values, limit])
        lines = [Entry(**{**dict(r), "data": json.loads(r["data"])}) for r in rows]
        if lines:
            by_id = {e.id: e for e in lines}
            marks = ",".join("?" * len(by_id))
            for q in await self._ask(f"SELECT * FROM queries WHERE log IN ({marks}) ORDER BY id", list(by_id)):
                by_id[q["log"]].queries.append(Query(q["source"], q["text"], q["rows"], q["seconds"]))
        return lines

    def _count(self, c: sqlite3.Connection, who: str) -> int:
        return c.execute(
            "INSERT INTO counts (day, person, questions) VALUES (?, ?, 1) ON CONFLICT (day, person) DO UPDATE SET questions = questions + 1 "
            "RETURNING questions", (self._day(), who)).fetchone()[0]

    async def count(self, person: Any) -> int:
        """Count a question that isn't logged with log_answer. Returns how many there are today."""
        return await self._do(lambda c: self._count(c, key(person)))

    async def used_today(self, person: Any) -> int:
        """Questions this person asked today, on the company's calendar."""
        rows = await self._ask("SELECT questions FROM counts WHERE day = ? AND person = ?", (self._day(), key(person)))
        return rows[0][0] if rows else 0

    async def daily(self, days: int = 30) -> list[tuple[str, int, int]]:
        """For each day: the date, questions, people."""
        first = (dt.date.fromisoformat(self._day()) - dt.timedelta(days=days - 1)).isoformat()
        rows = await self._ask("SELECT day, SUM(questions), COUNT(*) FROM counts WHERE day >= ? GROUP BY day ORDER BY day", (first,))
        return [tuple(r) for r in rows]

    # Letting people in --------------------------------------------------------------------------

    async def codes(self) -> list[dict[str, Any]]:
        return [dict(r) for r in await self._ask("SELECT * FROM codes ORDER BY expires")]

    async def save_code(self, code: dict[str, Any]) -> None:
        row = [code[k] for k in ("code", "channel", "id", "name", "expires")]
        await self._do(lambda c: c.execute("INSERT OR REPLACE INTO codes (code, channel, id, name, expires) VALUES (?, ?, ?, ?, ?)", row))

    async def drop_code(self, code: str) -> None:
        await self._do(lambda c: c.execute("DELETE FROM codes WHERE code = ?", (code,)))

    async def people(self) -> list[dict[str, Any]]:
        return [dict(r) for r in await self._ask("SELECT * FROM people ORDER BY name, channel")]

    async def save_person(self, person: dict[str, Any]) -> None:
        row = [*(person[k] for k in ("channel", "id", "name", "role")), self.clock()]
        await self._do(lambda c: c.execute("INSERT OR REPLACE INTO people (channel, id, name, role, at) VALUES (?, ?, ?, ?, ?)", row))

    async def drop_person(self, channel: str, id: str) -> None:
        await self._do(lambda c: c.execute("DELETE FROM people WHERE channel = ? AND id = ?", (channel, id)))

    # Dashboards ---------------------------------------------------------------------------------

    async def save_dashboard(self, report: Report, *, by: Any = "", id: str = "", role: str = "") -> Dashboard:
        """Keep the queries of a report and how each is drawn, without its rows, values or sentences.

        `role` is whose view it was made with: run its queries again under the role of the person who looks, not this one.
        """
        made = Dashboard(id or new_id("d_"), report.title, key(by), role or getattr(by, "role", ""), self.clock(), report.subtitle, report.company,
                         [Query(q.source, q.text, table=q.table) for q in report.queries], _sections(report))
        body = _json({"subtitle": made.subtitle, "company": made.company, "sections": made.sections,
                      "queries": [{"source": q.source, "text": q.text, "table": q.table} for q in made.queries]})
        await self._do(lambda c: c.execute("INSERT OR REPLACE INTO dashboards (id, title, by, role, body, at) VALUES (?, ?, ?, ?, ?, ?)",
                                           (made.id, made.title, made.by, made.role, body, made.at)))
        return made

    async def dashboards(self) -> list[Dashboard]:
        return [_dashboard(r) for r in await self._ask("SELECT * FROM dashboards ORDER BY at DESC")]

    async def dashboard(self, id: str) -> Dashboard | None:
        rows = await self._ask("SELECT * FROM dashboards WHERE id = ?", (id,))
        return _dashboard(rows[0]) if rows else None

    async def drop_dashboard(self, id: str) -> bool:
        return bool(await self._do(lambda c: c.execute("DELETE FROM dashboards WHERE id = ?", (id,)).rowcount))

    # Schedules ----------------------------------------------------------------------------------

    async def schedules(self) -> list[dict[str, Any]]:
        return [json.loads(r["body"]) | {"id": r["id"]} for r in await self._ask("SELECT * FROM schedules ORDER BY at")]

    async def save_schedule(self, schedule: dict[str, Any]) -> str:
        id = str(schedule.get("id") or new_id("s_"))
        body = _json({k: v for k, v in schedule.items() if k != "id"})
        await self._do(lambda c: c.execute(
            "INSERT INTO schedules (id, body, at) VALUES (?, ?, ?) ON CONFLICT (id) DO UPDATE SET body = excluded.body", (id, body, self.clock())))
        return id

    async def drop_schedule(self, id: str) -> bool:
        return bool(await self._do(lambda c: c.execute("DELETE FROM schedules WHERE id = ?", (id,)).rowcount))

    async def claim_run(self, schedule: str, due: float) -> bool:
        """True for the one caller that may do this run. It stays claimed after a restart, which is what stops a second message."""
        return await self._do(lambda c: c.execute(
            "INSERT OR IGNORE INTO runs (schedule, due, state, at) VALUES (?, ?, 'working', ?)", (schedule, due, self.clock())).rowcount == 1)

    async def mark_run(self, schedule: str, due: float, state: str, detail: str = "") -> None:
        """States: working (nothing sent yet), sending, sent, quiet, missed, failed."""
        await self._do(lambda c: c.execute(
            "INSERT INTO runs (schedule, due, state, detail, at) VALUES (?, ?, ?, ?, ?) ON CONFLICT (schedule, due) DO UPDATE SET "
            "state = excluded.state, detail = excluded.detail, at = excluded.at", (schedule, due, state, redact(detail)[:500], self.clock())))

    async def release_run(self, schedule: str, due: float) -> None:
        """Give back a run that never got as far as sending."""
        await self._do(lambda c: c.execute("DELETE FROM runs WHERE schedule = ? AND due = ? AND state = 'working'", (schedule, due)))

    async def runs(self, schedule: str = "", limit: int = 20, *, state: str = "") -> list[dict[str, Any]]:
        where = [f"{name} = ?" for name, value in (("schedule", schedule), ("state", state)) if value]
        values = [v for v in (schedule, state) if v]
        return [dict(r) for r in await self._ask(
            f"SELECT * FROM runs{' WHERE ' + ' AND '.join(where) if where else ''} ORDER BY due DESC LIMIT ?", [*values, limit])]

    # Small things to keep -----------------------------------------------------------------------

    async def put(self, name: str, value: Any) -> None:
        row = (name, _json(value), self.clock())
        await self._do(lambda c: c.execute("INSERT OR REPLACE INTO notes (key, value, at) VALUES (?, ?, ?)", row))

    async def get(self, name: str, default: Any = None) -> Any:
        rows = await self._ask("SELECT value FROM notes WHERE key = ?", (name,))
        return json.loads(rows[0][0]) if rows else default

    # Letting go ---------------------------------------------------------------------------------

    async def tidy(self) -> None:
        """Drop what is older than the owner wants to keep. Runs at the start, and once a day from the scheduler."""
        at = self.clock()

        def work(c: sqlite3.Connection) -> int:
            gone = 0
            if self.keep_days:
                gone += c.execute("DELETE FROM turns WHERE at < ?", (at - self.keep_days * 86400,)).rowcount
            if self.keep_log_days:
                since = at - self.keep_log_days * 86400
                gone += c.execute("DELETE FROM log WHERE at < ?", (since,)).rowcount
                c.execute("DELETE FROM counts WHERE day < ?", (self._day(since),))
            c.execute("DELETE FROM codes WHERE expires < ?", (at,))
            c.execute("DELETE FROM notes WHERE key LIKE 'draft:%' AND at < ?", (at - 2 * 86400,))
            c.execute("DELETE FROM runs WHERE due < ?", (at - 400 * 86400,))
            return gone
        if await self._do(work):
            await self._empty_wal()

    async def _empty_wal(self) -> None:
        """Forgotten words would otherwise stay readable in the file beside the database."""
        def run() -> None:
            assert self._write is not None
            self._write.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if self._write is not None:
            await asyncio.get_running_loop().run_in_executor(self._writes, run)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


# Dashboards without data -------------------------------------------------------------------------

def _sections(report: Report) -> list[dict[str, Any]]:
    tables = {s.table.id: s.table for s in report.sections if s.table is not None and s.table.id}
    out = []
    for s in report.sections:
        chart = _shape(s.chart, tables.get(s.chart.table) or s.table) if s.chart else None
        # A heading such as "Revenue fell by 12%" is a finding of that day. The chart's own title says what it shows.
        heading = s.heading if not re.search(r"\d", s.heading) else (chart or {}).get("title") or "Section"
        out.append({"heading": heading, "chart": chart, "table": s.table.id if s.table else (s.chart.table if s.chart else ""),
                    "shows_table": s.table is not None})
    return out


def _shape(chart: Chart, table: Table | None) -> dict[str, Any]:
    title = chart.title if not re.search(r"\d", chart.title) else ", ".join(s.name for s in chart.series if s.name) or "Chart"
    along, columns, split = _places(chart, table) if table else ("", {}, None)
    return {"kind": chart.kind, "title": title, "unit": chart.unit, "x_title": chart.x_title, "y_title": chart.y_title, "table": chart.table,
            "x": along, "series": [] if split else [{"name": s.name, "column": columns.get(s.name, s.name)} for s in chart.series], "split": split}


def _places(chart: Chart, table: Table) -> tuple[str, dict[str, str], dict[str, str] | None]:
    """Find the columns that a chart was drawn from, by comparing names first and values after."""
    def same(column: int, values: Sequence[Any]) -> bool:
        cells = [r[column] for r in table.rows]
        return len(cells) == len(values) and all(_close(a, b) for a, b in zip(cells, values))

    names = [c.lower() for c in table.columns]
    along = next((i for i in range(len(names)) if same(i, chart.x)), 0 if names else -1)
    columns = {}
    for s in chart.series:
        by_name = names.index(s.name.lower()) if s.name.lower() in names else None
        place = by_name if by_name is not None else next((i for i in range(len(names)) if i != along and same(i, s.values)), None)
        if place is not None:
            columns[s.name] = table.columns[place]
    if not columns and len(table.columns) >= 3:            # one row for each pair, such as week and city
        inside = [{str(r[i]) for r in table.rows} for i in range(len(names))]
        by = next((i for i, seen in enumerate(inside) if {s.name for s in chart.series} <= seen), None)
        across = next((i for i, seen in enumerate(inside) if i != by and {str(x) for x in chart.x} <= seen), None)
        value = next((i for i, k in enumerate(table.kinds) if k == "number" and i not in (by, across)), None)
        if None not in (by, across, value):
            return table.columns[across], {}, {"by": table.columns[by], "value": table.columns[value]}      # type: ignore[index]
    return (table.columns[along] if along >= 0 else ""), columns, None


def _close(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b or abs(a - b) <= 1e-9 * max(abs(a), abs(b))
    return str(a) == str(b)


def _dashboard(row: sqlite3.Row) -> Dashboard:
    body = json.loads(row["body"])
    queries = [Query(q["source"], q["text"], table=q["table"]) for q in body["queries"]]
    return Dashboard(row["id"], row["title"], row["by"], row["role"], row["at"], body["subtitle"], body["company"], queries, body["sections"])


def _drawn(shape: dict[str, Any], tables: dict[str, Table]) -> Chart | None:
    table = tables.get(shape["table"])
    if table is None:
        return None
    place = {c.lower(): i for i, c in enumerate(table.columns)}

    def cells(name: str) -> list[Any]:
        i = place.get(name.lower())
        return [None if i is None else row[i] for row in table.rows]

    def value(cell: Any) -> float | None:
        return float(cell) if hasattr(cell, "__float__") and not isinstance(cell, bool) else None

    x = cells(shape["x"])
    if shape.get("split"):
        x, groups = list(dict.fromkeys(x)), {}
        for along, by, cell in zip(cells(shape["x"]), cells(shape["split"]["by"]), cells(shape["split"]["value"])):
            groups.setdefault(str(by), {})[along] = value(cell)
        series = [Series(name, [found.get(a) for a in x]) for name, found in groups.items()]
    else:
        series = [Series(s["name"], [value(c) for c in cells(s["column"])]) for s in shape["series"]]
    return Chart(shape["kind"], shape["title"], x, series, unit=shape["unit"], x_title=shape["x_title"], y_title=shape["y_title"],
                 table=shape["table"])
