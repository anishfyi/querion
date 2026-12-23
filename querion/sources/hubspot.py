"""HubSpot: contacts, companies, deals, tickets and other records of the CRM.

    - name: crm
      kind: hubspot
      token: ${HUBSPOT_TOKEN}       # a service key with only .read scopes
"""

from __future__ import annotations

import asyncio
import datetime as dt
import decimal
from functools import partial
from typing import Any

from querion.guard.http import HttpError, ReadOnlyHttp
from querion.sources._api import DAYS, ApiSource, Found, Read, Records, chosen, paged
from querion.sources.base import SourceError

VERSION = "2026-09"                 # HubSpot names its API versions by month and keeps each for 18 months
MORE = {"type": "array", "maxItems": 40, "items": {"type": "string", "pattern": r"[a-z0-9_]{1,100}"},
        "description": "Other properties to add, by their internal name. The read 'properties' lists them."}
OWNER = {"type": "string", "description": "The id of an owner, from the read 'owners'.", "pattern": r"\d{1,20}"}
WORDS = {"type": "string", "description": "Words to look for."}

# object: columns, column that says when it began, what it is, extra filters (argument -> property)
OBJECTS: dict[str, tuple[str, str, str, dict[str, str]]] = {
    "deals": (
        "dealname amount dealstage pipeline createdate closedate hs_is_closed_won hs_is_closed hubspot_owner_id dealtype "
        "hs_lastmodifieddate",
        "createdate",
        "Deals. The days limit createdate, or closedate with by=closedate. Join dealstage to the read 'stages' for its name.",
        {"owner": "hubspot_owner_id", "pipeline": "pipeline", "stage": "dealstage"},
    ),
    "contacts": (
        "firstname lastname email company createdate lifecyclestage hs_lead_status hubspot_owner_id country hs_analytics_source "
        "lastmodifieddate",
        "createdate",
        "Contacts. The days limit createdate.",
        {"owner": "hubspot_owner_id", "stage": "lifecyclestage"},
    ),
    "companies": (
        "name domain industry createdate lifecyclestage numberofemployees annualrevenue country hubspot_owner_id hs_lastmodifieddate",
        "createdate",
        "Companies. The days limit createdate.",
        {"owner": "hubspot_owner_id", "stage": "lifecyclestage"},
    ),
    "tickets": (
        "subject hs_pipeline hs_pipeline_stage hs_ticket_priority hs_ticket_category createdate closed_date hubspot_owner_id "
        "hs_lastmodifieddate",
        "createdate",
        "Support tickets. The days limit createdate.",
        {"owner": "hubspot_owner_id", "pipeline": "hs_pipeline", "stage": "hs_pipeline_stage"},
    ),
    "line_items": (
        "name quantity price amount hs_sku createdate",
        "createdate",
        "Products on deals and quotes. The days limit createdate.",
        {},
    ),
}
KINDS = [*OBJECTS, "products", "quotes", "invoices", "orders", "leads"]


class HubSpot(ApiSource):
    kind = "hubspot"
    proof = "Tested against a stand-in built from HubSpot's documentation, not the real service"
    read_only_login = "In HubSpot, open Development, Keys, Service keys, and make a key with only scopes that end in .read."

    def _reads(self) -> list[Read]:
        reads = []
        for name, (_, _, about, filters) in OBJECTS.items():
            arguments: dict[str, Any] = {**DAYS, "words": WORDS, "properties": MORE}
            if name == "deals":
                arguments["by"] = {
                    "type": "string",
                    "enum": ["createdate", "closedate"],
                    "description": "Which day 'from' and 'to' are about.",
                }
            for one in filters:
                arguments[one] = (
                    OWNER
                    if one == "owner"
                    else {"type": "string", "description": f"The internal id of a {one}.", "pattern": r"[\w-]{1,100}"}
                )
            reads.append(Read(name, about, partial(self._search, name), arguments))
        reads.append(Read("owners", "People in HubSpot that records belong to.", self._owners))
        reads.append(Read("stages", "Pipelines and their stages, with names and the chance to win.", self._stages,
                          {"object": {"type": "string", "enum": ["deals", "tickets"], "description": "deals when not set."}}))
        reads.append(Read("properties", "The properties that a kind of record has, also those your company made.", self._properties,
                          {"object": {"type": "string", "enum": KINDS}}, ("object",)))
        return reads

    async def _open(self) -> None:
        token = str(self.settings.get("token") or "")
        if not token:
            raise SourceError("Set 'token' to a HubSpot service key.")
        self.http = ReadOnlyHttp(
            str(self.settings.get("endpoint") or "https://api.hubapi.com"),
            headers={"Authorization": f"Bearer {token}"},
            secrets=self.secrets,
            tries=6,
            at_once=4,
            allow=[
                f"/crm/owners/{VERSION}",
                *(f"/crm/pipelines/{VERSION}/{o}" for o in ("deals", "tickets")),
                *(f"/crm/properties/{VERSION}/{o}" for o in KINDS),
            ],
            post=[*(f"/crm/objects/{VERSION}/{o}/search" for o in OBJECTS), "/oauth/v2/private-apps/get/access-token-info"],
        )
        self.token = token
        self._types: dict[str, dict[str, Any]] = {}

    async def _close(self) -> None:
        await self.http.close()

    async def _known(self, name: str) -> dict[str, Any]:
        """HubSpot gives every value as text, so the kind of each property is read once."""
        if name not in self._types:
            found = (await self.http.get(f"/crm/properties/{VERSION}/{name}")).json()["results"]
            self._types[name] = {p["name"]: p for p in found}
        return self._types[name]

    async def _search(self, name: str, arguments: dict[str, Any], most: int) -> Found:
        columns, when, _, filters = OBJECTS[name]
        known = await self._known(name)
        wanted = [c for c in columns.split() if c in known]
        for one in arguments.get("properties") or []:
            if one not in known:
                raise SourceError(f"HubSpot has no property '{one}' for {name}. The read 'properties' lists them.")
            wanted.append(one)
        when = arguments.get("by") or when
        start, end = self.between(arguments)
        limits = [{"propertyName": filters[k], "operator": "EQ", "value": v} for k, v in arguments.items() if k in filters]
        if start:
            limits.append({"propertyName": when, "operator": "GTE", "value": str(int(start.timestamp() * 1000))})
        if end:
            limits.append({"propertyName": when, "operator": "LT", "value": str(int(end.timestamp() * 1000))})
        body: dict[str, Any] = {"properties": list(dict.fromkeys(wanted)), "limit": min(200, most),
                                "sorts": [{"propertyName": "hs_object_id", "direction": "ASCENDING"}]}
        if arguments.get("words"):
            body["query"] = arguments["words"]

        async def page(last: Any) -> tuple[Records, Any]:
            """HubSpot's own paging ends after 10,000 rows, so each page begins behind the last id."""
            rules = [*limits, *([{"propertyName": "hs_object_id", "operator": "GT", "value": last}] if last else [])]
            found = (
                await self.http.post(
                    f"/crm/objects/{VERSION}/{name}/search", {**body, **({"filterGroups": [{"filters": rules}]} if rules else {})}
                )
            ).json()
            rows = found["results"]
            return rows, rows[-1]["id"] if rows and len(rows) < int(found.get("total") or 0) else None
        records, more = await paged(page, most)
        return [{"id": r["id"], **{c: _value(known[c], r["properties"].get(c)) for c in body["properties"]}} for r in records], more

    async def _owners(self, arguments: dict[str, Any], most: int) -> Found:
        async def page(after: Any) -> tuple[Records, Any]:
            found = (await self.http.get(f"/crm/owners/{VERSION}", {"limit": 100, "after": after})).json()
            return [chosen(o, "id first_name=firstName last_name=lastName email team=teams.0.name archived") for o in found["results"]], (
                ((found.get("paging") or {}).get("next") or {}).get("after"))
        return await paged(page, most)

    async def _stages(self, arguments: dict[str, Any], most: int) -> Found:
        found = (await self.http.get(f"/crm/pipelines/{VERSION}/{arguments.get('object') or 'deals'}")).json()["results"]
        return [
            {
                "pipeline": p["id"],
                "pipeline_name": p["label"],
                "stage": s["id"],
                "stage_name": s["label"],
                "position": s.get("displayOrder"),
                "chance": _number((s.get("metadata") or {}).get("probability")),
                "closed": (s.get("metadata") or {}).get("isClosed"),
            }
            for p in found
            for s in sorted(p["stages"], key=lambda s: s.get("displayOrder") or 0)
        ], False

    async def _properties(self, arguments: dict[str, Any], most: int) -> Found:
        known = await self._known(arguments["object"])
        return [
            {
                **chosen(p, "name label type description"),
                "choices": ", ".join(f"{o['value']}={o['label']}" for o in (p.get("options") or [])[:30]) or None,
            }
            for p in known.values()
            if not p.get("hidden")
        ], False

    async def _facts(self) -> tuple[str, bool | None, str]:
        names = list(OBJECTS)
        found = await asyncio.gather(*(self._known(n) for n in names), return_exceptions=True)
        good = [n for n, r in zip(names, found) if not isinstance(r, BaseException)]
        if not good:
            raise next(r for r in found if isinstance(r, BaseException))
        about = f"HubSpot, may read {', '.join(good).replace('_', ' ')}."
        try:
            info = (await self.http.post("/oauth/v2/private-apps/get/access-token-info", {"tokenKey": self.token})).json()
        except HttpError:                                                   # only tokens of private apps can be asked about
            return f"{about} HubSpot doesn't say what this key may change, so check that its scopes end in .read.", None, ""
        writes = [s for s in info.get("scopes") or [] if s.endswith(".write")]
        return f"{about} HubSpot account {info.get('hubId')}.", bool(writes), f"it has the scope {writes[0]}" + (
            f" and {len(writes) - 1} more" if len(writes) > 1 else "") if writes else ""


def _number(value: Any) -> decimal.Decimal | None:
    try:
        return decimal.Decimal(value) if value not in (None, "") else None
    except decimal.InvalidOperation:
        return None


def _value(about: dict[str, Any], value: Any) -> Any:
    if value in (None, ""):
        return None
    kind = about.get("type")
    if kind == "number":
        return _number(value)
    if kind == "bool":
        return value == "true"
    if kind in ("date", "datetime"):
        try:
            moment = dt.datetime.fromisoformat(str(value))
        except ValueError:
            return value
        return moment.date() if kind == "date" else moment
    return value
