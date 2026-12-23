"""Stripe, Shopify, Razorpay, HubSpot and Google Analytics, against stand-ins that answer as their documentation says."""

from __future__ import annotations

import base64
import datetime as dt
import json
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from api_standin import Asked, Standin
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from querion.sources import make
from querion.sources._api import checked, money
from querion.sources.base import SourceError

INDIA = ZoneInfo("Asia/Kolkata")
PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


def at(day: int, hour: int = 12) -> int:
    return int(dt.datetime(2026, 11, day, hour, tzinfo=dt.UTC).timestamp())


# --- shared ------------------------------------------------------------------

def test_money_follows_the_currency():
    assert (
        money(1999, "usd") == Decimal("19.99")
        and money(500, "JPY") == 500
        and money(1234, "kwd") == Decimal("1.234")
        and money(None, "usd") is None
    )
    assert money(-400, "inr") == -4


def test_arguments_are_checked():
    schema = {
        "properties": {
            "from": {"type": "string", "format": "date"},
            "n": {"type": "integer", "minimum": 1, "maximum": 5},
            "s": {"type": "string", "enum": ["a", "b"]},
            "l": {"type": "array", "maxItems": 2, "items": {"type": "string", "pattern": r"\w+"}},
        },
        "required": ["n"],
    }
    assert checked({"from": "2026-12-01", "n": "3", "s": None, "l": "x"}, schema) == {"from": dt.date(2026, 12, 1), "n": 3, "l": ["x"]}
    for wrong, said in (
        ({}, "'n' is missing"),
        ({"n": 9}, "between 1 and 5"),
        ({"n": 1, "x": 2}, "no argument 'x'"),
        ({"n": 1, "s": "c"}, "one of: a, b"),
        ({"n": 1, "from": "yesterday"}, "should be a day"),
        ({"n": True}, "integer"),
        ({"n": 1, "l": ["a", "b", "c"]}, "at most 2"),
        ({"n": 1, "l": ["a b"]}, "doesn't look right"),
    ):
        with pytest.raises(SourceError, match=said):
            checked(wrong, schema)


# --- Stripe ------------------------------------------------------------------

class Stripe:
    def __init__(self, count: int = 0) -> None:
        self.charges = [
            {
                "id": f"ch_{i:04}",
                "object": "charge",
                "created": at(30) - i * 3600,
                "amount": 1099,
                "amount_refunded": 0,
                "currency": "usd",
                "status": "succeeded",
                "paid": True,
                "customer": "cus_1",
                "billing_details": {"email": "a@example.com"},
                "payment_method_details": {"type": "card", "card": {"brand": "visa", "country": "US"}},
            }
            for i in range(count)
        ]
        self.closed: set[str] = set()

    def __call__(self, asked: Asked):
        name = asked.path.removeprefix("/v1/")
        assert asked.method == "GET" and asked.headers["stripe-version"] == "2026-12-16.endive"
        if name in self.closed:
            return 403, {
                "error": {
                    "type": "invalid_request_error",
                    "message": f"The provided key '{asked.headers['authorization'][7:]}' does not have the required permissions",
                }
            }
        if name == "balance":
            return 200, {
                "object": "balance",
                "available": [{"amount": 120050, "currency": "usd"}],
                "pending": [{"amount": 700, "currency": "jpy"}],
            }
        if name == "subscriptions":
            assert asked.query["status"] == "all"
            price = {"id": "price_1", "currency": "usd", "product": "prod_1", "nickname": None, "unit_amount": 12000,
                     "recurring": {"interval": "year", "interval_count": 1, "usage_type": "licensed"}}
            meter = {**price, "id": "price_2", "recurring": {"interval": "month", "interval_count": 1, "usage_type": "metered"}}
            return 200, {
                "has_more": False,
                "data": [
                    {
                        "id": "sub_1",
                        "status": "active",
                        "customer": "cus_1",
                        "currency": "usd",
                        "created": at(1),
                        "canceled_at": None,
                        "items": {"data": [{"price": price, "quantity": 3, "current_period_end": at(30)}, {"price": meter}]},
                    }
                ],
            }
        rows = self.charges if name == "charges" else []
        rows = [r for r in rows if int(asked.query.get("created[gte]", 0)) <= r["created"] < int(asked.query.get("created[lt]", 1 << 40))]
        if after := asked.query.get("starting_after"):
            rows = rows[next(i for i, r in enumerate(rows) if r["id"] == after) + 1:]
        size = int(asked.query["limit"])
        return 200, {"object": "list", "url": asked.path, "data": rows[:size], "has_more": len(rows) > size}


def stripe(url: str, key: str = "rk_test_abc12345", **more):
    return make("pay", "stripe", {"key": key, "endpoint": url, "timezone": "Asia/Kolkata", **more})


async def test_stripe_rows_and_days_of_the_business():
    async with Standin(Stripe(3)) as server:
        source = stripe(server.url)
        table = await source.fetch("charges", {"from": "2026-11-30", "to": "2026-11-30"}, limit=100, timeout=10)
        row = dict(zip(table.columns, table.rows[0]))
        assert (
            row["amount"] == Decimal("10.99")
            and row["created"] == dt.datetime(2026, 11, 30, 17, 30, tzinfo=INDIA)
            and row["card_brand"] == "visa"
            and row["email"] == "a@example.com"
        )
        sent = server.asked[0].query
        assert (
            int(sent["created[gte]"]) == dt.datetime(2026, 11, 30, tzinfo=INDIA).timestamp()
            and int(sent["created[lt]"]) == dt.datetime(2026, 12, 1, tzinfo=INDIA).timestamp()
        )
        assert (await source.fetch("balance", {}, limit=10, timeout=10)).rows == [
            ["available", "usd", Decimal("1200.50")],
            ["pending", "jpy", Decimal("700")],
        ]
        rows = (await source.fetch("subscriptions", {}, limit=10, timeout=10)).records()
        assert rows[0]["monthly_amount"] == Decimal("30.00") and rows[1]["monthly_amount"] is None and rows[0]["quantity"] == 3
        await source.close()


async def test_stripe_reads_a_long_period_in_parts_without_gaps_or_doubles():
    answers = Stripe(650)
    async with Standin(answers) as server:
        source = stripe(server.url)
        table = await source.fetch("charges", {"from": "2026-10-15", "to": "2026-11-30"}, limit=5000, timeout=20)
        wanted = [c["id"] for c in answers.charges if c["created"] >= dt.datetime(2026, 10, 15, tzinfo=INDIA).timestamp()]
        assert [r[0] for r in table.rows] == wanted and len(wanted) == 650 and not table.truncated
        table = await source.fetch("charges", {"from": "2026-10-15", "to": "2026-11-30"}, limit=250, timeout=20)
        assert [r[0] for r in table.rows] == wanted[:250] and table.truncated
        await source.close()


async def test_stripe_check_says_what_the_key_may_do():
    answers = Stripe(1)
    answers.closed = {"disputes", "payouts"}
    async with Standin(answers) as server:
        found = await stripe(server.url).check()
        assert found.ok and found.can_write is None and "no access to disputes, payouts" in found.detail and "test data" in found.detail
        found = await stripe(server.url, "sk_live_abc12345").check()
        assert found.can_write is True and "restricted key" in found.detail and "sk_live_abc12345" not in found.detail
        with pytest.raises(SourceError) as said:
            await stripe(server.url).fetch("disputes", {}, limit=5, timeout=5)
        assert "refused the credential" in str(said.value) and "rk_test_abc12345" not in str(said.value)
    assert "rk_live_" in (await stripe("http://127.0.0.1:1", "pk_live_x").check()).detail


# --- Razorpay ------------------------------------------------------------------

class Razorpay:
    def __init__(self, count: int) -> None:
        self.payments = [
            {
                "id": f"pay_{i:04}",
                "entity": "payment",
                "amount": 100050,
                "currency": "INR",
                "status": "captured",
                "method": "upi",
                "fee": 2360,
                "tax": 360,
                "created_at": at(30) - i * 1800,
                "amount_refunded": 0,
                "captured": True,
            }
            for i in range(count)
        ]

    def __call__(self, asked: Asked):
        assert asked.method == "GET"
        if asked.headers["authorization"] != "Basic " + base64.b64encode(b"rzp_live_1:secret-1234").decode():
            return 401, {"error": {"code": "BAD_REQUEST_ERROR", "description": "Authentication failed"}}
        if asked.path == "/v1/settlements/recon/combined":
            assert (asked.query["year"], asked.query["month"]) == ("2026", "03")
            return 200, {
                "entity": "collection",
                "count": 1,
                "items": [
                    {
                        "entity_id": "pay_1",
                        "type": "payment",
                        "amount": 100000,
                        "credit": 97640,
                        "debit": 0,
                        "fee": 2360,
                        "tax": 360,
                        "currency": "INR",
                        "settled_at": at(2),
                        "created_at": at(1),
                        "settled": True,
                    }
                ],
            }
        rows = [r for r in self.payments if int(asked.query.get("from", 0)) <= r["created_at"] <= int(asked.query.get("to", 1 << 40))]
        skip, count = int(asked.query["skip"]) if "skip" in asked.query else 0, int(asked.query["count"])
        return 200, {"entity": "collection", "count": len(rows[skip:skip + count]), "items": rows[skip:skip + count]}


async def test_razorpay():
    answers = Razorpay(500)
    async with Standin(answers) as server:
        source = make(
            "pay", "razorpay", {"key_id": "rzp_live_1", "key_secret": "secret-1234", "endpoint": server.url, "timezone": "Asia/Kolkata"}
        )
        table = await source.fetch("payments", {"from": "2026-11-15", "to": "2026-11-30"}, limit=5000, timeout=20)
        assert [r[0] for r in table.rows] == [p["id"] for p in answers.payments] and not table.truncated
        row = table.records()[0]
        assert (
            row["amount"] == Decimal("1000.50")
            and row["fee"] == Decimal("23.60")
            and row["created_at"] == dt.datetime(2026, 11, 30, 17, 30, tzinfo=INDIA)
        )
        table = await source.fetch("payments", {}, limit=150, timeout=20)
        assert len(table.rows) == 150 and table.truncated
        settled = (await source.fetch("settled", {"year": 2026, "month": 3}, limit=10, timeout=5)).records()[0]
        assert settled["credit"] == Decimal("976.40")
        found = await source.check()
        assert found.ok and found.can_write is True and "no keys that can only read" in found.detail
        await source.close()
        found = await make("pay", "razorpay", {"key_id": "rzp_live_1", "key_secret": "wrong-1234", "endpoint": server.url}).check()
        assert not found.ok and "refused" in found.detail and "wrong-1234" not in found.detail


# --- HubSpot ------------------------------------------------------------------

class HubSpot:
    scopes = ["crm.objects.deals.read", "crm.objects.owners.read"]

    def __init__(self, count: int = 0) -> None:
        self.deals = [
            {
                "id": str(1000 + i),
                "properties": {
                    "dealname": f"Deal {i}",
                    "amount": "1500.50",
                    "createdate": "2026-11-05T10:00:00Z",
                    "hs_is_closed_won": "true",
                    "dealstage": "won",
                    "hubspot_owner_id": "7",
                    "closedate": "",
                    "region": "north",
                },
            }
            for i in range(count)
        ]
        self.bodies: list[dict] = []

    def __call__(self, asked: Asked):
        path = asked.path
        if asked.headers["authorization"] != "Bearer pat-na1-1234567":
            return 401, {"status": "error", "message": "Authentication credentials not found."}
        if path.startswith("/crm/properties/2026-09/"):
            kinds = {
                "dealname": "string",
                "amount": "number",
                "createdate": "datetime",
                "closedate": "datetime",
                "hs_is_closed_won": "bool",
                "dealstage": "enumeration",
                "hubspot_owner_id": "enumeration",
                "region": "enumeration",
                "pipeline": "enumeration",
            }
            return 200, {
                "results": [
                    {"name": k, "label": k.title(), "type": v, "options": [{"value": "north", "label": "North"}] if k == "region" else []}
                    for k, v in kinds.items()
                ]
            }
        if path == "/crm/objects/2026-09/deals/search":
            body = asked.json
            self.bodies.append(body)
            assert len(asked.body) <= 3000 and body["limit"] <= 200
            rows, after = self.deals, int(body.get("after") or 0)
            for rule in (body.get("filterGroups") or [{}])[0].get("filters", []):
                if rule["propertyName"] == "hs_object_id":
                    rows = [r for r in rows if int(r["id"]) > int(rule["value"])]
            if after + body["limit"] > 10_000:
                return 400, {"message": "The search endpoints are limited to 10,000 total results"}
            page = rows[after:after + body["limit"]]
            wanted = [{"id": r["id"], "properties": {k: v for k, v in r["properties"].items() if k in body["properties"]}} for r in page]
            more = {"paging": {"next": {"after": str(after + len(page))}}} if after + len(page) < min(len(rows), 10_000) else {}
            return 200, {"total": len(rows), "results": wanted, **more}
        if path == "/crm/pipelines/2026-09/deals":
            return 200, {"results": [{"id": "default", "label": "Sales", "stages": [
                {"id": "won", "label": "Won", "displayOrder": 2, "metadata": {"isClosed": "true", "probability": "1.0"}},
                {"id": "new", "label": "New", "displayOrder": 1, "metadata": {"isClosed": "false", "probability": "0.2"}}]}]}
        if path == "/crm/owners/2026-09":
            return 200, {
                "results": [{"id": "7", "firstName": "Asha", "lastName": "Rao", "email": "a@example.com", "teams": [{"name": "North"}]}]
            }
        assert path == "/oauth/v2/private-apps/get/access-token-info" and asked.json == {"tokenKey": "pat-na1-1234567"}
        return 200, {"hubId": 123, "scopes": self.scopes}


def hubspot(url: str, token: str = "pat-na1-1234567"):
    return make("crm", "hubspot", {"token": token, "endpoint": url})


async def test_hubspot():
    answers = HubSpot(3)
    async with Standin(answers) as server:
        source = hubspot(server.url)
        table = await source.fetch(
            "deals",
            {"from": "2026-11-01", "to": "2026-11-30", "by": "closedate", "owner": "7", "properties": ["region"]},
            limit=100,
            timeout=10,
        )
        row = table.records()[0]
        assert (
            row["amount"] == Decimal("1500.50")
            and row["hs_is_closed_won"] is True
            and row["createdate"] == dt.datetime(2026, 11, 5, 10, tzinfo=dt.UTC)
        )
        assert row["closedate"] is None and row["region"] == "north" and row["id"] == "1000"
        assert answers.bodies[0]["filterGroups"] == [
            {
                "filters": [
                    {"propertyName": "hubspot_owner_id", "operator": "EQ", "value": "7"},
                    {"propertyName": "closedate", "operator": "GTE", "value": "1793491200000"},
                    {"propertyName": "closedate", "operator": "LT", "value": "1796083200000"},
                ]
            }
        ]
        with pytest.raises(SourceError, match="no property 'regon'"):
            await source.fetch("deals", {"properties": ["regon"]}, limit=10, timeout=5)
        stages = await source.fetch("stages", {}, limit=10, timeout=5)
        assert [r[3] for r in stages.rows] == ["New", "Won"]
        assert (await source.fetch("owners", {}, limit=10, timeout=5)).rows == [["7", "Asha", "Rao", "a@example.com", "North", None]]
        assert any(
            r["name"] == "region" and r["choices"] == "north=North"
            for r in (await source.fetch("properties", {"object": "deals"}, limit=50, timeout=5)).records()
        )
        found = await source.check()
        assert found.ok and found.can_write is False
        answers.scopes = [*answers.scopes, "crm.objects.deals.write"]
        assert (await source.check()).can_write is True
        await source.close()
        found = await hubspot(server.url, "pat-na1-wrong99").check()
        assert not found.ok and "pat-na1-wrong99" not in found.detail


async def test_hubspot_goes_on_after_ten_thousand():
    async with Standin(HubSpot(10_450)) as server:
        source = hubspot(server.url)
        table = await source.fetch("deals", {}, limit=20_000, timeout=30)
        assert [r[0] for r in table.rows] == [str(1000 + i) for i in range(10_450)] and not table.truncated
        await source.close()


# --- Shopify ------------------------------------------------------------------

class Shopify:
    def __init__(self) -> None:
        self.scopes = ["read_orders", "read_products", "read_customers"]
        self.throttled, self.most, self.warnings, self.lines = 1, 100, [], 45

    def __call__(self, asked: Asked):
        if asked.path == "/admin/oauth/access_token":
            assert asked.body == b"grant_type=client_credentials&client_id=cid&client_secret=shhh-1234"
            return 200, {"access_token": "shpat_new", "scope": "read_orders", "expires_in": 86399}
        assert (
            asked.method == "POST"
            and asked.path == "/admin/api/2026-10/graphql.json"
            and asked.headers["x-shopify-access-token"] == "shpat_new"
        )
        question, values = asked.json["query"], asked.json["variables"]
        assert question.startswith("query") and "mutation" not in question
        if "accessScopes" in question:
            return 200, {
                "data": {
                    "shop": {
                        "name": "Asha Teas",
                        "myshopifyDomain": "asha.myshopify.com",
                        "currencyCode": "INR",
                        "ianaTimezone": "Asia/Kolkata",
                    },
                    "currentAppInstallation": {"accessScopes": [{"handle": s} for s in self.scopes]},
                }
            }
        if self.throttled:
            self.throttled -= 1
            return 200, {"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}], "extensions": {"cost": {
                "requestedQueryCost": 101, "throttleStatus": {"maximumAvailable": 1000.0, "currentlyAvailable": 100, "restoreRate": 50.0}}}}
        if values.get("first", 0) > self.most:
            return 200, {
                "errors": [
                    {
                        "message": "Query cost is 2003, which exceeds the single query max cost limit (1000).",
                        "extensions": {"code": "MAX_COST_EXCEEDED"},
                    }
                ]
            }
        search = (
            {"extensions": {"search": [{"path": ["orders"], "query": values.get("filter"), "warnings": self.warnings}]}}
            if self.warnings
            else {}
        )
        if "productVariants" in question:
            return 200, {
                "data": {
                    "productVariants": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "id": "gid://shopify/ProductVariant/5",
                                "title": "250 g",
                                "sku": "TEA",
                                "price": "199.00",
                                "compareAtPrice": None,
                                "inventoryQuantity": 4,
                                "createdAt": "2026-11-01T00:00:00Z",
                                "product": {
                                    "id": "gid://shopify/Product/2",
                                    "title": "Tea",
                                    "status": "ACTIVE",
                                    "vendor": "Asha",
                                    "productType": "Drink",
                                },
                            }
                        ],
                    }
                }
            }

        def money(amount: str):
            return {"shopMoney": {"amount": amount}}
        line = {
            "id": "gid://shopify/LineItem/1",
            "title": "Tea",
            "variantTitle": "250 g",
            "sku": "TEA",
            "vendor": "Asha",
            "quantity": 2,
            "currentQuantity": 1,
            "product": {"id": "gid://shopify/Product/2", "productType": "Drink"},
            "variant": None,
            "discountedTotalSet": money("398.0"),
            "originalTotalSet": money("400.0"),
        }
        if question.startswith("query ($id"):
            assert values["id"] == "gid://shopify/Order/1"
            return 200, {
                "data": {
                    "order": {"lineItems": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [line] * (self.lines - 20)}}
                }
            }
        start = int(values.get("after") or 0)
        nodes = [
            {
                "id": f"gid://shopify/Order/{i + 1}",
                "name": f"#{1001 + i}",
                "createdAt": "2026-11-05T20:00:00Z",
                "processedAt": "2026-11-05T20:00:00Z",
                "cancelledAt": None,
                "displayFinancialStatus": "PARTIALLY_REFUNDED",
                "displayFulfillmentStatus": "FULFILLED",
                "currencyCode": "INR",
                "test": False,
                "discountCodes": ["DIWALI"],
                "customer": {"id": "gid://shopify/Customer/9"},
                "shippingAddress": {"countryCodeV2": "IN", "province": "Goa", "city": "Panaji"},
                "currentTotalPriceSet": money("300.50"),
                "currentSubtotalPriceSet": money("250.0"),
                "totalDiscountsSet": money("10.0"),
                "totalRefundedSet": money("99.5"),
                "currentTotalTaxSet": money("50.5"),
                "totalShippingPriceSet": None,
                "lineItems": {"pageInfo": {"hasNextPage": i == 0, "endCursor": "20"}, "nodes": [line] * (20 if i == 0 else 1)},
            }
            for i in range(start, min(start + values["first"], 60))
        ]
        end = start + len(nodes)
        return 200, {"data": {"orders": {"pageInfo": {"hasNextPage": end < 60, "endCursor": str(end)}, "nodes": nodes}}, **search}


def shopify(url: str):
    return make("shop", "shopify", {"shop": "asha.myshopify.com", "client_id": "cid", "client_secret": "shhh-1234", "endpoint": url})


async def test_shopify_orders():
    answers = Shopify()
    answers.most = 30
    async with Standin(answers) as server:
        source = shopify(server.url)
        table = await source.fetch(
            "orders", {"from": "2026-11-01", "to": "2026-11-30", "status": "partially_refunded"}, limit=1000, timeout=20
        )
        assert len(table.rows) == 60 and not table.truncated and "60 days" not in table.query
        row = table.records()[0]
        assert (
            row["id"] == "1"
            and row["total"] == Decimal("300.50")
            and row["refunded"] == Decimal("99.5")
            and row["shipping"] is None
            and row["discount_codes"] == "DIWALI"
        )
        assert (
            row["created_at"] == dt.datetime(2026, 11, 6, 1, 30, tzinfo=INDIA)
            and row["financial_status"] == "partially_refunded"
            and row["country"] == "IN"
        )
        asked = [a.json["variables"] for a in server.asked if "orders(" in str(a.json if a.path.endswith("json") else "")]
        assert (
            asked[-1]["filter"]
            == "created_at:>='2026-10-31T18:30:00Z' created_at:<'2026-11-30T18:30:00Z' financial_status:partially_refunded"
        )
        table = await source.fetch("orders", {"from": "2026-01-01"}, limit=10, timeout=20)
        assert table.truncated and "only orders of the last 60 days" in table.query
        answers.warnings = [{"field": "created_at", "message": "Invalid search field for this query."}]
        with pytest.raises(SourceError, match="didn't understand the filter created_at"):
            await source.fetch("orders", {"from": "2026-11-01"}, limit=10, timeout=20)
        await source.close()


async def test_shopify_lines_products_and_check():
    answers = Shopify()
    async with Standin(answers) as server:
        source = shopify(server.url)
        table = await source.fetch("order_lines", {}, limit=1000, timeout=20)
        assert len(table.rows) == 45 + 59 and table.records()[0]["total"] == Decimal("398.0") and table.records()[0]["kept"] == 1
        product = (await source.fetch("products", {"status": "active"}, limit=10, timeout=20)).records()[0]
        assert (
            product["price"] == Decimal("199.00") and product["stock"] == 4 and product["status"] == "active" and product["product"] == "2"
        )
        found = await source.check()
        assert found.ok and found.can_write is False and "last 60 days" in found.detail
        await source.close()
        answers.scopes = ["read_all_orders", "write_orders"]
        found = await shopify(server.url).check()
        assert found.can_write is True and "write_orders" in found.detail and "lacks read_products, read_customers" in found.detail


# --- Google Analytics -----------------------------------------------------------

class Analytics:
    def __init__(self) -> None:
        self.metadata: dict = {}
        self.status = 200

    def __call__(self, asked: Asked):
        if asked.path == "/token":
            return 200, {"access_token": "ya29.x", "expires_in": 3599}
        assert asked.headers["authorization"] == "Bearer ya29.x"
        if self.status != 200:
            return self.status, {
                "error": {
                    "code": self.status,
                    "message": "User does not have sufficient permissions for this property.",
                    "status": "PERMISSION_DENIED",
                }
            }
        if asked.path == "/v1beta/properties/1234/metadata":
            return 200, {
                "dimensions": [{"apiName": "country", "uiName": "Country", "category": "Geography", "description": "The country."}],
                "metrics": [{"apiName": "sessions", "uiName": "Sessions", "category": "Session", "description": "The number of sessions."}],
            }
        assert asked.method == "POST" and asked.path in ("/v1beta/properties/1234:runReport", "/v1beta/properties/1234:runRealtimeReport")
        self.body = asked.json
        kinds = {
            "sessions": "TYPE_INTEGER",
            "activeUsers": "TYPE_INTEGER",
            "engagementRate": "TYPE_FLOAT",
            "purchaseRevenue": "TYPE_CURRENCY",
        }
        values = {
            "date": "20261105",
            "country": "India",
            "sessions": "12",
            "activeUsers": "12345",
            "engagementRate": "0.61",
            "purchaseRevenue": "1200.5",
        }
        return 200, {
            "dimensionHeaders": [{"name": d["name"]} for d in self.body["dimensions"]],
            "metricHeaders": [{"name": m["name"], "type": kinds[m["name"]]} for m in self.body["metrics"]],
            "rows": [
                {
                    "dimensionValues": [{"value": values[d["name"]]} for d in self.body["dimensions"]],
                    "metricValues": [{"value": values[m["name"]]} for m in self.body["metrics"]],
                }
            ],
            "rowCount": 1,
            "metadata": self.metadata,
            "kind": "analyticsData#runReport",
        }


def ga4(url: str):
    account = {
        "type": "service_account",
        "private_key": PEM,
        "client_email": "querion@shop.iam.gserviceaccount.com",
        "token_uri": f"{url}/token",
    }
    return make("web", "ga4", {"property": "properties/1234", "credentials": json.dumps(account), "endpoint": url})


async def test_google_analytics():
    answers = Analytics()
    async with Standin(answers) as server:
        source = ga4(server.url)
        answers.metadata = {"dataLossFromOtherRow": True}
        table = await source.fetch(
            "report",
            {
                "metrics": ["sessions", "engagementRate", "purchaseRevenue"],
                "dimensions": ["date", "country"],
                "from": "2026-11-01",
                "to": "2026-11-30",
                "where": {"country": ["India", "Nepal"]},
                "contains": {"pagePath": "/blog/"},
                "order_by": "-sessions",
            },
            limit=100,
            timeout=10,
        )
        assert table.rows == [[dt.date(2026, 11, 5), "India", 12, 0.61, 1200.5]] and "row (other)" in table.query
        assert answers.body == {
            "dateRanges": [{"startDate": "2026-11-01", "endDate": "2026-11-30"}],
            "keepEmptyRows": False,
            "limit": "101",
            "metrics": [{"name": "sessions"}, {"name": "engagementRate"}, {"name": "purchaseRevenue"}],
            "dimensions": [{"name": "date"}, {"name": "country"}],
            "dimensionFilter": {
                "andGroup": {
                    "expressions": [
                        {"filter": {"fieldName": "country", "inListFilter": {"values": ["India", "Nepal"], "caseSensitive": False}}},
                        {
                            "filter": {
                                "fieldName": "pagePath",
                                "stringFilter": {"matchType": "CONTAINS", "value": "/blog/", "caseSensitive": False},
                            }
                        },
                    ]
                }
            },
            "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}],
        }
        assert (await source.fetch("realtime", {}, limit=10, timeout=5)).rows == [[12345]]
        assert (await source.fetch("fields", {"words": "geography"}, limit=10, timeout=5)).rows == [
            ["country", "dimension", "Country", "Geography", "The country."]
        ]
        found = await source.check()
        assert found.ok and found.can_write is False and "12,345 active users" in found.detail
        with pytest.raises(SourceError, match="after"):
            await source.fetch("report", {"metrics": ["sessions"], "from": "2026-12-01", "to": "2026-11-01"}, limit=10, timeout=5)
        await source.close()
        answers.status = 403
        found = await ga4(server.url).check()
        assert not found.ok and "The account is querion@shop.iam.gserviceaccount.com" in found.detail
    assert "doesn't start with G-" in (await make("web", "ga4", {"property": "G-ABC123"}).check()).detail
