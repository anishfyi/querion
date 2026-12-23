"""BigQuery, over its REST API, so it needs no Google library.

Two locks hold on Google's side: the token is limited to `bigquery.readonly`, and every query is
first sent as a dry run, which tells what kind of statement it is and how much it would read. Only
a SELECT below the limit of `max_gb` is then run.
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json
import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Any
from urllib.parse import quote as escaped

from querion.guard.http import HttpError, ReadOnlyHttp
from querion.sources._errors import one_line
from querion.sources._sql import Catalog, Rows, SqlSource, quoter, too_slow
from querion.sources._tokens import google, google_project
from querion.sources.base import SourceError, TableInfo

SCOPE = "https://www.googleapis.com/auth/bigquery.readonly"
MOST_TABLES = 2000
_SHARD = re.compile(r"(.+_)(\d{8})")
quote = quoter("`", "`", r"[A-Za-z_][A-Za-z0-9_]*")


class BigQuery(SqlSource):
    kind = "bigquery"
    dialect = "bigquery"
    proof = "Tested against a stand-in built from Google's documentation, not the real service"
    read_only_login = """gcloud iam service-accounts create querion
gcloud projects add-iam-policy-binding PROJECT --role=roles/bigquery.jobUser \\
  --member=serviceAccount:querion@PROJECT.iam.gserviceaccount.com
gcloud projects add-iam-policy-binding PROJECT --role=roles/bigquery.dataViewer \\
  --member=serviceAccount:querion@PROJECT.iam.gserviceaccount.com"""

    def __init__(self, name: str, settings: dict[str, Any]) -> None:
        super().__init__(name, {"schemas": settings.get("datasets") or settings.get("dataset"), **settings})
        self.most_bytes = int(float(settings.get("max_gb") or 50) * 1e9)

    async def _open(self) -> None:
        s = self.settings
        self.project = google_project(s)
        if not self.project:
            raise SourceError("Set 'project' to the id of the Google Cloud project that pays for the queries.")
        self.data = str(s.get("data_project") or self.project)              # the data may live in another project
        run, read = f"/bigquery/v2/projects/{self.project}/queries", f"/bigquery/v2/projects/{self.data}/datasets"
        self.token = google(s, SCOPE)
        self.http = ReadOnlyHttp(
            str(s.get("endpoint") or "https://bigquery.googleapis.com"),
            secrets=self.secrets,
            headers=self.token.headers,
            allow=[f"{run}/*", read, f"{read}/*/tables", f"{read}/*/tables/*"],
            post=[run],
            largest=60_000_000,
            at_once=12,
        )
        self.run = run
        self.datasets = self.schemas or await self._datasets()

    async def _close(self) -> None:
        await self.http.close()

    async def _datasets(self) -> list[str]:
        found = await self._pages(f"/bigquery/v2/projects/{self.data}/datasets", "datasets")
        return [d["datasetReference"]["datasetId"] for d in found]

    async def _pages(self, path: str, key: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        token = None
        while True:
            page = (await self.http.get(path, {"maxResults": 1000, "pageToken": token})).json()
            out += page.get(key) or []
            token = page.get("nextPageToken")
            if not token:
                return out

    async def _read(self, sql: str, most: int, seconds: float) -> tuple[Sequence[str], Rows]:
        ask: dict[str, Any] = {
            "query": sql,
            "useLegacySql": False,
            "maximumBytesBilled": str(self.most_bytes),
            "labels": {"app": "querion"},
        }
        if len(self.datasets) == 1:
            ask["defaultDataset"] = {"projectId": self.data, "datasetId": self.datasets[0]}
        if self.settings.get("location"):
            ask["location"] = self.settings["location"]
        wait = round(min(10.0, seconds) * 1000)
        try:
            plan = (await self.http.post(self.run, {**ask, "dryRun": True}, timeout=seconds)).json()
            if plan.get("statementType") != "SELECT":
                raise SourceError(
                    f"Only reading is allowed here, and BigQuery calls this statement "
                    f"{plan.get('statementType') or 'something other than SELECT'}."
                )
            size = int(plan.get("totalBytesProcessed") or 0)
            if size > self.most_bytes:
                raise SourceError(f"This would read {size / 1e9:,.0f} GB, and the limit is {self.most_bytes / 1e9:,.0f} GB. "
                                  "Read fewer columns or fewer days, or raise 'max_gb' for this source.")
            found = (await self.http.post(self.run, {
                **ask, "maxResults": most, "timeoutMs": wait, "jobTimeoutMs": str(round(seconds * 1000)),
                "formatOptions": {"useInt64Timestamp": True}}, timeout=seconds + 2)).json()
            job = found.get("jobReference") or {}
            rows = list(found.get("rows") or [])
            token = found.get("pageToken")
            while not found.get("jobComplete") or (token and len(rows) < most):
                found = (await self.http.get(f"{self.run}/{job['jobId']}", {
                    "location": job.get("location"), "pageToken": token, "maxResults": most - len(rows), "timeoutMs": wait,
                    "formatOptions.useInt64Timestamp": True}, timeout=seconds + 2)).json()
                rows += found.get("rows") or []
                token = found.get("pageToken")
        except HttpError as exc:
            raise _said(exc, seconds) from None
        fields = (found.get("schema") or {}).get("fields") or []
        return [f["name"] for f in fields], [[_value(f, cell["v"]) for f, cell in zip(fields, row["f"])] for row in rows[:most]]

    async def _facts(self) -> tuple[str, bool | None, str]:
        await self._read("SELECT 1", 1, 20)
        gate = await asyncio.gather(*(self._listed(d) for d in self.datasets[:50]))
        count = sum(len(tables) for tables in gate)
        many = "dataset" if len(self.datasets) == 1 else "datasets"
        about = f"BigQuery, {count} {'table' if count == 1 else 'tables'} in {len(self.datasets)} {many} of {self.data}."
        if self.token.limited:
            return f"{about} The token is limited to reading.", False, ""
        return f"{about} This sign-in isn't limited to reading. Use the key of a service account, as its token can only read.", None, ""

    async def _listed(self, dataset: str) -> dict[str, tuple[str, int]]:
        """The tables of a dataset: name as written in SQL, id of the one to look at, and how many days it holds.

        Tables that hold one day each count as one."""
        out: dict[str, tuple[str, int]] = {}
        for found in await self._pages(f"/bigquery/v2/projects/{self.data}/datasets/{escaped(dataset, safe='')}/tables", "tables"):
            name = found["tableReference"]["tableId"]
            shard = _SHARD.fullmatch(name)
            key = f"{shard[1]}*" if shard else name
            last, days = out.get(key, ("", 0))
            out[key] = (max(last, name), days + 1)
        return out

    async def tables(self) -> list[TableInfo]:
        await self.open()
        try:
            return await self._tables()
        except SourceError as exc:
            raise self._said(exc) from None

    async def _tables(self) -> list[TableInfo]:
        listed = await asyncio.gather(*(self._listed(d) for d in self.datasets))
        wanted = [(d, name, id, days) for d, tables in zip(self.datasets, listed) for name, (id, days) in tables.items()][:MOST_TABLES]
        details = await asyncio.gather(
            *(
                self.http.get(f"/bigquery/v2/projects/{self.data}/datasets/{escaped(d, safe='')}/tables/{escaped(id, safe='')}", timeout=60)
                for d, _, id, _ in wanted
            )
        )
        catalog, newest = Catalog(), {}
        for (dataset, name, id, days), reply in zip(wanted, details):
            table = reply.json()
            shown = name if len(self.datasets) == 1 and self.data == self.project else f"{dataset}.{name}"
            if self.data != self.project:
                shown = f"{self.data}.{shown}"
            sharded = name.endswith("*")
            about = str(table.get("description") or "")
            if sharded:
                about = f"One table a day, {days} days, the latest is {id[-8:]}. Limit the days with _TABLE_SUFFIX. {about}".strip()
                newest[(dataset, name)] = f"{id[-8:-4]}-{id[-4:-2]}-{id[-2:]}"
            elif table.get("requirePartitionFilter"):
                column = (table.get("timePartitioning") or {}).get("field") or "_PARTITIONTIME"
                about = f"{about} A query has to limit {column}.".strip()
            rows = table.get("numRows") if table.get("type") in ("TABLE", "SNAPSHOT", "CLONE", None) and not sharded else None
            catalog.table((dataset, name), shown if not sharded and _bare(shown) else f"`{shown}`", rows=rows, about=about)
            for field in (table.get("schema") or {}).get("fields") or []:
                self._column(catalog, (dataset, name), field, "")
            limits = table.get("tableConstraints") or {}
            if limits.get("primaryKey"):
                catalog.key((dataset, name), limits["primaryKey"].get("columns") or [])
        for (dataset, name, _, _), reply in zip(wanted, details):
            for link in (reply.json().get("tableConstraints") or {}).get("foreignKeys") or []:
                to, pairs = link["referencedTable"], link.get("columnReferences") or []
                catalog.link(
                    (dataset, name),
                    [p["referencingColumn"] for p in pairs],
                    (to["datasetId"], to["tableId"]),
                    [p["referencedColumn"] for p in pairs],
                )
        for key, day in newest.items():
            catalog.get(key).newest = day
        return catalog.done()

    def _column(self, catalog: Catalog, key: Any, field: dict[str, Any], before: str) -> None:
        """Fields of a record are listed with their path. Those of a repeated record need UNNEST, which the type says."""
        kind = _KINDS.get(field["type"], field["type"])
        repeated = field.get("mode") == "REPEATED"
        inner = field.get("fields") or []
        shown = f"ARRAY<{kind}>" if repeated else kind
        if inner and repeated:
            shown = "ARRAY<STRUCT<" + ", ".join(f"{f['name']} {_KINDS.get(f['type'], f['type'])}" for f in inner[:40]) + ">>"
        catalog.column(key, before + field["name"], shown, nullable=field.get("mode") != "REQUIRED", about=field.get("description"))
        if inner and not repeated:
            for one in inner:
                self._column(catalog, key, one, f"{before}{field['name']}.")


_KINDS = {"INTEGER": "INT64", "FLOAT": "FLOAT64", "BOOLEAN": "BOOL", "RECORD": "STRUCT"}


def _bare(name: str) -> bool:
    """A project id may hold hyphens without quotes; other names may not."""
    first, *rest = name.split(".")
    return all(quote(p) == p for p in (rest if len(rest) == 2 else [first, *rest]))


def _said(exc: HttpError, seconds: float) -> SourceError:
    try:
        found = json.loads(exc.body)["error"]
    except (ValueError, KeyError, TypeError):
        return exc
    reasons = {e.get("reason") for e in found.get("errors") or [] if isinstance(e, dict)}
    if reasons & {"stopped", "timeout"} or "job timed out" in str(found.get("message", "")).lower():
        return too_slow(seconds)
    return SourceError(one_line(found["message"])) if exc.status == 400 and found.get("message") else exc


def _value(field: dict[str, Any], value: Any) -> Any:
    if value is None:
        return None
    if field.get("mode") == "REPEATED":
        single = {**field, "mode": "NULLABLE"}
        return [_value(single, one["v"]) for one in value]
    kind = field["type"]
    if kind in ("RECORD", "STRUCT"):
        return {f["name"]: _value(f, cell["v"]) for f, cell in zip(field.get("fields") or [], value["f"])}
    if kind in ("INTEGER", "INT64"):
        return int(value)
    if kind in ("NUMERIC", "BIGNUMERIC"):
        return Decimal(value)
    if kind in ("FLOAT", "FLOAT64"):
        return float(value)
    if kind in ("BOOLEAN", "BOOL"):
        return str(value).lower() == "true"
    if kind == "DATE":
        return dt.date.fromisoformat(value)
    if kind == "DATETIME":
        return dt.datetime.fromisoformat(value)
    if kind == "TIMESTAMP":
        return dt.datetime(1970, 1, 1, tzinfo=dt.UTC) + dt.timedelta(microseconds=int(value))
    if kind == "BYTES":
        return base64.b64decode(value)
    return value
