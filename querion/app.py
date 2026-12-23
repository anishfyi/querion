"""Querion itself: one object that holds the sources, the mind and the analyst.

Every channel, the web page, the command line and the call agent use only this:

    app = await Querion.open(config)
    answer = await app.ask(Question("How was last week?", person), on_event)
    await app.close()
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import importlib
import logging
import secrets
import time
from collections import OrderedDict
from typing import Any

from querion import words
from querion.analyst import answer, headline
from querion.brain import base as brains
from querion.brain.base import Bounds, Brain, BrainError, Spent, Talk, Tool
from querion.config import Config
from querion.desk import Desk, beginning, show
from querion.guard.access import Access
from querion.library import Library
from querion.mind.drafts import finish, private, settle
from querion.mind.meaning import Meaning
from querion.mind.periods import Calendar
from querion.mind.pulse import Pulse
from querion.mind.reads import sight
from querion.mind.skills import Skills
from querion.mind.skills import sight as may_see
from querion.mind.store import Store
from querion.mindtools import calculating, figures_now, playbooks, remembering, scheduling
from querion.outputs import figures
from querion.sources.base import SourceError
from querion.swarm import helpers
from querion.tools import quiet, reading, showing
from querion.types import Answer, Event, File, OnEvent, Person, Question, Report

log = logging.getLogger("querion")

_THREADS = 200              # conversations kept open
_IDLE = 2 * 3600.0          # seconds before a quiet one is put away; its words stay in the store
_FULL = 150_000             # tokens at which a talk starts afresh from its last turns
_BACK = 6                   # turns it then takes along


class _Thread:
    def __init__(self, key: str, desk: Desk, bench: Any) -> None:
        self.key, self.desk, self.bench = key, desk, bench
        self.talk: Talk | None = None
        self.turns: list[tuple[str, str]] = []
        self.question: Question | None = None
        self.size = 0
        self.used = time.monotonic()
        self.told_at = 0.0          # when the key figures in this talk were read
        self.lock = asyncio.Lock()
        self.task: asyncio.Task[Answer] | None = None

    async def close(self) -> None:
        if self.talk:
            await self.talk.close()
            self.talk = None
        close = getattr(self.bench, "close", None)
        if close:
            await close()


class Querion:
    def __init__(self, config: Config, library: Library, brain: Brain, bench: Any = None) -> None:
        self.config, self.library, self.brain = config, library, brain
        self.store = Store.from_config(config)
        self.meaning = Meaning.from_config(config)
        self.calendar = Calendar.from_config(config)
        self.pulse = Pulse(self)
        self.skills = Skills.from_config(config)
        self.scheduler: Any = None                      # set by whoever keeps Querion running
        self._bench = bench or _workbench
        self._threads: OrderedDict[str, _Thread] = OrderedDict()

    @classmethod
    async def open(cls, config: Config) -> Querion:
        config.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        if config.outputs.get("numbers"):
            figures.use(str(config.outputs["numbers"]))
        app = cls(config, Library(config), brains.make(config.brain))
        await asyncio.gather(app.library.open(), app.store.open())
        await app.pulse.recover()
        app.pulse.start()
        return app

    async def ask(self, question: Question, on_event: OnEvent | None = None) -> Answer:
        """Answer one question. Never raises for a bad question; the Answer says what went wrong."""
        began = time.perf_counter()
        try:
            thread = await self._thread(question)
        except Exception as exc:                    # a full disk, or no room for one more talk
            log.error("A talk couldn't be opened: %s: %s", type(exc).__name__, str(exc)[:500])
            return _short("I can't start on this right now. Try again in a minute.", "error")
        async with thread.lock:
            thread.task = asyncio.create_task(self._answer(thread, question, on_event))
            try:
                async with asyncio.timeout(self.config.limits.answer_seconds):
                    found = await asyncio.shield(thread.task)
            except TimeoutError:
                await _end(thread.task)
                found = _short("This took longer than I may spend on one question. Ask for a shorter period or one part of it.", "error")
            except asyncio.CancelledError:
                stopped = thread.task.cancelled()
                await _end(thread.task)
                if not stopped:                     # the caller went away, not the person who said stop
                    raise
                found = _short("Stopped.", "stopped")
            except BrainError as exc:
                found = _short(str(exc), "error")
            except Exception as exc:                # the person gets one plain line, the log gets the rest
                found = _short("Something went wrong on my side while working on this. Try again.", "error")
                log.error("A question failed: %s: %s", type(exc).__name__, str(exc)[:500])
            finally:
                thread.task = None
                thread.used = time.monotonic()
        found.seconds = time.perf_counter() - began
        await self._keep(question, found)
        return found

    async def _keep(self, question: Question, found: Answer) -> None:
        """Write it down for the next conversation and for the log. A full disk must not cost the answer."""
        try:
            await self.store.log_answer(question, found)
            if found.status in ("done", "unsure"):
                await self.store.add_turn(_name(question), question.text, found.text, person=question.person)
        except Exception as exc:
            log.warning("The answer couldn't be kept: %s", type(exc).__name__)

    async def stop(self, thread: str) -> bool:
        """Stop the work on a thread. True when there was some."""
        found = [t for k, t in self._threads.items() if k.partition("\n")[0] == thread and t.task and not t.task.done()]
        for t in found:
            assert t.task is not None
            t.task.cancel()
        return bool(found)

    async def forget(self, thread: str) -> None:
        """Start the thread afresh."""
        for key in [k for k in self._threads if k.partition("\n")[0] == thread]:
            await self._threads.pop(key).close()
        await self.store.forget(thread)

    async def close(self) -> None:
        await self.pulse.stop()
        for thread in self._threads.values():
            if thread.task:
                await _end(thread.task)
            await thread.close()
        self._threads.clear()
        await self.library.close()
        await self.brain.close()
        await self.store.close()

    # One question

    async def _answer(self, thread: _Thread, question: Question, on_event: OnEvent | None) -> Answer:
        desk = thread.desk
        desk.begin(on_event)
        thread.question = question
        done = await settle(self, question)
        if done:
            thread.turns.append((question.text, done.text))
            thread.size = _FULL + 1                     # the next question opens a talk that knows it
            return done
        access = Access.of(question.person, self.config)
        spent = Spent()
        limits = self.config.limits
        if thread.talk is None or thread.size > _FULL:
            await self._open_talk(thread, question, access, spent)
        files = await self._take_files(thread, question)
        desk.known.say(question.text)
        message = await self._message(thread, question, access, files)
        assert thread.talk is not None
        found = await answer(thread.talk, desk, message, spoken=question.spoken, bounds=Bounds(limits.steps, limits.dollars_per_answer), spent=spent)
        await finish(self, question, found)
        thread.turns.append((question.text, found.text))
        del thread.turns[:-50]
        return found

    async def _message(self, thread: _Thread, question: Question, access: Access, files: str) -> str:
        """The question with everything that is already known about it, so that it often needs no further read."""
        desk, text = thread.desk, question.text.strip()[:8000]
        lines = [f"<now>{words.now(self.config)}</now>"]
        if question.person.name:
            lines.append(f"<asked-by>{quiet(question.person.name)}</asked-by>")
        periods = self.pulse.dates(text, access)
        if periods:
            lines.append(f"<periods>{'; '.join(periods)}</periods>")
        if self.pulse.read_at > thread.told_at:
            found = self.pulse.text(access)
            if found:
                desk.place(figures_now(self.pulse.readings(access)))
                desk.known.say(found)
                lines.append(f"<key-figures>\n{quiet(found)}\n</key-figures>")
            thread.told_at = self.pulse.read_at
        facts = await self.store.recall(text, person=question.person if private(question) else "", limit=5)
        if facts:
            told = "\n".join(f"- {f.text}" for f in facts)
            desk.known.say(told)
            lines.append(f"<remembered>\n{quiet(told)}\n</remembered>")
        ready = await self._read_ahead(thread, text, access)
        if ready:
            lines.append(f"<read-for-you>\n{quiet(ready)}\n</read-for-you>")
        if files:
            lines.append(f"<files>{quiet(files)}</files>")
        return "\n".join([*lines, text])

    async def _read_ahead(self, thread: _Thread, text: str, access: Access) -> str:
        """When the question is one the company has a checked query for, run it before the model is even asked."""
        self.meaning.refresh()
        match = self.meaning.answer(text)
        if match is None or sight(self, access)(match.item) is None:
            return ""
        item = match.item
        name = item.name if match.kind == "metric" else item.question
        try:
            sql = self.meaning.query(match, self.library.shelves[item.source].source.dialect)
            await thread.desk.tell(Event("status", f"Reading {name[:1].lower() + name[1:]}"))
            table = await thread.desk.add(await self.library.read(access, item.source, sql), name)
            await thread.bench.load(table, table.id)
        except Exception as exc:                    # the analyst can still read it another way
            log.info("Reading ahead failed: %s", type(exc).__name__)
            return ""
        when = f", {match.period.label}" if match.period else ""
        return f"{name}{when}{f', in {item.unit}' if getattr(item, 'unit', '') else ''}\n{show(table)}"

    async def _open_talk(self, thread: _Thread, question: Question, access: Access, spent: Spent) -> None:
        if thread.talk:
            await thread.talk.close()
        settings, desk = self.config.brain, thread.desk
        names = self.library.names(access)
        found = await asyncio.gather(*(self.library.tables(access, n) for n in names), return_exceptions=True)
        tables = {n: t for n, t in zip(names, found) if not isinstance(t, BaseException)}
        told = words.company(self.config, self.library, access, tables, self.meaning.prompt(may=sight(self, access)),
                             "" if question.spoken else self.skills.prompt(may=may_see(self, access)))
        desk.known.say(told)
        system = [words.RULES + (words.SPOKEN if question.spoken else ""), told]
        model = settings.fast_model if question.spoken else settings.model
        effort = "low" if question.spoken else settings.effort

        def reads(charts: bool = False) -> list[Tool]:
            return [*reading(self.library, access, desk, thread.bench, charts=charts), calculating(desk, thread.bench)]


        def heard() -> str:
            return "\n".join([thread.question.text if thread.question else "", *(q for q, _ in thread.turns)])
        tools = [*reads(True), *showing(desk, None if question.spoken else self._make_file(thread), self.config.company),
                 *remembering(self, lambda: thread.question or question, heard)]
        if self.scheduler:
            tools.append(scheduling(self, lambda: thread.question or question, heard))
        if not question.spoken:
            tools.append(playbooks(self, access))
            tools.append(helpers(self.brain, desk, system, reads, model=settings.fast_model, effort="medium", at_once=self.config.limits.helpers,
                                 dollars=self.config.limits.dollars_per_answer / 4, spent=spent))
        if not thread.turns:                        # the server was restarted, or the thread was put away
            kept = await self.store.turns(_name(question), _BACK, role=question.person.role)
            thread.turns = [(t.question, t.answer) for t in kept]
            desk.known.say("\n".join(t.answer for t in kept))
        thread.talk = await self.brain.talk(system, tools, model=model, effort=effort, before=thread.turns[-_BACK:], live=True)
        thread.size, thread.told_at = 0, 0.0

    def _make_file(self, thread: _Thread) -> Any:
        async def build(kind: str, report: Report) -> File:
            assert thread.question is not None
            module = importlib.import_module(f"querion.outputs.{kind}")
            folder = thread.desk.folder / secrets.token_hex(6)      # two files with one title must not become one
            folder.mkdir(parents=True, exist_ok=True)
            options = self.file_options(kind, thread.question.person)
            if kind == "powerbi":
                options["tables"] = [thread.desk.get(s.chart.table) for s in report.sections if s.chart and s.chart.table]
            return await asyncio.to_thread(functools.partial(module.build, report, folder, **options))
        return build

    def file_options(self, kind: str, person: Person) -> dict[str, Any]:
        """What a file needs beside the report. A Power BI project carries the metrics this person may see as measures. Only
        someone who manages Querion gets one that reads the sources itself, since it names their servers and tables."""
        if kind != "powerbi":
            return {}
        from querion.outputs import powerbi
        access = Access.of(person, self.config)
        may = sight(self, access)
        metrics = [m for m in self.meaning.metrics if may(m) is not None]
        return {"metrics": metrics, "connect": powerbi.connections(self.config.sources) if access.role.manage else None,
                "numbers": str(self.config.outputs.get("numbers") or ""), "week_starts": self.config.week_starts,
                "year_starts": self.config.year_starts}

    async def _take_files(self, thread: _Thread, question: Question) -> str:
        """Files that came with the question become results like any other."""
        out = []
        for file in question.files:
            try:
                found = await thread.bench.load_file(file.path, file.name.rsplit(".", 1)[0])
                for info in found:
                    start = await thread.bench.query(f"SELECT * FROM {info.name}", limit=self.config.limits.rows)
                    title = file.name if len(found) == 1 else f"{file.name}, {info.name.replace('_', ' ')}"
                    table = await thread.desk.add(start, title)
                    await thread.bench.rename(info.name, table.id)          # with all its rows, under the name the analyst uses
                    thread.desk.whole.add(table.id)
                    rows = info.rows if info.rows is not None else len(table.rows)
                    long = f"{rows:,} row{'' if rows == 1 else 's'}"
                    out.append(f"{title} is {table.id}, with {long}. Total and read it with combine. It starts like this:\n{beginning(table)}")
            except Exception as exc:                # a broken file is told to the analyst, who tells the person
                log.info("A file couldn't be read: %s: %s", type(exc).__name__, str(exc)[:300])
                out.append(f"{file.name} couldn't be read" + (f": {str(exc)[:200]}" if isinstance(exc, SourceError) else ""))
        return "\n\n".join(out)

    # Conversations

    async def _thread(self, question: Question) -> _Thread:
        """A thread belongs to one role, so what one person may see never reaches another through the talk."""
        name = _name(question)
        key = f"{name}\n{question.person.role}\n{'spoken' if question.spoken else ''}"
        thread = self._threads.get(key)
        if thread is None:
            await self._make_room()
            folder = self.config.home / "files" / _safe(name)
            thread = self._threads[key] = _Thread(key, Desk(folder), self._bench())
        self._threads.move_to_end(key)
        return thread

    async def _make_room(self) -> None:
        now = time.monotonic()
        for key, thread in list(self._threads.items()):
            if thread.task is None and not thread.lock.locked() and (now - thread.used > _IDLE or len(self._threads) >= _THREADS):
                with contextlib.suppress(Exception):        # one that can't be tidied up mustn't cost the next question
                    await self._threads.pop(key).close()


def _workbench() -> Any:
    from querion.workbench import Workbench
    return Workbench()


def _name(question: Question) -> str:
    return question.thread or f"{question.person.channel}:{question.person.id}"


def _short(text: str, status: Any) -> Answer:
    return Answer(text, status, headline(text))


async def _end(task: asyncio.Task[Any]) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in name)[:80] or "thread"


__all__ = ["Querion"]
