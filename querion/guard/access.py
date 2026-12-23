"""What one person may see. The model is never told about the rest."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import replace
from fnmatch import fnmatchcase
from typing import Any

from querion.config import Config, Role
from querion.guard.sql import Known, plain
from querion.sources.base import TableInfo
from querion.types import Person, Table

_USUAL = ("public", "main", "dbo", "default")       # schemas that a source leaves out of a table's name


class Access:
    def __init__(self, role: Role) -> None:
        self.role = role
        self._tables = [_pattern(p) for p in role.tables]
        self._hide = [_pattern(p) for p in role.hide]

    @classmethod
    def of(cls, person: Person, config: Config) -> Access:
        """The person's role. An unknown role sees nothing, so a typing mistake never opens the door."""
        role = config.roles.get(person.role)
        return cls(role or Role(person.role or "nobody", sources=["-"]))

    def source(self, name: str) -> bool:
        if not self.role.sources:
            return True
        return any(fnmatchcase(name.lower(), p.lower()) for p in self.role.sources)

    def _closed(self, *names: str) -> bool:
        return any(fnmatchcase(n, p) for n in names for p in self._hide)

    def table(self, source: str, table: str) -> bool:
        """`table` is a table, or a read of an API. Its name may stand in quotes, as the source writes it in SQL."""
        if not self.source(source):
            return False
        full = _names(source, table)
        if self._closed(*full):
            return False
        return not self._tables or any(fnmatchcase(full[0], p) for p in self._tables)

    def hidden(self, source: str, table: TableInfo) -> list[str]:
        full = _names(source, table.name)
        gone = {c.name for c in table.columns if self._closed(*(f"{f}.{c.name.lower()}" for f in full))}
        # `customer.email` lies inside `customer`. One closed field closes the whole record, since a read could take it out again.
        tops = {c.name for c in table.columns}
        for name in list(gone):
            top = name.split(".")[0]
            if top != name and top in tops:
                gone |= {top, *(n for n in tops if n.startswith(f"{top}."))}
        return [c.name for c in table.columns if c.name in gone]

    def open(self, source: str, table: TableInfo) -> bool:
        """True when there is something in this table that the person may see."""
        return self.table(source, table.name) and (not table.columns or len(self.hidden(source, table)) < len(table.columns))

    def tables(self, source: str, tables: Iterable[TableInfo]) -> list[TableInfo]:
        """The tables as this person may know them, without the hidden columns and without links to what is hidden."""
        every = list(tables)
        seen = {t.name: {c.lower() for c in self.hidden(source, t)} for t in every if self.open(source, t)}
        out = []
        for table in every:
            if table.name not in seen:
                continue
            gone = seen[table.name]
            links = [link for link in table.links if link.table in seen and not gone & {c.lower() for c in link.columns}
                     and not seen[link.table] & {c.lower() for c in link.to}]
            if gone or len(links) != len(table.links):
                table = replace(table, columns=[c for c in table.columns if c.name.lower() not in gone],
                                keys=[k for k in table.keys if k.lower() not in gone], links=links)
            out.append(table)
        return out

    def known(self, source: str, tables: Iterable[TableInfo], stored: Any = str) -> dict[str, Known]:
        """What the guard has to know: the open tables, and the open columns of those with something hidden."""
        out = {}
        for table in tables:
            if not self.open(source, table):
                continue
            gone = self.hidden(source, table)
            tops = {c.name for c in table.columns}
            columns = [stored(c.name) for c in table.columns if c.name not in gone and ("." not in c.name or c.name.split(".")[0] not in tops)]
            out[table.name] = Known(columns, gone) if gone else Known()
        return out

    def without(self, source: str, read: str, table: Table) -> Table:
        """The result of an API's read without the hidden fields, also those inside a value that holds JSON."""
        if not self._hide:
            return table

        def closed(field: str) -> bool:
            field = field.lower()
            last = field.rsplit(".", 1)[-1]
            return self._closed(*(f"{f}.{n}" for f in (f"{source}.{read}".lower(), source.lower()) for n in (field, last)))

        keep = [i for i, c in enumerate(table.columns) if not closed(c)]
        rows = [[_cleaned(r[i], table.columns[i], closed) for i in keep] for r in table.rows]
        return replace(table, columns=[table.columns[i] for i in keep], rows=rows, kinds=[table.kinds[i] for i in keep] if table.kinds else [])


def idle_rules(config: Config, tables: Mapping[str, Iterable[TableInfo]], reads: Mapping[str, Iterable[str]] | None = None) -> list[str]:
    """Rules under people.roles that match nothing, most often a typing mistake. A `hide` that hides nothing is a hole."""
    names, columns = set(), set()
    for source, every in tables.items():
        for table in every:
            for full in _names(source, table.name):
                names.add(full)
                columns |= {f"{full}.{c.name.lower()}" for c in table.columns}
    apis = {f"{source}.{read}".lower() for source, some in (reads or {}).items() for read in some}
    known = [s.name for s in config.sources]
    out = []
    for role in config.roles.values():
        for rule in role.sources:
            if rule != "-" and not any(fnmatchcase(n.lower(), rule.lower()) for n in known):
                out.append(f"The role {role.name}: `sources: {rule}` matches no source.")
        for kind, rules in (("tables", role.tables), ("hide", role.hide)):
            for rule in rules:
                wanted = _pattern(rule)
                source = wanted.split(".")[0]
                if any(fnmatchcase(n, wanted) for n in names | apis | (columns if kind == "hide" else set())):
                    continue
                if kind == "hide" and any(wanted.startswith(f"{a}.") or fnmatchcase(a, wanted.rsplit(".", 1)[0]) for a in apis):
                    continue                                    # the fields of an API are only known once it answers
                if source in {n.lower() for n in known} and source not in {s.lower() for s in (*tables, *(reads or {}))}:
                    continue                                    # that source can't be reached now
                out.append(f"The role {role.name}: `{kind}: {rule}` matches nothing. Write it as source.table or source.table.column.")
    return out


def _pattern(rule: str) -> str:
    return plain(rule)


def _names(source: str, table: str) -> list[str]:
    """`shop.orders`, and `shop.public.orders` for a table that the source shows without its usual schema."""
    name = plain(table)
    return [f"{source.lower()}.{name}", *([f"{source.lower()}.{s}.{name}" for s in _USUAL] if "." not in name else [])]


def _cleaned(value: Any, path: str, closed: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _cleaned(v, f"{path}.{k}", closed) for k, v in value.items() if not closed(f"{path}.{k}")}
    if isinstance(value, (list, tuple)):
        return [_cleaned(v, path, closed) for v in value]
    if isinstance(value, str) and value.lstrip()[:1] in ("{", "["):
        try:
            found = json.loads(value)
        except ValueError:
            return value
        clean = _cleaned(found, path, closed)
        return value if clean == found else json.dumps(clean, ensure_ascii=False)
    return value
