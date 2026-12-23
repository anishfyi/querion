"""Version 0.1 in Querion's place, for an honest before and after.

It gets what 1.0 gets: the same data (as one Postgres database, the only kind it reads), the
same words about the company, the same meanings, the same model and the same questions. It has
no memory, so a follow-up reaches it alone, just as it would have in real use.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

from evals.purse import METER
from querion import demo
from querion.types import Answer, Chart, Event, OnEvent, Query, Question, Series

COMMIT = "0677caa"
WORKER = Path(__file__).with_name("old_worker.py")


class OldTrouble(RuntimeError):
    """The machine or the account failed, not the analyst."""


class OldQuerion:
    def __init__(self, checkout: Path, folder: Path, python: Path, *, dollars: float) -> None:
        self.checkout, self.folder, self.python, self.dollars = checkout, folder, python, dollars
        self.working: set[asyncio.subprocess.Process] = set()

    @classmethod
    def set_up(
        cls, checkout: Path, folder: Path, company: Path, url: str, *, model: str, dollars: float, meaning: bool = True, claude: str = ""
    ) -> OldQuerion:
        """Write 0.1's settings and make a Python with the packages it asks for."""
        checkout = checkout.expanduser().resolve()
        if not (checkout / "querion" / "engine.py").exists():
            raise OldTrouble(f"{checkout} isn't a checkout of version 0.1. Make one with: git worktree add PATH {COMMIT}")
        folder.mkdir(parents=True, exist_ok=True)
        about = yaml.safe_load((company / demo.SETTINGS).read_text())
        known = [about["about"].strip(), "Everything is in one Postgres database. Its tables come from these two sources."]
        known += [f"{s['name']}: {s['about'].strip()}" for s in about["sources"]]
        known.append(f"Time zone: {about['timezone']}. Weeks start on {about['week_starts']}. The financial year starts in month {about['year_starts']}.")
        if meaning:
            known.append("What the words and numbers of the company mean:\n" + (company / demo.MEANING).read_text())
        (folder / "knowledge.md").write_text("\n\n".join(known))
        settings = {
            "company": about["company"],
            "model": model,
            "claude_bin": claude,
            "database": {"dsn": "${EVALS_OLD_DSN}"},
            "trove": {"enabled": True, "layer_path": "knowledge.md"},
        }
        (folder / "querion.yaml").write_text(yaml.safe_dump(settings, sort_keys=False))
        python = folder / "env" / "bin" / "python"
        if not python.exists():
            for command in (
                ["uv", "venv", "-q", str(folder / "env")],
                ["uv", "pip", "install", "-q", "--python", str(python), "-r", str(checkout / "requirements.txt")],
            ):
                done = subprocess.run(command, capture_output=True, text=True, check=False)
                if done.returncode:
                    raise OldTrouble(f"{' '.join(command[:3])} failed: {done.stderr.strip()[:300]}")
        app = cls(checkout, folder, python, dollars=dollars)
        app.url = url
        return app

    url = ""

    async def ask(self, question: Question, on_event: OnEvent | None = None) -> Answer:
        env = {**os.environ, "EVALS_OLD_DSN": self.url}
        if env.get("ANTHROPIC_API_KEY"):  # then the claude command needs nothing of this machine's own set-up
            env["CLAUDE_CONFIG_DIR"] = str(self.folder / "claude")
        empty = self.folder / "empty"  # so that no project's instructions reach it
        empty.mkdir(exist_ok=True)
        work = await asyncio.create_subprocess_exec(
            str(self.python), "-P", str(WORKER), str(self.checkout), str(self.folder / "querion.yaml"), str(self.dollars),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            cwd=empty, env=env, limit=64 * 1024 * 1024, start_new_session=sys.platform != "win32",
        )  # fmt: skip
        self.working.add(work)
        assert work.stdin and work.stdout and work.stderr
        errors = asyncio.create_task(work.stderr.read())
        dollars, last = 0.0, None
        try:
            work.stdin.write(question.text.encode())
            work.stdin.close()
            async for raw in work.stdout:
                line = json.loads(raw)
                if "result" in line:
                    last = line
                    continue
                dollars += line["spent"]
                if meter := METER.get():
                    meter.add(dollars=line["spent"], read=line["read"], cached=line["cached"], written=line["written"])
                    meter.models.update(line["models"])
            await work.wait()
        finally:
            _end(work)
            self.working.discard(work)
            said = (await asyncio.gather(errors, return_exceptions=True))[0]
        if last is None:
            raise OldTrouble(f"0.1 ended without an answer: {said.decode(errors='replace').strip()[-300:] if isinstance(said, bytes) else ''}")
        if last["broken"] and last["result"]["status"] == "error":
            raise OldTrouble(last["broken"])
        answer = as_answer(last["result"])
        answer.seconds = answer.first_words = last["seconds"]  # it shows nothing until it is done
        answer.dollars = dollars
        if on_event:
            await on_event(Event("text", answer.text))
        return answer

    async def close(self) -> None:
        for work in list(self.working):
            _end(work)


def as_answer(found: dict[str, Any]) -> Answer:
    """0.1's result in today's words. What it showed people is its text and its charts."""
    charts = []
    for spec in found["charts"]:
        if not isinstance(spec, dict) or not spec.get("series"):
            continue
        series = [Series(str(s.get("name", "")), [v if isinstance(v, (int, float)) else None for v in s.get("values") or []]) for s in spec["series"]]
        kind = {"bar": "column", "line": "line", "pie": "pie"}.get(str(spec.get("type")), "column")
        charts.append(Chart(kind, str(spec.get("title", "")), list(spec.get("x") or []), series))  # type: ignore[arg-type]
    return Answer(
        found["refused"] or found["answer"],
        {"done": "done", "refused": "refused"}.get(found["status"], "error"),  # type: ignore[arg-type]
        charts=charts,
        queries=[Query("shop", sql) for sql in found["sqls"]],
    )


def _end(work: asyncio.subprocess.Process) -> None:
    """Stop the process that this file started, with the `claude` command it may be waiting for."""
    if work.returncode is not None:
        return
    try:
        if sys.platform == "win32":
            work.kill()
        else:
            os.killpg(work.pid, 9)
    except ProcessLookupError:
        pass
