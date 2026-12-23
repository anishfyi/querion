"""The semantic model: tables, measures and relationships, written as TMDL.

TMDL reference: learn.microsoft.com/analysis-services/tmdl/tmdl-overview (read December 2026).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from querion.outputs.pbi import text

FIGURES = "Key figures"  # holds every measure, so that people find them in one place
DATES = "Date"
RESERVED = {"measures", FIGURES.casefold(), DATES.casefold(), "queries", "metrics"}


@dataclass
class Column:
    name: str
    type: str = "string"  # string, int64, double, dateTime or boolean
    form: str = ""
    hidden: bool = False
    sort_by: str = ""
    key: bool = False
    values: list[Any] = field(default_factory=list, repr=False)
    day: bool = False  # a date without a time


@dataclass
class Measure:
    name: str
    dax: str
    form: str = ""
    dynamic: str = ""  # DAX that makes the format, for what one format can't say
    about: str = ""
    at: tuple[str, str] = ("", "")  # the table and column that it reads


@dataclass
class ModelTable:
    name: str
    columns: list[Column]
    m: list[str]
    about: str = ""
    hidden: bool = False
    dates: bool = False
    live: bool = False  # read from the source on every refresh

    def column(self, name: str) -> Column:
        return next(c for c in self.columns if c.name == name)


@dataclass
class Relation:
    table: str
    column: str
    to_table: str
    to_column: str
    active: bool = True
    many: bool = False  # nothing promises that the other side holds each value once


@dataclass
class Model:
    title: str
    tables: list[ModelTable] = field(default_factory=list)
    measures: list[Measure] = field(default_factory=list)
    relations: list[Relation] = field(default_factory=list)
    parameters: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.taken = set(RESERVED)
        self.named: set[str] = set()

    def add(self, table: ModelTable) -> ModelTable:
        self.tables.append(table)
        return table

    def table_name(self, words: str, otherwise: str = "Data") -> str:
        # square brackets and quotes are legal in a name, but people have to type it in formulas
        plain = text.line(words.translate(str.maketrans({"[": "(", "]": ")", '"': "", "'": "\u2019"})), 60)
        return text.unique(plain or otherwise, self.taken, 60)

    def measure(self, words: str, table: ModelTable, column: str, *, total: bool = True, about: str = "", **looks: str) -> Measure:
        """The measure on this column. One that is there already is used again."""
        for one in self.measures:
            if one.at == (table.name, column):
                return one
        at = text.dax(table.name, column)
        # a rate has no total: where several rows meet, an empty cell is right and a sum is wrong
        dax = f"SUM({at})" if total else f"IF(COUNTROWS({text.dax(table.name)}) = 1, MAX({at}))"
        plain = text.line(words.replace("[", "(").replace("]", ")"), 80) or column
        if plain.casefold() in self.named:
            plain = text.line(f"{plain} ({table.name})", 100)
        made = Measure(text.unique(plain, self.named), dax, about=about, at=(table.name, column), **looks)
        self.measures.append(made)
        return made

    # -- writing

    def files(self) -> dict[str, str]:
        """Every file under definition/."""
        shown = [self._figures(), *self.tables]
        out = {"database.tmdl": _join(["database", "\tcompatibilityLevel: 1601", "\tcompatibilityMode: powerBI"])}
        out["model.tmdl"] = _join(
            [
                "model Model",
                "\tculture: en-US",
                "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
                "\tsourceQueryCulture: en-US",
                "\tdataAccessOptions",
                "\t\tlegacyRedirects",
                "\t\treturnErrorValuesAsNull",
                "",
                "annotation __PBI_TimeIntelligenceEnabled = 0",  # the Date table is ours, so no hidden ones
                "",
                *[f"ref table {text.name(t.name)}" for t in shown],
            ]
        )
        if self.parameters:
            rows: list[str] = []
            for name, words in self.parameters.items():
                meta = '[IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]'
                rows += [
                    f"expression {text.name(name)} = {text.m(words)} meta {meta}",
                    f"\tlineageTag: {text.key(self.title, 'parameter', name)}",
                    "",
                    "\tannotation PBI_ResultType = Text",
                    "",
                ]
            out["expressions.tmdl"] = _join(rows)
        if self.relations:
            out["relationships.tmdl"] = _join([r for one in self.relations for r in self._relation(one)])
        taken: set[str] = set()
        for table in shown:
            out[f"tables/{_file(table.name, taken)}.tmdl"] = _join(self._table(table))
        return out

    def _figures(self) -> ModelTable:
        m = ["Source = #table(type table [Column1 = text], {})"]
        return ModelTable(FIGURES, [Column("Column1", hidden=True)], m, "Every measure of this report.")

    def _relation(self, one: Relation) -> list[str]:
        out = [f"relationship {text.key(self.title, 'relation', one.table, one.column, one.to_table)}"]
        if not one.active:
            out.append("\tisActive: false")
        if one.many:
            out += ["\ttoCardinality: many", "\tcrossFilteringBehavior: oneDirection"]
        out.append(f"\tfromColumn: {text.name(one.table)}.{text.name(one.column)}")
        out.append(f"\ttoColumn: {text.name(one.to_table)}.{text.name(one.to_column)}")
        return [*out, ""]

    def _table(self, table: ModelTable) -> Iterator[str]:
        yield from text.about(table.about)
        yield f"table {text.name(table.name)}"
        if table.hidden:
            yield "\tisHidden"
        if table.dates:
            yield "\tdataCategory: Time"
        yield f"\tlineageTag: {text.key(self.title, table.name)}"
        yield ""
        for one in self.measures if table.name == FIGURES else []:
            yield from text.about(one.about, 1)
            yield f"\tmeasure {text.name(one.name)} = {one.dax}"
            if one.form and not one.dynamic:
                yield f"\t\tformatString: {text.value(one.form)}"
            yield f"\t\tlineageTag: {text.key(self.title, 'measure', one.name)}"
            yield ""
            if one.dynamic:
                yield f"\t\tformatStringDefinition = {one.dynamic}"
                yield ""
        for column in table.columns:
            yield f"\tcolumn {text.name(column.name)}"
            yield f"\t\tdataType: {column.type}"
            if column.hidden:
                yield "\t\tisHidden"
            if column.key:
                yield "\t\tisKey"
            if column.form:
                yield f"\t\tformatString: {text.value(column.form)}"
            yield f"\t\tlineageTag: {text.key(self.title, table.name, column.name)}"
            yield "\t\tsummarizeBy: none"
            yield f"\t\tsourceColumn: {text.value(column.name)}"
            if column.sort_by:
                yield f"\t\tsortByColumn: {text.name(column.sort_by)}"
            yield ""
        yield f"\tpartition {text.name(table.name)} = m"
        yield "\t\tmode: import"
        yield "\t\tsource ="
        yield "\t\t\t\tlet"
        steps = table.m
        for i, step in enumerate(steps):
            yield f"\t\t\t\t    {step}{',' if i < len(steps) - 1 else ''}"
        yield "\t\t\t\tin"
        yield f"\t\t\t\t    {steps[-1].split(' = ', 1)[0]}"
        yield ""
        yield "\tannotation PBI_ResultType = Table"
        yield ""


def date_table(first: dt.date, last: dt.date, *, week_starts: str = "monday", year_starts: int = 1, live: bool = False) -> ModelTable:
    """One row for each day of whole years, which is what Power BI's time functions need."""
    end = f"#date({last.year}, 12, 31)"
    if live:
        end = f"List.Max({{{end}, Date.EndOfYear(DateTime.Date(DateTime.LocalNow()))}})"
    week = {"sun": "Day.Sunday", "sat": "Day.Saturday"}.get(week_starts.lower()[:3], "Day.Monday")
    columns = [
        Column("Date", type="dateTime", form="d mmm yyyy", key=True, day=True),
        Column("Year", type="int64", form="0"),
        Column("Quarter", sort_by="Quarter order"),
        Column("Quarter order", type="int64", hidden=True),
        Column("Month", sort_by="Month order"),
        Column("Month order", type="int64", hidden=True),
        Column("Week starting", type="dateTime", form="d mmm yyyy", day=True),
        Column("Weekday", sort_by="Weekday order"),
        Column("Weekday order", type="int64", hidden=True),
    ]
    added = [
        ("Year", "Date.Year([Date])", "Int64.Type"),
        ("Quarter", '"Q" & Text.From(Date.QuarterOfYear([Date])) & " " & Text.From(Date.Year([Date]))', "type text"),
        ("Quarter order", "Date.Year([Date]) * 10 + Date.QuarterOfYear([Date])", "Int64.Type"),
        ("Month", 'Date.ToText([Date], [Format = "MMM yyyy", Culture = "en-US"])', "type text"),
        ("Month order", "Date.Year([Date]) * 100 + Date.Month([Date])", "Int64.Type"),
        ("Week starting", f"Date.StartOfWeek([Date], {week})", "type date"),
        ("Weekday", 'Date.ToText([Date], [Format = "ddd", Culture = "en-US"])', "type text"),
        ("Weekday order", f"Date.DayOfWeek([Date], {week})", "Int64.Type"),
    ]
    if year_starts > 1:
        begins = f"(Date.Year([Date]) - (if Date.Month([Date]) < {int(year_starts)} then 1 else 0))"
        columns += [Column("Financial year")]
        added += [("Financial year", f'"FY " & Text.From({begins}) & "-" & Text.End(Text.From({begins} + 1), 2)', "type text")]
    m = [
        f"First = #date({first.year}, 1, 1)",
        f"Last = {end}",
        "Every = List.Dates(First, Duration.Days(Last - First) + 1, #duration(1, 0, 0, 0))",
        'Days = Table.FromList(Every, Splitter.SplitByNothing(), {"Date"})',
        'Typed = Table.TransformColumnTypes(Days, {{"Date", type date}})',
    ]
    before = "Typed"
    for name, how, kind in added:
        step = text.m_name(f"With {name.lower()}")
        m.append(f"{step} = Table.AddColumn({before}, {text.m(name)}, each {how}, {kind})")
        before = step
    return ModelTable(DATES, columns, m, "One row for each day, for filters by year, quarter, month or week.", dates=True, live=live)


def relate(model: Model) -> None:
    """Join the tables where the data says so, and each date to the Date table.

    Power BI allows one active path between two tables. Tables that are joined already get an
    inactive relationship, which a measure can still use.
    """
    group = {t.name: t.name for t in model.tables}

    def root(name: str) -> str:
        while group[name] != name:
            name = group[name]
        return name

    def join(one: Relation) -> None:
        one.active = root(one.table) != root(one.to_table)
        group[root(one.table)] = root(one.to_table)
        model.relations.append(one)

    known = [(t, c, _keys(c)) for t in model.tables if not t.dates for c in t.columns if c.type in ("string", "int64") and not c.hidden]
    for table, column, values in known:
        for other, same, held in known:
            if other is table or same.name.casefold() != column.name.casefold() or same.type != column.type or len(held) < 2:
                continue
            once = None not in held and len(set(held)) == len(held)
            again = len(set(values)) < len(values)
            if once and again and set(values) - {None} <= set(held):
                join(Relation(table.name, column.name, other.name, same.name, many=other.live))
    dates = next((t for t in model.tables if t.dates), None)
    for table in model.tables if dates else []:
        for column in table.columns:
            if column.day and table is not dates and in_calendar(column):
                join(Relation(table.name, column.name, DATES, "Date"))


def in_calendar(column: Column) -> bool:
    """Can a Date table cover this column? A stray 9999-12-31 would make it eight thousand years long."""
    days = [v for v in column.values if v is not None]
    return bool(days) and 1900 <= min(days).year and max(days).year - min(days).year <= 60 and max(days).year < 2200


def _keys(column: Column) -> list[Any]:
    return [v.casefold().rstrip() if isinstance(v, str) else v for v in column.values]


def _join(rows: Sequence[str] | Iterator[str]) -> str:
    """A file of TMDL. Each row stays one row whatever is in it, because a new line can start a new object."""
    return "\n".join(text.row(r) for r in rows).rstrip("\n") + "\n"


def _file(name: str, taken: set[str]) -> str:
    """A file name that Windows can hold."""
    plain = "".join("-" if c in '<>:"/\\|?*' else c for c in name).strip(" .") or "table"
    if plain.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10))}:
        plain = f"{plain} table"
    return text.unique(plain, taken)
