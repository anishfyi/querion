"""Keeps the main numbers of the business at hand, so that "how are we doing?" needs no query.

Each metric is read for today, this week and this month, against the same part of the period
before. Two things keep it honest. The comparison ends where the data ends: if the last load
was at 8:40 this morning, every period is counted up to 8:40 on both sides. And every number
carries the time it was read. It reads seldom when nobody asks, and never takes more than
a small share of the database's time.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from querion.analysis.values import join, number, show
from querion.guard.access import Access
from querion.mind.fresh import End, data_ends, ways
from querion.mind.fresh import spoken as said
from querion.mind.meaning import Metric
from querion.mind.metricsql import adds_up, over, series, takes_period
from querion.mind.periods import UTC, Calendar, Period
from querion.mind.reads import dialect, read, sight

log = logging.getLogger("querion.pulse")

EVERY = 600.0                       # seconds between two readings
_PAID = {"bigquery", "snowflake", "databricks", "athena"}       # these cost money for each query
_EVERY_PAID = 3600.0
_QUIET = 6 * 3600.0                 # when nobody has asked for a day
_SHARE = 0.02                       # at most this share of the time is spent reading
_MOST = 8                           # metrics
_KEPT = "pulse"


@dataclass
class Reading:
    """One metric for one period, and for the same part of the period before."""

    metric: str
    source: str
    unit: str
    good: str                       # "up" or "down": which way is good news
    confirmed: bool
    grain: str                      # day, week or month
    name: str                       # "this month"
    period: str                     # "1 to 23 December 2026", and ", until 08:39" when the data ends there
    against: str                    # "1 to 23 November 2026"
    than: str                       # "the same days of November"
    value: Any
    before: Any
    read_at: float                  # seconds since 1970
    day: str                        # the local day it was read
    through: str = ""               # where the data ends, when that isn't now: "2026-12-22" or "2026-12-23T08:39"
    doubt: str = ""                 # the time of the last row, when it is unusually long ago but may be right

    @property
    def change(self) -> float | None:
        """As a share, or in points for a percentage. None when there is nothing to compare with."""
        if self.value is None or self.before is None:
            return None
        if self.unit.strip() in ("%", "percent"):
            return float(self.value) - float(self.before)
        return (float(self.value) - float(self.before)) / abs(float(self.before)) if self.before else None

    @property
    def news(self) -> str:
        """"good", "bad" or ""."""
        change = self.change
        if not change or self.good not in ("up", "down"):
            return ""
        return "good" if (change > 0) == (self.good == "up") else "bad"

    @property
    def moved(self) -> str:
        """"up 4%", "down 1.2 points", "the same"."""
        change = self.change
        if change is None:
            return "" if self.value is None or self.before is None or self.value == self.before else f"up from {show(number(self.before), self.unit)}"
        points = self.unit.strip() in ("%", "percent")
        size = round(abs(change) * (1 if points else 100), 1 if abs(change) * (1 if points else 100) < 10 else 0)
        if not size:
            return "the same"
        return f"{'up' if change > 0 else 'down'} {size:,g}{' points' if points else '%'}"

    @property
    def text(self) -> str:
        if self.value is None:
            return f"{self.metric} {self.name}: no data."
        end = f", the same as {self.than}" if self.moved == "the same" else f", {self.moved} on {self.than}" if self.moved else ""
        unit = "" if self.unit.lower() in self.metric.lower() else self.unit           # not "Orders today: 4 orders"
        return f"{self.metric} {self.name}: {show(number(self.value), unit)}{end}."


class Pulse:
    """`readings()` is instant. `start()` keeps them fresh until `stop()`."""

    def __init__(self, app: Any, *, clock: Callable[[], float] = time.time) -> None:
        self.app, self.clock = app, clock
        self.calendar = Calendar.from_config(app.config)
        self.faults: dict[str, str] = {}            # metric -> why it couldn't be read
        self.read_at = 0.0
        self.ends: dict[str, str] = {}              # source -> where its data ends, as in Reading.through
        self._found: list[Reading] = []
        self._asked = clock()
        self._took = 0.0
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()

    # Running ------------------------------------------------------------------------------------

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="pulse")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _run(self) -> None:
        await self.recover()
        while True:
            left = self.read_at + self.every() - self.clock()
            if left > 0:
                self._wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), min(left, 600))
                continue
            try:
                await self.refresh()
            except Exception as exc:                # the next round may work
                log.warning("The pulse couldn't be read: %s", type(exc).__name__)
                await asyncio.sleep(60)

    def every(self) -> float:
        """Seconds between two rounds: longer for databases that charge for a query, slow ones, and when nobody asks."""
        paid = any(dialect(self.app, m.source) in _PAID for m in self.chosen())
        usual = max(_EVERY_PAID if paid else EVERY, self._took / _SHARE)
        return max(usual, _QUIET) if self.clock() - self._asked > 86400 else usual

    async def recover(self) -> None:
        """What was read before a restart, until there is something newer."""
        store = getattr(self.app, "store", None)
        if store is None or self._found:
            return
        kept = await store.get(_KEPT)
        if isinstance(kept, dict):
            with contextlib.suppress(TypeError, KeyError, ValueError):
                self._found = [Reading(**r) for r in kept["readings"]]
                self.ends = dict(kept.get("ends", {}))
                self.read_at = float(kept["read_at"])

    # Reading ------------------------------------------------------------------------------------

    def chosen(self) -> list[Metric]:
        """The metrics that people have confirmed, in the order of the file. Drafts only when there are none."""
        ready = [m for m in self.app.meaning.metrics if m.sql.strip() and takes_period(m) and m.source in self.app.library.shelves]
        return [m for m in ready if m.confirmed][:_MOST] or ready[:_MOST // 2]

    async def refresh(self) -> list[Reading]:
        """Read everything now. Two callers at once share one round."""
        began = self.clock()
        async with self._lock:
            if self.read_at >= began and self._found:
                return self._found
            timer = time.perf_counter()
            now = self.calendar.now(dt.datetime.fromtimestamp(self.clock(), UTC))
            gate, faults = asyncio.Semaphore(2), {}

            async def one(metric: Metric) -> list[Reading]:
                async with gate:
                    try:
                        return await self._metric(metric, now, ends[metric.source, metric.name])
                    except Exception as exc:        # one broken metric must not hide the others
                        faults[metric.name] = str(exc)[:200] or type(exc).__name__
                        return []
            chosen = self.chosen()
            ends = await data_ends(self.app, self.calendar, chosen, now)
            found = [r for rs in await asyncio.gather(*(one(m) for m in chosen)) for r in rs]
            wanted = {(m.source, m.name) for m in chosen}
            kept = [r for r in self._found if r.metric in faults and (r.source, r.metric) in wanted and r.day == now.date().isoformat()]
            self._found, self.faults, self.read_at = found + kept, faults, self.clock()
            self.ends = self._by_source(chosen, ends)
            self._took = time.perf_counter() - timer
            store = getattr(self.app, "store", None)
            if store is not None:
                await store.put(_KEPT, {"read_at": self.read_at, "ends": self.ends, "readings": [asdict(r) for r in self._found]})
            return self._found

    def _by_source(self, metrics: list[Metric], ends: dict[tuple[str, str], End]) -> dict[str, str]:
        """How far each source reaches: as far as its metric with the newest data. Tables by day say less than those by the minute."""
        best: dict[str, tuple[bool, dt.datetime, str]] = {}
        for metric in metrics:
            end = ends[metric.source, metric.name]
            mine = (ways(self.app, metric)[1] != "date", end.until, end.through)
            best[metric.source] = max(best.get(metric.source, mine), mine)
        return {source: through for source, (_, _, through) in best.items() if through}

    async def _metric(self, metric: Metric, now: dt.datetime, end: End) -> list[Reading]:
        language, times = ways(self.app, metric)
        until, through = end.until, end.through
        clock = f"{end.newest:%H:%M}" if end.newest and "T" in through else ""
        doubt = end.newest.replace(tzinfo=None).isoformat(timespec="minutes") if end.newest and end.doubt else ""
        spans: list[tuple[str, Period]] = []
        midnight = self.calendar.at(now.date())
        if until > midnight and times != "date":
            spans.append(("day", self.calendar.so_far(self.calendar.unit("day", 0, now, name="today"), until)))
        for grain in ("week", "month"):
            whole = self.calendar.unit(grain, 0, now, name=f"this {grain}")
            if until > whole.start:
                spans.append((grain, self.calendar.so_far(whole, until)))
            elif grain == "month":                              # on the 1st, last month is what people want to hear about
                last = self.calendar.unit(grain, 1, now, name=f"last {grain}")
                if until >= last.end:
                    spans.append((grain, last))
        pairs = [(p, self.calendar.before(p)) for _, p in spans]
        names = [f"{side}{i}" for i in range(len(pairs)) for side in ("a", "b")]
        flat = [p for pair in pairs for p in pair]
        values = await self._values(metric, flat, names, language, times)
        zero = 0 if adds_up(metric, language) else None
        out = []
        for i, ((grain, _), (period, before)) in enumerate(zip(spans, pairs)):
            value, was = (_plain(values.get(f"{side}{i}"), zero) for side in ("a", "b"))
            stop = clock if period.cut else ""
            labels = [f"{p.label}, until {stop}" if stop else p.label for p in (period, before)]
            out.append(Reading(
                metric.name, metric.source, metric.unit, metric.good, metric.confirmed, grain, period.name.removesuffix(" so far"), *labels,
                _than(grain, period, before, stop), value, was, self.clock(), now.date().isoformat(), through, doubt if grain == "day" else ""))
        return out

    async def _values(self, metric: Metric, periods: list[Period], names: list[str], language: str, times: str) -> dict[str, Any]:
        try:
            tables = [await read(self.app, metric.source, sql) for sql in series(metric, periods, language, times=times, names=names)]
            return {str(row[0]).strip(): row[1] for t in tables for row in t.rows}
        except Exception:                           # some queries can't stand inside another one, so ask one by one
            out = {}
            for name, period in zip(names, periods):
                out[name] = (await read(self.app, metric.source, over(metric, period, language, times=times), limit=2)).rows[0][0]
            return out

    def dates(self, text: str, access: Access | None = None) -> list[str]:
        """The periods that a question names, as exact dates, and for one that is still running where the data ends.
        A comparison made by hand has to stop there, too."""
        now = self.calendar.now(dt.datetime.fromtimestamp(self.clock(), UTC))
        fresh = self.read_at and self.calendar.now(dt.datetime.fromtimestamp(self.read_at, UTC)).date() == now.date()
        seen = {r.source for r in self.readings(access)}
        out = []
        for found in self.calendar.find(text, now)[:4]:
            period = found.period
            line = f"{text[found.start:found.end]}: {period.start.date().isoformat()} to {period.last_day.isoformat()}"
            for source, through in self.ends.items() if fresh else ():
                at = dt.datetime.fromisoformat(through)
                stop = (at if "T" in through else at + dt.timedelta(days=1)).replace(tzinfo=self.calendar.zone)
                if source not in seen or not period.start < now or period.end <= stop:
                    continue
                line += f"; the data of {source} ends {said(through, now.date())}"
                if period.start < stop:
                    clock = f" up to {at:%H:%M}" if "T" in through else ""
                    line += f", so compare its figures with {self.calendar.before(self.calendar.so_far(period, stop)).label}{clock}"
            out.append(line)
        return out

    # Telling ------------------------------------------------------------------------------------

    def readings(self, access: Access | None = None) -> list[Reading]:
        """What is known now, for this role. Never waits for a database. Readings of another day are left out."""
        self._asked = self.clock()
        if self.clock() - self.read_at > self.every():
            self._wake.set()
        today = self.calendar.now(dt.datetime.fromtimestamp(self.clock(), UTC)).date().isoformat()
        found = [r for r in self._found if r.day == today]
        if access is None:
            return found
        may = sight(self.app, access)
        seen = {(m.source, m.name) for m in self.app.meaning.metrics if may(m) is not None}
        return [r for r in found if (r.source, r.metric) in seen]

    def text(self, access: Access | None = None, *, spoken: bool = False) -> str:
        """The state of the business in a few lines, or "" when nothing is known yet."""
        found = self.readings(access)
        if not found:
            return ""
        by_metric: dict[str, list[Reading]] = {}
        for r in found:
            by_metric.setdefault(r.metric, []).append(r)
        at = dt.datetime.fromtimestamp(min(r.read_at for r in found), self.calendar.zone)
        lines, ends, doubts, drafts = [], {}, {}, []
        chosen = list(by_metric.items())[:3 if spoken else _MOST]
        for name, rows in chosen:
            told = [r for r in reversed(rows) if r.grain != "week"] if spoken else rows
            lines += [r.text if spoken else f"- {r.text}" for r in told or rows]
            if rows[0].through:
                ends.setdefault((rows[0].source, rows[0].through), []).append(name)
            if rows[0].doubt:
                doubts.setdefault(rows[0].doubt, []).append(name)
            if not rows[0].confirmed:
                drafts.append(name)
        first = []
        for (source, through), names in ends.items():   # said first, because every number below depends on it
            others = [name for name, rows in chosen if rows[0].source == source and name not in names]
            of, whose = (f" for {join(names)}", "its" if len(names) == 1 else "their") if others else (f" of {source}", "its")
            if len(names) == len(chosen):
                of, whose = "", "all"
            first.append(f"The data{of} ends {said(through, at.date())}, so {whose} comparisons stop there.")
        lines = first + lines
        for last, names in doubts.items():
            lines.append(f"The last row for {join(names)} came {said(last, at.date())}, longer ago than usual, so today may not be complete.")
        if drafts:
            lines.append(f"Nobody has confirmed yet how {join(drafts)} {'is' if len(drafts) == 1 else 'are'} counted.")
        months = [r for r in found if r.grain == "month"]
        if months and not spoken:
            lines.append(f"{months[0].name.capitalize()} is {months[0].period}, compared with {months[0].against}.")
        lines.append(f"Read at {at:%H:%M}.")
        return (" " if spoken else "\n").join(lines)


def _than(grain: str, period: Period, before: Period, stop: str = "") -> str:
    """What the number is compared with, in words that can be said aloud. `stop` is the time of day where the data ends."""
    if grain == "day":
        return "the same hours yesterday"
    up_to = f" up to {stop}" if stop else ""
    if grain == "week":
        return f"the same days last week{up_to}"
    if before.start.day != 1:                       # the month before was too short, so other days were taken
        return f"{before.label}{up_to}"
    return f"the same days of {before.start:%B}{up_to}" if period.cut else f"{before.start:%B}"


def _plain(value: Any, empty: int | None) -> Any:
    """A number that JSON can hold. The sum of no rows is empty in SQL and 0 for people."""
    found = number(value)
    if found is None:
        return empty
    return found if isinstance(found, (int, float)) else int(found) if found == found.to_integral_value() else float(found)
