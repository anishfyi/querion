"""Finds the moment where the data of a metric ends, so that a load at 8:40 isn't told as a bad afternoon.

Most companies load their data once a night or once a morning. A comparison that runs up to now then
sets half a day against a whole one. So every running period ends where the data ends, on both sides.

Whether data has ended or it is only quiet is decided by what usually comes: how many rows there were
between the same two times of the week in earlier weeks. That knows about closed nights and Sundays,
which an average gap doesn't. Without earlier weeks, the average gap has to do.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from querion.analysis.values import moment, number
from querion.mind.meaning import Metric
from querion.mind.metricsql import counting, newest, series, times_of
from querion.mind.periods import MONTHS, UTC, Calendar, Period
from querion.mind.reads import dialect, known_tables, read

log = logging.getLogger("querion.fresh")

_BACK = 60          # days to look at
_WEEKS = 8          # earlier weeks to compare a silence with
_DAY = dt.timedelta(days=1)
_HOUR = dt.timedelta(hours=1)
_SOON = dt.timedelta(minutes=5)         # a pause that is never worth a query
_LATE = dt.timedelta(minutes=30)        # a shorter delay changes the comparison, but nobody has to hear of it


@dataclass(frozen=True)
class End:
    """Until when the numbers of a metric are complete."""

    until: dt.datetime
    newest: dt.datetime | None = None   # its last row, or that of its source
    ended: bool = False                 # the data stops before now, and that is worth saying
    doubt: bool = False                 # few rows a day, and none for longer than usual: quiet, or not loaded yet

    @property
    def reach(self) -> dt.datetime:
        """Up to where a cautious reader compares: before a silence that may only be a late load."""
        return self.newest.replace(microsecond=0) + dt.timedelta(seconds=1) if self.doubt and self.newest else self.until

    @property
    def through(self) -> str:
        """For keeping: the last full day, or the moment when it ends inside a day."""
        if not self.ended:
            return ""
        whole = self.until.time() == dt.time()
        return (self.until.date() - _DAY).isoformat() if whole else (self.newest or self.until).replace(tzinfo=None).isoformat(timespec="minutes")


def ways(app: Any, metric: Metric) -> tuple[str, str]:
    """The SQL dialect of a metric, and how its time column keeps time."""
    language = dialect(app, metric.source)
    return language, times_of(metric, known_tables(app, metric.source), language)


def spoken(through: str, today: dt.date) -> str:
    """`End.through` in words: "at 08:39 today", "on 21 December"."""
    at = dt.datetime.fromisoformat(through)
    day = f"{at.day} {MONTHS[at.month - 1]}"
    if len(through) == 10:
        return f"on {day}"
    near = {today: " today", today - _DAY: " yesterday"}.get(at.date(), f" on {day}")
    return f"at {at:%H:%M}{near}"


async def data_ends(app: Any, calendar: Calendar, metrics: Sequence[Metric], now: dt.datetime) -> dict[tuple[str, str], End]:
    """(source, name) -> where its data ends. The metrics of one source are looked at together: when orders still come in,
    a day without refunds is good news and not missing data."""
    looks = await asyncio.gather(*(_look(app, calendar, m, now) for m in metrics))
    out: dict[tuple[str, str], End] = {}
    for source in {m.source for m in metrics}:
        out |= await _source(calendar, [look for look in looks if look.metric.source == source], now)
    return out


@dataclass
class _Look:
    """What a metric's own rows say about time."""

    app: Any
    metric: Metric
    times: str
    calendar: Calendar
    newest: dt.datetime | None = None
    oldest: dt.datetime | None = None
    count: int = 0

    @property
    def gap(self) -> dt.timedelta:
        """The usual time between two rows, day and night."""
        if self.newest is None or self.oldest is None or self.count < 2:
            return dt.timedelta(days=_BACK)
        return max(self.newest - self.oldest, _DAY) / self.count

    async def usual(self, start: dt.datetime, end: dt.datetime) -> tuple[float, bool]:
        """How many rows usually come after one moment and before another, and whether some came every time."""
        if self.times != "date":
            start += dt.timedelta(seconds=1)            # the row at `start` is there
        length = end - start
        if length <= dt.timedelta(0) or self.oldest is None:
            return 0.0, False
        step = -(-length // (7 * _DAY)) * 7             # whole weeks, long enough not to meet the silence itself
        back = [d for k in range(1, _WEEKS + 1) if (d := k * step * _DAY) <= start - self.oldest]
        if back:
            spans = [Period(self._shift(start, d), self._shift(end, d)) for d in back]
            try:
                counts = await self._count(spans)
                return sum(counts) / len(counts), len(counts) >= 6 and min(counts) > 0
            except Exception as exc:                    # some databases or queries can't do this, and the gap still can
                log.debug("Earlier weeks of %s can't be counted: %s", self.metric.name, type(exc).__name__)
        return length / self.gap, False

    def _shift(self, at: dt.datetime, by: dt.timedelta) -> dt.datetime:
        """The same time by the clock on the wall."""
        return (at.replace(tzinfo=None) - by).replace(tzinfo=self.calendar.zone)

    async def _count(self, spans: list[Period]) -> list[float]:
        found = dict.fromkeys((str(i) for i in range(len(spans))), 0.0)
        language = dialect(self.app, self.metric.source)
        for sql in series(counting(self.metric, language), spans, language, times=self.times, names=list(found)):
            for name, value in (await read(self.app, self.metric.source, sql)).rows:
                found[str(name).strip()] = float(number(value) or 0)
        return list(found.values())


async def _look(app: Any, calendar: Calendar, metric: Metric, now: dt.datetime) -> _Look:
    language, times = ways(app, metric)
    look = _Look(app, metric, times, calendar)
    sql = newest(metric, Period(calendar.at(now.date() - _BACK * _DAY), now), language, times=times)
    if not sql:
        return look
    try:
        last, count, first = (await read(app, metric.source, sql, limit=2)).rows[0]
    except Exception:                                   # the metric itself will say what is wrong
        return look

    zone = calendar.zone if times in ("date", "local") else UTC
    look.newest, look.oldest, look.count = _there(last, zone, calendar), _there(first, zone, calendar), int(count or 0)
    return look


def _there(value: Any, zone: dt.tzinfo, calendar: Calendar) -> dt.datetime | None:
    """A time from the database on the company's clock. One that carries its zone is right as it is, in whatever zone it comes."""
    if isinstance(value, str):
        with contextlib.suppress(ValueError):
            value = dt.datetime.fromisoformat(value.strip())
    if isinstance(value, dt.datetime) and value.tzinfo is not None:
        return value.astimezone(calendar.zone)
    found = moment(value)
    return found and found.replace(tzinfo=zone).astimezone(calendar.zone)


async def _source(calendar: Calendar, looks: list[_Look], now: dt.datetime) -> dict[tuple[str, str], End]:
    moments = [look for look in looks if look.newest and look.times != "date"]
    whole = End(now)
    if moments:
        latest = max(moments, key=lambda look: look.newest or now)
        busiest = max(moments, key=lambda look: look.count)
        whole = await _ended(busiest, latest.newest or now, now, enough=3.0)
    return dict([((look.metric.source, look.metric.name), await _own(calendar, look, whole, now)) for look in looks])


async def _ended(look: _Look, newest: dt.datetime, now: dt.datetime, *, enough: float) -> End:
    """Whether rows that usually come between the newest one and now are missing."""
    silence, gap = now - newest, look.gap
    if silence <= max(_SOON, gap / 2):
        return End(now, newest)
    missing, _ = await look.usual(newest, now)
    before = newest.date() < now.date()
    if gap <= _HOUR:
        if missing < enough:
            return End(now, newest)
        end = newest.replace(microsecond=0) + dt.timedelta(seconds=1)
        midnight = look.calendar.at(newest.date() + _DAY)
        if before and (await look.usual(newest, midnight))[0] < 1:          # nothing else would have come on that day
            end = midnight
        return End(end, newest, silence > _LATE)
    # With a few rows a day, a quiet afternoon is normal. A day is only left out when it has none at all.
    if before and missing >= (min(enough, 0.5) if gap < _DAY else enough):
        return End(look.calendar.at(newest.date() + _DAY), newest, True)
    return End(now, newest, doubt=not before and missing >= enough)


async def _own(calendar: Calendar, look: _Look, whole: End, now: dt.datetime) -> End:
    """The end for one metric. Its own rows can stop while others of the source go on, which takes more to believe."""
    if look.times == "date":
        return await _by_day(calendar, look, whole, now)
    if look.newest is None:
        return whole
    silence = whole.until - look.newest
    if silence <= 2 * _HOUR:
        return whole
    if look.gap <= _HOUR or silence > 2 * _DAY:         # a few rows a day have to be missing for days, or a week without refunds would be cut off
        own = await _ended(look, look.newest, whole.until, enough=10.0)
        if own.ended:
            return own
    if not whole.ended and look.gap > _HOUR and (await look.usual(look.newest, now))[0] >= 3:
        return End(whole.until, look.newest, doubt=True)
    return whole


async def _by_day(calendar: Calendar, look: _Look, whole: End, now: dt.datetime) -> End:
    """A table with dates has no finished today. A day that is always there and now isn't, isn't loaded yet."""
    midnight = calendar.at(now.date())
    end = min(midnight, calendar.at(whole.until.date()))
    result = End(end, look.newest, whole.ended and end < midnight)
    if look.newest is None:
        return result
    after = calendar.at(look.newest.date() + _DAY)
    if after < end:
        missing, always = await look.usual(after, end)
        if always or missing >= 3:
            return End(after, look.newest, True)
    return result
