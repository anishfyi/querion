"""The company in a Postgres that lives in Docker as long as it is needed."""

from __future__ import annotations

import contextlib
import datetime as dt
import secrets
import subprocess
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from querion import demo

IMAGE = "postgres:16"
READER = "querion_reader"


@dataclass
class Copy:
    name: str  # of the container
    url: str  # for the login that may only read

    def ask(self, sql: str) -> str:
        """One value, read as the owner of the database."""
        return _docker("exec", self.name, "psql", "-U", "postgres", "-d", "shop", "-tAc", sql).strip()

    def writes(self) -> int:
        """Rows that were ever added, changed or deleted. It stays the same while everybody only reads."""
        self.ask("SELECT pg_stat_force_next_flush()")
        return int(self.ask("SELECT COALESCE(SUM(n_tup_ins + n_tup_upd + n_tup_del), 0) FROM pg_stat_user_tables"))


@contextlib.contextmanager
def copy(today: dt.date) -> Iterator[Copy]:
    """Start Postgres with the company in it, and remove it afterwards."""
    owner, reader = secrets.token_hex(12), secrets.token_hex(12)
    name = f"querion-evals-{secrets.token_hex(4)}"
    _docker("run", "-d", "--rm", "--name", name, "-e", f"POSTGRES_PASSWORD={owner}", "-e", "POSTGRES_DB=shop", "-p", "127.0.0.1::5432", IMAGE)
    try:
        port = _docker("port", name, "5432/tcp").splitlines()[0].rsplit(":", 1)[1]
        _wait(name)
        with tempfile.TemporaryDirectory() as folder:
            dump = demo.sql_dump(Path(folder) / "company.sql", today)
            with dump.open("rb") as sql:
                _docker("exec", "-i", name, "psql", "-U", "postgres", "-d", "shop", "-q", "-v", "ON_ERROR_STOP=1", stdin=sql)
        made = Copy(name, f"postgresql://{READER}:{reader}@127.0.0.1:{port}/shop")
        made.ask(f"CREATE ROLE {READER} LOGIN PASSWORD '{reader}'")
        made.ask(f"ALTER ROLE {READER} SET default_transaction_read_only = on")
        made.ask(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {READER}")
        yield made
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)


def _wait(name: str) -> None:
    """The image starts twice: once to set itself up, then for good. Only the second one listens on the network."""
    for _ in range(120):
        ready = subprocess.run(["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"], capture_output=True, check=False)
        if ready.returncode == 0:
            return
        time.sleep(0.5)
    raise RuntimeError("Postgres didn't start within a minute.")


def _docker(*args: str, stdin: object = None) -> str:
    done = subprocess.run(["docker", *args], stdin=stdin, capture_output=True, check=False)  # type: ignore[arg-type]
    if done.returncode:
        words = [a for a in args if "PASSWORD" not in a]
        said = done.stderr.decode(errors="replace").strip()[:400]
        raise RuntimeError(f"docker {' '.join(words[:3])} failed: {'(hidden, it held a password)' if 'PASSWORD' in said else said}")
    return done.stdout.decode()
