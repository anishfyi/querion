"""Judges one metric for an alert: over a fixed limit, or out of the ordinary for this time of the day.

A day that is still running is compared with the same part of earlier days, so that 14:05 on
a Monday isn't measured against whole days. The words and the chart are made here, without a
model, so an alert costs one query and can't say anything that isn't in the data.
"""

from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field
from typing import Any

from querion.analysis.outliers import unusual
from querion.analysis.values import number, show
from querion.guard.access import Access
from querion.mind.fresh import data_ends, spoken, ways
from querion.mind.meaning import Metric
from querion.mind.metricsql import adds_up, series
from querion.mind.periods import MONTHS, WEEKDAYS, Calendar, Period
from querion.mind.timing import Alert
from querion.types import Answer, Chart, Query, Series, Table

_BACK = {"day": 56, "week": 16, "month": 13}            # how many earlier periods say what is normal
_KEEP = 40 * 3600.0                                     # seconds that an old value may be used again

Kept = dict[tuple[str, str, str], tuple[float, float | None]]


@dataclass
class Judged:
    fire: bool
    why: str                            # one line for the log
    key: str = ""                       # the period that was judged; one alert for each
    value: float | None = None
    stopped: bool = False               # rows that usually come by now are missing
    enough: bool = True                 # False when there is too little history to say what is normal
    answer: Answer | None = None
    sql: list[str] = field(default_factory=list)


def before_running(calendar: Calendar, alert: Alert, at: dt.datetime) -> tuple[str, dt.datetime]:
    """The key of the last full period, and when the running one began."""
    running = calendar.unit(alert.grain if alert.grain in _BACK else "day", 0, at)
    grain = running.grain
    return f"{grain}:{calendar.step(running.start.date(), grain, -1).isoformat()}", running.start


async def judge(app: Any, calendar: Calendar, metric: Metric, alert: Alert, at: dt.datetime, access: Access, *, whole: bool = False,
                done: str = "", kept: Kept | None = None) -> Judged:
    """Look at the metric as it was at `at`, up to where its data ends. `whole` judges the last period that the data
    covers completely, and does nothing when that is the one called `done`."""
    grain = alert.grain if alert.grain in _BACK else "day"
    others = [m for m in app.meaning.metrics if m.confirmed and m.source == metric.source and m is not metric][:3]
    data = (await data_ends(app, calendar, [metric, *others], at))[metric.source, metric.name]
    until, stopped = data.reach, data.ended or data.doubt
    through = data.through or (until.replace(tzinfo=None).isoformat(timespec="minutes") if data.doubt else "")
    running = calendar.unit(grain, 0, at)
    end = None
    if whole or (alert.limit is not None and alert.way == "down"):
        now = _span(calendar, calendar.step(calendar.floor(until.date(), grain), grain, -1), grain)
    elif until <= running.start:
        return Judged(False, f"the data ends {spoken(through, at.date())}" if through else "nothing has come yet", stopped=stopped)
    else:
        now = Period(running.start, until)
        end = until.replace(tzinfo=None) - running.start.replace(tzinfo=None)
    key = f"{grain}:{now.start.date().isoformat()}"
    if whole and key == done:
        return Judged(False, "that period was looked at before", key, stopped=stopped)
    count = _BACK[grain] if alert.limit is None else 27 if grain == "day" else 8
    spans = [_part(calendar, calendar.step(now.start.date(), grain, -i), grain, end) for i in range(count, 0, -1)] + [now]
    values, sql, seconds = await _values(app, metric, spans, access, kept)
    value = values[-1]
    if value is None:
        return Judged(False, "there is no value", key, stopped=stopped, sql=sql)
    past = [v for v in values[:-1] if v is not None]
    when = _when(now, grain, end is not None)
    if alert.limit is not None:
        fire = value > alert.limit if alert.way != "down" else value < alert.limit
        side = "over" if alert.way != "down" else "under"
        said = f"That is {side} your limit of {show(_neat(alert.limit), metric.unit)}."
        verdict_words = f"is {side} the limit"
    else:
        verdict = unusual(past, value, season=7 if grain == "day" else 1, direction=alert.way)
        if not verdict.enough:
            return Judged(False, "there is too little history to say what is normal", key, value, stopped, False, sql=sql)
        fire = verdict.unusual
        side = "high" if verdict.direction == "up" else "low"
        part = "by this time" if end is not None else f"for a {grain}"
        usual = f"{show(_neat(verdict.low), metric.unit)} to {show(_neat(verdict.high), metric.unit)}"
        said = f"That is unusually {side}: {usual} is normal {part}."
        verdict_words = f"is unusually {side}"
    if not fire:
        return Judged(False, f"{show(_neat(value), metric.unit)} is normal", key, value, stopped, sql=sql)
    text = f"**{metric.name}** {when}: {show(_neat(value), _unit(metric))}. {said}"
    if through and end is not None:
        text += f" The data ends {spoken(through, at.date())}, and earlier {grain}s are counted up to the same time."
    shown = min(28, len(spans)) if grain == "day" else len(spans)
    days = [s.start.date() for s in spans[-shown:]]
    note = f"Each {grain} up to {_clock(until)}" if end is not None and grain == "day" else f"By {grain}"
    table = Table([grain, metric.name], [[d, v] for d, v in zip(days, values[-shown:])], source=metric.source, query=sql[0], seconds=seconds,
                  id="t1", title=metric.name)
    line = Series(metric.name, values[-shown:])
    chart = Chart("line", f"{metric.name} {verdict_words}", list(days), [line], metric.unit, note, [days[-1]], table="t1")
    answer = Answer(text, headline=text.replace("**", ""), tables=[table], charts=[chart],
                    queries=[Query(metric.source, q, len(table.rows), seconds, "t1") for q in sql[:1]],
                    next=[f"What is behind {metric.name.lower()} {when.partition(' until ')[0]}?", f"{metric.name} by week for the last 3 months"])
    return Judged(True, headline(text), key, value, stopped, answer=answer, sql=sql)


async def silence(app: Any, calendar: Calendar, metric: Metric, at: dt.datetime) -> Answer:
    """What to say when rows stop that at this time have always been there. It can't know which of the two it is."""
    others = [m for m in app.meaning.metrics if m.confirmed and m.source == metric.source and m is not metric][:3]
    data = (await data_ends(app, calendar, [metric, *others], at))[metric.source, metric.name]
    last = spoken(data.newest.replace(tzinfo=None).isoformat(timespec="minutes"), at.date()) if data.newest else "a while ago"
    text = (f"**{metric.name}**: the last entry came {last}. On other days there are newer ones by {_clock(at)}. "
            f"Either {metric.name.lower()} or the loading of the data has stopped.")
    return Answer(text, headline=text.replace("**", ""), next=[f"{metric.name} by hour, today and yesterday"])


def headline(text: str) -> str:
    return text.replace("**", "").partition(". ")[0]


async def _values(app: Any, metric: Metric, spans: list[Period], access: Access, kept: Kept | None) -> tuple[list[float | None], list[str], float]:
    """The metric for each span. Old spans don't change much, so they are read once a day and not every hour."""
    kept = {} if kept is None else kept
    language, times = ways(app, metric)
    now = time.monotonic()
    for old in [k for k, (read_at, _) in kept.items() if now - read_at > _KEEP]:
        del kept[old]

    def name(span: Period) -> tuple[str, str, str]:
        return f"{metric.source}.{metric.name}", metric.sql + metric.time_column + times, f"{span.start.isoformat()}/{span.end.isoformat()}"
    missing = [s for i, s in enumerate(spans) if i == len(spans) - 1 or name(s) not in kept]
    empty = 0.0 if adds_up(metric, language) else None
    sql = series(metric, missing, language, times=times, names=[str(i) for i in range(len(missing))])
    seconds = 0.0
    for query in sql:
        table = await app.library.read(access, metric.source, query, limit=1000)
        seconds += table.seconds
        for row in table.rows:
            found = number(row[1])
            kept[name(missing[int(str(row[0]).strip())])] = now, empty if found is None else float(found)
    return [kept[name(s)][1] if name(s) in kept else empty for s in spans], sql, seconds


def _span(calendar: Calendar, first: dt.date, grain: str) -> Period:
    return Period(calendar.at(first), calendar.at(calendar.step(first, grain, 1)))


def _part(calendar: Calendar, first: dt.date, grain: str, length: dt.timedelta | None) -> Period:
    """The same part of an earlier period, by the clock on the wall. A shorter month ends where it ends."""
    whole = _span(calendar, first, grain)
    if length is None:
        return whole
    end = (whole.start.replace(tzinfo=None) + length).replace(tzinfo=calendar.zone)
    return Period(whole.start, min(end, whole.end))


def _when(span: Period, grain: str, running: bool) -> str:
    day = f"{WEEKDAYS[span.start.weekday()]}, {span.start.day} {MONTHS[span.start.month - 1]}"
    if grain == "day":
        return f"today until {_clock(span.end)}" if running else f"on {day}"
    if running:
        return f"this {grain} so far"
    return f"in {MONTHS[span.start.month - 1]}" if grain == "month" else f"in the week of {day}"


def _clock(at: dt.datetime) -> str:
    return f"{at.hour}:{at.minute:02d}"


def _unit(metric: Metric) -> str:
    return "" if metric.unit.lower() in metric.name.lower() else metric.unit


def _neat(value: float) -> float | int:
    """Limits and ranges for reading: 5,114.28 becomes 5,114 and 41.0 becomes 41."""
    return int(round(value)) if abs(value) >= 100 or float(value).is_integer() else round(value, 1 if abs(value) >= 10 else 2)
