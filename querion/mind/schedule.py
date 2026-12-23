"""Sends reports and alerts at their time: "every Monday at 9 in #sales", "tell me when refunds go above normal".

Three promises. A report never goes out twice: each run is claimed in the store before the
work starts, and one that was cut off while sending is not sent again. A report that was
missed because Querion was off goes out late when that still helps, and says so. And a
report shows only what the person who asked for it, and everyone in the chat it goes to, may see
at that moment, not at the moment it was set up.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from querion.config import Role
from querion.guard.access import Access
from querion.mind.alerts import Judged, before_running, judge, silence
from querion.mind.fresh import ways
from querion.mind.meaning import Metric
from querion.mind.metricsql import takes_period
from querion.mind.periods import UTC, Calendar
from querion.mind.reads import runs
from querion.mind.timing import APPS, Alert, Plan, TimingError, check, due_between, next_time, parse, words
from querion.types import Answer, Person, Question

log = logging.getLogger("querion.schedule")

LATE = 6 * 3600.0               # a missed report still goes out within this many seconds
QUIET = 20.0                    # hours without a second alert about the same thing
TRIES = 3
_EACH, _ALL = 25, 300           # schedules for one person, and in all
_AT_ONCE = 3
_ONCE_A_DAY = "5 9 * * *"
_PAID = {"bigquery", "snowflake", "databricks", "athena"}


@dataclass
class Item:
    """One report or alert."""

    id: str
    cron: str
    when: str                               # in words
    ask: str = ""                           # the question, for a report
    alert: Alert | None = None
    name: str = ""
    to: str = ""                            # a channel, chat or person of the app
    channel: str = ""                       # the app
    on: bool = True
    fixed: bool = False                     # it comes from the settings file
    by: dict[str, str] = field(default_factory=dict)            # channel, id and name of the person who asked for it
    role: str = ""                          # for those in the settings file
    private: bool = False                   # only the person who asked reads it
    elsewhere: bool = False                 # it goes to another place than the chat it was asked for in, which takes someone who manages Querion
    since: float = 0.0
    quiet: float = QUIET
    note: str = ""                          # how something open was read; said once, when it is made
    problem: str = ""                       # why it can't run
    next: dt.datetime | None = None
    last: str = ""                          # how the last run ended

    @property
    def what(self) -> str:
        if self.name:
            return self.name
        if self.alert:
            a = self.alert
            start = f"Alert when {a.metric} {'are' if a.metric.endswith('s') else 'is'}"
            if a.limit is not None:
                return f"{start} {'under' if a.way == 'down' else 'over'} {a.limit:,.10g} in a {a.grain}"
            return f"{start} {({'up': 'above', 'down': 'below'}.get(a.way) or 'far from')} normal"
        return self.ask[:1].upper() + self.ask[1:]

    def __str__(self) -> str:
        parts = [self.what, self.when]
        if self.to and not self.private:
            parts.append(f"to {self.to}")
        text = ", ".join(p for p in parts if p)
        if self.problem:
            return f"{text} (not running: {self.problem})"
        if not self.on:
            return f"{text} (paused)"
        return f"{text} (last time: {self.last})" if self.last else text

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "what": self.what, "when": self.when, "to": "" if self.private else self.to, "channel": self.channel, "on": self.on,
            "fixed": self.fixed, "by": self.by.get("name", ""), "next": self.next.isoformat() if self.next else "", "last": self.last,
            "problem": self.problem,
        }


class Scheduler:
    """`await Scheduler(app, gateway).run()` until cancelled. Set `gateway.scheduler` to it, so that chats and the web page can use it."""

    def __init__(self, app: Any, gateway: Any, *, clock: Callable[[], float] = time.time, pause: Callable[[float], Any] = asyncio.sleep) -> None:
        self.app, self.gateway, self.clock, self._pause = app, gateway, clock, pause
        self.config = app.config
        self.store = getattr(app, "store", None) or gateway.store
        self.calendar = Calendar.from_config(self.config)
        self.items: dict[str, Item] = {}
        self._seen: dict[str, float] = {}               # id -> runs up to here are dealt with
        self._jobs: set[asyncio.Task[None]] = set()
        self._gate = asyncio.Semaphore(_AT_ONCE)
        self._wake = asyncio.Event()
        self._kept: dict[Any, Any] = {}                 # old values for alerts
        self._loaded = False
        self._tidied = 0.0

    # Running ------------------------------------------------------------------------------------

    async def run(self) -> None:
        await self.load()
        await self._recover()
        try:
            while True:
                try:
                    await self.tick()
                except Exception:                       # a full disk now must not end every later report
                    log.exception("A round of the schedules failed")
                self._wake.clear()
                soonest = min((i.next.timestamp() for i in self.items.values() if i.next and i.on and not i.problem), default=self.clock() + 60)
                with contextlib.suppress(TimeoutError):         # never sleep long: laptops do, and clocks get set
                    await asyncio.wait_for(self._wake.wait(), min(60.0, max(0.05, soonest - self.clock())))
        finally:
            for job in self._jobs:
                job.cancel()
            await asyncio.gather(*self._jobs, return_exceptions=True)

    async def load(self) -> None:
        """Read the settings file's schedules and the stored ones."""
        if self._loaded:
            return
        now = self.clock()
        found = [self._fixed(s) for s in self.config.schedules]
        for row in await self.store.schedules():
            try:
                alert = Alert(**row["alert"]) if row.get("alert") else None
                known = {k: v for k, v in row.items() if k in Item.__dataclass_fields__ and k not in ("alert", "next", "problem", "last")}
                found.append(Item(**{**known, "alert": alert, "cron": check(row["cron"])}, problem=str(row.get("stopped") or "")))
            except (KeyError, TypeError, TimingError) as exc:
                log.warning("A stored schedule can't be read: %s", exc)
        for item in found:
            if item.fixed and not item.problem:         # a new line in the settings begins now, not in the past
                item.since = await self.store.get(f"since:{item.id}") or now
                await self.store.put(f"since:{item.id}", item.since)
            self.items[item.id] = item
            last = await self.store.runs(item.id, 1)
            self._seen[item.id] = max(item.since, last[0]["due"] if last else 0.0)
            item.last = _ended(last[0]["state"], last[0]["detail"]) if last else ""
            self._plan(item)
        self._loaded = True

    async def _recover(self) -> None:
        """After a restart: work that hadn't sent anything is given back, and a message that may have gone out stays as it is."""
        for run in await self.store.runs("", 200, state="working"):
            await self.store.release_run(run["schedule"], run["due"])
            if run["schedule"] in self._seen:
                self._seen[run["schedule"]] = min(self._seen[run["schedule"]], run["due"] - 1)
        for run in await self.store.runs("", 200, state="sending"):
            await self.store.mark_run(run["schedule"], run["due"], "failed", "Querion stopped while it was sending. It may have arrived.")

    async def tick(self) -> None:
        """Start what is due. Safe to call at any time."""
        now = self.clock()
        if now - self._tidied > 86400:
            self._tidied = now
            await self.store.tidy()
        for item in list(self.items.values()):
            if item.problem or not item.on:
                continue
            seen = self._seen.get(item.id, now)
            if seen > now + 3600:                       # the clock was set back; don't stay silent until it catches up
                self._seen[item.id] = seen = now
            due = due_between(item.cron, dt.datetime.fromtimestamp(seen, UTC), dt.datetime.fromtimestamp(now, UTC), self.calendar.zone)
            if due:
                self._seen[item.id] = due[-1].timestamp()
                if not item.alert:
                    for missed in due[-20:-1]:
                        await self._missed(item, missed)
                if now - due[-1].timestamp() <= self._grace(item, due[-1]):
                    self._start(item, due[-1])
                elif not item.alert:
                    await self._missed(item, due[-1])
            self._plan(item)

    def _grace(self, item: Item, due: dt.datetime) -> float:
        """How late a run may be: six hours for a daily or weekly one, half the time between two for the others."""
        gap = (next_time(item.cron, due, self.calendar.zone) - due).total_seconds()
        return min(LATE, max(gap / 2, 600.0)) if not item.alert else min(1800.0, gap / 2)

    async def _missed(self, item: Item, due: dt.datetime) -> None:
        if await self.store.claim_run(item.id, due.timestamp()):
            await self.store.mark_run(item.id, due.timestamp(), "missed", "Querion wasn't running")
            item.last = _ended("missed", "")

    def _start(self, item: Item, due: dt.datetime) -> None:
        job = asyncio.create_task(self._one(item, due), name=f"schedule-{item.id}")
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    async def settle(self) -> None:
        """Wait for what is being made now."""
        while self._jobs:
            await asyncio.gather(*self._jobs, return_exceptions=True)

    def _plan(self, item: Item) -> None:
        item.next = None
        if item.on and not item.problem:
            after = max(self.clock(), self._seen.get(item.id, 0.0))
            item.next = next_time(item.cron, dt.datetime.fromtimestamp(after, UTC), self.calendar.zone)

    # One run ------------------------------------------------------------------------------------

    async def _one(self, item: Item, due: dt.datetime) -> None:
        at = due.timestamp()
        if not await self.store.claim_run(item.id, at):
            return
        state, detail = "failed", ""
        try:
            async with self._gate:
                person = await self._person(item)
                if person is None:
                    detail = item.problem
                elif item.alert:
                    state, detail = await self._alert(item, due, person)
                else:
                    state, detail = await self._report(item, due, person)
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                await asyncio.shield(self.store.release_run(item.id, at))
            raise
        except Exception as exc:
            log.exception("The schedule %s failed", item.id)
            detail = _reason(exc)
        await self.store.mark_run(item.id, at, state, detail)
        if state != "quiet":
            item.last = _ended(state, detail)

    async def _report(self, item: Item, due: dt.datetime, person: Person) -> tuple[str, str]:
        thread = f"schedule:{item.id}:{int(due.timestamp())}"
        answer = Answer("", "error")
        for attempt in range(TRIES):
            answer = await self.app.ask(Question(item.ask, person, thread, item.channel))
            if answer.status not in ("error", "stopped"):
                break
            if attempt + 1 < TRIES:
                await self._pause(60.0 * (attempt + 1))
        with contextlib.suppress(Exception):
            await self.app.forget(thread)
        failed = answer.status in ("error", "stopped")
        lead = f"**{item.what}**\n\n"
        late = self.clock() - due.timestamp()
        if late > 900 and not failed:
            lead += f"This was due at {due:%H:%M} and is late, because Querion wasn't running then.\n\n"
        if failed:
            answer = Answer(f"{lead}I couldn't make this report today. {answer.text}".strip(), "error")
        else:
            answer = replace(answer, text=lead + answer.text)
        await self._send(item, due, answer)
        return ("failed", answer.text[-300:]) if failed else ("sent", answer.headline)

    async def _alert(self, item: Item, due: dt.datetime, person: Person) -> tuple[str, str]:
        assert item.alert is not None
        metric = self._metric(item.alert.metric)
        if metric is None:
            await self._stop(item, f"there is no metric called {item.alert.metric} any more")
            return "failed", item.problem
        name = f"alert:{item.id}"
        kept = {"told": [], "at": 0.0, "whole": "", "seen": {}, **(await self.store.get(name) or {})}
        judged, answer = await self._judge(item, metric, due, person, kept)
        fire = answer is not None and judged.key not in kept["told"] and due.timestamp() - kept["at"] >= item.quiet * 3600
        if fire:
            kept |= {"told": [*kept["told"][-9:], judged.key], "at": due.timestamp()}
        # Written before it is sent. After a crash in between, silence is better than the same alert twice.
        await self.store.put(name, kept)
        if not fire or answer is None:
            return "quiet", f"already told: {judged.why}" if answer else judged.why
        await self._send(item, due, answer)
        return "sent", judged.why

    async def _judge(self, item: Item, metric: Metric, due: dt.datetime, person: Person, kept: dict[str, Any]) -> tuple[Judged, Answer | None]:
        """First the last full day, once and as soon as its data is there, so that a late evening isn't missed. Then the running one."""
        alert, access = item.alert, Access.of(person, self.config)
        assert alert is not None
        last, began = before_running(self.calendar, alert, due)
        if not kept["whole"] and item.since >= began.timestamp():
            kept["whole"] = last                        # a new alert is about what happens from now on
        judged = Judged(False, "the last full period was looked at before", last)
        if kept["whole"] != last:
            judged = await judge(self.app, self.calendar, metric, alert, due, access, whole=True, done=kept["whole"], kept=self._kept)
            kept["whole"] = judged.key or kept["whole"]
            if judged.fire and judged.key not in kept["told"]:
                return judged, judged.answer
        if item.cron == _ONCE_A_DAY or (alert.limit is not None and alert.way == "down"):
            return judged, None
        judged = await judge(self.app, self.calendar, metric, alert, due, access, kept=self._kept)
        if judged.fire:
            return judged, judged.answer
        if self._unusual_silence(kept["seen"], due, judged.stopped) and alert.way != "up":
            judged = replace(judged, why="nothing new has come for longer than usual", key=f"silence:{due.date().isoformat()}")
            return judged, await silence(self.app, self.calendar, metric, due)
        return judged, None

    @staticmethod
    def _unusual_silence(seen: dict[str, int], due: dt.datetime, stopped: bool) -> bool:
        """Data that is loaded each morning is always behind in the afternoon. Orders that always reach this hour, and today
        don't, are news. Only earlier days can tell the two apart, so this needs a week of looks."""
        hour = f"T{due:%H}"
        before = [seen.get((due.date() - dt.timedelta(days=d)).isoformat() + hour) for d in range(1, 8)]
        seen[due.date().isoformat() + hour] = int(stopped)
        oldest = (due.date() - dt.timedelta(days=8)).isoformat()
        for old in [k for k in seen if k < oldest]:
            del seen[old]
        return stopped and before[6] == 0 and before.count(0) >= 5

    async def _send(self, item: Item, due: dt.datetime, answer: Answer) -> None:
        await self.store.mark_run(item.id, due.timestamp(), "sending")
        await self.gateway.send(item.channel, item.to, answer)

    async def _person(self, item: Item) -> Person | None:
        """Who the report is for, with the role they have now. In a group it shows only what everybody there may see.

        None when they are gone, or may no longer send it there. The report is stopped then, and its entry says why.
        """
        if item.fixed:
            role, name = item.role or "owner", ""
        else:
            role, name = await self._today(item.by.get("channel", ""), item.by.get("id", ""))
            if role not in self.config.roles:
                await self._stop(item, "the person who asked for it may no longer use Querion")
                return None
            if item.elsewhere and not self._manages(role, item.by):
                await self._stop(item, "the person who asked for it may no longer send reports to other places")
                return None
        if role not in self.config.roles:
            await self._stop(item, f"there is no role called {role} any more")
            return None
        if not item.private:
            role = await self.gateway.group_role(role, item.channel, item.to)
        return Person(item.by.get("channel") or item.channel, item.by.get("id") or f"schedule-{item.id}", name, role)

    async def _today(self, channel: str, id: str) -> tuple[str, str]:
        """The role and name somebody has at this moment, from where that is kept. The role that was stored with a report is never used."""
        member = next((m for m in self.config.members if id and m.ids.get(channel) == id), None)
        if member:
            return member.role, member.name
        if channel == "web":
            role, name = await asyncio.to_thread(_account, self.config, id)
            if role == "member":                        # the web page's own role, which needs no line in the settings
                self.config.roles.setdefault("member", Role("member"))
            return role, name
        people = getattr(self.gateway, "people", None)
        known = await people.find(channel, (id,)) if people and channel in APPS else None
        return (known.role, known.name) if known else ("", "")

    def _manages(self, role: str, by: dict[str, str]) -> bool:
        """In a group an owner has the role of the group, so the settings count as well."""
        owners = [m for m in self.config.members if m.role in self.config.roles and self.config.roles[m.role].manage]
        found = self.config.roles.get(role)
        return bool(found and found.manage) or any(m.ids.get(by.get("channel", "")) == by.get("id") for m in owners if by.get("id"))

    async def _stop(self, item: Item, why: str) -> None:
        """Turn a report off for good, until somebody turns it on again. The list says why, also after a restart."""
        item.problem, item.next = why, None
        log.warning("The schedule %s was stopped: %s", item.id, why)
        row = next((r for r in await self.store.schedules() if r["id"] == item.id), None)
        if row:
            await self.store.save_schedule({**row, "stopped": why})

    async def _check_people(self) -> None:
        """Before a list is shown: a report of somebody who left is stopped now, and not only when it is next due."""
        for item in list(self.items.values()):
            if not item.fixed and not item.problem:
                await self._person(item)

    # Adding and changing ------------------------------------------------------------------------

    async def add(self, question: Question, text: str = "", *, when: str = "", ask: str = "", to: str = "") -> Item:
        """Set up what a person asks for in a chat. Raises TimingError with what to say differently.

        `text` is the sentence (default: the question). A model that has already taken it apart gives `when`, `ask` and `to`.
        """
        item = await self.prepare(question, text, when=when, ask=ask, to=to)
        if item.id:
            return item
        saved = {k: v for k, v in asdict(item).items() if k not in ("id", "note", "problem", "next", "last", "fixed")}
        item.id = await self.store.save_schedule(saved)
        self.items[item.id] = item
        self._seen[item.id] = item.since
        self._plan(item)
        self._wake.set()
        return item

    def names_time(self, text: str) -> bool:
        """Whether a person's own message says when something should come."""
        try:
            return self._read(text) is not None
        except TimingError:
            return True

    async def prepare(self, question: Question, text: str = "", *, when: str = "", ask: str = "", to: str = "") -> Item:
        """What `add` would set up, with every check, and without setting it up. One that exists already comes back with its id."""
        await self.load()
        person = question.person
        plan = self._read(when or text or question.text)
        if plan is None:
            raise TimingError('I couldn\'t read when that should be. Say it like this: "Every Monday at 9, last week\'s revenue."')
        if when and plan.to and not to.strip() and not self._named(plan.to, question.text):
            # `when` was written by a model, which may have read a place in the data. Only `to` is checked by the caller.
            raise TimingError(f"The person hasn't named {plan.to} in this message. If they did before, give it in `to`.")
        what = (ask or plan.ask).strip()
        if not plan.alert and not what:
            raise TimingError(f"What should I send {plan.when}? For example: last week's revenue by city.")
        if (await self._today(person.channel, person.id))[0] not in self.config.roles:
            raise TimingError("I don't know you outside this window. Ask me for it in a chat app or on the web page.")
        manage = self._manages(person.role, {"channel": person.channel, "id": person.id})
        channel, target, private = self._destination(question, plan, to.strip(), manage)
        mine = [i for i in self.items.values() if not i.fixed and self._same(i.by, person)]
        wanted = (plan.cron, what.lower(), plan.alert, channel, target)
        same = next((i for i in mine if (i.cron, i.ask.lower(), i.alert, i.channel, i.to) == wanted), None)
        if same:
            return same
        if len(mine) >= _EACH:
            raise TimingError(f"You already have {len(mine)} reports. Delete one first.")
        if len(self.items) >= _ALL:
            raise TimingError("There are too many reports already. An owner can delete some.")
        item = Item("", check(plan.cron), plan.when, what[:2000], plan.alert, "", target, channel, True, False,
                    {"channel": person.channel, "id": person.id, "name": person.name}, person.role, private,
                    not private and (channel, target) != (question.channel or person.channel, _place(question)), self.clock(), note=plan.note)
        if item.alert:
            await self._check_alert(item, person)
        return item

    def _read(self, text: str) -> Plan | None:
        return parse(text, week_starts=self.config.week_starts, year_starts=self.config.year_starts)

    def _named(self, place: str, text: str) -> bool:
        """Whether the person's own message holds this place, as a whole word."""
        if re.search(rf"(?<![\w#-]){re.escape(place.lower())}(?![\w-])", text.lower()) and place.startswith("#"):
            return True
        try:
            own = self._read(text)
        except TimingError:
            return False
        return own is not None and own.to.lower() == place.lower()

    def _destination(self, question: Question, plan: Plan, to: str, manage: bool) -> tuple[str, str, bool]:
        """(app, place, whether only this person reads it). Another place than this chat needs someone who manages Querion."""
        person = question.person
        here, place = question.channel or person.channel, _place(question)
        offered = [c for c in getattr(self.gateway, "channels", {})]
        target = to or plan.to
        if ":" in target and target.partition(":")[0] in APPS:
            channel, _, target = target.partition(":")
        else:
            channel = plan.channel or (here if here in APPS else "")
            if not channel:
                channel = offered[0] if len(offered) == 1 else "slack" if target.startswith("#") else ""
        if not channel or (offered and channel not in offered):
            raise TimingError("Reports go out in a chat app. Say where, such as: in #sales on Slack." if not channel else
                              f"{channel.capitalize()} isn't switched on. Reports can go out on {', '.join(offered)}.")
        if not target:
            if channel == here:
                target = place
            else:
                ids = next((m.ids for m in self.config.members if m.ids.get(person.channel) == person.id), {})
                target = ids.get(channel, "")
            if not target:
                raise TimingError(f"I don't know where to reach you on {channel.capitalize()}. Ask me there, or name a channel such as #sales.")
        if not manage and (channel, target) != (here, place):
            raise TimingError("Only an owner can have reports sent to another place than this chat.")
        own = target == person.id or (channel == "slack" and target[:1] == "D" and target == place)
        return channel, target, own and channel == here or target in self._own_ids(person, channel)

    def _own_ids(self, person: Person, channel: str) -> list[str]:
        return [m.ids[channel] for m in self.config.members if m.ids.get(channel) and m.ids.get(person.channel) == person.id]

    async def _check_alert(self, item: Item, person: Person) -> None:
        """Find the metric and look at it once, so that a person learns now, and not by silence, when the alert can't work."""
        assert item.alert is not None
        access = Access.of(person, self.config)
        metric = self._metric(item.alert.metric)
        if metric is None or not runs(self.app, access, metric.source, metric.sql):
            names = [m.name for m in self.app.meaning.metrics if m.sql and takes_period(m) and runs(self.app, access, m.source, m.sql)][:12]
            known = f" I can watch {', '.join(names)}." if names else " No metric is described yet. An owner can run: querion learn"
            raise TimingError(f"I don't know a metric called \"{item.alert.metric}\".{known}")
        if not takes_period(metric):
            raise TimingError(f"{metric.name} has no time column, so I can't watch it over time. Add `time_column` to it in meaning.yaml.")
        item.alert.metric = metric.name
        language, times = ways(self.app, metric)
        if language in _PAID or times == "date":
            item.cron, item.when = _ONCE_A_DAY, "once a day at 9:05, for the day before"
        notes = [item.note] if item.note else []
        if not metric.confirmed:
            notes.append(f"Nobody has confirmed yet how {metric.name} is counted.")
        try:
            now = dt.datetime.fromtimestamp(self.clock(), self.calendar.zone)
            judged = await judge(self.app, self.calendar, metric, item.alert, now, access, whole=item.cron == _ONCE_A_DAY, kept=self._kept)
            if not judged.enough:
                notes.append("There is too little history to know what is normal, so this alert stays silent until there is more.")
        except Exception as exc:
            raise TimingError(f"I couldn't read {metric.name}: {_reason(exc)}") from exc
        item.note = " ".join(notes)

    def _metric(self, name: str) -> Metric | None:
        meaning = self.app.meaning
        found = meaning.metric(name) or meaning.metric(f"{name}s") or meaning.metric(re.sub(r"s$", "", name))
        if found is None:
            hits = [m for m in meaning.match(f"{name} yesterday") if m.kind == "metric" and not m.left and "more than one" not in m.why_not]
            found = hits[0].item if len(hits) == 1 else None
        return found if found is not None and found.sql.strip() else None

    async def listing(self, person: Person) -> list[Item]:
        """What this person may know of: their own, and everything for someone who manages Querion."""
        await self.load()
        await self._check_people()
        role = self.config.roles.get(person.role)
        everything = bool(role and role.manage)
        return [i for i in self.items.values() if everything or (not i.fixed and self._same(i.by, person))]

    async def shown(self, person: Person, manage: bool = False) -> list[dict[str, Any]]:
        """For the web page, which lists those of the settings file itself."""
        await self.load()
        await self._check_people()
        return [i.as_dict() for i in self.items.values() if not i.fixed and (manage or self._same(i.by, person))]

    async def change(self, id: str, on: bool | None, person: Person, manage: bool = False) -> bool:
        """Turn one on or off, or delete it when `on` is None. False when this person has no such schedule."""
        await self.load()
        item = self.items.get(id)
        if item is None or item.fixed or not (manage or self._same(item.by, person)):
            return False
        if on is None:
            del self.items[id]
            self._seen.pop(id, None)
            await self.store.drop_schedule(id)
        else:
            if on:
                self._seen[id] = self.clock()           # what was due while it was off stays off
                item.problem = ""
            item.on = on
            row = next((r for r in await self.store.schedules() if r["id"] == id), None)
            if row:
                await self.store.save_schedule({**row, "on": on, **({"since": self.clock(), "stopped": ""} if on else {})})
            self._plan(item)
        self._wake.set()
        return True

    def _same(self, by: dict[str, str], person: Person) -> bool:
        """One person may write from Slack and look at the web page."""
        if (by.get("channel"), by.get("id")) == (person.channel, person.id):
            return True
        return bool(by.get("id")) and any(
            m.ids.get(by["channel"]) == by["id"] and m.ids.get(person.channel) == person.id for m in self.config.members)

    # The settings file --------------------------------------------------------------------------

    def _fixed(self, raw: dict[str, Any]) -> Item:
        """One entry under `schedules:`. A mistake in it is shown in the list and doesn't stop the others."""
        raw = raw if isinstance(raw, dict) else {"when": str(raw)}
        on = raw.get("on", raw.get(True))               # YAML reads the bare word `on` as true, also when it is a key
        name, ask = str(raw.get("name") or ""), str(raw.get("ask") or raw.get("question") or "")
        when, cron = str(raw.get("when") or ""), str(raw.get("cron") or "")
        to = str(raw.get("to") or "")
        parts = [str(raw.get("id") or name), ask, when, cron, to, str(raw.get("alert") or "")]
        id = "c_" + hashlib.sha256("\n".join(parts).encode()).hexdigest()[:12]
        item = Item(id, cron, when or cron, ask, None, name, to, str(raw.get("channel") or ""), on is not False, True,
                    role=str(raw.get("role") or ""))
        try:
            plan = None
            if raw.get("quiet"):
                try:
                    item.quiet = max(0.0, float(raw["quiet"]))
                except (TypeError, ValueError):
                    raise TimingError("`quiet` is the number of hours without a second alert, such as 24.") from None
            if raw.get("alert"):
                plan = self._read(f"tell me when {re.sub(r'^(?:tell me )?when ', '', str(raw['alert']), flags=re.IGNORECASE)}")
                if plan is None or plan.alert is None:
                    raise TimingError('`alert` can\'t be read. Write it like this: "refunds go above normal" or "orders drop below 50 a day".')
                item.alert = plan.alert
                item.cron, item.when = plan.cron, plan.when
            if cron:
                item.cron = check(cron)
                item.when = words(item.cron)
            elif when:
                timed = self._read(when)
                if timed is None:
                    raise TimingError(f'`when: {when}` can\'t be read. Write it like this: "every Monday at 9:00".')
                item.cron, item.when, item.ask = check(timed.cron), timed.when, item.ask or timed.ask
                to = to or timed.to
                item.channel = item.channel or timed.channel
            elif not plan:
                raise TimingError("It needs `when`, such as: every Monday at 9:00.")
            if not item.alert and not item.ask:
                raise TimingError("It needs `ask`, the question to answer.")
            if ":" in to and to.partition(":")[0] in APPS:
                item.channel, _, to = to.partition(":")
            offered = list(self.config.channels)
            if not item.channel:
                item.channel = "slack" if to.startswith("#") and "slack" in offered else offered[0] if len(offered) == 1 else ""
            item.to = to
            if not item.to or not item.channel:
                raise TimingError('It needs `to`, such as "slack:#sales".')
            if item.role and item.role not in self.config.roles:
                raise TimingError(f"The role {item.role} isn't described under people.roles.")
        except TimingError as exc:
            item.problem = str(exc)
            log.warning("The schedule '%s' in the settings doesn't run: %s", name or ask or when, exc)
        return item


def _account(config: Any, id: str) -> tuple[str, str]:
    """The role and name of a web account today. Both are empty when it was removed or never used. The web page writes the file, this only reads."""
    from querion.web import makers
    from querion.web.hall import OWNER
    if id == OWNER:
        return makers.owner_role(config), makers.owner_name(config)
    file = config.home / "web.db"
    if not id or not file.exists():
        return "", ""
    with contextlib.closing(sqlite3.connect(f"{file.resolve().as_uri()}?mode=ro", uri=True, timeout=5)) as db:
        row = db.execute("SELECT role, name FROM people WHERE id = ? AND password != ''", (id,)).fetchone()
    return (str(row[0]), str(row[1])) if row else ("", "")


def _place(question: Question) -> str:
    """Where a question was asked, as the channel's `send` takes it. Threads are called app:place or app:place:thread."""
    app, _, rest = question.thread.partition(":")
    if app not in APPS or not rest:
        return question.person.id
    return rest.split(":", 1)[0] if app in ("slack", "telegram") else rest


def _ended(state: str, detail: str) -> str:
    if state == "failed":
        return f"failed, {detail[:120]}" if detail else "failed"
    return {"sent": "sent", "missed": "missed, because Querion wasn't running"}.get(state, "")


def _reason(exc: Exception) -> str:
    """Words for people. Errors of our own say what happened, and others may hold anything, so only their kind is kept."""
    ours = type(exc).__module__.startswith("querion.")
    return str(exc)[:300] if ours else type(exc).__name__
