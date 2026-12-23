"""Stripe: payments, fees, refunds, invoices, subscriptions and more.

    - name: stripe
      kind: stripe
      key: ${STRIPE_KEY}            # a restricted key (rk_...) with Read for what Querion may see

Amounts come back in whole money (19.99), not in cents.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import decimal
from collections.abc import Mapping
from functools import partial
from typing import Any

from querion.guard.http import HttpError, ReadOnlyHttp
from querion.sources._api import DAYS, ApiSource, Found, Read, Records, chosen, money, paged, side_by_side, slices
from querion.sources.base import SourceError

VERSION = "2026-12-16.endive"
CUSTOMER = {"type": "string", "description": "A customer id, such as cus_123.", "pattern": r"\w{3,80}"}
_TIMES = frozenset(
    "created available_on arrival_date current_period_start current_period_end canceled_at trial_end ended_at due_date paid_at".split()
)
_AMOUNTS = frozenset(
    "amount amount_captured amount_refunded fee net amount_due amount_paid amount_remaining subtotal total unit_amount balance".split()
)
_MONTHS = {"day": decimal.Decimal(365) / 12, "week": decimal.Decimal(52) / 12, "month": decimal.Decimal(1), "year": decimal.Decimal(1) / 12}

LISTS: dict[str, tuple[str, str, Mapping[str, Any]]] = {
    "charges": (
        "id created amount amount_refunded currency status paid refunded disputed customer email=billing_details.email description "
        "method=payment_method_details.type card_brand=payment_method_details.card.brand card_country=payment_method_details.card.country "
        "failure_code failure_message payment_intent balance_transaction",
        "Payments that were tried, with their result. For revenue, count those with status succeeded and take off amount_refunded.",
        {"customer": CUSTOMER},
    ),
    "balance_transactions": (
        "id created available_on type reporting_category amount fee net currency status source description",
        "Every movement of money in the Stripe balance, after fees. The best read for net revenue, fees and what was paid out.",
        {
            "type": {"type": "string", "description": "Such as charge, refund, payout, adjustment or stripe_fee.", "pattern": r"\w{2,60}"},
            "payout": {"type": "string", "description": "Only what one payout holds, such as po_123.", "pattern": r"\w{3,80}"},
        },
    ),
    "refunds": ("id created amount currency status reason charge payment_intent", "Money that went back to customers.", {}),
    "disputes": ("id created amount currency status reason charge payment_intent", "Chargebacks.", {}),
    "payouts": (
        "id created arrival_date amount currency status method type description failure_code",
        "Transfers from Stripe to the bank account.",
        {"status": {"type": "string", "enum": ["pending", "paid", "failed", "canceled"]}},
    ),
    "invoices": (
        "id number created due_date paid_at=status_transitions.paid_at status customer customer_name customer_email currency "
        "subtotal total amount_due amount_paid "
        "amount_remaining billing_reason collection_method attempt_count",
        "Invoices. Open ones with a due_date in the past are overdue.",
        {"customer": CUSTOMER, "status": {"type": "string", "enum": ["draft", "open", "paid", "uncollectible", "void"]}},
    ),
    "customers": (
        "id created name email country=address.country currency balance delinquent description",
        "Customers.",
        {"email": {"type": "string", "description": "The exact email address."}},
    ),
    "products": (
        "id created name active description",
        "Products. Join them to subscriptions and prices by id.",
        {"active": {"type": "boolean"}},
    ),
    "prices": (
        "id created product nickname active currency unit_amount type interval=recurring.interval interval_count=recurring.interval_count",
        "Prices of products.",
        {"active": {"type": "boolean"}, "product": {"type": "string", "pattern": r"\w{3,80}"}},
    ),
}


class Stripe(ApiSource):
    kind = "stripe"
    proof = "Tested against a stand-in built from Stripe's documentation, not the real service"
    read_only_login = "Make a restricted key at dashboard.stripe.com/apikeys with Read for what Querion may see, and None for the rest."

    def _reads(self) -> list[Read]:
        reads = [Read(name, about, partial(self._list, name), {**DAYS, **more}) for name, (_, about, more) in LISTS.items()]
        reads.append(
            Read(
                "subscriptions",
                "Subscriptions, one row for each price in them. monthly_amount is the list price for one month, before discounts, "
                "so its sum over "
                "active and past_due rows is the monthly recurring revenue at list price.",
                self._subscriptions,
                {
                    **DAYS,
                    "customer": CUSTOMER,
                    "status": {
                        "type": "string",
                        "description": "Without it, all are given.",
                        "enum": ["active", "past_due", "trialing", "canceled", "unpaid", "incomplete", "incomplete_expired", "paused"],
                    },
                },
            )
        )
        reads.append(Read("balance", "Money that is in the Stripe balance now.", self._balance))
        return reads

    async def _open(self) -> None:
        self.key = str(self.settings.get("key") or self.settings.get("token") or "")
        if not self.key.startswith(("rk_", "sk_")):
            raise SourceError("Set 'key' to a restricted Stripe key. It starts with rk_live_ or rk_test_.")
        headers = {"Authorization": f"Bearer {self.key}", "Stripe-Version": VERSION}
        if self.settings.get("account"):
            headers["Stripe-Account"] = str(self.settings["account"])
        self.http = ReadOnlyHttp(
            str(self.settings.get("endpoint") or "https://api.stripe.com"),
            headers=headers,
            secrets=self.secrets,
            at_once=10,
            allow=[*(f"/v1/{name}" for name in LISTS), "/v1/subscriptions", "/v1/balance"],
        )

    async def _close(self) -> None:
        await self.http.close()

    async def _pages(self, path: str, filters: Mapping[str, Any], most: int) -> Found:
        async def page(after: Any) -> tuple[Records, Any]:
            found = (await self.http.get(path, {**filters, "limit": min(100, most), "starting_after": after})).json()
            return found["data"], found["data"][-1]["id"] if found["has_more"] and found["data"] else None
        return await paged(page, most)

    async def _over(self, path: str, arguments: dict[str, Any], most: int) -> Found:
        """Stripe gives 100 rows a page, one after another. A long period is cut in parts that are read at the same time."""
        start, end = self.between(arguments)
        filters = {k: v for k, v in arguments.items() if k not in DAYS}
        def within(a: dt.datetime | None, b: dt.datetime | None) -> dict[str, Any]:
            return {**filters, "created[gte]": a and int(a.timestamp()), "created[lt]": b and int(b.timestamp())}
        now = dt.datetime.now(self.zone)
        if not start or most <= 200 or min(end or now, now) - start < dt.timedelta(days=2):
            return await self._pages(path, within(start, end), most)
        parts = [(a, b) for a, b in slices(start.replace(microsecond=0), min(end or now, now).replace(microsecond=0), 6)]
        if not end or end > now:
            parts[0] = (parts[0][0], end)
        return await side_by_side((self._pages(path, within(a, b), most) for a, b in parts), most)

    async def _list(self, name: str, arguments: dict[str, Any], most: int) -> Found:
        records, more = await self._over(f"/v1/{name}", arguments, most)
        return [self._row(r, LISTS[name][0]) for r in records], more

    def _row(self, record: Mapping[str, Any], columns: str) -> dict[str, Any]:
        row = chosen(record, columns)
        for name, value in row.items():
            if name in _TIMES:
                row[name] = self.moment(value)
            elif name in _AMOUNTS:
                row[name] = money(value, record.get("currency"))
        return row

    async def _subscriptions(self, arguments: dict[str, Any], most: int) -> Found:
        records, more = await self._over("/v1/subscriptions", {"status": "all", **arguments}, most)
        out = []
        for one in records:
            base = self._row(
                one,
                "id status customer currency created trial_end cancel_at_period_end canceled_at ended_at "
                "reason=cancellation_details.reason",
            )
            for item in one["items"]["data"]:
                price = item.get("price") or {}
                every = price.get("recurring") or {}
                amount, quantity = money(price.get("unit_amount"), price.get("currency")), item.get("quantity")
                monthly = None
                if (
                    amount is not None
                    and quantity is not None
                    and every.get("interval") in _MONTHS
                    and every.get("usage_type") != "metered"
                ):
                    monthly = round(amount * quantity * _MONTHS[every["interval"]] / (every.get("interval_count") or 1), 2)
                out.append(
                    {
                        **base,
                        "price": price.get("id"),
                        "product": price.get("product"),
                        "nickname": price.get("nickname"),
                        "unit_amount": amount,
                        "quantity": quantity,
                        "interval": every.get("interval"),
                        "interval_count": every.get("interval_count"),
                        "monthly_amount": monthly,
                        "current_period_end": self.moment(item.get("current_period_end")),
                    }
                )
        return out, more

    async def _balance(self, arguments: dict[str, Any], most: int) -> Found:
        found = (await self.http.get("/v1/balance")).json()
        return [{"state": state, "currency": one["currency"], "amount": money(one["amount"], one["currency"])}
                for state in ("available", "pending") for one in found.get(state) or []], False

    async def _facts(self) -> tuple[str, bool | None, str]:
        """Stripe has no way to ask what a key may do, so each list is asked for one row."""
        paths = [*LISTS, "subscriptions", "balance"]
        found = await asyncio.gather(
            *(self.http.get(f"/v1/{p}", {"limit": 1} if p != "balance" else None) for p in paths), return_exceptions=True
        )
        good = [p for p, r in zip(paths, found) if not isinstance(r, BaseException)]
        if not good:
            raise next(r for r in found if isinstance(r, BaseException))
        closed = [p for p, r in zip(paths, found) if isinstance(r, HttpError) and r.status in (401, 403)]
        about = f"Stripe{' test data' if '_test_' in self.key else ''}, may read {', '.join(good).replace('_', ' ')}."
        if closed:
            about += f" The key gives no access to {', '.join(closed).replace('_', ' ')}."
        if self.key.startswith("sk_"):
            return about, True, "it is a secret key with full or wide rights"
        return f"{about} It is a restricted key. Stripe doesn't say what it may write, so check that every right is Read or None.", None, ""
