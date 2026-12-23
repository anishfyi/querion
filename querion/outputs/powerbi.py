"""A report as a Power BI project: open it in Power BI Desktop, keep it in Git, or publish it.

`build` writes the project as a folder and as one zip file. `publish` puts it in a workspace
through the Fabric REST API. The files follow Microsoft's published schemas for PBIP, PBIR and
TMDL (December 2026) and are checked against them in the tests.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any

from querion.outputs import figures as fig
from querion.outputs import look, prose, shape
from querion.outputs.dashboard import file_name, label
from querion.outputs.pbi import data, text
from querion.outputs.pbi.fabric import FabricError, Published, Workspace
from querion.outputs.pbi.model import Model, date_table, in_calendar, relate
from querion.outputs.pbi.pages import Pages
from querion.outputs.pbi.source import Connection, connection, connections
from querion.outputs.pbi.theme import theme as our_theme
from querion.types import File, Report, Table

if TYPE_CHECKING:
    from querion.mind.meaning import Metric

proof = "Checked against Microsoft's published schemas, not yet opened in Power BI Desktop"

__all__ = ["Connection", "FabricError", "Published", "build", "connection", "connections", "publish"]

SCHEMAS = "https://developer.microsoft.com/json-schemas/fabric/"
BASE = "Fluent2-CY26SU10"
HOW = """\
How to open this report

1. Unpack the whole folder and keep it together.
2. Open {name}.pbip in Power BI Desktop (January 2026 or later).
3. Choose Refresh. The project holds no loaded data until then.
{live}
The numbers are as of {when}. The page called Queries shows what was read.
"""
LIVE = """\
4. Power BI asks for a sign-in to: {names}. Use one that can only read.
   It may also ask you to approve each query, because the queries came with the file.
"""


def build(
    report: Report,
    folder: Path,
    *,
    metrics: Sequence[Metric] = (),
    tables: Iterable[Table] = (),
    connect: Mapping[str, Connection] | None = None,
    numbers: str = "",
    theme: str = "light",
    week_starts: str = "monday",
    year_starts: int = 1,
    name: str = "",
) -> File:
    """Write the project and return it as a zip.

    tables    results that charts were made from. A chart that names one is put on it
    connect   sources that Power BI may read itself, from `connections(config.sources)`.
              Without it, the rows go into the file and the report shows this moment
    """
    folder = Path(folder)
    slug = name or file_name(report.title, "report")
    files = project(
        report,
        slug,
        metrics=metrics,
        tables=tables,
        connect=connect,
        numbers=numbers,
        theme=theme,
        week_starts=week_starts,
        year_starts=year_starts,
    )
    home = folder / f"{slug}-power-bi"
    if home.exists():
        shutil.rmtree(home)
    for path, content in files.items():
        (home / path).parent.mkdir(parents=True, exist_ok=True)
        (home / path).write_text(content, encoding="utf-8", newline="\n")
    packed = folder / f"{slug}-power-bi.zip"
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as out:
        for path, content in files.items():
            out.writestr(f"{slug}-power-bi/{path}", content)
    return File(packed.name, packed, "application/zip")


def project(report: Report, slug: str, **options: Any) -> dict[str, str]:
    """Every file of the project by its path. A JSON file is given as text."""
    numbers = fig.grouping(options.get("numbers") or "")
    connect = dict(options.get("connect") or {})
    model = Model(report.title)
    chosen = look.theme(options.get("theme") or "light")
    pages = Pages(report, model, list(options.get("tables") or ()), connect, chosen, numbers)
    metrics = list(options.get("metrics") or ())
    for section in report.sections:  # tables first, so that a metric can give its name to a column that charts use too
        if section.table and section.table.columns:
            pages.table(section.table, section.heading or section.table.title)
    _metrics(model, metrics, numbers)
    made = pages.make()
    days = [v for t in model.tables for c in t.columns if c.day and in_calendar(c) for v in c.values if v]
    if days:
        live = any(t.live for t in model.tables)
        week, year = options.get("week_starts") or "monday", int(options.get("year_starts") or 1)
        model.add(date_table(min(days).date(), max(days).date(), week_starts=week, year_starts=year, live=live))
    relate(model)
    theme_name, theme = our_theme(chosen)
    title = text.line(re.sub(r'[<>:"/\\|?*%#]', " ", report.title), 80) or slug
    out = {
        f"{slug}.pbip": _json(
            {
                "$schema": f"{SCHEMAS}pbip/pbipProperties/1.0.0/schema.json",
                "version": "1.0",
                "artifacts": [{"report": {"path": f"{slug}.Report"}}],
                "settings": {"enableAutoRecovery": True},
            }
        ),
        ".gitignore": "**/.pbi/localSettings.json\n**/.pbi/cache.abf\n",
        "How to open this report.txt": _how(report, slug, model),
    }
    front, back = f"{slug}.Report/", f"{slug}.SemanticModel/"
    out[f"{front}.platform"] = _platform("Report", title, slug)
    out[f"{front}definition.pbir"] = _json(
        {
            "$schema": f"{SCHEMAS}item/report/definitionProperties/2.0.0/schema.json",
            "version": "4.0",
            "datasetReference": {"byPath": {"path": f"../{slug}.SemanticModel"}},
        }
    )
    out[f"{front}definition/version.json"] = _json(
        {"$schema": f"{SCHEMAS}item/report/definition/versionMetadata/1.0.0/schema.json", "version": "2.0.0"}
    )
    out[f"{front}definition/report.json"] = _json(_report(theme_name))
    for path, content in made.items():
        out[f"{front}definition/pages/{path}"] = _json(content)
    base = resources.files("querion.outputs.pbi") / "base" / f"{BASE}.json"
    out[f"{front}StaticResources/SharedResources/BaseThemes/{BASE}.json"] = base.read_text(encoding="utf-8")
    out[f"{front}StaticResources/RegisteredResources/{theme_name}"] = _json(theme)
    out[f"{back}.platform"] = _platform("SemanticModel", title, slug)
    out[f"{back}definition.pbism"] = _json(
        {"$schema": f"{SCHEMAS}item/semanticModel/definitionProperties/1.0.0/schema.json", "version": "4.2", "settings": {}}
    )
    for path, content in model.files().items():
        out[f"{back}definition/{path}"] = content
    return {path: prose.clean(content) for path, content in out.items()}


def _report(theme_name: str) -> dict[str, Any]:
    version = {"visual": "2.5.0", "report": "3.1.0", "page": "2.0.0"}
    items = {
        "SharedResources": [{"name": BASE, "path": f"BaseThemes/{BASE}.json", "type": "BaseTheme"}],
        "RegisteredResources": [{"name": theme_name, "path": theme_name, "type": "CustomTheme"}],
    }
    return {
        "$schema": f"{SCHEMAS}item/report/definition/report/3.1.0/schema.json",
        "themeCollection": {
            "baseTheme": {"name": BASE, "reportVersionAtImport": version, "type": "SharedResources"},
            "customTheme": {"name": theme_name, "reportVersionAtImport": version, "type": "RegisteredResources"},
        },
        "resourcePackages": [{"name": name, "type": name, "items": held} for name, held in items.items()],
        "settings": {
            "useStylableVisualContainerHeader": True,
            "exportDataMode": "AllowSummarized",
            "defaultDrillFilterOtherVisuals": True,
            "allowChangeFilterTypes": True,
            "useEnhancedTooltips": True,
            "useDefaultAggregateDisplayName": True,
        },
    }


def _platform(kind: str, title: str, slug: str) -> str:
    return _json(
        {
            "$schema": f"{SCHEMAS}gitIntegration/platformProperties/2.0.0/schema.json",
            "metadata": {"type": kind, "displayName": title},
            "config": {"version": "2.0", "logicalId": text.key(slug, kind)},
        }
    )


def _how(report: Report, slug: str, model: Model) -> str:
    names = sorted({n.rsplit(" ", 1)[0] for n in model.parameters})
    when = fig.moment(report.as_of or dt.datetime.now().replace(second=0, microsecond=0))
    return HOW.format(name=slug, when=when, live=LIVE.format(names=", ".join(names)) if names else "")


def _json(content: dict[str, Any]) -> str:
    return json.dumps(content, indent=2, ensure_ascii=False) + "\n"


# ---- metrics


def _metrics(model: Model, metrics: Sequence[Metric], numbers: str) -> None:
    """A measure for each metric that a table of this report holds, under the name that the company uses."""
    if not metrics:
        return
    tables = list(model.tables)
    for metric in metrics:
        total, alias = _reads(metric.sql)
        names = {_plain(n) for n in (metric.name, alias, *metric.synonyms) if n}
        fits = [(t, c) for t in tables for c in t.columns if c.type in ("int64", "double") and _plain(c.name) in names]
        if not fits:
            continue
        table, column = max(fits, key=lambda f: len(f[1].values))
        about = [prose.clean(metric.about).strip(), f"Here it covers the rows of {table.name}, which this report read."]
        if metric.sql.strip():
            about.append(f"The full definition:\n{metric.sql.strip()}")
        good = {"up": "Higher is better.", "down": "Lower is better."}.get(metric.good, "")
        known = [v for v in column.values if v is not None]
        # 0.1 may be 0.1% or 10%. The number alone says nothing false
        part = metric.unit.strip() == "%" and max(map(abs, known), default=0) <= 1
        looks = data.form_of("" if part else metric.unit, known, numbers)
        model.measure(
            metric.name,
            table,
            column.name,
            total=total and shape.adds_up(metric.unit) and fig.sums(metric.name) and fig.sums(column.name),
            about="\n".join(a for a in (*about[:1], good, *about[1:]) if a),
            **looks,
        )


def _plain(words: str) -> str:
    return " ".join(label(words).casefold().replace("_", " ").split())


def _reads(sql: str) -> tuple[bool, str]:
    """Can this metric be added up over rows, and what does its query call the result?"""
    import sqlglot
    from sqlglot import exp

    try:
        tree = sqlglot.parse_one(re.sub(r"\{\w+\}", "0", sql))
    except sqlglot.errors.SqlglotError:
        return False, ""
    select = tree.find(exp.Select) if tree else None
    if not select or not select.expressions:
        return False, ""
    first = select.expressions[0]
    inside = first.unalias()
    whole = isinstance(inside, exp.Sum | exp.Count) and not inside.find(exp.Distinct)
    return whole, first.alias


# ---- publishing


async def publish(
    project: File | Path,
    *,
    tenant: str,
    client_id: str,
    client_secret: str,
    workspace: str,
    name: str = "",
    refresh: bool = True,
    replace: bool = False,
    wait: float = 600.0,
) -> Published:
    """Create or update the model and the report in a workspace, then load the data.

    `project` is what `build` returned, or its folder. An item of the same name is updated when
    Querion made it. One that somebody else made is left alone, unless `replace` is set.
    """
    async with Workspace(tenant, client_id, client_secret, workspace, wait=wait) as there:
        return await there.publish(read(project), name=name, refresh=refresh, replace=replace)


def read(project: File | Path) -> dict[str, bytes]:
    """The files of a project, from its zip or its folder."""
    path = Path(project.path if isinstance(project, File) else project)
    if path.is_dir():
        return {p.relative_to(path).as_posix(): p.read_bytes() for p in sorted(path.rglob("*")) if p.is_file()}
    with zipfile.ZipFile(path) as held:
        return {n.split("/", 1)[1]: held.read(n) for n in held.namelist() if "/" in n and not n.endswith("/")}
