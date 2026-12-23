"""One process for all chat apps.

A channel hands over a Question with a Reply. The gateway decides whether it gets
an answer: is it a repeat, is Querion meant, may this person ask, is it a command,
is the thread busy, is the day's limit reached. Then it asks Querion, cleans what
comes back, and passes it to the Reply. A channel that fails is started again
without troubling the others.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import random
import re
import secrets
import time
from collections import OrderedDict, deque
from collections.abc import Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.routing import Route

from querion.channels import TITLES, load
from querion.channels import format as fmt
from querion.channels.base import Channel, Reply
from querion.channels.kit import ChannelError, Redactor, safe_name
from querion.channels.people import People, Store, Tally, Waiting, asked_on_the_page, asked_today, everywhere, now, sees_nothing
from querion.config import Config
from querion.types import Answer, Event, File, Person, Question, new_id

log = logging.getLogger("querion.gateway")

QUEUE = 5                          # questions that may wait in one thread
OLD = 6 * 3600.0                   # after a long time away, older messages are left alone
BIGGEST_FILE = 25 * 1024 * 1024
KEEP_FILES = 7 * 86400.0
LINK_LIFE = 3 * 86400


@dataclass
class Where:
    """What only the app knows about a message. The defaults fit a direct chat."""

    private: bool = True           # nobody else reads the answer
    chat: str = ""                 # the group, to find its role in the settings
    named: bool = True             # in a group: Querion was named or replied to
    delivery: str = ""             # the app's id for this message; a repeat is ignored
    sent: float = 0.0              # when it was written, in Unix seconds
    outsider: bool = False         # a guest, or somebody from another company
    also: tuple[str, ...] = ()     # other ids of the same person
    sure: bool = True              # False when the app only hints at who writes; such a person can't approve anybody


@dataclass
class Work:
    """One thread: what is being answered and what waits."""

    question: Question | None = None
    task: asyncio.Task[Answer] | None = None
    stopping: bool = False
    waiting: deque[asyncio.Future[bool]] = field(default_factory=deque)


@dataclass
class Health:
    state: str = "starting"        # "working", "waiting" or "off"
    problem: str = ""
    note: str = ""                 # something the owner should know while the app works
    since: float = 0.0
    restarts: int = 0


COMMANDS = {
    "new": ("new", "new chat", "reset", "start over", "forget"),
    "stop": ("stop", "cancel"),
    "status": ("status",),
    "metrics": ("metrics",),
    "schedule": ("schedule", "schedules"),
    "help": ("help", "start"),
    "sql": ("sql", "show the sql", "show sql", "show the query"),
}

HELP = """Ask me about your data in your own words, for example "How was last week?" or "Why did orders fall in Pune?"

You can also send me a CSV or Excel file and ask about it.

- **new** starts a fresh conversation
- **stop** ends what I'm working on
- **status** shows what I'm doing and how many questions you have left today
- **metrics** lists the numbers I know
- **schedule** lists the reports I send on their own
- **show the SQL** shows how I got the last answer"""


APART = "The people in this group may see different data, and there is nothing that all of them may see. Ask me in a direct message."


async def channel_members(channel: Channel, chat: str, ids: list[str]) -> set[str] | None:
    """Which of these ids are in a chat, or None when the app doesn't say. A channel that can tell has `async def among(chat, ids)`."""
    among = getattr(channel, "among", None)
    found = await asyncio.wait_for(among(chat, ids), 5) if among and chat else None
    return None if found is None else set(found)


def command(text: str) -> tuple[str, str]:
    """The command and the words after it, or ("", ""). Only a message that is nothing else counts."""
    words = re.sub(r"^[/!](\w+)(?:@\w+)?", r"\1", text.strip())
    bare = re.sub(r"\s+", " ", words).strip(" .!").lower()
    for name, spellings in COMMANDS.items():
        if bare in spellings:
            return name, ""
    match = re.fullmatch(r"(?i)(approve|refuse)\s+([A-Z0-9][A-Z0-9\- ]{4,14}?)(?:\s+as\s+([\w \-]+))?", words.strip(" ."))
    if match and len(re.sub(r"[^A-Za-z0-9]", "", match.group(2))) == 8:
        return match.group(1).lower(), f"{match.group(2)}\n{match.group(3) or ''}"
    return "", ""


class Gateway:
    first_wait = 1.0
    longest_wait = 300.0

    def __init__(self, app: Any, config: Config, store: Store) -> None:
        self.app = app
        self.config = config
        self.store = store
        self.scheduler: Any = None                    # set by whoever starts the Scheduler, for the `schedule` command
        self.people = People(config, store)
        self.hosts = fmt.own_hosts(str(config.web.get("address") or ""))
        self.redactor = Redactor(config.channels)
        self.channels: dict[str, Channel] = {}
        self.health: dict[str, Health] = {}
        self._work: dict[str, Work] = {}
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._last: OrderedDict[str, Answer] = OrderedDict()
        self._jobs: set[asyncio.Task[Any]] = set()
        self._there: dict[tuple[str, str], tuple[float, set[str] | None]] = {}          # who is in a group, for a minute
        self._blind: dict[str, str] = {}                  # why an app didn't say it
        self._counting = asyncio.Lock()
        for name, settings in config.channels.items():
            settings = settings or {}
            if settings.get("on") is False:
                continue
            self.health[name] = Health()
            try:
                self.channels[name] = load(name)(self, settings)
            except ChannelError as exc:
                self.health[name] = Health("off", str(exc), time.time())
                log.error("%s is off. %s", TITLES.get(name, name), exc)
        self.redactor.watch("querion", "aiogram", "aiohttp", "slack_bolt", "slack_sdk", "microsoft_teams", "discord", "httpx", "httpx2")

    # Questions

    async def handle(self, question: Question, reply: Reply, where: Where | None = None) -> None:
        """Answer one question, or say why not. Returns when the reply is out."""
        where = where or Where()
        if self._repeated(question.channel, where.delivery):
            return
        if not where.private and not where.named:
            return
        if where.sent and time.time() - where.sent > OLD:
            log.info("Left a message from %s alone that is more than %d hours old", question.channel, OLD // 3600)
            return
        question.text = question.text.strip()
        person = question.person
        if not person.role:                            # only code that has checked a sign-in sets a role, never a chat app
            known = await self.people.find(person.channel, (person.id, *where.also), outsider=where.outsider)
            if known is None:
                await self._stranger(person, reply, where)
                return
            person.role, person.name = known.role, known.name or person.name
        if not question.text and not question.files:
            return
        if not where.private:                          # before the commands, because their answers are read by everybody too
            whole = person.role
            person.role = await self.group_role(person.role, person.channel, where.chat)
        name, rest = command(question.text) if not question.files else ("", "")
        if name:
            answer = await self._command(name, rest, question, where)
            if answer:
                await self._deliver(reply, answer, question)
            return
        if not where.private and sees_nothing(self.config.roles[person.role]) and not sees_nothing(self.config.roles[whole]):
            await self._deliver(reply, Answer(APART, status="refused"), question)
            return
        question.text = self._numbered(question)
        if not await self._count(question):
            await self._deliver(reply, Answer(
                f"You have asked {self.config.limits.per_day:,} questions today, which is the limit. You can ask again tomorrow.",
                status="refused"), question)
            return
        failed = False
        try:
            failed = await self._in_turn(question, reply)
        finally:
            Tally.of(self.store).end(question.id, give_back=failed)

    def _repeated(self, channel: str, delivery: str) -> bool:
        if not delivery:
            return False
        key = f"{channel}:{delivery}"
        if key in self._seen:
            return True
        self._seen[key] = None
        while len(self._seen) > 20_000:
            self._seen.popitem(last=False)
        return False

    def _numbered(self, question: Question) -> str:
        """Apps without buttons list the follow-ups by number, so "2" asks the second one."""
        last = self._last.get(question.thread)
        if last and re.fullmatch(r"[1-9]", question.text) and int(question.text) <= len(last.next):
            return last.next[int(question.text) - 1]
        return question.text

    async def group_role(self, role: str, channel: str, chat: str) -> str:
        """What everybody in this group may see. Who is there is asked once a minute."""
        app = self.channels.get(channel)
        there = None
        if app is not None:
            at, there = self._there.get((channel, chat), (0.0, None))
            if time.monotonic() - at > 60 or at == 0.0:
                try:
                    there = await channel_members(app, chat, await self.people.ids(channel))
                    if self.health[channel].note == self._blind.pop(channel, None):
                        self.health[channel].note = ""                 # the owner has given the missing right
                except Exception as exc:
                    log.info("%s didn't say who is in %s: %s", TITLES.get(channel, channel), chat, self.safe(exc))
                    if isinstance(exc, ChannelError):
                        self._blind[channel] = self.health[channel].note = str(exc)
                    there = None
                if len(self._there) > 2000:
                    self._there.clear()
                self._there[channel, chat] = (time.monotonic(), there)
        return await self.people.group_role(role, channel, chat, there)

    async def _count(self, question: Question) -> bool:
        """Count a question before its work starts, or say no. Two at the same moment can't both take the last one."""
        limit = self.config.limits.per_day
        if not limit:
            return True
        async with self._counting:
            if await self.used(question.person) >= limit:
                return False
            Tally.of(self.store).begin(question.id, question.person)
            return True

    async def used(self, person: Person) -> int:
        """One person has one limit, also when they ask in several apps and on the web page."""
        same = everywhere(self.config, person)
        page = next((p for p in same if p.channel == "web"), None)
        ended = int(await now(self.store.used_today(page)) or 0) if page else 0
        apps = await asked_today(self.store, [p for p in same if p is not page])
        return apps + (max(ended, asked_on_the_page(self.config, page.id)) if page else 0)

    async def _in_turn(self, question: Question, reply: Reply) -> bool:
        """One question at a time in a thread, in the order they came. True when Querion failed and had counted the question."""
        work = self._work.setdefault(question.thread, Work())
        if work.question is not None:
            if len(work.waiting) >= QUEUE:
                await self._note(reply, f"{QUEUE} questions are already waiting here. Send this one again when I've caught up.")
                return False
            turn: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
            work.waiting.append(turn)
            place = len(work.waiting)
            sending = work.task is not None and work.task.done()      # the answer is there and only its chart is on the way
            if place > 1:
                await self._note(reply, f"I'm still working. {place - 1} {'question is' if place == 2 else 'questions are'} before this one.")
            elif not sending:
                await self._note(reply, "I'm still on your last question. This one is next.")
            if not await turn:
                return False
        work.question = question
        try:
            return await self._answer(question, reply, work)
        finally:
            work.question, work.task, work.stopping = None, None, False
            while work.waiting:
                turn = work.waiting.popleft()
                if not turn.done():
                    work.question = question            # keeps the place until the next one takes over
                    turn.set_result(True)
                    break
            else:
                self._work.pop(question.thread, None)

    async def _answer(self, question: Question, reply: Reply, work: Work) -> bool:
        cleaner = fmt.Cleaner(self.hosts)
        shown = ""

        async def on_event(event: Event) -> None:
            nonlocal cleaner, shown
            if event.kind == "text":
                new = cleaner.feed(event.text)
                shown += new
                event = Event("text", new)
                if not new:
                    return
            elif event.kind == "correction":
                cleaner = fmt.Cleaner(self.hosts)
                shown = cleaner.feed(event.text + " ").rstrip()
                event = Event("correction", shown)
            try:
                await reply.event(event)
            except Exception as exc:
                log.info("Progress was not shown on %s: %s", question.channel, self.safe(exc))

        try:
            await reply.start()
        except Exception as exc:
            log.warning("The start was not shown on %s: %s", question.channel, self.safe(exc))
        work.task = asyncio.create_task(self.app.ask(question, on_event))
        limit = self.config.limits.answer_seconds * 1.5 + 30
        failed = False
        try:
            answer = await asyncio.wait_for(asyncio.shield(work.task), limit)
            failed = answer.status == "error"           # the analyst wrote this one down, so it is in the store's count
        except asyncio.CancelledError:
            work.task.cancel()
            if not work.stopping:
                raise                                   # Querion itself is closing
            answer = self._stopped(shown)
        except TimeoutError:
            work.task.cancel()
            await now(self.app.stop(question.thread))
            answer = Answer("This took too long, so I stopped. Try a shorter period or one part of the question.", status="error")
        except Exception:
            log.exception("Question %s failed", question.id)
            answer = Answer("Something went wrong on my side. Ask again, and if it happens twice, tell the owner this number: "
                            f"{question.id}", status="error")
        if work.stopping and (answer.status == "done" or (answer.status == "stopped" and shown.strip() not in answer.text)):
            answer = self._stopped(shown)                # what people have read already stays
        self._remember(question.thread, answer)
        await self._deliver(reply, answer, question)
        return failed

    @staticmethod
    def _stopped(shown: str) -> Answer:
        shown = shown.strip()
        return Answer(f"{shown}\n\nStopped." if shown else "Stopped.", status="stopped")

    def _remember(self, thread: str, answer: Answer) -> None:
        self._last[thread] = answer
        self._last.move_to_end(thread)
        while len(self._last) > 500:
            self._last.popitem(last=False)

    async def _deliver(self, reply: Reply, answer: Answer, question: Question) -> None:
        try:
            await reply.finish(fmt.clean_answer(answer, self.hosts))
        except Exception as exc:
            log.error("The answer to %s could not be delivered on %s: %s", question.id, question.channel, self.safe(exc))

    async def _note(self, reply: Reply, text: str) -> None:
        note = getattr(reply, "note", None)
        try:
            await (note(text) if note else reply.finish(Answer(text)))
        except Exception as exc:
            log.info("A note was not shown: %s", self.safe(exc))

    async def stop(self, thread: str) -> bool:
        """Stop the work on a thread, and drop what waits there."""
        work = self._work.get(thread)
        if work is None or work.question is None:
            return False
        for turn in work.waiting:
            if not turn.done():
                turn.set_result(False)
        work.waiting.clear()
        work.stopping = True
        task = work.task
        with contextlib.suppress(Exception):
            await now(self.app.stop(thread))
        if task and not task.done():
            await asyncio.wait({task}, timeout=3)       # it may end by itself with a tidy answer
            task.cancel()
        return True

    # Strangers

    async def _stranger(self, person: Person, reply: Reply, where: Where) -> None:
        if not where.private:
            if self._told_group(person):
                await self._note(reply, "I don't know you yet. Write to me in a direct message to get access.")
            return
        waiting, speak = await self.people.ask(person.channel, person.id, person.name)
        if not speak or waiting is None:
            return
        await self._note(reply, f"I don't know you yet. Your code is **{waiting.code}**. Send it to the person who runs Querion at "
                                f"{self.config.company}. It works for one hour.")
        await self._tell_owners(waiting)

    def _told_group(self, person: Person) -> bool:
        key = f"stranger:{person.channel}:{person.id}:{int(time.time() // 3600)}"
        return not self._repeated("gateway", key)

    async def remark(self, channel: str, text: str) -> None:
        """Something the owner has to do. It goes to them once an hour at most, and into the status."""
        self.health.setdefault(channel, Health()).note = text
        if self._repeated("gateway", f"remark:{channel}:{text}:{int(time.time() // 3600)}"):
            return
        log.warning("%s: %s", TITLES.get(channel, channel), text)
        for app, id in self.people.owners(channel):
            with contextlib.suppress(Exception):
                await self.send(app, id, Answer(text))

    async def _tell_owners(self, waiting: Waiting) -> None:
        roles = self.people.choices()[:2]
        app = TITLES.get(waiting.channel, waiting.channel)
        name = fmt.literal(waiting.name) + (f" ({fmt.literal(waiting.id)})" if waiting.channel in ("whatsapp", "telegram") else "")
        answer = Answer(f"{name} on {app} wants to use Querion. The code is **{waiting.code}**.",
                        next=[*(f"Approve {waiting.code} as {role}" for role in roles), f"Refuse {waiting.code}"])
        for channel, id in self.people.owners(waiting.channel):
            try:
                await self.send(channel, id, answer)
            except Exception as exc:
                log.warning("The owner could not be told on %s: %s", channel, self.safe(exc))

    async def _welcome(self, waiting: Waiting) -> None:
        with contextlib.suppress(Exception):
            await self.send(waiting.channel, waiting.id, Answer('You\'re in. Ask me something, for example "How was last week?"'))

    async def _watch_codes(self) -> None:
        """Greet people whose code was approved from the command line, which is another process."""
        before: dict[str, Waiting] = {}
        while True:
            await asyncio.sleep(5)
            after = {w.code: w for w in await self.people.waiting()}
            for code, waiting in before.items():
                used = code not in after and waiting.expires > time.time()
                if used and await self.people.find(waiting.channel, [waiting.id], outsider=True):
                    await self._welcome(waiting)
            before = after

    # Commands

    async def _command(self, name: str, rest: str, question: Question, where: Where) -> Answer | None:
        role = self.config.roles.get(question.person.role)
        manage = bool(role and role.manage)
        if name == "help":
            text = HELP
            if manage:
                text += "\n- **approve CODE as ROLE** lets somebody in"
            return Answer(text)
        if name == "new":
            await self.stop(question.thread)
            await now(self.app.forget(question.thread))
            self._last.pop(question.thread, None)
            return Answer("Done. This is a fresh conversation.")
        if name == "stop":
            return None if await self.stop(question.thread) else Answer("Nothing is running here.")
        if name in ("approve", "refuse"):
            if not where.private:
                return Answer("Do that in a direct message to me.", status="refused")
            if not manage:
                return Answer("Only an owner can do that.", status="refused")
            if not where.sure:
                return Answer("Do that in another app or with `querion approve`. Here I can't be certain who writes.", status="refused")
            code, _, role_name = rest.partition("\n")
            by = f"{question.person.channel}:{question.person.id}"
            try:
                if name == "refuse":
                    person = await self.people.refuse(code, by)
                    return Answer(f"{fmt.literal(person.name)} was not let in.")
                person = await self.people.approve(code, role_name, by)
            except ChannelError as exc:
                return Answer(str(exc), status="refused")
            await self._welcome(person)
            return Answer(f"{fmt.literal(person.name)} can now ask me on {TITLES.get(person.channel, person.channel)}.")
        if name == "sql":
            return self._sql(question.thread)
        if name == "status":
            return Answer(await self._status(question, manage))
        if name == "metrics":
            return Answer(self._metrics(question.person))
        if not where.private:
            return Answer("Ask me that in a direct message. The list has your own reports, and everybody here would read it.")
        return Answer(await self._schedules(question, manage))

    def _sql(self, thread: str) -> Answer:
        last = self._last.get(thread)
        if last is None or not last.queries:
            return Answer("There is no query to show for the last answer here.")
        blocks = []
        for q in last.queries[:6]:
            sql = q.text.strip().replace("```", "")
            blocks.append(f"On {q.source}, {q.rows:,} {'row' if q.rows == 1 else 'rows'}:\n\n```sql\n{sql}\n```")
        more = f"\n\n{len(last.queries) - 6} more queries are not shown." if len(last.queries) > 6 else ""
        return Answer("\n\n".join(blocks) + more)

    async def _status(self, question: Question, manage: bool) -> str:
        work = self._work.get(question.thread)
        lines = [f'I\'m working on "{fmt.cut(work.question.text, 120)}".' if work and work.question else "I'm ready for a question."]
        limit = self.config.limits.per_day
        if limit:
            used = await self.used(question.person)
            lines.append(f"You have {max(0, limit - used):,} of {limit:,} questions left today.")
        if manage:
            words = {"working": "working", "starting": "starting", "waiting": "trying again", "off": "off"}
            for name, health in self.health.items():
                more = health.problem or health.note
                lines.append(f"- {TITLES.get(name, name)}: {words[health.state]}" + (f". {more}" if more else ""))
        return "\n\n".join(lines[:2]) + ("\n\n" + "\n".join(lines[2:]) if lines[2:] else "")

    def _metrics(self, person: Person) -> str:
        """The metrics whose own query would run for this person, as in files and in the analyst's notes. In doubt, none."""
        from querion.guard.access import Access
        from querion.mind.reads import sight
        try:
            may = sight(self.app, Access.of(person, self.config))
            metrics = [m for m in (may(m) for m in self.app.meaning.metrics) if m is not None]
        except Exception as exc:
            log.warning("The metrics can't be listed: %s", self.safe(exc))
            metrics = []
        if not metrics:
            role = self.config.roles.get(person.role)
            return "No metrics are described yet. Run: querion learn" if role and role.manage else "There are no metrics that I can show you here."
        lines = [f"- **{fmt.literal(fmt.heading(m.name))}**" + (f": {fmt.literal(fmt.cut(m.about, 160))}" if m.about else "") for m in metrics[:30]]
        return "I know these numbers:\n\n" + "\n".join(lines) + (f"\n\nAnd {len(metrics) - 30} more." if len(metrics) > 30 else "")

    async def _schedules(self, question: Question, manage: bool) -> str:
        """A person's own reports, and all of them for someone who manages Querion."""
        listing = getattr(self.scheduler, "listing", None)
        items = [str(i) for i in await now(listing(question.person)) or []] if listing else []
        if listing is None and manage:
            for s in self.config.schedules:
                what, when = s.get("name") or s.get("ask") or s.get("question") or "Report", s.get("when") or s.get("cron") or ""
                items.append(", ".join(str(p) for p in (what, when, f"to {s['to']}" if s.get("to") else "") if p))
        if not items:
            return 'Nothing is scheduled. To add a report, tell me, for example: "Every Monday at 9, send me last week\'s revenue."'
        return "These reports go out on their own:\n\n" + "\n".join(f"- {fmt.literal(i)}" for i in items)

    # Sending and running

    async def send(self, channel: str, to: str, answer: Answer) -> None:
        """Start a message, for schedules and alerts."""
        if channel not in self.channels:
            problem = self.health[channel].problem if channel in self.health else ""
            raise ChannelError(f"{TITLES.get(channel, channel)} isn't switched on. {problem}".strip())
        await self.channels[channel].send(to, fmt.clean_answer(answer, self.hosts))

    async def run(self) -> None:
        """Keep every channel going until cancelled."""
        self._tidy_files()
        tasks = [asyncio.create_task(self._keep(name, channel), name=f"channel-{name}") for name, channel in self.channels.items()]
        if not tasks:
            return
        tasks.append(asyncio.create_task(self._watch_codes(), name="channel-codes"))
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in [*tasks, *self._jobs]:
                if not task.cancelling():              # a second time would break into its tidying up
                    task.cancel()
            await asyncio.gather(*tasks, *self._jobs, return_exceptions=True)
            for channel in self.channels.values():
                with contextlib.suppress(Exception):
                    await channel.close()

    async def _keep(self, name: str, channel: Channel) -> None:
        health = self.health[name]
        fails = 0
        while True:
            started = time.monotonic()
            try:
                await channel.run()
                problem = "It stopped by itself."
            except asyncio.CancelledError:
                raise
            except ChannelError as exc:
                problem = str(exc)
            except Exception as exc:
                problem = f"It failed with {type(exc).__name__}."
                log.error("%s failed: %s", TITLES.get(name, name), self.safe(exc))
            if time.monotonic() - started > 120:
                fails = 0
            wait = min(self.longest_wait, self.first_wait * 2**fails) * random.uniform(0.8, 1.2)  # noqa: S311
            fails = min(fails + 1, 12)
            health.state, health.problem, health.since = "waiting", problem, time.time()
            health.restarts += 1
            log.warning("%s stopped. %s Starting it again in %d seconds.", TITLES.get(name, name), problem, max(1, round(wait)))
            with contextlib.suppress(Exception):
                await channel.close()
            await asyncio.sleep(wait)

    def up(self, name: str) -> None:
        """A channel calls this once it is connected."""
        health = self.health.setdefault(name, Health())
        if health.state != "working" or health.problem:
            log.info("%s is connected", TITLES.get(name, name))
        health.state, health.problem, health.since = "working", "", time.time()

    def later(self, work: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        """Work that goes on after an app got its quick reply."""
        task = asyncio.create_task(work)
        self._jobs.add(task)

        def done(t: asyncio.Task[Any]) -> None:
            self._jobs.discard(t)
            if not t.cancelled() and t.exception():
                log.error("A message was not handled: %s", self.safe(t.exception()))

        task.add_done_callback(done)
        return task

    def safe(self, exc: BaseException | None) -> str:
        """An error for the log, without credentials."""
        return self.redactor.clean(f"{type(exc).__name__}: {exc}")[:500]

    # Files

    def keep_file(self, channel: str, name: str, data: bytes, media_type: str = "") -> File:
        """Store a file that a person sent, under the home folder."""
        if len(data) > BIGGEST_FILE:
            raise ChannelError(f"That file is larger than {BIGGEST_FILE // 1024 // 1024} MB.")
        folder = Path(self.config.home) / "inbox" / new_id(f"{channel}_")
        folder.mkdir(parents=True, mode=0o700)
        path = folder / safe_name(name)
        path.write_bytes(data)
        return File(path.name, path, media_type or "application/octet-stream")

    def _tidy_files(self) -> None:
        inbox = Path(self.config.home) / "inbox"
        for path in inbox.glob("*/*") if inbox.exists() else []:
            with contextlib.suppress(OSError):
                if path.is_file() and time.time() - path.stat().st_mtime > KEEP_FILES:
                    path.unlink()
                    path.parent.rmdir()

    def link(self, file: File) -> str:
        """An address on Querion's own page for apps that can't carry the file, or "" when it has none.

        The address holds a signature and works for three days. Only files in the home folder have one.
        """
        address = str(self.config.web.get("address") or "").rstrip("/")
        try:
            path = Path(file.path).resolve().relative_to(Path(self.config.home).resolve())
        except ValueError:
            return ""
        if not address:
            return ""
        until = int(time.time()) + LINK_LIFE
        return f"{address}/files/{until}/{self._sign(str(path), until)}/{quote(str(path))}"

    def _linked(self, until: int, given: str, path: str) -> Path | None:
        home = Path(self.config.home).resolve()
        whole = (home / path).resolve()
        good = hmac.compare_digest(self._sign(path, until).encode(), given.encode("utf-8", "replace"))
        return whole if good and until > time.time() and whole.is_relative_to(home) and whole.is_file() else None

    def _sign(self, path: str, until: int) -> str:
        key = Path(self.config.home) / "link.key"
        if not key.exists():
            key.parent.mkdir(parents=True, exist_ok=True)
            key.touch(mode=0o600)
            key.write_text(secrets.token_hex(32))
        return hmac.new(key.read_bytes(), f"{until}\n{path}".encode(), hashlib.sha256).hexdigest()

    async def _file(self, request: Request) -> Response:
        until, given, path = request.path_params["until"], request.path_params["sign"], request.path_params["path"]
        whole = self._linked(until, given, path)
        if whole is None:
            return PlainTextResponse("This link has ended. Ask Querion for the file again.", 404)
        return FileResponse(whole, filename=whole.name, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})

    def routes(self) -> list[Any]:
        """Addresses that apps call, for the web server to serve."""
        routes: list[Any] = [Route("/files/{until:int}/{sign}/{path:path}", self._file)]
        for channel in self.channels.values():
            routes += channel.routes()
        return routes
