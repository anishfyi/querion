"""Files are read by a process of their own, with limits on memory, time and disk.

A file from a person may be made to take all the memory of the server, or to crash the library
that reads it. Then only this process ends, and the person hears that the file can't be read.
It gets no settings and no keys. Each file becomes a small DuckDB file, which `take` copies from.

    for made in await read_apart([Job([path], "orders")], folder):
        made.fault or take(cursor, made)
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import os
import signal
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb

from querion.sources._duck import _always, _text
from querion.sources.base import SourceError

_ROOT = str(Path(__file__).resolve().parents[2])
_START = "import sys; sys.path.append(sys.argv[1]); from querion.sources._apart import main; main()"
_FULL = 70                  # the exit code that says: too much memory
_SPLIT = "Read a part of it, or put it in a database."
_number = itertools.count()


@dataclass(frozen=True)
class Limits:
    seconds: float = 120                # for one file
    memory: int = 2_000_000_000         # for the whole process; half of the machine when that is less
    disk: int = 2_000_000_000           # for each file that it writes


@dataclass(frozen=True)
class Job:
    """One table to be, and the files that it comes from."""

    paths: Sequence[Path]
    name: str
    about: str = ""


@dataclass
class Part:
    """A table that was read. The name and the words about it may be changed before it is taken."""

    made_as: str
    name: str
    title: str                          # of the sheet, when it came from an Excel file
    about: str
    rows: int


@dataclass(frozen=True)
class Made:
    job: Job
    file: Path
    tables: list[Part] = field(default_factory=list)
    fault: str = ""

    def clear(self) -> None:
        for end in ("", ".wal"):
            Path(f"{self.file}{end}").unlink(missing_ok=True)


async def read_apart(jobs: Sequence[Job], folder: Path, limits: Limits | None = None) -> list[Made]:
    """Read files one after another. One that is too much, or breaks the process, doesn't stop the ones after it."""
    out: list[Made] = []
    while len(out) < len(jobs):
        out += await _one_process(list(jobs[len(out):]), folder, limits or Limits())
    return out


async def _one_process(jobs: list[Job], folder: Path, limits: Limits) -> list[Made]:
    """Each job up to the one that ended the process, which is the last in the list."""
    files = [folder / f"read-{next(_number)}.duckdb" for _ in jobs]
    asked = {
        "seconds": limits.seconds, "memory": min(limits.memory, _half()), "disk": limits.disk, "parent": os.getpid(),
        "jobs": [{"paths": [str(p) for p in j.paths], "name": j.name, "about": j.about, "file": str(f)} for j, f in zip(jobs, files)],
    }
    with tempfile.TemporaryDirectory(prefix="spare-", dir=folder) as spare:
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-c", _START, _ROOT, cwd=spare, limit=10_000_000, start_new_session=True,
            env={"TMPDIR": spare, "PATH": os.defpath, "LANG": "C.UTF-8"},
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        assert child.stdin and child.stdout
        out: list[Made] = []
        try:
            with contextlib.suppress(OSError):                      # it may have ended already; its exit code says why
                child.stdin.write(json.dumps(asked).encode())
                await child.stdin.drain()
                child.stdin.close()
            for job, file in zip(jobs, files):
                try:
                    line = await asyncio.wait_for(child.stdout.readline(), limits.seconds)
                except TimeoutError:
                    out.append(Made(job, file, fault=f"{job.paths[0].name} took longer than {limits.seconds:g} seconds to read. {_SPLIT}"))
                    break
                if not line.endswith(b"\n"):
                    out.append(Made(job, file, fault=_why(await child.wait(), job.paths[0].name, limits.seconds)))
                    break
                said = json.loads(line)
                out.append(Made(job, file, [Part(**t) for t in said.get("tables") or []], said.get("fault") or ""))
            return out
        finally:
            with contextlib.suppress(ProcessLookupError):
                child.kill()
            await child.wait()


def _why(code: int, name: str, seconds: float) -> str:
    if code in (_FULL, -9):                                         # the system ends a process that takes too much with signal 9
        return f"{name} takes too much memory to read. {_SPLIT}"
    if code == -24:                                                 # SIGXCPU
        return f"{name} took longer than {seconds:g} seconds to read. {_SPLIT}"
    return f"{name} can't be read. It may be damaged."


def _half() -> int:
    """Half of the memory of this machine, or of the container that Querion runs in."""
    found = [1 << 40]
    with contextlib.suppress(ValueError, OSError, AttributeError):
        found.append(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
    for place in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        with contextlib.suppress(ValueError, OSError):
            found.append(int(Path(place).read_text()))
    return min(found) // 2


def take(cursor: duckdb.DuckDBPyConnection, made: Made) -> None:
    """Copy the tables of a file that was read. DuckDB does it itself, so its memory limit holds."""
    alias = f"read_{next(_number)}"
    cursor.execute(f"ATTACH {_text(str(made.file))} AS {alias} (READ_ONLY)")
    try:
        for table in made.tables:
            cursor.execute(f"CREATE OR REPLACE TABLE {_always(table.name)} AS SELECT * FROM {alias}.main.{_always(table.made_as)}")
            if table.about:
                cursor.execute(f"COMMENT ON TABLE {_always(table.name)} IS {_text(table.about)}")
    finally:
        cursor.execute(f"DETACH {alias}")


# --- in the other process -----------------------------------------------------------

def main() -> None:
    """Read what was asked on stdin and answer one line for each file."""
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)                                                   # nothing that a library prints may look like an answer
    asked = json.loads(sys.stdin.buffer.read())
    _limit(asked)

    from querion.sources._reading import disk_full, load_file

    for job in asked["jobs"]:
        paths = [Path(p) for p in job["paths"]]
        answer: dict[str, Any]
        db: duckdb.DuckDBPyConnection | None = None
        try:
            db = duckdb.connect(job["file"], config={
                "memory_limit": f"{asked['memory'] // 2_000_000}MB", "threads": str(min(4, os.cpu_count() or 1)),
                "temp_directory": os.getcwd(), "max_temp_directory_size": f"{asked['disk'] // 1_000_000}MB",
                "autoinstall_known_extensions": "false", "autoload_known_extensions": "false", "allow_community_extensions": "false",
                "python_enable_replacements": "false", "errors_as_json": "false"})
            tables = []
            for name, title in load_file(db, paths[0], job["name"], about=job["about"], also=paths[1:]):
                rows = db.execute(f"SELECT count(*) FROM {_always(name)}").fetchone()
                about = f"{job['about']}, sheet {title}" if job["about"] and title else job["about"]
                tables.append({"made_as": name, "name": name, "title": title, "about": about, "rows": rows[0] if rows else 0})
            answer = {"tables": tables}
        except (MemoryError, duckdb.OutOfMemoryException):
            os._exit(_FULL)
        except SourceError as exc:
            answer = {"fault": str(exc)}
        except OSError:
            answer = {"fault": f"{paths[0].name} can't be opened."}
        except Exception as exc:
            answer = {"fault": f"{paths[0].name} takes too much room on the disk. {_SPLIT}" if disk_full(exc) else
                      f"{paths[0].name} can't be read. It may be damaged."}
        if db:
            db.close()
        out.write(json.dumps(answer).encode() + b"\n")
        out.flush()


def _limit(asked: dict[str, Any]) -> None:
    """The watch works everywhere. Linux also refuses the memory itself, which can't be too late."""
    most, parent = asked["memory"], asked["parent"]
    try:
        import resource
    except ImportError:                                             # Windows has no such limits
        return
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)                   # then a write that is too much fails with an error
    seconds = int(asked["seconds"] * len(asked["jobs"]) * 4) + 1
    wanted = [(resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, asked["disk"]), (resource.RLIMIT_CPU, seconds)]
    if sys.platform == "linux":                                     # this counts what is set aside, such as stacks, and not only what is used
        wanted.append((resource.RLIMIT_DATA, most + 1_000_000_000))
    for what, value in wanted:
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(what, (value, value))

    def taken() -> int:
        if sys.platform == "linux":                                 # there, the peak of the usage counts Querion itself in
            return int(Path("/proc/self/statm").read_text().split()[1]) * resource.getpagesize()
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    def watch() -> None:
        while True:
            if taken() > most:
                os._exit(_FULL)
            if os.getppid() != parent:                              # Querion itself has ended
                os._exit(1)
            time.sleep(0.02)
    threading.Thread(target=watch, daemon=True).start()
