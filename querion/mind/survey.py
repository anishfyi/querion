"""Looks at the tables of a source with a few cheap queries: how full columns are, their range, and the words in short lists.

One query for each table counts everything at once. A large table is looked at through a
part of its rows. A personal column is only counted: its values are never read out of the
database, except where a harmless name hides them, and then they are dropped here.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from fnmatch import fnmatch
from typing import Any

from sqlglot import exp

from querion.analysis.values import moment
from querion.guard.sql import Refused
from querion.mind import private
from querion.mind.reads import dialect, read, tables
from querion.sources.base import SourceError, TableInfo

PART = 200_000              # rows of a large table that are looked at
MOST_TABLES = 80
_WIDE = 40                  # columns in one query
_LIST = 30                  # a column with at most this many different words is a list of choices
_AT_ONCE = 3

_JUNK = re.compile(
    r"(^|[._])(django_(migrations|session|content_type|admin_log)|schema_migrations|ar_internal_metadata|alembic_version|flyway\w*|knex_\w+|_prisma\w*"
    r"|__\w+|sqlite_\w+|spatial_ref_sys|pg_\w+|celery\w*|auth_(group|permission)\w*|sysdiagrams|databasechangelog\w*|failed_jobs|cache_locks"
    r"|oauth_\w+|password_reset\w*|personal_access_tokens)$"
    r"|(^|[._])(tmp|temp|bak|backup|old|copy|stg|staging)_|_(tmp|temp|bak|backup|old|copy|deleted|archive)(_?\d*)$")
_FREE = re.compile(
    r"note|comment|message|remark|feedback|body|(?<!_)text|description|content|\bquery|review|reply|\bbio\b|instruction|subject|title|url|path|json")
_TIMELY = re.compile(r"(_at|_on|_date|_time|_day|_month|_ts)$|^(date|day|month|week|timestamp|time|created|updated|datetime|period)$|^(date|time)_")
_CODED = re.compile(r"status|state|stage|type|level|kind")
_RESERVED = frozenset("""
    all and as asc between by case check column create cross current default desc distinct end for from full group having in index inner interval
    into is join key left like limit natural not null of offset on or order outer partition primary range rank references right row rows select set
    some start table then to union unique update use user using values when where window with
""".split())


@dataclass
class Column:
    name: str
    type: str
    kind: str                                   # number, flag, text, time, date, id or other
    personal: str = ""                          # what personal thing it holds, or ""
    empty: float = 0.0                          # share of rows without a value
    different: int | None = None
    low: Any = None
    high: Any = None
    average: float | None = None
    values: list[tuple[Any, int]] = field(default_factory=list)     # the choices with their counts, most common first
    about: str = ""

    def words(self) -> list[str]:
        return [str(v) for v, _ in self.values if v is not None]


@dataclass
class Look:
    """One table, as the numbers show it."""

    info: TableInfo
    columns: list[Column]
    rows: int = 0
    part: bool = False                          # only a part of the rows was looked at
    fault: str = ""

    @property
    def name(self) -> str:
        return self.info.name

    @property
    def plain(self) -> str:
        return self.name.rsplit(".", 1)[-1].strip('"`[]')

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name.lower() == name.lower()), None)


@dataclass
class Tie:
    """Rows of `child` point at a row of `parent`."""

    child: str
    column: str
    parent: str
    key: str
    declared: bool = False
    found: float = 1.0                          # share of the values in the child that the parent has
    most: int = 1                               # rows of the parent for one value; more than 1 multiplies rows
    each: float = 1.0                           # rows of the child for one parent, on average

    def written(self) -> str:
        return f"{self.child}.{self.column} = {self.parent}.{self.key}"


Tell = Callable[[str], Awaitable[None]]


async def survey(app: Any, source: str, tell: Tell, *, only: Iterable[str] = ()) -> tuple[list[Look], list[str]]:
    """Every table worth knowing, and the names of those that were left out."""
    known = await tables(app, source)
    wanted = {o.lower() for o in only}
    if wanted:
        known = [t for t in known if t.name.lower() in wanted or t.name.lower().rsplit(".", 1)[-1] in wanted]
    useful = [t for t in known if wanted or not _JUNK.search(t.name.lower().replace('"', ""))]
    useful.sort(key=lambda t: (-len(t.links) - sum(any(k.table == t.name for k in o.links) for o in known), -(t.rows or 0), t.name))
    chosen = useful[:MOST_TABLES]
    gate = asyncio.Semaphore(_AT_ONCE)

    async def one(info: TableInfo) -> Look:
        async with gate:
            await tell(f"Reading {info.name}")
            return await look(app, source, info)
    looks = await asyncio.gather(*(one(t) for t in chosen))
    names = {t.name for t in chosen}
    return list(looks), [t.name for t in known if t.name not in names]


async def look(app: Any, source: str, info: TableInfo) -> Look:
    language = dialect(app, source)
    hidden = [h.lower().split(".", 1)[1] for r in app.config.roles.values() for h in r.hide if h.lower().startswith((f"{source.lower()}.", "*."))]
    columns = []
    for c in info.columns:
        kind = kind_of(c.type, c.name, language)
        personal = private.by_name(c.name, info.name)
        if not personal and any(fnmatch(f"{info.name}.{c.name}".lower(), h) or fnmatch(f"{info.name}.{c.name}".lower(), f"*.{h}") for h in hidden):
            personal = "hidden"                 # some role may not see it, so its values stay out of the notes
        columns.append(Column(c.name, c.type, kind, personal, about=c.about))
    found = Look(info, columns)
    try:
        for i in range(0, len(columns), _WIDE):
            await _count(app, source, found, columns[i:i + _WIDE], language)
        if found.rows:
            await _choices(app, source, found, language)
            if found.part:
                await _newest(app, source, found, language)
    except (SourceError, Refused) as exc:
        found.fault = str(exc)[:200]
    except Exception as exc:                    # one odd table must not end the rest
        found.fault = type(exc).__name__
    return found


async def _count(app: Any, source: str, found: Look, columns: list[Column], language: str) -> None:
    def ask(simple: bool) -> str:
        picks: list[exp.Expression] = [_as(exp.Count(this=exp.Star()), "n")]
        for i, c in enumerate(columns):
            name = _column(c.name, language)
            picks.append(_as(exp.Count(this=name), f"c{i}"))
            if simple or c.kind == "other":
                continue
            picks.append(_as(exp.Count(this=exp.Distinct(expressions=[name.copy()])), f"d{i}"))
            if c.kind in ("number", "time", "date") and not c.personal:
                picks += [_as(exp.Min(this=name.copy()), f"l{i}"), _as(exp.Max(this=name.copy()), f"h{i}")]
            if c.kind == "number" and not c.personal:
                picks.append(_as(exp.Avg(this=name.copy()), f"a{i}"))
        inner = _part(found, [c.name for c in columns], language)
        return exp.select(*picks).from_(inner).sql(dialect=language)
    try:
        table = await read(app, source, ask(False), limit=5)
    except SourceError:                         # a type that can't be compared; count at least
        table = await read(app, source, ask(True), limit=5)
    row = dict(zip([c.lower() for c in table.columns], table.rows[0]))
    found.rows = int(row["n"] or 0)
    found.part = found.part or _large(found.info) or (found.info.rows is None and found.rows >= PART)
    for i, c in enumerate(columns):
        c.empty = 1 - int(row[f"c{i}"] or 0) / found.rows if found.rows else 0.0
        c.different = int(row[f"d{i}"]) if row.get(f"d{i}") is not None else None
        c.low, c.high = row.get(f"l{i}"), row.get(f"h{i}")
        c.average = float(row[f"a{i}"]) if row.get(f"a{i}") is not None else None
        if c.kind in ("time", "date") and c.low is not None and moment(c.low) is None:
            c.kind, c.low, c.high = "text", None, None          # called a date, but holds something else
    if found.part and found.info.rows:
        found.rows = found.info.rows


async def _choices(app: Any, source: str, found: Look, language: str) -> None:
    """The words in columns that hold one of a few, such as a status."""
    rows = min(found.rows, PART)
    wanted = [
        c for c in found.columns
        if not c.personal and c.different and c.different <= _LIST and rows >= 2 * c.different and not _FREE.search(private.words(c.name))
        and (c.kind == "text" or (c.kind == "number" and c.different <= 12 and _CODED.search(private.words(c.name))))
    ][:12]
    if not wanted:
        return
    parts = []
    for i, c in enumerate(wanted):
        name = _column(c.name, language)
        choice = name if c.kind == "text" else exp.cast(name, "VARCHAR")
        picked = exp.select(_as(exp.Literal.number(i), "place"), _as(choice, "choice"), _as(exp.Count(this=exp.Star()), "n"))
        parts.append(picked.from_(_part(found, [c.name], language)).group_by(name.copy()).sql(dialect=language))
    table = await read(app, source, "\nUNION ALL\n".join(parts), limit=_LIST * 12 + 12)
    for place, value, n in table.rows:
        wanted[int(place)].values.append((value, int(n)))
    for c in wanted:
        c.values.sort(key=lambda v: (-v[1], str(v[0])))
        seen = private.by_values(v for v, _ in c.values)
        if seen:
            c.personal = seen
        if seen or any(len(str(v)) > 40 for v, _ in c.values):
            c.values = []


async def _newest(app: Any, source: str, found: Look, language: str) -> None:
    """The first rows of a large table are often its oldest, so ask for the latest time of all."""
    for c in found.columns:
        if c.kind in ("time", "date") and not c.personal and _TIMELY.search(private.words(c.name)):
            sql = exp.select(_as(exp.Max(this=_column(c.name, language)), "h")).from_(_table(found.name, language)).sql(dialect=language)
            try:
                c.high = (await read(app, source, sql, limit=5)).rows[0][0] or c.high
            except (SourceError, Refused):
                return


# Joins ---------------------------------------------------------------------------------------------

async def ties(app: Any, source: str, looks: list[Look], tell: Tell) -> list[Tie]:
    """Declared joins, and likely ones by name that the data proves. A likely one that fits badly is left out."""
    by_name = {k.name.lower(): k for k in looks if not k.fault and k.rows}
    found: list[Tie] = []
    asked: list[tuple[Look, Column, Look, Column]] = []
    for child in by_name.values():
        done: set[str] = set()
        for link in child.info.links:
            short = link.table.lower().rsplit(".", 1)[-1]
            parent = by_name.get(link.table.lower()) or next((k for k in by_name.values() if k.plain.lower() == short), None)
            if parent and len(link.columns) == 1 and (column := child.column(link.columns[0])):
                found.append(Tie(child.name, column.name, parent.name, link.to[0] if link.to else "id", True, each=_each(child, column)))
                done.add(column.name.lower())
        for column in child.columns:
            if column.name.lower() not in done and column.kind in ("number", "text", "id") and column.different:
                if target := _target(child, column, list(by_name.values())):
                    asked.append((child, column, *target))
    if asked:
        await tell("Checking how the tables belong together")
    gate = asyncio.Semaphore(_AT_ONCE)

    async def one(child: Look, column: Column, parent: Look, key: Column) -> Tie | None:
        async with gate:
            try:
                return await _test(app, source, child, column, parent, key)
            except (SourceError, Refused):
                return None
    for tie in await asyncio.gather(*(one(*a) for a in asked[:60])):
        if tie:
            found.append(tie)
    return found


def _target(child: Look, column: Column, looks: list[Look]) -> tuple[Look, Column] | None:
    """The table a column such as customer_id or shipping_address_id seems to point at."""
    words = private.words(column.name)
    match = re.fullmatch(r"(\w+?)_(id|key|code|sku|uuid|no|number)", words)
    if not match:
        return None
    thing, ending = match.group(1), match.group(2)
    best: tuple[int, Look, Column] | None = None
    for parent in looks:
        if parent is child:
            continue
        noun = singular(thing_of(parent.plain))
        if not (thing == noun or thing.endswith(f"_{noun}")):
            continue
        for name in (column.name, ending, "id"):
            key = parent.column(name)
            if key and key.different and _same_kind(key, column):
                score = (thing == noun) * 4 + (key.different == parent.rows) * 2 + (name == column.name)
                if best is None or score > best[0]:
                    best = score, parent, key
                break
    return (best[1], best[2]) if best else None


async def _test(app: Any, source: str, child: Look, column: Column, parent: Look, key: Column) -> Tie | None:
    """Ask the data: does the parent have these values, and once or more than once?"""
    language = dialect(app, source)
    mine, theirs = _column(column.name, language), _column(key.name, language)
    values = exp.select(_as(mine, "v")).distinct().from_(_table(child.name, language)).where(mine.copy().is_(exp.null()).not_()).limit(2000)
    groups = exp.select(_as(theirs, "k"), _as(exp.Count(this=exp.Star()), "n")).from_(_table(parent.name, language)).group_by(theirs.copy())
    sql = exp.select("COUNT(*) AS asked", "COUNT(p.k) AS found", "MAX(p.n) AS most").from_(values.subquery("c")).join(
        groups.subquery("p"), on="p.k = c.v", join_type="left").sql(dialect=language)
    asked, found, most = (await read(app, source, sql, limit=5)).rows[0]
    if not asked or not found or int(found) / int(asked) < (0.9 if int(asked) >= 5 else 1):
        return None
    return Tie(child.name, column.name, parent.name, key.name, False, int(found) / int(asked), int(most or 1), _each(child, column))


def _each(child: Look, column: Column) -> float:
    rows = min(child.rows, PART) if child.part else child.rows
    return rows * (1 - column.empty) / column.different if column.different else 1.0


def _same_kind(a: Column, b: Column) -> bool:
    return a.kind == b.kind or {a.kind, b.kind} <= {"text", "id"}


# Names and types -----------------------------------------------------------------------------------

def kind_of(type: str, name: str = "", language: str = "") -> str:
    plain = re.sub(r"^(nullable|lowcardinality)\((.*)\)$", r"\2", type.lower().strip())
    plain = re.sub(r"^(nullable|lowcardinality)\((.*)\)$", r"\2", plain)
    if plain.endswith("[]") or re.match(
            r"json|variant|object|struct|array|map|tuple|blob|bytea|(var)?binary|bytes|geo|point|polygon|interval|image|xml|super|hstore|vector|row",
            plain):
        return "other"
    if re.match(r"bool|bit$|bit\(1\)|tinyint\(1\)", plain):
        return "flag"
    if re.match(r"uuid|uniqueidentifier|guid", plain):
        return "id"
    if re.match(r"date$|date32", plain):
        return "date"
    if re.match(r"timestamp|datetime|smalldatetime", plain):
        return "time"
    if re.match(r"u?(tiny|small|medium|big|huge)?int|decimal|numeric|number|float|double|real|(small)?money|(big)?serial", plain):
        return "number"
    if re.match(r"(n?var)?char|n?text|string|character|enum|(tiny|medium|long)text|clob|n?varchar2?|citext|fixedstring|bpchar", plain) or not plain:
        return "time" if language == "sqlite" and _TIMELY.search(private.words(name)) else "text"
    return "other"


def thing_of(table: str) -> str:
    """fct_order_items is about order_items."""
    words = private.words(table)
    return re.sub(r"^(fct|fact|dim|tbl|t|app|raw|mart|core|vw|v|public|shop|erp|crm)_|_(fact|dim|tbl|table|view|master|all)$", "", words) or words


def singular(words: str) -> str:
    if words.endswith("ies") and len(words) > 4:
        return words[:-3] + "y"
    if re.search(r"(ss|sh|ch|x|zz|(?<![oa])us)es$", words):         # boxes, addresses and statuses, but not warehouses or purchases
        return words[:-2]
    return words[:-1] if words.endswith("s") and not words.endswith(("ss", "us", "is")) else words


def column_sql(name: str, language: str) -> str:
    return _column(name, language).sql(dialect=language)


def _column(name: str, language: str) -> exp.Column:
    """Quoted only when the database needs it, so that a drafted query reads like one a person wrote."""
    simple = r"[a-z_][a-z0-9_]*" if language in ("postgres", "redshift", "duckdb") else r"[a-z_][a-z0-9_]*|[A-Z_][A-Z0-9_]*"
    return exp.column(exp.to_identifier(name, quoted=not re.fullmatch(simple, name) or name.lower() in _RESERVED))


def _table(name: str, language: str) -> exp.Table:
    return exp.to_table(name, dialect=language)


def _as(value: exp.Expression, name: str) -> exp.Expression:
    return exp.alias_(value, name)


def _large(info: TableInfo) -> bool:
    return info.rows is not None and info.rows > PART


def _part(found: Look, names: list[str], language: str) -> exp.Expression:
    """The table, or a part of a large one."""
    table = _table(found.name, language)
    if found.info.rows is not None and not _large(found.info):
        return table
    picked = exp.select(*(_column(n, language) for n in names)).from_(table)
    if language == "bigquery" and found.info.rows:              # a LIMIT there still pays for the whole table
        share = max(0.01, round(100 * PART / found.info.rows, 2))
        table.set("sample", exp.TableSample(method=exp.var("SYSTEM"), percent=exp.Literal.number(share)))
        return picked.subquery("part")
    return picked.limit(PART).subquery("part")


def newest(looked: Look, column: str) -> dt.datetime | None:
    found = looked.column(column)
    return moment(found.high) if found and found.high is not None else None
