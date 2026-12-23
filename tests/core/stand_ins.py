"""A small DuckDB source and a brain that follows a script, so the whole path runs without a paid service."""

import asyncio

import duckdb

from querion.brain.base import Bounds, Brain, Spent, Talk, Turn
from querion.config import BrainSettings, Config, Role
from querion.sources.base import Check, ColumnInfo, Source, TableInfo
from querion.types import Person, Table

OWNER = Person("cli", "me", "Meera", "owner")


class Shop(Source):
    kind, dialect = "duckdb", "duckdb"

    def __init__(self, name="shop", slow=0.0):
        super().__init__(name, {})
        self.db = duckdb.connect()
        self.db.execute("create table orders as select * from (values (1, date '2026-12-07', 1240350, 'Pune', 'a@x.in'),"
                        " (2, date '2026-12-14', 1414000, 'Delhi', 'b@x.in')) t(id, week, total, city, email)")
        self.db.execute("create table salaries as select 1 as id, 90000 as pay")
        self.db.execute("create table days as select date '2026-10-26' + cast(n as int) as day, 100 + n as total from range(56) r(n)")
        self.slow, self.ran = slow, []

    async def check(self):
        return Check(True)

    async def tables(self):
        return [TableInfo("orders", [ColumnInfo(c, t) for c, t in (("id", "int"), ("week", "date"), ("total", "int"), ("city", "text"), ("email", "text"))], ["id"]),
                TableInfo("days", [ColumnInfo("day", "date"), ColumnInfo("total", "int")]),
                TableInfo("salaries", [ColumnInfo("id", "int"), ColumnInfo("pay", "int")])]

    async def query(self, sql, *, limit, timeout):
        self.ran.append(sql)
        await asyncio.sleep(self.slow)
        found = self.db.execute(sql)
        rows = [list(r) for r in found.fetchmany(limit + 1)]
        return Table([d[0] for d in found.description], rows[:limit], truncated=len(rows) > limit)


class Bench:
    def __init__(self):
        self.db = duckdb.connect()

    async def load(self, table, name):
        columns = ", ".join(f'"{c}" {"double" if k == "number" else "varchar"}' for c, k in zip(table.columns, table.kinds))
        self.db.execute(f"create or replace table {name} ({columns})")
        if table.rows:
            self.db.executemany(f"insert into {name} values ({', '.join('?' * len(table.columns))})", [[str(v) if k != "number" else v for v, k in zip(r, table.kinds)] for r in table.rows])

    async def query(self, sql, limit):
        found = self.db.execute(sql)
        return Table([d[0] for d in found.description], [list(r) for r in found.fetchmany(limit)])


class Script(Brain):
    """Each step is text to say, or (tool name, arguments). A list of steps answers one message."""

    def __init__(self, *messages):
        super().__init__(BrainSettings())
        self.messages = list(messages)
        self.heard, self.results, self.systems = [], [], []

    async def talk(self, system, tools, *, model, effort, before=None, live=False):
        self.systems.append(system)
        return ScriptTalk(self, {t.name: t for t in tools})

    async def think(self, system, prompt, schema, *, model="", effort="medium"):
        return {}


class ScriptTalk(Talk):
    def __init__(self, brain, tools):
        self.brain, self.tools = brain, tools

    async def say(self, text, on_text, bounds: Bounds, on_note=None):
        self.brain.heard.append(text)
        said, asks = "", []
        for step in self.brain.messages.pop(0):
            if isinstance(step, tuple):
                self.brain.results.append(await self.tools[step[0]].call(step[1]))
            elif isinstance(step, list):
                asks = step
            else:
                for word in step.split(" "):
                    await on_text(word + " ")
                said += step
        return Turn(said, "done", Spent(0.01, 1), 100, asks)


def config(tmp_path, **more):
    roles = {"owner": Role("owner", manage=True), "sales": Role("sales", tables=["shop.orders"], hide=["shop.orders.email"])}
    return Config(company="Example Textiles", timezone="Asia/Kolkata", currency="INR", roles=roles, home=tmp_path, **more)
