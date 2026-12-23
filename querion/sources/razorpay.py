"""Razorpay: payments, orders, refunds, settlements, invoices, subscriptions and disputes.

    - name: razorpay
      kind: razorpay
      key_id: ${RAZORPAY_KEY_ID}
      key_secret: ${RAZORPAY_KEY_SECRET}

Amounts come back in rupees, not in paise. Razorpay has no keys that can only read, so the
fixed list of GET addresses below is what keeps Querion to reading.
"""

from __future__ import annotations

import base64
import datetime as dt
from collections.abc import Mapping
from functools import partial
from typing import Any

from querion.guard.http import ReadOnlyHttp
from querion.sources._api import DAYS, ApiSource, Found, Read, Records, chosen, money, paged, side_by_side, slices
from querion.sources.base import SourceError

_TIMES = frozenset(
    "created_at settled_at current_start current_end charge_at start_at end_at ended_at date paid_at expire_by respond_by".split()
)
_AMOUNTS = frozenset("amount amount_refunded amount_paid amount_due fee fees tax debit credit".split())

LISTS: dict[str, tuple[str, str, bool]] = {
    "payments": (
        "id created_at amount currency status method amount_refunded refund_status captured fee tax international bank wallet vpa "
        "email contact order_id "
        "invoice_id description error_code error_reason error_description",
        "Payments that were tried, with their result. For revenue, count those with status captured or refunded and take off "
        "amount_refunded.",
        True,
    ),
    "orders": (
        "id created_at amount amount_paid amount_due currency status attempts receipt",
        "Orders that a payment was asked for.",
        True,
    ),
    "refunds": ("id created_at payment_id amount currency status speed_processed receipt", "Money that went back to customers.", True),
    "settlements": ("id created_at amount currency status fees tax utr", "Transfers from Razorpay to the bank account.", True),
    "disputes": ("id created_at payment_id amount currency status phase reason_code reason_description respond_by", "Chargebacks.", True),
    "subscriptions": (
        "id created_at status plan_id customer_id quantity current_start current_end start_at end_at ended_at charge_at total_count "
        "paid_count "
        "remaining_count",
        "Subscriptions. Join plan_id to plans for the price.",
        True,
    ),
    "plans": (
        "id created_at period interval name=item.name amount=item.amount currency=item.currency active=item.active",
        "Plans that subscriptions follow.",
        True,
    ),
    "invoices": (
        "id invoice_number date created_at status customer_id customer_name=customer_details.name "
        "customer_email=customer_details.email amount amount_paid "
        "amount_due currency paid_at expire_by payment_id order_id",
        "Invoices. This list can't be limited to days, so filter the rows.",
        False,
    ),
}


class Razorpay(ApiSource):
    kind = "razorpay"
    proof = "Tested against a stand-in built from Razorpay's documentation, not the real service"
    read_only_login = "Razorpay has no keys that can only read."

    def _reads(self) -> list[Read]:
        reads = [Read(name, about, partial(self._list, name), DAYS if days else {}) for name, (_, about, days) in LISTS.items()]
        reads.append(
            Read(
                "settled",
                "Every payment, refund and adjustment that was settled in one month, with fee and tax. Use it to check bank transfers.",
                self._settled,
                {"year": {"type": "integer", "minimum": 2014, "maximum": 2100}, "month": {"type": "integer", "minimum": 1, "maximum": 12}},
                ("year", "month"),
            )
        )
        return reads

    async def _open(self) -> None:
        key, secret = str(self.settings.get("key_id") or ""), str(self.settings.get("key_secret") or "")
        if not key.startswith("rzp_") or not secret:
            raise SourceError("Set 'key_id' (it starts with rzp_live_ or rzp_test_) and 'key_secret' of a Razorpay API key.")
        self.test = key.startswith("rzp_test_")
        login = base64.b64encode(f"{key}:{secret}".encode()).decode()
        self.http = ReadOnlyHttp(
            str(self.settings.get("endpoint") or "https://api.razorpay.com"),
            headers={"Authorization": f"Basic {login}"},
            secrets=self.secrets,
            allow=[*(f"/v1/{name}" for name in LISTS), "/v1/settlements/recon/combined"],
        )

    async def _close(self) -> None:
        await self.http.close()

    async def _pages(self, path: str, filters: Mapping[str, Any], most: int) -> Found:
        size = min(100, most)

        async def page(skip: Any) -> tuple[Records, Any]:
            found = (await self.http.get(path, {**filters, "count": size, "skip": skip or 0})).json()
            rows = found.get("items") or []
            full = len(rows) >= size and found.get("has_more") is not False
            return rows, (skip or 0) + len(rows) if full else None
        return await paged(page, most)

    async def _list(self, name: str, arguments: dict[str, Any], most: int) -> Found:
        start, end = self.between(arguments)

        def within(a: dt.datetime | None, b: dt.datetime | None) -> dict[str, Any]:
            return {"from": a and int(a.timestamp()), "to": b and int(b.timestamp()) - 1}
        now = dt.datetime.now(self.zone).replace(microsecond=0) + dt.timedelta(seconds=1)
        if start and most > 200 and min(end or now, now) - start >= dt.timedelta(days=2):
            records, more = await side_by_side(
                (self._pages(f"/v1/{name}", within(a, b), most) for a, b in slices(start, min(end or now, now), 6)), most
            )
        else:
            records, more = await self._pages(f"/v1/{name}", within(start, end), most)
        return [self._row(r, LISTS[name][0]) for r in records], more

    async def _settled(self, arguments: dict[str, Any], most: int) -> Found:
        columns = (
            "entity_id type created_at settled_at amount debit credit fee tax currency settled settlement_id settlement_utr "
            "payment_id order_id order_receipt "
            "method card_network"
        )
        records, more = await self._pages(
            "/v1/settlements/recon/combined", {"year": arguments["year"], "month": f"{arguments['month']:02d}"}, most
        )
        return [self._row(r, columns) for r in records], more

    def _row(self, record: Mapping[str, Any], columns: str) -> dict[str, Any]:
        row = chosen(record, columns)
        currency = row.get("currency") or "INR"
        for name, value in row.items():
            if name in _TIMES:
                row[name] = self.moment(value)
            elif name in _AMOUNTS:
                row[name] = money(value, currency)
        return row

    async def _facts(self) -> tuple[str, bool | None, str]:
        await self.http.get("/v1/payments", {"count": 1})
        return f"Razorpay{' test data' if self.test else ''}.", True, "every Razorpay key can also make orders, captures and refunds"
