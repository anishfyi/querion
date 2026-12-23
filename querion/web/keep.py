"""What the web app remembers: people who sign in, conversations, files and dashboards.

One SQLite file in Querion's own folder, readable by this user alone. The shared memory
of the analyst is elsewhere (`querion/mind/store.py`); this holds what the page shows again.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from querion.types import new_id

TABLES = """
CREATE TABLE IF NOT EXISTS people (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, password TEXT NOT NULL DEFAULT '',
    invited TEXT NOT NULL DEFAULT '', created REAL NOT NULL, seen REAL);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, person TEXT NOT NULL, created REAL NOT NULL, until REAL NOT NULL, device TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS used (ticket TEXT PRIMARY KEY, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS keys (
    id TEXT PRIMARY KEY, person TEXT NOT NULL, name TEXT NOT NULL, hash TEXT NOT NULL UNIQUE, ending TEXT NOT NULL,
    created REAL NOT NULL, used REAL);
CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY, person TEXT NOT NULL, title TEXT NOT NULL, created REAL NOT NULL, touched REAL NOT NULL);
CREATE INDEX IF NOT EXISTS threads_person ON threads (person, touched);
CREATE TABLE IF NOT EXISTS answers (
    id TEXT PRIMARY KEY, thread TEXT NOT NULL, person TEXT NOT NULL, question TEXT NOT NULL, files TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL, body TEXT NOT NULL DEFAULT '{}', at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS answers_thread ON answers (thread, at);
CREATE INDEX IF NOT EXISTS answers_person ON answers (person, at);
CREATE TABLE IF NOT EXISTS asked (day TEXT NOT NULL, person TEXT NOT NULL, questions INTEGER NOT NULL, PRIMARY KEY (day, person));
CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY, person TEXT NOT NULL, thread TEXT NOT NULL DEFAULT '', name TEXT NOT NULL, path TEXT NOT NULL,
    media_type TEXT NOT NULL, size INTEGER NOT NULL, sent INTEGER NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS dashboards (
    id TEXT PRIMARY KEY, person TEXT NOT NULL, title TEXT NOT NULL, shared INTEGER NOT NULL DEFAULT 0, tiles TEXT NOT NULL,
    created REAL NOT NULL, touched REAL NOT NULL);
"""


class Keep:
    def __init__(self, home: Path) -> None:
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.home = home
        self.uploads = home / "uploads"
        self.made = home / "files" / "page"
        self.made.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = home / "web.db"
        if not path.exists():
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            self.db.execute("PRAGMA busy_timeout=5000")
            self.db.executescript(TABLES)
            # What was being made when Querion stopped will not be finished.
            self.db.execute("UPDATE answers SET status = 'stopped' WHERE status = 'working'")

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def all(self, sql: str, *values: Any) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(row) for row in self.db.execute(sql, values).fetchall()]

    def one(self, sql: str, *values: Any) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute(sql, values).fetchone()
        return dict(row) if row else None

    def run(self, sql: str, *values: Any) -> int:
        with self.lock:
            return self.db.execute(sql, values).rowcount

    # People and their sessions

    def person(self, id: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM people WHERE id = ?", id)

    def people(self) -> list[dict[str, Any]]:
        return self.all("SELECT id, name, role, password != '' AS joined, created, seen FROM people ORDER BY name COLLATE NOCASE")

    def invite(self, id: str, name: str, role: str, ticket: str) -> None:
        """Adds a person, or gives a known one a new link. Their old password stays until they use it."""
        self.run("INSERT INTO people (id, name, role, invited, created) VALUES (?, ?, ?, ?, ?) "
                 "ON CONFLICT (id) DO UPDATE SET name = excluded.name, role = excluded.role, invited = excluded.invited",
                 id, name, role, ticket, time.time())

    def join(self, ticket: str, password: str) -> str | None:
        """Takes an invitation, once. Everything that was signed in before is signed out."""
        found = self.one("SELECT id FROM people WHERE invited = ? AND invited != ''", ticket)
        if not found or not self.run("UPDATE people SET password = ?, invited = '' WHERE id = ? AND invited = ?", password, found["id"], ticket):
            return None
        self.run("DELETE FROM sessions WHERE person = ?", found["id"])
        return found["id"]

    def remove_person(self, id: str) -> bool:
        for thread in self.all("SELECT id FROM threads WHERE person = ?", id):
            self.remove_thread(id, thread["id"])
        for table in ("sessions", "keys", "dashboards"):
            self.run(f"DELETE FROM {table} WHERE person = ?", id)
        return self.run("DELETE FROM people WHERE id = ?", id) > 0

    def start_session(self, person: str, seconds: float, device: str = "") -> str:
        id, now = new_id("s_") + new_id(), time.time()
        self.run("DELETE FROM sessions WHERE until < ?", now)
        self.run("INSERT INTO sessions VALUES (?, ?, ?, ?, ?)", id, person, now, now + seconds, device[:200])
        self.run("UPDATE people SET seen = ? WHERE id = ?", now, person)
        return id

    def session(self, id: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM sessions WHERE id = ? AND until > ?", id, time.time())

    def end_session(self, id: str) -> None:
        self.run("DELETE FROM sessions WHERE id = ?", id)

    def end_sessions(self, person: str, but: str = "") -> None:
        self.run("DELETE FROM sessions WHERE person = ? AND id != ?", person, but)

    def use_ticket(self, ticket: str) -> bool:
        """True the first time only."""
        now = time.time()
        self.run("DELETE FROM used WHERE at < ?", now - 86400)
        return self.run("INSERT OR IGNORE INTO used VALUES (?, ?)", ticket, now) == 1

    # Keys for programs

    def add_key(self, person: str, name: str, hash: str, ending: str) -> str:
        id = new_id("k_")
        self.run("INSERT INTO keys (id, person, name, hash, ending, created) VALUES (?, ?, ?, ?, ?, ?)", id, person, name, hash, ending, time.time())
        return id

    def keys(self, person: str) -> list[dict[str, Any]]:
        return self.all("SELECT id, name, ending, created, used FROM keys WHERE person = ? ORDER BY created", person)

    def key_owner(self, hash: str) -> str | None:
        found = self.one("SELECT id, person, used FROM keys WHERE hash = ?", hash)
        if not found:
            return None
        if time.time() - (found["used"] or 0) > 60:
            self.run("UPDATE keys SET used = ? WHERE id = ?", time.time(), found["id"])
        return found["person"]

    # Conversations

    def threads(self, person: str, search: str = "", limit: int = 200) -> list[dict[str, Any]]:
        if search:
            like = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            return self.all(
                "SELECT id, title, touched FROM threads WHERE person = ? AND (title LIKE ? ESCAPE '\\' OR id IN "
                "(SELECT thread FROM answers WHERE person = ? AND question LIKE ? ESCAPE '\\')) ORDER BY touched DESC LIMIT ?",
                person, like, person, like, limit)
        return self.all("SELECT id, title, touched FROM threads WHERE person = ? ORDER BY touched DESC LIMIT ?", person, limit)

    def thread(self, person: str, id: str) -> dict[str, Any] | None:
        return self.one("SELECT id, title, created, touched FROM threads WHERE id = ? AND person = ?", id, person)

    def start_thread(self, person: str, title: str) -> str:
        id, now = new_id("w_"), time.time()
        self.run("INSERT INTO threads VALUES (?, ?, ?, ?, ?)", id, person, title[:200], now, now)
        return id

    def rename_thread(self, person: str, id: str, title: str) -> bool:
        return self.run("UPDATE threads SET title = ? WHERE id = ? AND person = ?", title[:200], id, person) > 0

    def remove_thread(self, person: str, id: str) -> bool:
        if not self.run("DELETE FROM threads WHERE id = ? AND person = ?", id, person):
            return False
        self.run("DELETE FROM answers WHERE thread = ?", id)
        for file in self.all("SELECT path FROM files WHERE thread = ?", id):
            _drop(Path(file["path"]), self.home)
        self.run("DELETE FROM files WHERE thread = ?", id)
        return True

    def start_answer(self, id: str, thread: str, person: str, question: str, files: list[dict[str, Any]]) -> None:
        now = time.time()
        self.run("INSERT INTO answers (id, thread, person, question, files, status, at) VALUES (?, ?, ?, ?, ?, 'working', ?)",
                 id, thread, person, question, json.dumps(files), now)
        self.run("UPDATE threads SET touched = ? WHERE id = ?", now, thread)

    def finish_answer(self, id: str, status: str, body: dict[str, Any]) -> None:
        self.run("UPDATE answers SET status = ?, body = ? WHERE id = ?", status, json.dumps(body, ensure_ascii=False), id)

    def answers(self, person: str, thread: str) -> list[dict[str, Any]]:
        return [_answer(row) for row in self.all("SELECT * FROM answers WHERE thread = ? AND person = ? ORDER BY at", thread, person)]

    def answer(self, person: str, id: str) -> dict[str, Any] | None:
        row = self.one("SELECT * FROM answers WHERE id = ? AND person = ?", id, person)
        return _answer(row) if row else None

    def count_question(self, person: str, day: str, most: int | None) -> bool:
        """Counts a question towards the day, unless the person has had `most` already. Nothing else takes away from this count."""
        self.run("DELETE FROM asked WHERE day < date(?, '-7 days')", day)
        if most is not None and most <= 0:
            return False
        return self.run("INSERT INTO asked VALUES (?, ?, 1) ON CONFLICT (day, person) DO UPDATE SET questions = questions + 1 "
                        "WHERE ? IS NULL OR questions < ?", day, person, most, most) == 1

    def asked(self, person: str, day: str) -> int:
        found = self.one("SELECT questions FROM asked WHERE person = ? AND day = ?", person, day)
        return found["questions"] if found else 0

    # Files

    def add_file(self, person: str, name: str, path: Path, media_type: str, *, sent: bool, thread: str = "") -> dict[str, Any]:
        id, size = new_id("f_") + new_id(), path.stat().st_size
        self.run("INSERT INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 id, person, thread, name, str(path), media_type, size, int(sent), time.time())
        return {"id": id, "name": name, "size": size, "media_type": media_type}

    def file(self, person: str, id: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM files WHERE id = ? AND person = ?", id, person)

    def attach(self, person: str, id: str, thread: str) -> None:
        self.run("UPDATE files SET thread = ? WHERE id = ? AND person = ?", thread, id, person)

    def sent_bytes(self, person: str) -> int:
        found = self.one("SELECT COALESCE(SUM(size), 0) AS n FROM files WHERE person = ? AND sent = 1", person)
        return found["n"] if found else 0

    # Dashboards

    def add_dashboard(self, person: str, title: str, tiles: list[dict[str, Any]]) -> str:
        id, now = new_id("d_") + new_id(), time.time()
        self.run("INSERT INTO dashboards VALUES (?, ?, ?, 0, ?, ?, ?)", id, person, title[:200], json.dumps(tiles, ensure_ascii=False), now, now)
        return id

    def dashboards(self, person: str) -> list[dict[str, Any]]:
        rows = self.all("SELECT * FROM dashboards WHERE person = ? OR shared = 1 ORDER BY touched DESC", person)
        return [_dashboard(row, person) for row in rows]

    def dashboard(self, person: str, id: str) -> dict[str, Any] | None:
        row = self.one("SELECT * FROM dashboards WHERE id = ? AND (person = ? OR shared = 1)", id, person)
        return _dashboard(row, person) if row else None

    def change_dashboard(self, person: str, id: str, title: str, shared: bool, tiles: list[dict[str, Any]]) -> bool:
        return self.run("UPDATE dashboards SET title = ?, shared = ?, tiles = ?, touched = ? WHERE id = ? AND person = ?",
                        title[:200], int(shared), json.dumps(tiles, ensure_ascii=False), time.time(), id, person) > 0

    def remove_dashboard(self, person: str, id: str) -> bool:
        return self.run("DELETE FROM dashboards WHERE id = ? AND person = ?", id, person) > 0


def _answer(row: dict[str, Any]) -> dict[str, Any]:
    body = json.loads(row["body"])
    return {**body, "id": row["id"], "thread": row["thread"], "question": row["question"], "sent": json.loads(row["files"]),
            "status": row["status"], "at": row["at"]}


def _dashboard(row: dict[str, Any], person: str) -> dict[str, Any]:
    return {"id": row["id"], "title": row["title"], "shared": bool(row["shared"]), "mine": row["person"] == person,
            "by": row["person"], "tiles": json.loads(row["tiles"]), "created": row["created"], "touched": row["touched"]}


def _drop(path: Path, home: Path) -> None:
    """Removes a file, and only one that lives in Querion's own folder."""
    try:
        full = path.resolve()
        if home.resolve() in full.parents:
            if full.is_dir():
                shutil.rmtree(full, ignore_errors=True)
            else:
                full.unlink(missing_ok=True)
                full.parent.rmdir()             # its own folder, which stays when something else is in it
    except OSError:
        pass
