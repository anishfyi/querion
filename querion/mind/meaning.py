"""What the company's words and numbers mean: `meaning.yaml`, beside the settings file.

People read and edit that file, so Querion changes only the entry it has to and keeps
comments and order. It has these sections, all optional:

    metrics     one query each, with the period put in at {start} and {end} or on time_column
    terms       words and what they mean here
    approved    questions with a query that a person has checked
    joins       which columns belong together, and joins that give wrong totals
    tables      notes on tables and columns
    proposed    what people said in chats, waiting for an owner

What is under `proposed` is used for nothing until an owner accepts it. Otherwise anybody
in a chat could change what "revenue" means for everyone.
"""

from __future__ import annotations

import copy
import datetime as dt
import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from querion.mind import yamledit
from querion.mind.matching import Matcher
from querion.mind.metricsql import dates_in, over, takes_period, with_places
from querion.mind.periods import Calendar, Period
from querion.types import new_id

if TYPE_CHECKING:
    from querion.config import Config

FILE = "meaning.yaml"
_HEAD = """\
# What the company's words and numbers mean. Querion reads this file before it answers.
# Edit it freely. Querion adds to it, but never changes your comments or the order.
# A metric is used without a second look only when it says `confirmed: true`.
"""


class MeaningError(ValueError):
    """The file can't be read, or an entry can't be used. The message says where and what to do."""


@dataclass
class Metric:
    name: str
    about: str = ""
    source: str = ""
    sql: str = ""
    unit: str = ""
    time_column: str = ""
    dimensions: list[str] = field(default_factory=list)
    synonyms: list[str] = field(default_factory=list)
    good: str = ""                  # "up" or "down": which way is good news
    confirmed: bool = False
    times: str = ""                 # how time_column keeps time: utc, local, zone or date. Empty: from its type


@dataclass
class Term:
    word: str
    means: str = ""
    confirmed: bool = True


@dataclass
class Approved:
    """A question with a query that a person has checked."""

    question: str
    source: str = ""
    sql: str = ""
    chart: Any = ""                 # a kind such as "line", or a whole Chart as a dict
    by: str = ""
    times: str = ""                 # as in Metric, for {start} and {end}


@dataclass
class Join:
    """How two tables belong together: "order_items.order_id = orders.id"."""

    join: str
    source: str = ""
    about: str = ""
    avoid: bool = False
    confirmed: bool = True


@dataclass
class TableNote:
    name: str
    source: str = ""
    about: str = ""
    columns: dict[str, str] = field(default_factory=dict)       # column -> note
    confirmed: bool = True


@dataclass
class Proposal:
    """Something a person said in a chat. `item` holds the fields of the entry it would become."""

    kind: str                       # metric, term, approved, join or table
    item: dict[str, Any] = field(default_factory=dict)
    by: str = ""
    at: str = ""
    said: str = ""
    id: str = field(default_factory=lambda: new_id("p_"))


@dataclass
class Match:
    """An entry that may answer a question. Only a `sure` one may answer without the model."""

    kind: str                       # "approved" or "metric"
    item: Any
    score: float                    # 0 to 1
    sure: bool
    period: Period | None = None
    left: list[str] = field(default_factory=list)       # words of the question that this entry doesn't explain
    why_not: str = ""               # the reason when it isn't sure


_SECTIONS: dict[str, tuple[type, str]] = {
    "metrics": (Metric, "name"), "terms": (Term, "word"), "approved": (Approved, "question"), "joins": (Join, "join"),
    "tables": (TableNote, "name"), "proposed": (Proposal, "id"),
}
_KIND = {"metric": "metrics", "term": "terms", "approved": "approved", "join": "joins", "table": "tables"}
_ALWAYS = {"confirmed"}             # written for metrics even when it is the default, because a person should see it


class Meaning:
    def __init__(self, path: str | Path | None = None, calendar: Calendar | None = None) -> None:
        self.path = Path(path) if path else None
        self.calendar = calendar or Calendar()
        self.metrics: list[Metric] = []
        self.terms: list[Term] = []
        self.approved: list[Approved] = []
        self.joins: list[Join] = []
        self.tables: list[TableNote] = []
        self.proposed: list[Proposal] = []
        self.problems: list[str] = []       # what a person should put right in the file
        self._text = ""
        self._base: dict[str, list[Any]] = {name: [] for name in _SECTIONS}
        self._stamp: tuple[int, int] | None = None
        self._matcher: Matcher | None = None
        self._seen = ""

    @classmethod
    def load(cls, path: str | Path, calendar: Calendar | None = None) -> Meaning:
        """Read the file. One that isn't there yet is empty, and `save` makes it."""
        made = cls(path, calendar)
        made._read()
        return made

    @classmethod
    def from_config(cls, config: Config) -> Meaning:
        return cls.load((config.path.parent if config.path else config.home) / FILE, Calendar.from_config(config))

    # The file -----------------------------------------------------------------------------------

    def _read(self) -> None:
        assert self.path is not None
        self._stamp = _stamp(self.path)
        self._take(_text(self.path) if self._stamp else "")

    def _take(self, text: str) -> None:
        try:
            data = yamledit.read(text)
        except yamledit.YamlError as exc:
            raise MeaningError(f"{self.path or FILE}, {exc}. Correct that line and try again.") from exc
        problems: list[str] = []
        found = {name: _items(data.get(name), name, problems) for name in _SECTIONS}
        strange = [name for name in data if name not in (*_SECTIONS, "version")]
        problems += [f"The section `{name}` isn't known. The sections are {', '.join(_SECTIONS)}." for name in strange]
        for name, items in found.items():
            setattr(self, name, items)
        self._text, self._base, self.problems, self._matcher = text, copy.deepcopy(found), problems, None

    def refresh(self) -> bool:
        """Take in what a person has changed in the file. A broken file is reported in `problems`, and the last good one stays in use."""
        if self.path is None or _stamp(self.path) == self._stamp or self._changes():
            return False
        try:
            self._read()
        except MeaningError as exc:
            self.problems = [str(exc)]
            return False
        return True

    def save(self) -> None:
        """Write what has changed since the file was read, and nothing else. Changes that a person made meanwhile stay."""
        changes = self._changes()
        if self.path is None or not changes:
            return
        now = _stamp(self.path)
        text = self._text if now == self._stamp else _text(self.path) if now else ""
        for section, what, key, item in changes:
            text = _apply(text or _HEAD, section, what, key, item)
        _write(self.path, text)
        self._stamp = _stamp(self.path)
        self._take(text)

    def _changes(self) -> list[tuple[str, str, tuple[str, int], Any]]:
        out: list[tuple[str, str, tuple[str, int], Any]] = []
        for section, (cls, id_name) in _SECTIONS.items():
            before, after = _keyed(self._base[section], id_name), _keyed(list(getattr(self, section)), id_name)
            out += [(section, "remove", key, None) for key in reversed(before) if key not in after]
            for key, item in after.items():
                if key not in before:
                    out.append((section, "add", key, _plain(item)))
                    continue
                old, new = _plain(before[key]), _plain(item)
                if old != new:
                    named = [f.name for f in fields(cls)]
                    out.append((section, "set", key, {k: new.get(k) for k in named if old.get(k) != new.get(k)}))
        return out

    # Proposals ----------------------------------------------------------------------------------

    def propose(self, kind: str, item: dict[str, Any], *, by: str = "", said: str = "", now: dt.datetime | None = None) -> Proposal:
        """Keep what somebody said until an owner accepts it. The same proposal twice stays one."""
        if kind not in _KIND:
            raise MeaningError(f"There is no '{kind}' to propose. It can be {', '.join(_KIND)}.")
        cls, id_name = _SECTIONS[_KIND[kind]]
        known = {f.name for f in fields(cls)}
        item = {k: v for k, v in item.items() if k in known and k != "confirmed"}
        if not str(item.get(id_name, "")).strip():
            raise MeaningError(f"A {kind} needs its {id_name}.")
        same = next((p for p in self.proposed if p.kind == kind and p.item == item), None)
        if same:
            return same
        made = Proposal(kind, item, by, self.calendar.now(now).date().isoformat(), re.sub(r"\s+", " ", said).strip()[:300])
        self.proposed.append(made)
        return made

    def accept(self, id: str, *, by: str = "") -> Any:
        """Put a proposal into use. An entry with the same name takes over the proposed fields and keeps the others."""
        found = self._proposal(id)
        section = _KIND[found.kind]
        cls, id_name = _SECTIONS[section]
        items = getattr(self, section)
        name = str(found.item[id_name])
        old = next((i for i in items if str(getattr(i, id_name)).lower() == name.lower()), None)
        fresh = {k: v for k, v in found.item.items() if k != id_name}
        if any(f.name == "confirmed" for f in fields(cls)):
            fresh["confirmed"] = True
        if found.kind == "approved" and not fresh.get("by"):
            fresh["by"] = by or found.by
        if old is None:
            old = cls(**{id_name: name}, **fresh)
            items.append(old)
        else:
            for key, value in fresh.items():
                setattr(old, key, value)
        self.proposed.remove(found)
        return old

    def reject(self, id: str) -> Proposal:
        found = self._proposal(id)
        self.proposed.remove(found)
        return found

    def _proposal(self, id: str) -> Proposal:
        found = next((p for p in self.proposed if p.id == id), None)
        if found is None:
            raise MeaningError("That proposal is no longer waiting.")
        return found

    def approve(self, question: str, source: str, sql: str, *, chart: Any = "", by: str = "", now: dt.datetime | None = None) -> Approved:
        """Keep a checked query for a question. When it reads exactly the period in the question, it also answers for later ones."""
        found = self.calendar.find(question, now)
        times = ""
        if len(found) == 1:
            sql, times = with_places(sql, found[0].period)
        made = Approved(question.strip(), source, sql, chart, by, times)
        self.approved = [a for a in self.approved if a.question.strip().lower() != made.question.lower()] + [made]
        return made

    # Finding ------------------------------------------------------------------------------------

    def match(self, question: str, *, now: dt.datetime | None = None, limit: int = 3) -> list[Match]:
        """Approved questions and metrics that fit, best first. A few milliseconds at most.

        `sure` is strict on purpose. Every word of the question has to be explained by the entry or by the period, and nothing
        else may fit as well. "Revenue last week" is sure; "revenue last week in Delhi" and "why did revenue fall" are not.
        """
        now_there = self.calendar.now(now)
        found = [self._judge(*hit, now_there) for hit in self._words().find(question, now_there)]
        found.sort(key=lambda m: (m.sure, m.score, m.kind == "approved"), reverse=True)
        sure = [m for m in found if m.sure]
        if len(sure) > 1 and not (sure[0].kind == "approved" and all(m.kind == "metric" for m in sure[1:])):
            found = [replace(m, sure=False, why_not="more than one entry fits") if m.sure else m for m in found]
        return found[:limit]

    def answer(self, question: str, *, now: dt.datetime | None = None) -> Match | None:
        """The one entry that may answer without the model, or None."""
        found = self.match(question, now=now, limit=1)
        return found[0] if found and found[0].sure else None

    def query(self, match: Match, dialect: str = "", *, times: str = "") -> str:
        """What to run for a match. Send it through the library like any other query, so the person's role still counts."""
        item = match.item
        if match.kind == "metric":
            return over(item, match.period, dialect, times=times)
        whole = Metric(item.question, source=item.source, sql=item.sql, times=item.times or "utc")
        return over(whole, match.period if "{" in item.sql else None, dialect, times=item.times or times)

    def _judge(self, kind: str, item: Any, score: float, left: list[str], periods: list[Period], reason: str, now: dt.datetime) -> Match:
        period = periods[0] if len(periods) == 1 else None
        why = reason
        if not why and left:
            why = f"the entry doesn't cover: {', '.join(left)}"
        if not why and len(periods) > 1:
            why = "the question names more than one period"
        if not why and period is not None and (period.doubt or period.future):
            why = period.doubt or "the period is in the future"
        if not why and not item.sql.strip():
            why = "it has no query"
        if kind == "metric":
            if not why and not item.confirmed:
                why = "the metric isn't confirmed yet"
            if not why and not takes_period(item):
                why = "the metric can't be read for a period"
            if not why and period is None:
                why = "the question names no period"
        elif not why:
            why = _stale(item, period, self.calendar, now)
        return Match(kind, item, round(score * (1 if not reason else 0.8), 3), not why, period, left, why)

    def _words(self) -> Matcher:
        """The index over names and questions, made again only when something in it changed."""
        seen = repr([(m.name, m.synonyms, m.unit, m.sql) for m in self.metrics]) + repr([(a.question, a.source) for a in self.approved])
        if self._matcher is None or seen != self._seen:
            self._matcher, self._seen = Matcher(self.metrics, self.approved, self.calendar), seen
        return self._matcher

    # For the model ------------------------------------------------------------------------------

    def prompt(self, limit: int = 12_000, *, may: Callable[[Any], Any] | None = None) -> str:
        """The compact text for the model, at most `limit` characters, the most useful first.

        `may` gives back an entry as the person who asks may know it, or None (see `reads.sight`). Text is put on one line,
        so nothing in a note can pass for a new section. The same file gives the same text, which keeps the prompt cached.
        """
        def seen(items: list[Any]) -> list[Any]:
            return items if may is None else [known for i in items if (known := may(i)) is not None]

        metrics = sorted(seen(self.metrics), key=lambda m: not m.confirmed)
        joins = sorted(seen(self.joins), key=lambda j: (not j.avoid, not j.confirmed))
        parts = [
            ("Metrics. Use these queries as they are. Put the period in at {start} and {end}, or as a condition on the time column.",
             [_metric_line(m) for m in metrics], "metric"),
            ("Words", [f"- {_one(t.word)}: {_one(t.means, 400)}{'' if t.confirmed else _GUESS}" for t in self.terms], "word"),
            ("Joins", [_join_line(j) for j in joins], "join"),
            ("Notes on tables", [_table_line(t) for t in seen(self.tables)], "table note"),
            ("Questions with a checked query",
             [f'- "{_one(a.question, 200)}" in {a.source}: {_one(a.sql, 1200)}' for a in seen(self.approved)], "checked question"),
        ]
        out: list[str] = []
        room = limit
        for head, lines, word in parts:
            if not lines:
                continue
            kept, used = [], len(head) + 40
            for line in lines:
                if used + len(line) + 1 > room:
                    break
                kept.append(line)
                used += len(line) + 1
            if not kept:
                continue
            rest = len(lines) - len(kept)
            if rest:
                kept.append(f"({rest} more {word}{'' if rest == 1 else 's'} not shown)")
            block = "\n".join([head, *kept])
            out.append(block)
            room -= len(block) + 2
        return "\n\n".join(out)

    def find(self, text: str, *, may: Callable[[Any], Any] | None = None, limit: int = 8) -> str:
        """Entries that share words with `text`, written as in `prompt`. For what didn't fit there."""
        words = set(re.findall(r"[\w\u0900-\u097F]{3,}", text.lower()))
        lines: list[tuple[int, str]] = []
        for items, write in ((self.metrics, _metric_line), (self.joins, _join_line), (self.tables, _table_line)):
            for item in items:
                known = item if may is None else may(item)
                if known is not None:
                    line = write(known)                 # type: ignore[operator]
                    lines.append((sum(w in line.lower() for w in words), line))
        lines += [(sum(w in f"{t.word} {t.means}".lower() for w in words), f"- {_one(t.word)}: {_one(t.means, 400)}{'' if t.confirmed else _GUESS}")
                  for t in self.terms]
        return "\n".join(line for hits, line in sorted(lines, key=lambda x: -x[0])[:limit] if hits)

    def metric(self, name: str) -> Metric | None:
        """By its name or one of its synonyms."""
        wanted = name.strip().lower()
        return next((m for m in self.metrics if m.name.lower() == wanted), None) or next(
            (m for m in self.metrics if wanted in (s.lower() for s in m.synonyms)), None)


def _stale(item: Approved, period: Period | None, calendar: Calendar, now: dt.datetime) -> str:
    """Why an approved query can't be used for this period, or ""."""
    if "{start" in item.sql or "{end" in item.sql:
        return "" if period else "the question names no period"
    own = calendar.find(item.question, now)
    if period is not None and not (len(own) == 1 and (own[0].period.start, own[0].period.end) == (period.start, period.end)):
        return "the checked query was for another period"
    if dates_in(item.sql):
        if period is None:
            return "the checked query has fixed dates in it"
        if with_places(item.sql, period)[0] == item.sql:
            return "the checked query has the dates of another time in it"
    return ""


# One line for each entry ---------------------------------------------------------------------------

_GUESS = " (a guess)"


def _one(text: Any, most: int = 300) -> str:
    text = re.sub(r"\s+", " ", str(text)).strip()
    return text if len(text) <= most else text[:most - 1].rstrip() + "\u2026"


def _metric_line(m: Metric) -> str:
    head = f"- {_one(m.name, 80)}{f' ({_one(m.unit, 20)})' if m.unit else ''} in {m.source or 'any source'}"
    if m.synonyms:
        head += f", also called {', '.join(_one(s, 40) for s in m.synonyms[:8])}"
    if not m.confirmed:
        head += ". Not confirmed: say so when you use it"
    about = f". {_one(m.about, 400).rstrip('.')}" if m.about else ""
    extra = f". Time: {m.time_column}{f' ({m.times})' if m.times else ''}" if m.time_column else ""
    extra += f". Split by: {', '.join(m.dimensions[:12])}" if m.dimensions else ""
    return f"{head}{about}{extra}\n  {_one(m.sql, 2000)}"


def _join_line(j: Join) -> str:
    about = f". {_one(j.about)}" if j.about else ""
    return f"- {'Avoid' if j.avoid else 'Use'}{f' in {j.source}' if j.source else ''}: {_one(j.join)}{about}{'' if j.confirmed else _GUESS}"


def _table_line(t: TableNote) -> str:
    notes = "; ".join(f"{_one(c, 60)}: {_one(n, 160)}" for c, n in list(t.columns.items())[:40])
    about = f": {_one(t.about).rstrip('.')}." if t.about else ""
    name = f"{f'{t.source}.' if t.source else ''}{_one(t.name, 80)}"
    return f"- {name}{about}{f' Columns: {notes}' if notes else ''}{'' if t.confirmed else _GUESS}"


# Between the file and the entries ------------------------------------------------------------------

def _items(value: Any, section: str, problems: list[str]) -> list[Any]:
    cls, id_name = _SECTIONS[section]
    if value is None:
        return []
    if not isinstance(value, list):
        problems.append(f"`{section}` should be a list. Start each entry with a dash.")
        return []
    out = []
    for number, entry in enumerate(value, start=1):
        if not isinstance(entry, dict) or not str(entry.get(id_name) or "").strip():
            problems.append(f"Entry {number} under `{section}` needs a `{id_name}`.")
            continue
        out.append(cls(**{f.name: _value(f, entry[f.name]) for f in fields(cls) if f.name in entry and entry[f.name] is not None}))
        if section == "metrics":
            if not out[-1].sql.strip():
                problems.append(f"The metric {out[-1].name} has no query.")
            if out[-1].good not in ("", "up", "down"):
                problems.append(f"`good` of the metric {out[-1].name} should be up or down.")
    return out


def _value(spec: Any, value: Any) -> Any:
    """Read what people write: one synonym without a list, a number where a word is meant."""
    default = spec.default_factory() if spec.default_factory is not MISSING else spec.default if spec.default is not MISSING else ""
    if isinstance(default, bool):
        return value if isinstance(value, bool) else str(value).strip().lower() in ("yes", "true", "on")
    if isinstance(default, list):
        return [str(v) for v in value] if isinstance(value, list) else [s.strip() for s in str(value).split(",") if s.strip()]
    if isinstance(default, dict):
        return dict(value) if isinstance(value, dict) else {}
    if spec.name == "chart":
        return value
    return str(value).strip() if spec.name != "sql" else str(value).strip("\n")


def _plain(item: Any) -> dict[str, Any]:
    """The fields worth writing: those that differ from the default."""
    out: dict[str, Any] = {}
    for f in fields(item):
        value = getattr(item, f.name)
        default = f.default_factory() if f.default_factory is not MISSING else f.default
        if value != default or (f.name in _ALWAYS and isinstance(item, Metric)) or f.name == "id":
            out[f.name] = copy.deepcopy(value)
    return out


def _keyed(items: list[Any], id_name: str) -> dict[tuple[str, int], Any]:
    out: dict[tuple[str, int], Any] = {}
    for item in items:
        name, nth = str(getattr(item, id_name)), 0
        while (name, nth) in out:
            nth += 1
        out[name, nth] = item
    return out


def _apply(text: str, section: str, what: str, key: tuple[str, int], item: Any) -> str:
    id_name = _SECTIONS[section][1]
    found = yamledit.read(text).get(section) or []
    places = [i for i, e in enumerate(found) if str((e.get(id_name) if isinstance(e, dict) else "") or "").strip() == key[0]]
    place = places[key[1]] if key[1] < len(places) else None
    try:
        if what == "add":
            return yamledit.append(text, section, item) if place is None else yamledit.update(text, section, place, item)
        if place is None:
            return text                             # a person has taken it out meanwhile
        return yamledit.remove(text, section, place) if what == "remove" else yamledit.update(text, section, place, item)
    except yamledit.YamlError as exc:
        raise MeaningError(f"Querion couldn't change {FILE}: {exc}.") from exc


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        found = path.stat()
    except FileNotFoundError:
        return None
    return found.st_mtime_ns, found.st_size


def _text(path: Path) -> str:
    """With its line ends as they are."""
    try:
        return path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise MeaningError(f"{path} isn't UTF-8 text. Save it as UTF-8 and try again.") from exc


def _write(path: Path, text: str) -> None:
    """Never leave half a file behind."""
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            out.write(text)
        os.chmod(name, path.stat().st_mode & 0o777 if path.exists() else 0o600)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
