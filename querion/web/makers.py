"""Files made from an answer, for the page and for other agents, and who the owner is."""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from querion.config import Config
from querion.types import Answer, File, Person, Report, new_id
from querion.web import desk, shapes


@dataclass(frozen=True)
class Kind:
    module: str
    words: str
    ends: tuple[str, ...]


KINDS = {
    "slides": Kind("querion.outputs.slides", "a deck", (".pptx",)),
    "excel": Kind("querion.outputs.excel", "a spreadsheet", (".xlsx",)),
    "powerbi": Kind("querion.outputs.powerbi", "a Power BI project", (".zip", ".pbip")),
    "dashboard": Kind("querion.outputs.dashboard", "a dashboard", (".html",)),
}


def can(kind: str) -> bool:
    try:
        return importlib.util.find_spec(KINDS[kind].module) is not None
    except ImportError:
        return False


async def build(kind: str, report: Report, folder: Path, **options: Any) -> File:
    if not can(kind):
        raise desk.Missing(f"This version of Querion can't make {KINDS[kind].words}.")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)       # noqa: ASYNC240  # a moment on the local disk

    def work() -> Any:
        return importlib.import_module(KINDS[kind].module).build(report, folder, **options)
    made = await asyncio.to_thread(work)
    return await made if inspect.isawaitable(made) else made


def set_apart(file: File, folder: Path) -> Path:
    """A copy of a finished file in a new folder of its own, since the analyst names files by their title and writes over old ones."""
    own = folder / new_id("m_")
    own.mkdir(parents=True, mode=0o700)
    return Path(shutil.copyfile(file.path, own / Path(file.path).name))


def options(kind: str, app: Any, person: Person) -> dict[str, Any]:
    """What the app adds to a file. A Power BI project carries the metrics that this person may see."""
    made = getattr(app, "file_options", None)
    return made(kind, person) if made else {}


async def from_answer(kind: str, answer: Answer, question: str, app: Any, person: Person) -> File:
    kept = {**shapes.answer(answer, []), "question": question}
    return await build(kind, shapes.report(kept, app.config.company), app.config.home / "made" / new_id(), **options(kind, app, person))


# The owner: the person whose computer or server this is

def owner_role(config: Config) -> str:
    roles = config.roles
    return "owner" if "owner" in roles and roles["owner"].manage else next((n for n, r in roles.items() if r.manage), "owner")


def owner_name(config: Config) -> str:
    known = next((m for m in config.members if m.ids.get("web") == "owner"), None)
    managers = [m for m in config.members if m.role in config.roles and config.roles[m.role].manage]
    return known.name if known else managers[0].name if len(managers) == 1 else "Owner"
