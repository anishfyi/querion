"""A first draft of what a source means, made from its shape and its numbers alone.

It guesses the way an analyst does on the first day: the orders table has a total, a time
and a status, and cancelled orders shouldn't count. Every guess is marked as one, and what
can't be known from the data becomes a question for the owner.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from querion.config import Config
from querion.mind import private
from querion.mind.meaning import Join, Metric, TableNote, Term
from querion.mind.metricsql import stored
from querion.mind.periods import Calendar
from querion.mind.survey import Column, Look, Tie, column_sql, newest, singular, thing_of

_MONEY = re.compile(
    r"(^|_)(amount|amt|total|price|revenue|sales|cost|fees?|paid|gross|net|subtotal|value|mrr|arr|gmv|discount|tax|gst|refund(ed)?|balance|spend|spent"
    r"|budget|charges?|payout|commission|margin|profit|earnings?|income|expense|premium|paise|cents|rupees|inr|usd|eur)(_|$)")
_NOT_MONEY = re.compile(
    r"(_|^)(id|count|qty|quantity|number|no|percent|pct|rate|ratio|items?|days|hours|minutes|type|status|code|weight|score)$|^(is|has)_")
_MAIN_MONEY = [
    "grand_total", "total_amount", "order_total", "total", "net_amount", "amount", "order_value", "amount_paid", "total_price", "net_total", "value",
    "subtotal", "revenue", "sales",
]
_EACH = re.compile(r"(^|_)price$|(^|_)mrp$|^unit_|_each$|(^|_)(balance|budget)(_|$)")      # adding these up means nothing
_QUANTITY = re.compile(r"(^|_)(quantity|qty|units|pieces)$")
_MINOR = re.compile(r"(^|_)(paise|paisa|cents|minor)(_|$)")
_STATUS = re.compile(r"(^|_)(status|state|stage)$")
_STATE = re.compile(r"open|clos|active|pend|cancel|done|paid|new|complete|won|lost", re.IGNORECASE)
_VOID = re.compile(r"cancel|void|reject|declin|fail|error|fraud|abandon|expired|deleted|\btest\b|\bdraft\b|\bspam\b|duplicate", re.IGNORECASE)
_BACK = re.compile(r"refund|return|\brto\b|charge_?back|unpaid|pending|on_?hold", re.IGNORECASE)
_TEST = re.compile(r"^(is_)?(test|demo|internal|sandbox|dummy)(_(order|user|account|data))?$")
_GONE = re.compile(r"^(is_)?(deleted|archived|void)$")
_GONE_AT = re.compile(r"^(deleted|archived|voided)(_at|_on|_date)?$")
_WHO = re.compile(
    r"(^|_)(customer|user|client|account|member|buyer|patient|student|subscriber|guest|shopper|company|organi[sz]ation)_(id|key|uuid|code)$")
_SALES = re.compile(r"(^|_)(orders?|sales?|invoices?|bookings?|purchases?|transactions?|subscriptions?|deals?)$")
_PAID = re.compile(r"(^|_)(payments?|receipts?|collections?|settlements?)$")
_BAD = re.compile(r"refund|return|cancel|complain|ticket|incident|churn|expense|cost|error|failure|spend|discount|dispute")
_PERSONS = re.compile(r"(^|_)(customers?|users?|clients?|members?|patients?|students?|subscribers?|leads?|contacts?|signups?|accounts?)$")
_FIRST_TIMES = [
    r"^(order|placed|ordered|sale|sold|invoice|booking|booked|transaction|txn|payment|paid|purchase|purchased|event|start|started|signup|signed_up|issued)"
    r"(_at|_on|_date|_time|_ts)?$",
    r"^(created|creation|create|inserted)(_at|_on|_date|_time|_ts)?$", r"^(date|day|timestamp|datetime|time|month|week)$",
    r"(_at|_on|_date|_time|_ts|_day|_month)$",
]
_NOT_FIRST = re.compile(r"update|modif|delet|birth|dob|expir|cancel|due|end|login|seen|sync|valid|until")


@dataclass
class Draft:
    notes: list[TableNote] = field(default_factory=list)
    joins: list[Join] = field(default_factory=list)
    terms: list[Term] = field(default_factory=list)
    metrics: list[Metric] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)      # for the owner, the most important first
    personal: dict[str, list[str]] = field(default_factory=dict)        # table -> columns


def draft(source: str, looks: Sequence[Look], ties: Sequence[Tie], config: Config, language: str = "", now: dt.datetime | None = None) -> Draft:
    made = Draft()
    calendar = Calendar.from_config(config)
    here = calendar.now(now)
    alive = [k for k in looks if not k.fault and k.rows]
    latest = [t for k in alive if (c := main_time(k)) and (t := newest(k, c.name))]
    last = max((t for t in latest if t.date() <= here.date() + dt.timedelta(days=1)), default=None)
    minor = {(k.name, c.name): _minor(k, c, looks, ties) for k in alive for c in k.columns if is_money(c)}
    facts: list[tuple[int, Look]] = []
    for look in looks:
        when = main_time(look)
        times, asked = _times(look, when, calendar, here, language)
        made.notes.append(_note(source, look, when, times, minor, last))
        hidden = [c.name for c in look.columns if c.personal and c.personal != "hidden"]
        if hidden:
            made.personal[look.name] = hidden
        if look in alive and when and not _still(look, when, last):
            facts.append((_worth(look, ties), look))
            if asked:
                made.questions.append(asked)
    made.joins = _joins(source, looks, ties)
    facts.sort(key=lambda f: (-f[0], f[1].name))
    for _, look in facts[:8]:
        _metrics(made, source, look, minor, calendar, here, language, config)
    _ask(made, looks)
    return made


# What columns are ----------------------------------------------------------------------------------

def main_time(look: Look) -> Column | None:
    """The time that says when a row happened."""
    times = [c for c in look.columns if c.kind in ("time", "date") and not c.personal and c.empty < 0.5]
    for pattern in _FIRST_TIMES:
        for c in times:
            name = private.words(c.name)
            if re.search(pattern, name) and not _NOT_FIRST.search(name):
                return c
    return None


def is_money(c: Column) -> bool:
    name = private.words(c.name)
    return c.kind == "number" and not c.personal and bool(_MONEY.search(name)) and not _NOT_MONEY.search(name)


def main_money(look: Look) -> Column | None:
    found = [c for c in look.columns if is_money(c) and c.empty < 0.5 and not _EACH.search(private.words(c.name).replace("total_price", "total"))]
    for name in _MAIN_MONEY:
        for c in found:
            if private.words(c.name) == name or re.fullmatch(rf"{name}_(paise|cents|inr|usd|eur|rs)", private.words(c.name)):
                return c
    return found[0] if found else None


def _priced(look: Look) -> Column | None:
    """The price of one piece, when the table also says how many, or when each row is one sale."""
    counted = any(_QUANTITY.search(private.words(c.name)) for c in look.columns)
    if not counted and not _SALES.search(private.words(look.plain)):
        return None
    return next((c for c in look.columns if is_money(c) and c.empty < 0.5 and private.words(c.name).endswith("price")), None)


def status(look: Look) -> Column | None:
    """A column called state may hold Karnataka, so its words have to sound like a status."""
    for c in look.columns:
        name = private.words(c.name)
        if c.values and _STATUS.search(name) and not re.search(r"address|billing|shipping", name):
            if not name.endswith("state") or any(_STATE.search(w) for w in c.words()):
                return c
    return None


def _minor(look: Look, column: Column, looks: Sequence[Look], ties: Sequence[Tie]) -> str:
    """Why an amount seems to be in paise or cents, or ""."""
    if _MINOR.search(private.words(column.name)):
        return "by its name"
    if not column.average or not isinstance(column.high, int):
        return ""
    for tie in ties:
        other = tie.parent if tie.child == look.name else tie.child if tie.parent == look.name else ""
        if not other or tie.each > 1.5:
            continue
        for there in (k for k in looks if k.name == other):
            for c in there.columns:
                if is_money(c) and c.average and 60 <= column.average / c.average <= 140 and "total" in private.words(c.name):
                    return f"about 100 times {there.name}.{c.name}"
    return ""


def _times(look: Look, when: Column | None, calendar: Calendar, here: dt.datetime, language: str) -> tuple[str, str]:
    """How the main time is kept, and the question to ask when the data doesn't show it."""
    if when is None:
        return "", ""
    kept = stored(when.type, when.name, language) if when.kind != "date" else "date"
    if kept != "utc":
        return kept, ""
    offset = here.utcoffset() or dt.timedelta()
    if not offset:
        return "utc", ""
    top, utc, local = newest(look, when.name), here.astimezone(dt.UTC).replace(tzinfo=None), here.replace(tzinfo=None)
    slack = dt.timedelta(minutes=10)
    if top is not None:                             # a row can't come from the future, so one of the two readings may be impossible
        if offset > dt.timedelta() and utc + slack < top <= local + slack:
            return "local", ""
        if offset < dt.timedelta() and local + slack < top <= utc + slack:
            return "utc", ""
    where = f"{look.name}.{when.name}"
    return "", f"Is the time in {where} in UTC or in {calendar.zone.key} time? I read it as UTC. If that is wrong, set `times: local` on its metrics."


def _still(look: Look, when: Column, last: dt.datetime | None) -> bool:
    """True when nothing was added for two months while other tables went on."""
    top = newest(look, when.name)
    return bool(top and last and last - top > dt.timedelta(days=60))


def _worth(look: Look, ties: Sequence[Tie]) -> int:
    name = private.words(look.plain)
    score = 6 * bool(_SALES.search(name)) + 4 * bool(_PAID.search(name)) + 3 * (main_money(look) is not None) + 2 * bool(_PERSONS.search(name))
    score += min(3, sum(t.child == look.name for t in ties)) + bool(status(look))
    return score - 4 * bool(re.search(r"(_|^)(items?|lines?|details?|logs?|history|events?|audit)$", name))


# Notes and joins -----------------------------------------------------------------------------------

def _note(source: str, look: Look, when: Column | None, times: str, minor: dict[tuple[str, str], str], last: dt.datetime | None) -> TableNote:
    parts = []
    if look.info.about:
        parts.append(look.info.about.rstrip("."))
    elif look.rows and any(c.name.lower() == "id" and c.different and c.different >= look.rows * 0.999 for c in look.columns):
        parts.append(f"One row for each {singular(thing_of(look.plain)).replace('_', ' ')}")
    if look.fault:
        parts.append("Couldn't be read when Querion looked at it")
    elif not look.rows:
        parts.append("Empty")
    if when:
        parts.append(f"Its main time is {when.name}{' (local time)' if times == 'local' else ''}")
        if _still(look, when, last):
            top = newest(look, when.name)
            assert top is not None
            parts.append(f"Nothing new since {top.day} {top:%B %Y}")
    notes: dict[str, str] = {}
    for c in look.columns:
        said = [c.about.rstrip(".")] if c.about else []
        if c.personal and c.personal != "hidden":
            said.append("Personal data")
        if c.values and not c.about:
            words = [w for w in c.words() if w.strip()]
            said.append(f"One of: {', '.join(_quoted(w) for w in words[:12])}{' and others' if len(words) > 12 else ''}")
        if why := minor.get((look.name, c.name)):
            said.append(f"Seems to be in paise or cents ({why})")
        if look.rows >= 20 and c.empty >= 0.98 and not c.personal:
            said.append("Nearly always empty")
        if said:
            notes[c.name] = ". ".join(said)
    return TableNote(look.name, source, ". ".join(parts), notes, confirmed=False)


def _quoted(word: str) -> str:
    return re.sub(r"\s+", " ", word) if re.fullmatch(r"[\w -]+", word) else repr(re.sub(r"\s+", " ", word))


def _joins(source: str, looks: Sequence[Look], ties: Sequence[Tie]) -> list[Join]:
    by_name = {k.name: k for k in looks}
    out: list[Join] = []
    for t in ties:
        parent = by_name.get(t.parent)
        if t.most > 1:
            out.append(Join(t.written(), source, f"{t.parent} has up to {t.most:,} rows for one {t.key}, so this join repeats rows. "
                            f"Take one row for each {t.key} first", avoid=True, confirmed=False))
            continue
        about = "" if t.found >= 0.995 else f"{t.found:.0%} of the values in {t.child} are found"
        if t.each > 1.05 and parent and any(is_money(c) or re.search(r"quantity|qty|count", private.words(c.name)) for c in parent.columns):
            warned = (f"One row of {t.parent} has {t.each:.3g} rows in {t.child} on average, so add up columns of {t.parent} before this join, "
                      "not after")
            about = f"{about}. {warned}" if about else warned
        out.append(Join(t.written(), source, about, confirmed=t.declared))
    children: dict[tuple[str, str], list[Tie]] = {}
    for t in ties:
        if t.most == 1:
            children.setdefault((t.parent, t.key), []).append(t)
    warned_of: set[frozenset[str]] = set()
    for (parent, _), group in children.items():
        summed = [t for t in group if _sums(by_name[t.child])]
        many = sorted((t for t in summed if t.each > 1.05), key=lambda t: -t.each)
        for a in many[:3]:
            for b in summed[:4]:
                pair = frozenset((a.child, b.child))
                if len(pair) == 2 and pair not in warned_of:
                    warned_of.add(pair)
                    out.append(Join(f"{a.child}.{a.column} = {b.child}.{b.column}", source, f"Both belong to {parent}, so joined to each other their "
                                    f"rows multiply. Total each by {a.column} on its own, then join the totals", avoid=True, confirmed=False))
    return out[:60]


def _sums(look: Look) -> bool:
    return any(is_money(c) for c in look.columns)


# Metrics -------------------------------------------------------------------------------------------

def _metrics(made: Draft, source: str, look: Look, minor: dict[tuple[str, str], str], calendar: Calendar, here: dt.datetime, language: str,
             config: Config) -> None:
    when = main_time(look)
    assert when is not None
    times, _ = _times(look, when, calendar, here, language)
    times = times if times == "local" else ""
    name = private.words(look.plain)
    things = thing_of(look.plain).replace("_", " ")
    thing = singular(things)
    where, left_out = _where(look, language)
    table = look.name

    def add(title: str, value: str, about: str, unit: str, good: str, synonyms: Sequence[str] = ()) -> bool:
        if any(m.name.lower() == title.lower() for m in made.metrics):
            return False
        sql = f"SELECT {value} FROM {table}{f' WHERE {where}' if where else ''}"
        taken = {s for m in made.metrics for s in (m.name.lower(), *m.synonyms)}
        made.metrics.append(Metric(title, about, source, sql, unit, column_sql(when.name, language), _dimensions(look, language),
                                   [s for s in synonyms if s not in taken], good, False, times))
        return True

    count = things.capitalize()
    good = "down" if _BAD.search(name) else "up"
    if _PERSONS.search(name):
        add(f"New {things}", "COUNT(*)", f"Rows added to {table}{left_out}", things, "up")
        return
    money = main_money(look) or _priced(look)
    is_item = bool(re.search(r"(_|^)(items?|lines?|details?)$", name))
    counted = not is_item and add(count, "COUNT(*)", f"Every row of {table}{left_out}", things, good, [f"number of {things}"])
    who = next((c for c in look.columns if _WHO.search(private.words(c.name)) and c.different and c.kind in ("number", "id", "text")), None)
    if money:
        cents = bool(minor.get((look.name, money.name)))
        column = column_sql(money.name, language)
        priced = bool(_EACH.search(private.words(money.name)))
        number = next((c for c in look.columns if _QUANTITY.search(private.words(c.name))), None) if priced else None
        value = f"SUM({column}{f' * {column_sql(number.name, language)}' if number else ''})" + (" / 100.0" if cents else "")
        first = not any(m.name == "Revenue" for m in made.metrics)
        if _SALES.search(name) and first:
            title, synonyms = "Revenue", ["sales", "turnover", "bikri"]
        elif _PAID.search(name):
            title, synonyms = "Money received", ["collections", "payments received"]
        else:
            title, synonyms = f"{thing} {'value' if number else private.words(money.name).replace('_', ' ')}".capitalize(), []
        said = f"The sum of {money.name}{f' times {number.name}' if number else ''} in {table}{left_out}" + (
            ". Divided by 100, because it seems to be in paise or cents" if cents else "")
        if add(title, value, said, config.currency, good, synonyms) and counted and title == "Revenue":
            add(f"Average {thing} value", f"{value} / NULLIF(COUNT(*), 0)", f"Revenue divided by {things}", config.currency, "up",
                ["aov", "basket size"] if thing == "order" else [])
    if who and _SALES.search(name):
        noun = singular(re.sub(r"_(id|key|uuid|code)$", "", private.words(who.name)).rsplit("_", 1)[-1])
        plural = f"{noun[:-1]}ies" if noun.endswith("y") else f"{noun}s"
        add(f"Active {plural}", f"COUNT(DISTINCT {column_sql(who.name, language)})", f"Different {plural} in {table}{left_out}", plural, "up",
            [f"buying {plural}"])


def _where(look: Look, language: str) -> tuple[str, str]:
    """What shouldn't count, as SQL and as words."""
    rules, words = [], []
    state = status(look)
    if state:
        column = column_sql(state.name, language)
        void = [w for w in state.words() if _VOID.search(w)]
        if void and len(void) < len([w for w in state.words() if w]):
            texts = ", ".join("'" + w.replace("'", "''") + "'" for w in void)
            safe = f"COALESCE({column}, '')" if state.empty > 0 else column
            rules.append(f"{safe} NOT IN ({texts})" if len(void) > 1 else f"{safe} <> {texts}")
            words.append(f"with the {state.name} {' or '.join(void)}")
    for c in look.columns:
        name, column = private.words(c.name), column_sql(c.name, language)
        flag = c.kind == "flag" or (c.kind == "number" and c.low in (0, None) and c.high in (0, 1, None))
        if flag and (_TEST.fullmatch(name) or _GONE.fullmatch(name)):
            real = c.kind == "flag" and language not in ("tsql", "mysql", "sqlite")
            rules.append((f"NOT COALESCE({column}, FALSE)" if c.empty else f"NOT {column}") if real else f"COALESCE({column}, 0) = 0")
            words.append("that are tests" if _TEST.fullmatch(name) else "that were deleted")
        elif c.kind in ("time", "date") and _GONE_AT.fullmatch(name):
            rules.append(f"{column} IS NULL")
            words.append("that were deleted")
    return " AND ".join(rules), f", without those {', or '.join(dict.fromkeys(words))}" if words else ""


def _dimensions(look: Look, language: str) -> list[str]:
    return [column_sql(c.name, language) for c in look.columns if c.values and len(c.words()) >= 2 and not c.personal][:8]


# For the owner -------------------------------------------------------------------------------------

def _ask(made: Draft, looks: Sequence[Look]) -> None:
    first: list[str] = []
    revenue = next((m for m in made.metrics if m.name == "Revenue"), None)
    if revenue:
        table = next((k for k in looks if f"FROM {k.name}" in revenue.sql), None)
        first.append(f"Is this what you call revenue? {revenue.about}.")
        others = [c.name for c in table.columns if is_money(c)] if table else []
        if len(others) > 1:
            first.append(f"{table.name} has {', '.join(others[:6])}. Which of them is revenue, with or without tax?")      # type: ignore[union-attr]
        state = status(table) if table else None
        unclear = [w for w in state.words() if _BACK.search(w)] if state else []
        if unclear and state and table:
            first.append(f"Should {table.name} with the {state.name} {' or '.join(unclear)} count as revenue? They do now.")
        if any(m.name == "Money received" for m in made.metrics):
            first.append("When you say revenue, do you mean what was ordered or the money that was received?")
    for note in made.notes:
        for column, said in note.columns.items():
            if "Seems to be in paise or cents" in said:
                first.append(f"Is {note.name}.{column} in paise or cents? I divide it by 100.")
    times = [q for q in made.questions if q.startswith("Is the time in")]
    if len(times) > 1:                                      # one question for all of them
        where = [q.removeprefix("Is the time in ").split(" in UTC", 1)[0] for q in times]
        rest = f" The same goes for {', '.join(where[1:6])}{' and others' if len(where) > 6 else ''}."
        times = [times[0] + rest]
    made.questions = [*first, *times][:8]
    revenue_void = re.search(r"with the (\w+) (.+)$", revenue.about) if revenue else None
    if revenue and revenue_void:
        for word in revenue_void[2].split(" or ")[:3]:
            made.terms.append(Term(word.lower(), f"{revenue_void[1]} is '{word}'. Left out of {revenue.name}", confirmed=False))
