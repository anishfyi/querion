"""Helpers: analysts with one job each, at work at the same time for one question."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from querion.brain.base import Bounds, Brain, BrainError, Result, Spent, Tool
from querion.desk import Desk
from querion.tools import about, safely, shape
from querion.types import Event

HELPER = """\
You are a helper on a larger question. Do only the job you are given, with as few reads as it takes, and report to the lead analyst, not to the person who asked.
Report what you found in at most eight short lines: each finding with its figure, its period and the name of the result it stands in, such as t4. Say what you couldn't find out.
"""


def helpers(
    brain: Brain, desk: Desk, system: list[str], tools: Callable[[], list[Tool]], *, model: str, effort: str, at_once: int, dollars: float, spent: Spent,
) -> Tool:
    """The tool that sends them out. They read under the same role, and their results land on the same desk."""
    gate = asyncio.Semaphore(max(1, at_once))

    async def one(name: str, job: str) -> str:
        async with gate:
            await desk.tell(Event("agent", name, {"state": "started", "job": job}))
            talk = await brain.talk([*system, HELPER], tools(), model=model, effort=effort)
            state = "failed"
            try:
                turn = await talk.say(job, _quiet, Bounds(steps=10, dollars=dollars))
                spent.add(turn.spent)
                state = "done"
                return f"## {name}\n{turn.text or 'Found nothing to report.'}"
            except BrainError as exc:
                return f"## {name}\nThis helper stopped: {exc}"
            finally:
                await desk.tell(Event("agent", name, {"state": state}))
                await talk.close()

    async def send(a: dict[str, Any]) -> Result:
        jobs = a["jobs"]
        await desk.tell(Event("status", f"{len(jobs)} helpers are at work"))
        reports = await asyncio.gather(*(one(j["name"], j["job"]) for j in jobs))
        return Result("\n\n".join(reports) + "\n\nTheir results are on your desk under the names they give. Check what doesn't fit together.")

    return Tool(
        "helpers", "Send out helpers that work at the same time, one job each. For broad questions with separate parts, such as a full review "
        "of the month: sales, customers, returns, marketing. Each helper sees the same data but not this conversation, so write each job so "
        "that it stands on its own, with the exact period.",
        shape(["jobs"], jobs={"type": "array", "minItems": 2, "maxItems": 8, "items": shape(
            ["name", "job"], name=about("Two or three words, shown to the person"), job=about("The full task with its period"))}), safely(send))


async def _quiet(_: str) -> None:
    return None
