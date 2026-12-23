"""Turns a metric's one query into the queries one needs: for a period, for many periods, split by a column.

The words of the owner stay as they are. Only the period is put in, either where the query
says {start} and {end}, or as a condition on the metric's time column. The bounds are written
the way the column stores time: midnight in India is 18:30 the evening before in UTC, and
getting that wrong moves every order of the night into the wrong day. {start_date} and
{end_date} are always plain dates on the company's calendar.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from querion.mind.periods import UTC, Period

if TYPE_CHECKING:
    from querion.mind.meaning import Metric
    from querion.sources.base import TableInfo

LONGEST = 18_000            # characters in one query; the guard refuses more than 20,000
_PLACE = re.compile(r"'\{(start|end|start_date|end_date)\}'|\{(start|end|start_date|end_date)\}")


class MetricError(ValueError):
    """The metric's query can't be used for this. The message says why."""


# Time ----------------------------------------------------------------------------------------------

def stored(type: str, name: str = "", dialect: str = "") -> str:
    """How a column keeps time: "date", "zone" (knows its zone) or "utc" (a bare time, taken as UTC)."""
    kind = type.lower()
    if re.search(r"with time zone|timestamptz|timestamp_l?tz|datetimeoffset", kind):
        return "zone"
    if kind.startswith("timestamp") and dialect in ("bigquery", "databricks"):
        return "zone"
    if re.fullmatch(r"date|date32|nullable\(date(32)?\)", kind):
        return "date"
    if "time" in kind:
        return "utc"
    return "date" if re.search(r"(^|_)(on|date|day|month|week|year)$", name.lower()) else "utc"


def times_of(metric: Metric, tables: Iterable[TableInfo] = (), dialect: str = "") -> str:
    """What the metric says about itself, else what the column's type says, else what its name suggests."""
    if metric.times:
        return metric.times
    column = metric.time_column.rsplit(".", 1)[-1].strip('"`[]').lower()
    if not column:
        return "utc"
    used = {t.name.rsplit(".", 1)[-1].lower() for t in _tables(metric.sql, dialect)}
    for table in tables:
        if table.name.rsplit(".", 1)[-1].strip('"`[]').lower() in used:
            for c in table.columns:
                if c.name.lower() == column:
                    return stored(c.type, c.name, dialect)
    return stored("", column, dialect)


def literal(moment: dt.datetime, times: str, dialect: str = "", *, end: bool = False) -> str:
    """A bound as the database should read it. For dates, a period that ends during a day includes that day."""
    if times == "date":
        day = moment.date()
        if end and moment.time() != dt.time():
            day += dt.timedelta(days=1)
        return f"'{day.isoformat()}'"
    if times == "local":
        return f"'{moment.replace(tzinfo=None).isoformat(sep=' ', timespec='seconds')}'"
    plain = moment.astimezone(UTC).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    if dialect == "clickhouse":
        return f"toDateTime('{plain}', 'UTC')"
    return f"'{plain}+00:00'" if times == "zone" and dialect not in ("mysql", "sqlite") else f"'{plain}'"


def _filled(sql: str, period: Period, times: str, dialect: str) -> str:
    bounds = {"start": literal(period.start, times, dialect), "end": literal(period.end, times, dialect, end=True)}
    bounds |= {"start_date": literal(period.start, "date"), "end_date": literal(period.end, "date", end=True)}
    return _PLACE.sub(lambda m: bounds[m[1] or m[2]], sql)


# The query -----------------------------------------------------------------------------------------

def takes_period(metric: Metric) -> bool:
    return bool(_PLACE.search(metric.sql)) or bool(metric.time_column)


def over(metric: Metric, period: Period | None, dialect: str = "", *, times: str = "") -> str:
    """The metric for one period. Without a period, for all time."""
    sql = metric.sql.strip().rstrip(";").strip()
    if not sql:
        raise MetricError(f"{metric.name} has no query yet.")
    if period is None:
        if _PLACE.search(sql):
            raise MetricError(f"{metric.name} needs a period.")
        return sql
    times = times or times_of(metric, (), dialect)
    if _PLACE.search(sql):
        return _filled(sql, period, times, dialect)
    if not metric.time_column:
        raise MetricError(f"{metric.name} has no time column and no {{start}} and {{end}} in its query, so it can't be read for a period.")
    return _within(_simple(metric, sql, dialect), metric.time_column, period, times, dialect).sql(dialect=dialect or None)


def series(metric: Metric, periods: Sequence[Period], dialect: str = "", *, times: str = "", names: Sequence[str] = ()) -> list[str]:
    """The metric for many periods with few queries. Rows come back as (name, value), where the name is the local start unless given."""
    out: list[str] = []
    lines: list[str] = []
    size = 0
    for i, period in enumerate(periods):
        one = over(metric, period, dialect, times=times)
        line = f"SELECT '{names[i] if names else mark(period)}' AS period_start, ({one}) AS value"
        if lines and size + len(line) > LONGEST:
            out.append("\nUNION ALL\n".join(lines))
            lines, size = [], 0
        lines.append(line)
        size += len(line) + 11
    if lines:
        out.append("\nUNION ALL\n".join(lines))
    return out


def mark(period: Period) -> str:
    return period.start.replace(tzinfo=None).isoformat(sep=" ", timespec="minutes")


@dataclass
class Pieces:
    """A metric split by a column. For a rate, `weight` is what it is divided by, so that mix and rate can be told apart."""

    sql: str                    # columns: the dimension, value and, for a rate, weight
    dimension: str
    rate: bool = False
    percent: bool = False       # the metric multiplies by 100


def split(metric: Metric, dimension: str, period: Period, dialect: str = "", *, times: str = "", limit: int = 5000) -> Pieces:
    """The metric for each value of a column. Works for a plain query with one aggregate; others say why not."""
    times = times or times_of(metric, (), dialect)
    sql = metric.sql.strip().rstrip(";")
    if _PLACE.search(sql):
        tree = _simple(metric, _filled(sql, period, times, dialect), dialect)
    else:
        tree = _simple(metric, sql, dialect)
        if not metric.time_column:
            raise MetricError(f"{metric.name} can't be read for a period.")
        tree = _within(tree, metric.time_column, period, times, dialect)
    if len(tree.expressions) != 1 or tree.args.get("group") or tree.args.get("limit") or tree.args.get("distinct") or not tree.args.get("from_"):
        raise MetricError(f"{metric.name} can't be split by itself, because its query is more than one total over some tables.")
    value = tree.expressions[0].unalias()
    if any(value.find_all(exp.Subquery, exp.Select, exp.Window)):
        raise MetricError(f"{metric.name} can't be split by itself, because its query holds another query.")
    try:
        column = sqlglot.parse_one(dimension, read=dialect or None)
    except SqlglotError as exc:
        raise MetricError(f"'{dimension}' isn't a column.") from exc
    if not isinstance(column, exp.Column):
        raise MetricError(f"'{dimension}' isn't a column.")
    top, bottom, percent = _fraction(value)
    name = column.name
    tree.set("expressions", [
        exp.alias_(column.copy(), name, quoted=False), exp.alias_(top, "value"), *([exp.alias_(bottom, "weight")] if bottom is not None else [])])
    tree.set("order", None)
    tree = tree.group_by(column.copy()).limit(limit)
    return Pieces(tree.sql(dialect=dialect or None), name, bottom is not None, percent)


def newest(metric: Metric, since: Period, dialect: str = "", *, times: str = "") -> str:
    """Asks for the last row that the metric counted, how many there were, and the first. "" when its query doesn't show how."""
    if not metric.time_column or _PLACE.search(metric.sql):
        return ""
    times = times or times_of(metric, (), dialect)
    try:
        tree = _within(_simple(metric, metric.sql.strip().rstrip(";"), dialect), metric.time_column, since, times, dialect)
        column = sqlglot.parse_one(metric.time_column, read=dialect or None)
        tree.set("expressions", [exp.alias_(exp.Max(this=column), "newest"), exp.alias_(exp.Count(this=exp.Star()), "counted"),
                                 exp.alias_(exp.Min(this=column.copy()), "oldest")])
    except (MetricError, SqlglotError):
        return ""
    if tree.args.get("group") or tree.args.get("limit"):
        return ""
    tree.set("order", None)
    return tree.sql(dialect=dialect or None)


def counting(metric: Metric, dialect: str = "") -> Metric:
    """A metric that counts the rows this one is made of, whatever it does with them."""
    tree = _simple(metric, metric.sql.strip().rstrip(";"), dialect)
    tree.set("expressions", [exp.alias_(exp.Count(this=exp.Star()), "counted")])
    tree.set("order", None)
    return replace(metric, sql=tree.sql(dialect=dialect or None))


def adds_up(metric: Metric, dialect: str = "") -> bool:
    """True when the values of the parts sum to the whole, as for revenue, and not for an average or a count of different people."""
    try:
        tree = sqlglot.parse_one(_PLACE.sub("'2026-01-01'", metric.sql), read=dialect or None)
    except SqlglotError:
        return False
    if not isinstance(tree, exp.Select) or len(tree.expressions) != 1:
        return False
    value = tree.expressions[0].unalias()
    if list(value.find_all(exp.Div, exp.Avg, exp.Distinct, exp.Min, exp.Max, exp.Subquery)):
        return False
    return any(value.find_all(exp.Sum, exp.Count))


def _simple(metric: Metric, sql: str, dialect: str) -> exp.Select:
    try:
        tree = sqlglot.parse_one(sql, read=dialect or None)
    except SqlglotError as exc:
        raise MetricError(f"The query of {metric.name} isn't valid {dialect or 'SQL'}.") from exc
    if not isinstance(tree, exp.Select):
        raise MetricError(f"The query of {metric.name} has to be one plain SELECT, or say {{start}} and {{end}} itself.")
    return tree


def _within(tree: exp.Select, column: str, period: Period, times: str, dialect: str) -> exp.Select:
    if not tree.args.get("from_"):
        raise MetricError("The query reads no table directly, so put {start} and {end} into it where the period belongs.")
    first, last = literal(period.start, times, dialect), literal(period.end, times, dialect, end=True)
    try:
        when = sqlglot.parse_one(column, read=dialect or None)
        if not isinstance(when, exp.Column):
            raise MetricError(f"The time column '{column}' isn't a column.")
        name = when.sql(dialect=dialect or None)
        if dialect == "sqlite":             # it keeps time as text, in whatever form the app wrote it
            name = f"{'date' if times == 'date' else 'datetime'}({name})"
        return tree.where(f"{name} >= {first}", f"{name} < {last}", dialect=dialect or None)
    except SqlglotError as exc:
        raise MetricError(f"The time column '{column}' can't be used in the query.") from exc


def _fraction(value: exp.Expression) -> tuple[exp.Expression, exp.Expression | None, bool]:
    """Take 100 * SUM(a) / COUNT(*) apart. An average becomes its total and its count."""
    percent = False
    while True:
        if isinstance(value, exp.Paren):
            value = value.this
        elif isinstance(value, exp.Mul) and any(_hundred(s) for s in (value.this, value.expression)):
            value, percent = (value.expression if _hundred(value.this) else value.this), True
        elif isinstance(value, exp.Round):
            value = value.this
        else:
            break
    if isinstance(value, exp.Div):
        top, bottom = value.this, value.expression
        for side in (top, bottom):
            if not list(side.find_all(exp.AggFunc)):
                return value.copy(), None, percent
        while isinstance(top, exp.Paren):
            top = top.this
        if isinstance(top, exp.Mul) and any(_hundred(s) for s in (top.this, top.expression)):
            top, percent = (top.expression if _hundred(top.this) else top.this), True
        if isinstance(bottom, exp.Nullif):
            bottom = bottom.this
        return top.copy(), bottom.copy(), percent
    if isinstance(value, exp.Avg):
        return exp.Sum(this=value.this.copy()), exp.Count(this=value.this.copy()), percent
    return value.copy(), None, percent


def _hundred(node: exp.Expression) -> bool:
    while isinstance(node, exp.Paren):
        node = node.this
    return isinstance(node, exp.Literal) and not node.is_string and float(node.this) == 100


def _tables(sql: str, dialect: str) -> list[exp.Table]:
    try:
        return list(sqlglot.parse_one(_PLACE.sub("'2026-01-01'", sql), read=dialect or None).find_all(exp.Table))
    except SqlglotError:
        return []


# Dates written into a query --------------------------------------------------------------------------

_DATE_TEXT = re.compile(r"'(\d{4}-\d\d-\d\d)(?:[ T](\d\d:\d\d(?::\d\d)?)(?:\.\d+)?(?:Z|[+-]\d\d(?::?\d\d)?)?)?'")


def dates_in(sql: str) -> list[str]:
    """The dates written into a query. One with dates answers for those dates only."""
    return [m.group(0) for m in _DATE_TEXT.finditer(sql)]


def with_places(sql: str, period: Period) -> tuple[str, str]:
    """Put {start} and {end} where the query has exactly the bounds of the period, so that it can answer for others.

    Returns the query and how its times are written. When the dates are anything else, the query comes back as it was.
    """
    bounds: dict[str, tuple[str, str]] = {}
    for times in ("date", "utc", "local", "zone"):
        for name, moment in (("start", period.start), ("end", period.end)):
            if times == "date" and moment.time() != dt.time():
                continue
            text = literal(moment, times).strip("'")
            bare = text.removesuffix("+00:00")
            forms = {text} if times == "date" else {bare, bare.removesuffix(":00")} if times != "zone" else {text, bare + "Z", bare + "+00"}
            place = f"{{{name}_date}}" if times in ("date", "local") else f"{{{name}}}"
            for form in forms:
                for written in (form, form.replace(" ", "T")):
                    bounds.setdefault(f"'{written}'", (place, times))
    found = dates_in(sql)
    if not found or not all(d in bounds for d in found):
        return sql, ""
    places, ways = {bounds[d][0] for d in found}, {bounds[d][1] for d in found}
    if places not in ({"{start}", "{end}"}, {"{start_date}", "{end_date}"}) or len(ways) != 1:
        return sql, ""
    way = ways.pop()
    return _DATE_TEXT.sub(lambda m: bounds[m.group(0)][0], sql), way if way in ("utc", "zone") else ""
