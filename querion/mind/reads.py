"""How this part of Querion reads data: through the library, so the guard checks every query here too.

Learning, the pulse and alerts work for the whole company and not for one person, so they
read as an owner. What they find is shown to a person only through `sight`, which leaves out
what that person's role may not see.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from querion.config import Role
from querion.guard.access import Access
from querion.guard.sql import Refused, check
from querion.mind.meaning import Approved, Join, Metric, TableNote
from querion.sources.base import TableInfo
from querion.types import Table


def everything() -> Access:
    return Access(Role("querion"))                  # empty lists mean everything the sources offer


async def read(app: Any, source: str, sql: str, *, limit: int = 1000) -> Table:
    return await app.library.read(everything(), source, sql, limit=limit)


async def tables(app: Any, source: str) -> list[TableInfo]:
    return await app.library.tables(everything(), source)


def dialect(app: Any, source: str) -> str:
    shelf = app.library.shelves.get(source)
    return shelf.source.dialect if shelf else ""


def known_tables(app: Any, source: str) -> list[TableInfo]:
    """The tables as last read, without waiting."""
    shelf = app.library.shelves.get(source)
    return shelf.tables if shelf else []


def sight(app: Any, access: Access) -> Callable[[Any], Any]:
    """A function that gives back an entry of `meaning.yaml` as this role may know it, or None.

    A metric is shown only when its own query would run for the role. A single-role answer can't leak a definition
    that names hidden tables that way.
    """
    kept: dict[tuple[str, str], bool] = {}

    def allowed(source: str, sql: str) -> bool:
        if (source, sql) not in kept:
            kept[source, sql] = runs(app, access, source, sql)
        return kept[source, sql]

    def may(entry: Any) -> Any:
        if isinstance(entry, (Metric, Approved)):
            if not entry.sql.strip() or not allowed(entry.source, entry.sql):
                return None
            if isinstance(entry, Metric) and entry.dimensions:
                hidden = {c.lower() for t in known_tables(app, entry.source) for c in access.hidden(entry.source, t)}
                return replace(entry, dimensions=[d for d in entry.dimensions if d.rsplit(".", 1)[-1].lower() not in hidden])
            return entry
        if isinstance(entry, TableNote):
            found = _table(app, entry.source, entry.name)
            if found is None:
                return entry if access.table(entry.source, entry.name) else None
            if not access.table(entry.source, found.name):
                return None
            hidden = {c.lower() for c in access.hidden(entry.source, found)}
            return replace(entry, columns={c: n for c, n in entry.columns.items() if c.lower() not in hidden})
        if isinstance(entry, Join):
            for name in re.findall(r"([\w.\"`\[\]]+)\.\"?\w+\"?\s*(?:=|$|\s|,)", entry.join):
                found = _table(app, entry.source, name)
                if not access.table(entry.source, found.name if found else name):
                    return None
        return entry
    return may


def _bare(sql: str) -> str:
    return re.sub(r"'?\{(?:start|end)(?:_date)?\}'?", "'2026-01-01'", sql)


def runs(app: Any, access: Access, source: str, sql: str) -> bool:
    """Whether the guard would let this role run a query. Nothing is sent to the database."""
    if not access.source(source):
        return False
    tables = known_tables(app, source)
    try:
        there = app.library.shelves[source].source
        check(_bare(sql), dialect(app, source), access.known(source, tables, there.stored), taken=[t.name for t in tables],
              functions=there.settings.get("functions") or (), strict=True)
    except (Refused, KeyError):
        return False
    return True


def _table(app: Any, source: str, name: str) -> TableInfo | None:
    plain = name.strip('"`[]').lower()
    found = known_tables(app, source)
    return next((t for t in found if t.name.lower() == plain), None) or next(
        (t for t in found if t.name.lower().rsplit(".", 1)[-1] == plain.rsplit(".", 1)[-1]), None)
