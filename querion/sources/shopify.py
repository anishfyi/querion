"""Shopify: orders, what was in them, products with stock, and customers.

    - name: shop
      kind: shopify
      shop: my-shop                 # the part before .myshopify.com
      client_id: ${SHOPIFY_CLIENT_ID}
      client_secret: ${SHOPIFY_CLIENT_SECRET}

An older custom app with a fixed token (shpat_...) uses `token` in place of the id and secret.
Shopify's API takes only GraphQL by POST. The three questions below are fixed text that begins
with `query`, and the values go beside them, so no request can hold a change.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import decimal
from collections.abc import Callable
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from querion.guard.http import ReadOnlyHttp
from querion.sources._api import DAYS, ApiSource, Found, Read, Records, chosen, paged
from querion.sources._errors import one_line
from querion.sources._tokens import Token, exchange
from querion.sources.base import SourceError

VERSION = "2026-10"                 # each version is supported for a year; the next one is 2027-01

SHOP = "query { shop { name myshopifyDomain currencyCode ianaTimezone } currentAppInstallation { accessScopes { handle } } }"
ORDERS = """query ($first: Int!, $after: String, $filter: String) {
  orders(first: $first, after: $after, query: $filter, sortKey: CREATED_AT, reverse: true) { pageInfo { hasNextPage endCursor } nodes {
    id name createdAt processedAt cancelledAt cancelReason displayFinancialStatus displayFulfillmentStatus
    currencyCode test sourceName discountCodes currentSubtotalLineItemsQuantity
    customer { id }
    shippingAddress { countryCodeV2 province city }
    currentTotalPriceSet { shopMoney { amount } }
    currentSubtotalPriceSet { shopMoney { amount } }
    totalDiscountsSet { shopMoney { amount } }
    totalRefundedSet { shopMoney { amount } }
    currentTotalTaxSet { shopMoney { amount } }
    totalShippingPriceSet { shopMoney { amount } }
  } }
}"""
_LINE = """id title variantTitle sku vendor quantity currentQuantity
      product { id productType }
      variant { id }
      discountedTotalSet { shopMoney { amount } }
      originalTotalSet { shopMoney { amount } }"""
LINES = """query ($first: Int!, $after: String, $filter: String) {
  orders(first: $first, after: $after, query: $filter, sortKey: CREATED_AT, reverse: true) { pageInfo { hasNextPage endCursor } nodes {
    id name createdAt cancelledAt displayFinancialStatus currencyCode
    lineItems(first: 20) { pageInfo { hasNextPage endCursor } nodes {
      LINE
    } }
  } }
}""".replace("LINE", _LINE)
REST = """query ($id: ID!, $after: String) {
  order(id: $id) { lineItems(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes {
      LINE
  } } }
}""".replace("LINE", _LINE)
PRODUCTS = """query ($first: Int!, $after: String, $filter: String) {
  productVariants(first: $first, after: $after, query: $filter) { pageInfo { hasNextPage endCursor } nodes {
    id title sku price compareAtPrice inventoryQuantity createdAt
    product { id title status vendor productType }
  } }
}"""
CUSTOMERS = """query ($first: Int!, $after: String, $filter: String) {
  customers(first: $first, after: $after, query: $filter, sortKey: CREATED_AT, reverse: true) { pageInfo { hasNextPage endCursor } nodes {
    id createdAt displayName numberOfOrders state
    amountSpent { amount currencyCode }
    defaultEmailAddress { emailAddress marketingState }
    defaultAddress { countryCodeV2 province city }
  } }
}"""

FINANCIAL = ["authorized", "pending", "paid", "partially_paid", "refunded", "partially_refunded", "voided", "expired"]


class Shopify(ApiSource):
    kind = "shopify"
    proof = "Tested against a stand-in, with every question checked against Shopify's published schema, not against a real shop"
    read_only_login = "Give the app only scopes that begin with read_, such as read_orders, read_products and read_customers."

    def _reads(self) -> list[Read]:
        status = {"type": "string", "enum": FINANCIAL, "description": "Whether it was paid."}
        return [
            Read(
                "orders",
                "Orders, newest first, in the currency of the shop. total is what the order is worth now, after refunds and removed "
                "items. Leave out rows with "
                "cancelled_at or test when you add up sales.",
                partial(self._orders, ORDERS, self._order),
                {**DAYS, "status": status},
            ),
            Read(
                "order_lines",
                "What was in the orders, one row for each product. total is after discounts, before refunds. kept is the quantity "
                "after refunds.",
                partial(self._orders, LINES, self._lines),
                {**DAYS, "status": status},
            ),
            Read(
                "products",
                "Products, one row for each variant, with price and stock.",
                self._products,
                {"status": {"type": "string", "enum": ["active", "draft", "archived"]}},
            ),
            Read(
                "customers",
                "Customers with the number of orders and what they spent in all. The days limit created_at.",
                self._customers,
                DAYS,
            ),
        ]

    async def _open(self) -> None:
        s = self.settings
        shop = str(s.get("shop") or "").removeprefix("https://").strip("/").removesuffix(".myshopify.com")
        if not shop or "." in shop or "/" in shop:
            raise SourceError("Set 'shop' to the name before .myshopify.com.")
        address = str(s.get("endpoint") or f"https://{shop}.myshopify.com")
        if s.get("token"):
            async def fetch() -> tuple[str, float]:
                return str(s["token"]), 1e9
        elif s.get("client_id") and s.get("client_secret"):
            async def fetch() -> tuple[str, float]:
                return await exchange(f"{address}/admin/oauth/access_token", {
                    "grant_type": "client_credentials", "client_id": str(s["client_id"]), "client_secret": str(s["client_secret"])})
        else:
            raise SourceError(
                "Set 'client_id' and 'client_secret' of an app that is installed in the shop, or 'token' of an older custom app."
            )
        self.path = f"/admin/api/{VERSION}/graphql.json"
        self.http = ReadOnlyHttp(
            address,
            headers=Token(fetch, name="X-Shopify-Access-Token", before="").headers,
            secrets=self.secrets,
            post=[self.path],
            at_once=4,
        )
        self.sizes: dict[str, int] = {}
        found = await self._ask(SHOP, {})
        self.shop = found["shop"]
        self.scopes = [a["handle"] for a in (found.get("currentAppInstallation") or {}).get("accessScopes") or []]
        if not s.get("timezone"):
            try:
                self.zone = ZoneInfo(self.shop["ianaTimezone"])
            except (ZoneInfoNotFoundError, ValueError):
                pass

    async def _close(self) -> None:
        await self.http.close()

    async def _ask(self, question: str, values: dict[str, Any]) -> dict[str, Any]:
        """Shopify answers 200 also for errors. When its points are used up, it says how fast they come back."""
        while True:
            found = (await self.http.post(self.path, {"query": question, "variables": values}, timeout=60)).json()
            errors = found.get("errors")
            if not errors:
                for search in (found.get("extensions") or {}).get("search") or []:
                    for warning in (
                        search.get("warnings") or []
                    ):  # Shopify leaves out a filter it doesn't know, and that would give wrong numbers
                        raise SourceError(f"Shopify didn't understand the filter {warning.get('field')}: {one_line(warning.get('message'))}")
                return found["data"]
            first = errors[0] if isinstance(errors, list) and isinstance(errors[0], dict) else {"message": str(errors)}
            code = (first.get("extensions") or {}).get("code")
            if code == "THROTTLED":
                cost = (found.get("extensions") or {}).get("cost") or {}
                state = cost.get("throttleStatus") or {}
                lacks = float(cost.get("requestedQueryCost") or 100) - float(state.get("currentlyAvailable") or 0)
                await asyncio.sleep(min(20.0, max(0.5, lacks / float(state.get("restoreRate") or 50))))
                continue
            if code == "ACCESS_DENIED":
                raise SourceError(f"Shopify doesn't let this app read that: {one_line(first.get('message'))}")
            raise TooMuch(str(first["message"])) if code == "MAX_COST_EXCEEDED" else SourceError(
                f"Shopify said: {one_line(first.get('message'))}")

    async def _pages(self, question: str, filters: list[str], most: int, turn: Callable[[dict[str, Any]], Any]) -> Found:
        async def page(after: Any) -> tuple[Records, Any]:
            while True:
                size = min(self.sizes.get(question, 100), most)
                try:
                    found = next(
                        iter((await self._ask(question, {"first": size, "after": after, "filter": " ".join(filters) or None})).values())
                    )
                    break
                except TooMuch:
                    if size <= 5:
                        raise
                    self.sizes[question] = size // 2
            rows: Records = []
            for node in found["nodes"]:
                made = turn(node)
                made = await made if asyncio.iscoroutine(made) else made
                rows += made if isinstance(made, list) else [made]
            return rows, found["pageInfo"]["endCursor"] if found["pageInfo"]["hasNextPage"] else None
        return await paged(page, most)

    def _within(self, arguments: dict[str, Any], field: str = "created_at") -> list[str]:
        start, end = self.between(arguments)
        return [f"{field}:{sign}'{at.astimezone(dt.UTC):%Y-%m-%dT%H:%M:%SZ}'" for sign, at in ((">=", start), ("<", end)) if at]

    async def _orders(self, question: str, turn: Any, arguments: dict[str, Any], most: int) -> Found:
        filters = self._within(arguments)
        if arguments.get("status"):
            filters.append(f"financial_status:{arguments['status']}")
        rows, more = await self._pages(question, filters, most, turn)
        start = arguments.get("from")
        if (
            self.scopes
            and "read_all_orders" not in self.scopes
            and (not start or start < dt.datetime.now(self.zone).date() - dt.timedelta(days=60))
        ):
            return rows, more, "Shopify gives this app only orders of the last 60 days, as it lacks the scope read_all_orders"
        return rows, more

    def _order(self, node: dict[str, Any]) -> dict[str, Any]:
        row = chosen(
            node,
            "id name created_at=createdAt processed_at=processedAt cancelled_at=cancelledAt cancel_reason=cancelReason "
            "financial_status=displayFinancialStatus fulfillment_status=displayFulfillmentStatus currency=currencyCode test "
            "source=sourceName "
            "items=currentSubtotalLineItemsQuantity customer=customer.id country=shippingAddress.countryCodeV2 "
            "province=shippingAddress.province "
            "city=shippingAddress.city",
        )
        for name, field in (("total", "currentTotalPriceSet"), ("subtotal", "currentSubtotalPriceSet"), ("discounts", "totalDiscountsSet"),
                            ("refunded", "totalRefundedSet"), ("tax", "currentTotalTaxSet"), ("shipping", "totalShippingPriceSet")):
            row[name] = _amount(node.get(field))
        row["discount_codes"] = ", ".join(node.get("discountCodes") or []) or None
        return self._tidy(row)

    async def _lines(self, node: dict[str, Any]) -> Records:
        lines, page = list(node["lineItems"]["nodes"]), node["lineItems"]["pageInfo"]
        while page["hasNextPage"]:
            more = (await self._ask(REST, {"id": node["id"], "after": page["endCursor"]}))["order"]["lineItems"]
            lines, page = lines + more["nodes"], more["pageInfo"]
        base = chosen(
            node,
            "order=id order_name=name created_at=createdAt cancelled_at=cancelledAt financial_status=displayFinancialStatus "
            "currency=currencyCode",
        )
        return [
            self._tidy(
                {
                    **base,
                    **chosen(
                        line,
                        "title variant_title=variantTitle sku vendor product_type=product.productType quantity kept=currentQuantity "
                        "product=product.id variant=variant.id",
                    ),
                    "total": _amount(line.get("discountedTotalSet")),
                    "total_before_discounts": _amount(line.get("originalTotalSet")),
                }
            )
            for line in lines
        ]

    async def _products(self, arguments: dict[str, Any], most: int) -> Found:
        def turn(node: dict[str, Any]) -> dict[str, Any]:
            row = chosen(
                node,
                "id product=product.id product_title=product.title variant_title=title sku status=product.status vendor=product.vendor "
                "product_type=product.productType stock=inventoryQuantity created_at=createdAt",
            )
            return self._tidy({**row, "price": _decimal(node.get("price")), "compare_at_price": _decimal(node.get("compareAtPrice"))})
        return await self._pages(PRODUCTS, [f"product_status:{arguments['status']}"] if arguments.get("status") else [], most, turn)

    async def _customers(self, arguments: dict[str, Any], most: int) -> Found:
        def turn(node: dict[str, Any]) -> dict[str, Any]:
            row = chosen(
                node,
                "id created_at=createdAt name=displayName email=defaultEmailAddress.emailAddress "
                "email_marketing=defaultEmailAddress.marketingState "
                "state country=defaultAddress.countryCodeV2 province=defaultAddress.province city=defaultAddress.city "
                "currency=amountSpent.currencyCode",
            )
            return self._tidy(
                {**row, "orders": int(node.get("numberOfOrders") or 0), "spent": _decimal((node.get("amountSpent") or {}).get("amount"))}
            )
        return await self._pages(CUSTOMERS, self._within(arguments, "customer_date"), most, turn)

    def _tidy(self, row: dict[str, Any]) -> dict[str, Any]:
        for name, value in row.items():
            if isinstance(value, str) and value.startswith("gid://"):
                row[name] = value.rsplit("/", 1)[1]
            elif isinstance(value, str) and name.endswith("_at"):
                row[name] = dt.datetime.fromisoformat(value).astimezone(self.zone)
            elif isinstance(value, str) and name in ("financial_status", "fulfillment_status", "status", "state"):
                row[name] = value.lower()
        return row

    async def _facts(self) -> tuple[str, bool | None, str]:
        about = f"The Shopify shop {self.shop['name']}, in {self.shop['currencyCode']}."
        if "read_all_orders" not in self.scopes:
            about += " It gives only orders of the last 60 days, unless the app also has the scope read_all_orders."
        missing = [
            s
            for s in ("read_orders", "read_products", "read_customers")
            if s not in self.scopes and s.replace("read_", "write_") not in self.scopes
        ]
        if missing:
            about += f" The app lacks {', '.join(missing)}."
        writes = [s for s in self.scopes if s.startswith("write_")]
        return (
            about,
            bool(writes),
            f"the app has the scope {writes[0]}" + (f" and {len(writes) - 1} more" if len(writes) > 1 else "") if writes else "",
        )


class TooMuch(SourceError):
    """One page costs more points than Shopify allows, so the page has to be smaller."""


def _decimal(value: Any) -> decimal.Decimal | None:
    return None if value is None else decimal.Decimal(str(value))


def _amount(bag: Any) -> decimal.Decimal | None:
    return _decimal(((bag or {}).get("shopMoney") or {}).get("amount"))
