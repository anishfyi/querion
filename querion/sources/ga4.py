"""Google Analytics 4: visits, sources, pages, events and purchases, as reports.

    - name: web
      kind: ga4
      property: "123456789"         # Admin, Property details
      credentials: google-key.json  # a service account that is a Viewer of the property

The token is limited to `analytics.readonly`, so it can't change anything.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from querion.guard.http import HttpError, ReadOnlyHttp
from querion.sources._api import DAYS, ApiSource, Found, Read
from querion.sources._errors import fault
from querion.sources._tokens import google, google_email
from querion.sources.base import SourceError

SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
MOST = 250_000
NAME = {"type": "string", "pattern": r"[A-Za-z]\w*(:\w+)?"}
METRICS = {
    "type": "array",
    "maxItems": 10,
    "items": NAME,
    "description": "Such as activeUsers, newUsers, sessions, screenPageViews, engagementRate, keyEvents, "
    "ecommercePurchases, purchaseRevenue, totalRevenue. The read 'fields' lists all.",
}
DIMENSIONS = {
    "type": "array",
    "maxItems": 9,
    "items": NAME,
    "description": "What to group by, such as date, yearMonth, sessionDefaultChannelGroup, sessionSource, "
    "sessionMedium, country, city, deviceCategory, landingPage, pagePath, eventName, itemName.",
}
WHERE = {
    "type": "object",
    "description": 'Only rows where a dimension has a value, such as {"country": "India"}, or one of several, such as {"country": '
                   '["India", "Nepal"]}.',
}
CONTAINS = {"type": "object", "description": "Only rows where a dimension contains a text, such as {\"pagePath\": \"/blog/\"}."}
ORDER = {
    "type": "string",
    "description": "A metric or dimension to sort by, with '-' in front for the largest first, such as -sessions.",
    "pattern": r"-?[A-Za-z]\w*(:\w+)?",
}


class GA4(ApiSource):
    kind = "ga4"
    proof = "Tested against a stand-in built from Google's documentation, not the real service"
    read_only_login = "Add the service account to the property as a Viewer."

    def _reads(self) -> list[Read]:
        return [
            Read(
                "report",
                "Website and app numbers for a period, the last 28 days when no days are given. Users can't be added up over days "
                "or groups, so ask for the "
                "total apart.",
                self._report,
                {"metrics": METRICS, "dimensions": DIMENSIONS, **DAYS, "where": WHERE, "contains": CONTAINS, "order_by": ORDER},
                ("metrics",),
            ),
            Read(
                "realtime",
                "What happened in the last 30 minutes.",
                self._realtime,
                {
                    "metrics": {**METRICS, "description": "activeUsers, screenPageViews, eventCount or keyEvents."},
                    "dimensions": {
                        **DIMENSIONS,
                        "description": "Such as country, city, deviceCategory, unifiedScreenName, eventName, minutesAgo.",
                    },
                },
            ),
            Read(
                "fields",
                "All metrics and dimensions of this property, also those your company made.",
                self._fields,
                {
                    "kind": {"type": "string", "enum": ["metric", "dimension"]},
                    "words": {"type": "string", "description": "Only those whose name or text holds this."},
                },
            ),
        ]

    async def _open(self) -> None:
        number = str(self.settings.get("property") or "").removeprefix("properties/")
        if not re.fullmatch(r"\d{4,20}", number):
            raise SourceError(
                "Set 'property' to the number of the Google Analytics property. It is in Admin, Property details, and doesn't start "
                "with G-."
            )
        self.token = google(self.settings, SCOPE)
        self.base = f"/v1beta/properties/{number}"
        self.http = ReadOnlyHttp(
            str(self.settings.get("endpoint") or "https://analyticsdata.googleapis.com"),
            headers=self.token.headers,
            secrets=self.secrets,
            allow=[f"{self.base}/metadata"],
            post=[f"{self.base}:runReport", f"{self.base}:runRealtimeReport"],
            largest=100_000_000,
        )

    async def _close(self) -> None:
        await self.http.close()

    async def _report(self, arguments: dict[str, Any], most: int) -> Found:
        today = dt.datetime.now(self.zone).date()
        last = arguments.get("to") or (today - dt.timedelta(days=1) if not arguments.get("from") else today)
        first = arguments.get("from") or last - dt.timedelta(days=27)
        self.between({"from": first, "to": last})
        body: dict[str, Any] = {"dateRanges": [{"startDate": str(first), "endDate": str(last)}], "keepEmptyRows": False}
        rules = []
        for name, value in (arguments.get("where") or {}).items():
            if isinstance(value, list):
                rules.append({"fieldName": _name(name), "inListFilter": {"values": [str(v) for v in value], "caseSensitive": False}})
            else:
                rules.append(
                    {"fieldName": _name(name), "stringFilter": {"matchType": "EXACT", "value": str(value), "caseSensitive": False}}
                )
        for name, value in (arguments.get("contains") or {}).items():
            rules.append({"fieldName": _name(name), "stringFilter": {"matchType": "CONTAINS", "value": str(value), "caseSensitive": False}})
        if rules:
            body["dimensionFilter"] = {"andGroup": {"expressions": [{"filter": r} for r in rules]}}
        order = arguments.get("order_by") or ("date" if "date" in arguments.get("dimensions", []) else "")
        if order:
            name = order.lstrip("-")
            body["orderBys"] = [
                {"metric": {"metricName": name}} if name in arguments["metrics"] else {"dimension": {"dimensionName": name}}
            ]
            body["orderBys"][0]["desc"] = order.startswith("-")
        return await self._run("runReport", arguments, body, most)

    async def _realtime(self, arguments: dict[str, Any], most: int) -> Found:
        return await self._run("runRealtimeReport", {"metrics": ["activeUsers"], **arguments}, {}, most)

    async def _run(self, method: str, arguments: dict[str, Any], body: dict[str, Any], most: int) -> Found:
        body |= {
            "metrics": [{"name": m} for m in arguments["metrics"]],
            "dimensions": [{"name": d} for d in arguments.get("dimensions") or []],
            "limit": str(min(most, MOST)),
        }
        found = (await self.http.post(f"{self.base}:{method}", body, timeout=60)).json()
        names = [h["name"] for h in found.get("dimensionHeaders") or []]
        metrics = found.get("metricHeaders") or []
        rows = [
            {
                **{n: _dimension(n, v.get("value")) for n, v in zip(names, r.get("dimensionValues") or [])},
                **{h["name"]: _metric(h.get("type", ""), v.get("value")) for h, v in zip(metrics, r.get("metricValues") or [])},
            }
            for r in found.get("rows") or []
        ]
        about = found.get("metadata") or {}
        notes = [text for there, text in (
            (about.get("samplingMetadatas"), "Google worked this out from a sample"),
            (about.get("subjectToThresholding"), "Google left out small groups to protect people's privacy"),
            (about.get("dataLossFromOtherRow"), "Google put rare values together in the row (other)")) if there]
        return rows, int(found.get("rowCount") or 0) > len(rows), ". ".join(notes)

    async def _fields(self, arguments: dict[str, Any], most: int) -> Found:
        found = (await self.http.get(f"{self.base}/metadata")).json()
        rows = [{"name": f["apiName"], "kind": kind, "label": f.get("uiName"), "group": f.get("category"), "about": f.get("description")}
                for kind in ("metric", "dimension") for f in found.get(f"{kind}s") or []]
        words = str(arguments.get("words") or "").lower()
        return [
            r for r in rows if arguments.get("kind") in (None, r["kind"]) and words in " ".join(str(v) for v in r.values()).lower()
        ], False

    async def _facts(self) -> tuple[str, bool | None, str]:
        try:
            rows, *_ = await self._report({"metrics": ["activeUsers"]}, 1)
        except HttpError as exc:
            who = google_email(self.settings)
            if exc.status == 403 and who:
                raise fault(
                    "Google doesn't let Querion read this property. Add the service account of this source to it as a Viewer, and turn on "
                    "the Google Analytics Data API in the Cloud project of that account.", f"The account is {who}."
                ) from None
            raise
        users = rows[0]["activeUsers"] if rows else 0
        about = f"Google Analytics property {self.base.rsplit('/', 1)[1]}, {users:,} active users in the last 28 days."
        if self.token.limited:
            return f"{about} The token is limited to reading.", False, ""
        return f"{about} This sign-in isn't limited to reading. Use the key of a service account.", None, ""


def _name(name: Any) -> str:
    if not re.fullmatch(NAME["pattern"], str(name)):
        raise SourceError(f"'{name}' isn't the name of a dimension. The read 'fields' lists them.")
    return str(name)


def _dimension(name: str, value: Any) -> Any:
    if value in (None, "", "(not set)"):
        return value or None
    if name == "date" or name.endswith("Date"):
        try:
            return dt.datetime.strptime(value, "%Y%m%d").date()
        except ValueError:
            return value
    return f"{value[:4]}-{value[4:]}" if name == "yearMonth" and len(value) == 6 else value


def _metric(kind: str, value: Any) -> Any:
    if value in (None, ""):
        return None
    return int(value) if kind == "TYPE_INTEGER" else float(value)
