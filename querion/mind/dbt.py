"""Reads what a dbt project already says: descriptions, tested relationships and simple metrics.

Takes `target/manifest.json` (version 12, which dbt has written since 1.8), one `schema.yml`, or the folder of a
project. People wrote these texts, so they win over what Querion guesses. Jinja is never
run: a definition that needs it is left out, unless it only names a dimension.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from querion.mind.meaning import Join, Metric, TableNote

_MOST = 300_000_000                 # bytes of a manifest
_REF = re.compile(r"^\s*(?:ref|source)\(\s*(?:['\"][^'\"]+['\"]\s*,\s*)?['\"]([^'\"]+)['\"]\s*(?:,[^)]*)?\)\s*$")
_DIMENSION = re.compile(r"\{\{\s*Dimension\(\s*['\"](?:\w+__)?(\w+)['\"]\s*\)\s*\}\}")
_SUMS = {"sum": "SUM({})", "count": "COUNT({})", "count_distinct": "COUNT(DISTINCT {})", "average": "AVG({})", "avg": "AVG({})", "min": "MIN({})",
         "max": "MAX({})", "sum_boolean": "SUM(CASE WHEN {} THEN 1 ELSE 0 END)"}


class DbtError(ValueError):
    """The file isn't one that dbt writes, or can't be read."""


@dataclass
class Dbt:
    tables: list[TableNote] = field(default_factory=list)       # named by table, as in the database
    joins: list[Join] = field(default_factory=list)
    metrics: list[Metric] = field(default_factory=list)         # `source` is empty; the table is in the query
    left_out: list[str] = field(default_factory=list)           # metrics that can't be read without dbt


def read(path: str | Path) -> Dbt:
    place = Path(path).expanduser()
    if place.is_dir():
        manifest = place / "target" / "manifest.json"
        if manifest.is_file():
            return read(manifest)
        folders = [place / "models"] if (place / "models").is_dir() else [place]
        found = Dbt()
        for file in sorted(f for d in folders for f in (*d.rglob("*.yml"), *d.rglob("*.yaml")) if not f.is_symlink())[:2000]:
            _schema(found, _yaml(file))
        return found
    if not place.is_file():
        raise DbtError(f"There is no dbt file at {place}.")
    if place.stat().st_size > _MOST:
        raise DbtError(f"{place} is too large to read.")
    if place.suffix == ".json":
        try:
            data = json.loads(place.read_bytes())
        except ValueError as exc:
            raise DbtError(f"{place} isn't valid JSON. Run dbt parse again and give the new target/manifest.json.") from exc
        if not isinstance(data, dict) or "nodes" not in data:
            raise DbtError(f"{place} isn't a dbt manifest. It is in the folder target of the project.")
        return _manifest(data)
    found = Dbt()
    _schema(found, _yaml(place))
    return found


def _yaml(file: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(file.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise DbtError(f"{file} isn't valid YAML.") from exc
    return data if isinstance(data, dict) else {}


# The manifest --------------------------------------------------------------------------------------

def _manifest(data: dict[str, Any]) -> Dbt:
    found = Dbt()
    nodes = {**data["nodes"], **(data.get("sources") or {})}
    tables = {
        id: _bare(n.get("relation_name") or n.get("alias") or n.get("identifier") or n.get("name") or "")
        for id, n in nodes.items() if n.get("resource_type") in ("model", "seed", "snapshot", "source")
    }
    for id, name in tables.items():
        node = nodes[id]
        columns = {str(c.get("name") or key): _text(c.get("description")) for key, c in (node.get("columns") or {}).items()}
        _table(found, name, _text(node.get("description")), columns)
    for node in nodes.values():
        test = node.get("test_metadata") or {}
        if node.get("resource_type") == "test" and test.get("name") == "relationships":
            wanted = test.get("kwargs") or {}
            child = tables.get(node.get("attached_node") or "")
            parent = _ref(wanted.get("to"), tables, nodes)
            if child and parent and node.get("column_name") and wanted.get("field"):
                _join(found, child, str(node["column_name"]), parent, str(wanted["field"]))
    measures = _measures(data, tables)
    for metric in (data.get("metrics") or {}).values():
        _metric(found, metric, measures)
    return found


def _ref(to: Any, tables: dict[str, str], nodes: dict[str, Any]) -> str:
    match = _REF.match(str(to or "").strip().removeprefix("{{").removesuffix("}}").strip())
    if not match:
        return ""
    return next((name for id, name in tables.items() if nodes[id].get("name") == match.group(1)), match.group(1))


def _measures(data: dict[str, Any], tables: dict[str, str]) -> dict[str, dict[str, str]]:
    """Every measure of the semantic models: the table, the aggregate and the time column."""
    out: dict[str, dict[str, str]] = {}
    for model in (data.get("semantic_models") or {}).values():
        used = (model.get("depends_on") or {}).get("nodes") or []
        relation = (model.get("node_relation") or {}).get("relation_name") or ""
        table = tables.get(used[0], "") if used else _bare(relation)
        columns = {d.get("name"): d.get("expr") or d.get("name") for d in model.get("dimensions") or []}
        default = (model.get("defaults") or {}).get("agg_time_dimension") or ""
        for measure in model.get("measures") or []:
            when = measure.get("agg_time_dimension") or default
            out[str(measure.get("name"))] = {
                "table": table or _bare(relation), "agg": str(measure.get("agg") or ""), "expr": str(measure.get("expr") or measure.get("name")),
                "time": str(columns.get(when) or when or ""), "columns": json.dumps(columns)}
    return out


# schema.yml ----------------------------------------------------------------------------------------

def _schema(found: Dbt, data: dict[str, Any]) -> None:
    measures: dict[str, dict[str, str]] = {}
    for model in _dicts(data.get("models")) + _dicts(data.get("seeds")) + _dicts(data.get("snapshots")):
        _described(found, str((model.get("config") or {}).get("alias") or model.get("name") or ""), model, measures)
    for source in _dicts(data.get("sources")):
        for table in _dicts(source.get("tables")):
            schema = str(source.get("schema") or source.get("name") or "")
            _described(found, f"{schema}.{table.get('identifier') or table.get('name')}", table, measures)
    for model in _dicts(data.get("semantic_models")):
        match = _REF.match(str(model.get("model") or ""))
        columns = {d.get("name"): d.get("expr") or d.get("name") for d in _dicts(model.get("dimensions"))}
        default = (model.get("defaults") or {}).get("agg_time_dimension") or ""
        for measure in _dicts(model.get("measures")):
            when = measure.get("agg_time_dimension") or default
            measures[str(measure.get("name"))] = {
                "table": match.group(1) if match else "", "agg": str(measure.get("agg") or ""),
                "expr": str(measure.get("expr") or measure.get("name")),
                "time": str(columns.get(when) or when or ""), "columns": json.dumps(columns)}
    for metric in _dicts(data.get("metrics")):
        _metric(found, metric, measures)


def _described(found: Dbt, name: str, model: dict[str, Any], measures: dict[str, dict[str, str]]) -> None:
    if not name:
        return
    columns: dict[str, str] = {}
    for column in _dicts(model.get("columns")):
        own = str(column.get("name") or "")
        columns[own] = _text(column.get("description"))
        for test in _dicts(column.get("data_tests") or column.get("tests")):
            rule = test.get("relationships") or {}
            rule = rule.get("arguments") or rule
            match = _REF.match(str(rule.get("to") or ""))
            if match and rule.get("field"):
                _join(found, name, own, match.group(1), str(rule["field"]))
    _table(found, name, _text(model.get("description")), columns)
    when = str(model.get("agg_time_dimension") or "")
    for metric in _dicts(model.get("metrics")):             # the newer way: metrics inside their model
        if str(metric.get("type") or "simple") == "simple" and metric.get("agg"):
            measures[str(metric.get("name"))] = {"table": name, "agg": str(metric["agg"]), "expr": str(metric.get("expr") or metric.get("name")),
                                                 "time": str(metric.get("agg_time_dimension") or when), "columns": "{}"}
            _metric(found, {**metric, "type_params": {"measure": metric.get("name")}}, measures)
        else:
            _metric(found, metric, measures)


# Into Querion's own entries ------------------------------------------------------------------------

def _table(found: Dbt, name: str, about: str, columns: dict[str, str]) -> None:
    columns = {c: t for c, t in columns.items() if c and t}
    if name and (about or columns):
        found.tables.append(TableNote(name, "", about, columns))


def _join(found: Dbt, child: str, column: str, parent: str, key: str) -> None:
    text = f"{child}.{column} = {parent}.{key}"
    if all(j.join != text for j in found.joins):
        found.joins.append(Join(text, "", ""))


def _metric(found: Dbt, metric: dict[str, Any], measures: dict[str, dict[str, str]]) -> None:
    name = _text(metric.get("label") or str(metric.get("name") or "").replace("_", " ").capitalize())
    params = metric.get("type_params") or metric
    kind = str(metric.get("type") or "")
    sql, when = "", ""
    if kind == "simple":
        sql, when = _simple(params.get("measure") or metric.get("name"), metric.get("filter"), measures)
    elif kind == "ratio":
        sql, when = _ratio(params.get("numerator"), params.get("denominator"), metric.get("filter"), measures)
    if not sql:
        if name:
            found.left_out.append(name)
        return
    percent = kind == "ratio" and "rate" in name.lower()
    found.metrics.append(Metric(name, _text(metric.get("description")) or "From the dbt project", "", sql, "%" if percent else "", when))


def _simple(measure: Any, extra: Any, measures: dict[str, dict[str, str]]) -> tuple[str, str]:
    part = _part(measure, extra, measures)
    return (f"SELECT {part[0]} FROM {part[1]}{f' WHERE {part[2]}' if part[2] else ''}", part[3]) if part else ("", "")


def _ratio(top: Any, bottom: Any, extra: Any, measures: dict[str, dict[str, str]]) -> tuple[str, str]:
    """Only when both sides read the same rows. Two tables would need a query each."""
    a, b = _part(top, extra, measures), _part(bottom, extra, measures)
    if not a or not b or a[1:] != b[1:]:
        return "", ""
    return f"SELECT 1.0 * {a[0]} / NULLIF({b[0]}, 0) FROM {a[1]}{f' WHERE {a[2]}' if a[2] else ''}", a[3]


def _part(measure: Any, extra: Any, measures: dict[str, dict[str, str]]) -> tuple[str, str, str, str] | None:
    filters = [*_filters(extra)]
    if isinstance(measure, dict):
        filters += _filters(measure.get("filter"))
        measure = measure.get("name")
    known = measures.get(str(measure))
    if not known or known["agg"] not in _SUMS or not known["table"] or "{" in known["expr"]:
        return None
    columns = json.loads(known["columns"])
    rules = []
    for text in filters:
        text = _DIMENSION.sub(lambda m: str(columns.get(m.group(1)) or m.group(1)), text).strip()
        if "{" in text:
            return None
        rules.append(text if len(filters) == 1 else f"({text})")
    when = known["time"] if re.fullmatch(r"\w+", known["time"]) else ""
    return _SUMS[known["agg"]].format(known["expr"]), known["table"], " AND ".join(rules), when


def _filters(value: Any) -> list[str]:
    if isinstance(value, dict):
        value = value.get("where_filters") or []
        return [str(v.get("where_sql_template") or "") for v in value if isinstance(v, dict) and v.get("where_sql_template")]
    if isinstance(value, list):
        return [str(v) for v in value if v]
    return [str(value)] if value else []


def _bare(relation: str) -> str:
    """"shop"."analytics"."orders" becomes analytics.orders."""
    return ".".join([p.strip('"`[]') for p in relation.split(".")][-2:])


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _text(value: Any) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return "" if "{{" in text else text[:600]


def names(found: Dbt) -> Iterable[str]:
    return (t.name for t in found.tables)
