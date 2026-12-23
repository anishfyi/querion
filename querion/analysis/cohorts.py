"""Do people come back? One row for each group that started together, one column for each step after.

A step that isn't over yet stays empty. Counting it would make every newest group look as if
it had suddenly stopped coming, which is the usual mistake in these tables.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field

from querion.analysis.series import moments, step
from querion.analysis.values import AnalysisError, column, label, number, percent
from querion.types import Chart, Series, Table


@dataclass
class Cohort:
    start: dt.date
    size: int
    kept: list[int | None]              # people seen at each step; None when that step isn't over

    def share(self, place: int) -> float | None:
        seen = self.kept[place] if place < len(self.kept) else None
        return None if seen is None or not self.size else seen / self.size


@dataclass
class Cohorts:
    grain: str
    rows: list[Cohort] = field(default_factory=list)
    average: list[float | None] = field(default_factory=list)       # over all groups that have finished that step, by size
    text: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def steps(self) -> int:
        return max((len(r.kept) for r in self.rows), default=0)

    def table(self, *, shares: bool = True) -> Table:
        columns = ["started", "people", *[f"{self.grain} {k}" for k in range(self.steps)]]
        rows = []
        for row in self.rows:
            cells = [row.share(k) if shares else (row.kept[k] if k < len(row.kept) else None) for k in range(self.steps)]
            rows.append([row.start, row.size, *cells])
        if shares and self.rows:
            rows.append(["All", sum(r.size for r in self.rows), *self.average])
        return Table(columns, rows, source="calculation", title=f"Who came back, by {self.grain}")

    def chart(self) -> Chart:
        def cells(row: Cohort) -> list[float | None]:
            return [None if (s := row.share(k)) is None else s * 100 for k in range(self.steps)]
        return Chart("heatmap", "Share of people who came back", [f"{self.grain} {k}" for k in range(self.steps)],
                     [Series(_said(r.start, self.grain), cells(r)) for r in self.rows], unit="%")


def floor(when: dt.datetime, grain: str, week_starts: int = 0) -> dt.datetime:
    day = when.replace(hour=0, minute=0, second=0, microsecond=0)
    if grain == "week":
        return day - dt.timedelta(days=(day.weekday() - week_starts) % 7)
    if grain == "month":
        return day.replace(day=1)
    if grain == "quarter":
        return day.replace(month=(day.month - 1) // 3 * 3 + 1, day=1)
    if grain == "day":
        return day
    raise AnalysisError("Cohorts go by day, week, month or quarter.")


def cohorts(table: Table, who: str, when: str, *, grain: str = "month", until: dt.date | None = None, week_starts: int = 0) -> Cohorts:
    """From one row for each visit or order: a person's group is the time of their first row.

    until   the first day without complete data, usually today. Steps that end after it stay empty.
    """
    place, times = column(table, who), moments(table, when)
    seen: dict[str, set[dt.datetime]] = defaultdict(set)
    skipped = 0
    for row, time in zip(table.rows, times):
        if row[place] is None or time is None:
            skipped += 1
            continue
        seen[_key(row[place])].add(floor(time, grain, week_starts))
    counts: dict[tuple[dt.datetime, dt.datetime], int] = defaultdict(int)
    for days in seen.values():
        first = min(days)
        for day in days:
            counts[first, day] += 1
    out = _build(counts, grain, until, week_starts)
    if skipped:
        out.notes.append(f"{skipped:,} rows without a person or a date were left out.")
    if table.truncated:
        out.notes.append("The table was cut off, so some people are missing. Group in the query instead.")
    out.text = _words(out)
    return out


def retention(
    table: Table, started: str, active: str, people: str, *, grain: str = "month", until: dt.date | None = None, week_starts: int = 0,
) -> Cohorts:
    """The same from rows that the database has already counted: when they started, when they were active, how many people."""
    place = column(table, people)
    counts: dict[tuple[dt.datetime, dt.datetime], int] = defaultdict(int)
    for row, first, day in zip(table.rows, moments(table, started), moments(table, active)):
        count = number(row[place])
        if first is None or day is None or count is None:
            continue
        a, b = floor(first, grain, week_starts), floor(day, grain, week_starts)
        if (a, b) in counts:
            raise AnalysisError(f"There are two rows for one {grain}. Count people by {grain} in the query, or some count twice.")
        counts[a, b] = int(count)
    out = _build(counts, grain, until, week_starts)
    out.text = _words(out)
    return out


def _key(value) -> str:
    return str(value).strip()


def _build(counts: dict[tuple[dt.datetime, dt.datetime], int], grain: str, until: dt.date | None, week_starts: int) -> Cohorts:
    out = Cohorts(grain)
    counts = {k: v for k, v in counts.items() if k[1] >= k[0]}
    if not counts:
        return out
    newest = max(b for _, b in counts)
    if until is None:
        end = newest                                         # the newest step may still be running
        if len({b for _, b in counts}) > 1:
            out.notes.append(f"The newest {grain} is left out, because it may not be over. Set `until` to include it.")
        else:
            end = step(newest, grain)
    else:
        end = floor(dt.datetime(until.year, until.month, until.day), grain, week_starts)
    first = min(a for a, _ in counts)
    starts = []
    while first < step(newest, grain) and len(starts) < 600:
        starts.append(first)
        first = step(first, grain)
    for start in starts:
        size = counts.get((start, start), 0)
        if not size:
            continue
        if start >= end:                                     # its first step isn't over, so its size isn't known either
            continue
        kept, when = [], start
        while when <= newest:
            kept.append(counts.get((start, when), 0) if when < end else None)
            when = step(when, grain)
        while kept and kept[-1] is None:
            kept.pop()
        out.rows.append(Cohort(start.date(), size, kept))
    for k in range(out.steps):
        done = [r for r in out.rows if k < len(r.kept) and r.kept[k] is not None]
        out.average.append(sum(r.kept[k] for r in done) / sum(r.size for r in done) if done else None)      # type: ignore[misc]
    return out


def _words(out: Cohorts) -> str:
    if not out.rows:
        return "There is no finished period to follow people from."
    people = sum(r.size for r in out.rows)
    text = [f"{people:,} people in {len(out.rows)} group{'' if len(out.rows) == 1 else 's'} by {out.grain}."]
    if len(out.average) > 1 and out.average[1] is not None:
        known = {k: share for k, share in enumerate(out.average) if share is not None and k in (1, 3, 6, 12)}
        text.append(f"{', '.join(f'{percent(share)} came back in {out.grain} {k}' for k, share in known.items())}.")
        done = [r for r in out.rows if r.share(1) is not None]
        if len(done) >= 4:
            half = len(done) // 2
            old, new = (sum(r.kept[1] for r in part) / sum(r.size for r in part) for part in (done[:half], done[half:]))     # type: ignore[misc]
            if abs(new - old) >= 0.03:
                often = "more" if new > old else "less"
                text.append(f"Newer groups come back {often} often: {percent(new)} against {percent(old)} in {out.grain} 1.")
    else:
        text.append(f"No group has finished its first {out.grain} yet.")
    return " ".join(text + out.notes)


def _said(day: dt.date, grain: str) -> str:
    return f"{day:%b %Y}" if grain in ("month", "quarter") else label(day)
