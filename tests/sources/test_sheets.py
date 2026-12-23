"""Google Sheets, against stand-ins that answer as the Sheets API reference says."""

from __future__ import annotations

import asyncio
import datetime as dt
import io
import json

import openpyxl
import pytest
from api_standin import Asked, Standin
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from querion.sources import make
from querion.sources.base import SourceError

ID = "1AbcdefghijklmnopqrstuvwxyzABCDEFG"
PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
TARGETS = [["Targets 2026"], [], ["Month", "Region", "Target", "Reached", "Checked at"],
           [46023, "North", 1000, 0.5, 46023.5], [46054, "South", 1200.5, "#N/A", 46054.25]]
KINDS = ["DATE", "TEXT", "CURRENCY", "PERCENT", "DATE_TIME"]


class Google:
    def __init__(self) -> None:
        self.tabs = {"Q1 Targets": TARGETS, "It's": [["id"], [1]], "Empty": [], "Hidden": [["secret"], [1]]}
        self.status = 200

    def __call__(self, asked: Asked):
        if asked.path == "/token":
            return 200, {"access_token": "ya29.x", "expires_in": 3599}
        assert asked.headers["authorization"] == "Bearer ya29.x" and asked.method == "GET"
        if self.status != 200:
            return self.status, {
                "error": {"code": self.status, "message": "The caller does not have permission", "status": "PERMISSION_DENIED"}
            }
        from urllib.parse import parse_qs

        ranges = [
            r[1:].partition("'!")[0].removesuffix("'").replace("''", "'")
            for r in parse_qs(asked.target.partition("?")[2]).get("ranges", [])
        ]
        if asked.path == f"/v4/spreadsheets/{ID}/values:batchGet":
            return 200, {
                "spreadsheetId": ID,
                "valueRanges": [
                    {"range": r, "majorDimension": "ROWS", **({"values": self.tabs[r]} if self.tabs[r] else {})} for r in ranges
                ],
            }
        assert asked.path == f"/v4/spreadsheets/{ID}"
        if ranges:
            row = {"values": [{"effectiveFormat": {"numberFormat": {"type": k}}} for k in KINDS]}
            return 200, {
                "sheets": [
                    {"properties": {"title": r}, "data": [{"rowData": [row] * 5 if r == "Q1 Targets" else [{}, {}]}]} for r in ranges
                ]
            }
        return 200, {"properties": {"title": "Plan"}, "sheets": [
            {"properties": {"title": t, "sheetType": "GRID", **({"hidden": True} if t == "Hidden" else {})}} for t in self.tabs]}


def sheets(url: str, **more):
    account = {
        "type": "service_account",
        "private_key": PEM,
        "client_email": "querion@shop.iam.gserviceaccount.com",
        "token_uri": f"{url}/token",
    }
    return make(
        "plan",
        "sheets",
        {"sheet": f"https://docs.google.com/spreadsheets/d/{ID}/edit#gid=0", "endpoint": url, "credentials": json.dumps(account), **more},
    )


async def test_a_sheet_read_with_a_service_account():
    async with Standin(Google()) as server:
        source = sheets(server.url)
        other, targets = await source.tables()
        assert (targets.name, other.name) == ("q1_targets", "it_s") and targets.newest == "2026-02-01"
        table = await source.query("SELECT * FROM q1_targets ORDER BY 1", limit=10, timeout=5)
        assert table.columns == ["Month", "Region", "Target", "Reached", "Checked at"]
        assert table.rows == [
            [dt.date(2026, 1, 1), "North", 1000, 0.5, dt.datetime(2026, 1, 1, 12)],
            [dt.date(2026, 2, 1), "South", 1200.5, None, dt.datetime(2026, 2, 1, 6)],
        ]
        checked = await source.check()
        assert checked.ok and checked.can_write is False and "Plan, 2 tabs" in checked.detail
        assert len([a for a in server.asked if "values:batchGet" in a.path]) == 1                       # the copy answers until it is old
        for sql in ("DROP TABLE q1_targets", "SELECT * FROM read_csv('/etc/passwd')", "COPY q1_targets TO '/tmp/x.csv'"):
            with pytest.raises(SourceError):
                await source.query(sql, limit=10, timeout=5)
        await source.close()


async def test_a_sheet_is_read_again_when_the_copy_is_old():
    google = Google()
    async with Standin(google) as server:
        source = sheets(server.url, refresh_minutes=0.0001, tabs=["It's"])
        assert (await source.query("SELECT max(id) FROM it_s", limit=1, timeout=5)).rows == [[1]]
        google.tabs["It's"] = [["id"], [2]]
        await asyncio.sleep(0.02)
        assert (await source.query("SELECT max(id) FROM it_s", limit=1, timeout=5)).rows == [[2]]
        await source.close()


async def test_what_to_do_when_the_sheet_is_not_shared():
    google = Google()
    async with Standin(google) as server:
        checked = await sheets(server.url, tabs=["Costs"]).check()
        assert not checked.ok and "no tab 'Costs'" in checked.detail and "Q1 Targets" in checked.detail
        google.status = 403
        checked = await sheets(server.url).check()
        assert not checked.ok and "The account is querion@shop.iam.gserviceaccount.com" in checked.detail
    checked = await make("plan", "sheets", {"sheet": "the plan"}).check()
    assert not checked.ok and "link of the Google Sheet" in checked.detail


def book() -> bytes:
    made = openpyxl.Workbook()
    made.active.title = "Sheet1"
    for row in (["Day", "Total"], [dt.date(2026, 1, 2), 5], [dt.date(2026, 1, 3), 7]):
        made.active.append(row)
    out = io.BytesIO()
    made.save(out)
    return out.getvalue()


@pytest.mark.parametrize(("link", "path"), [
    (f"https://docs.google.com/spreadsheets/d/{ID}/edit?usp=sharing", f"/spreadsheets/d/{ID}/export?format=xlsx"),
    (f"https://docs.google.com/spreadsheets/d/e/2PACX-{ID}/pubhtml", f"/spreadsheets/d/e/2PACX-{ID}/pub?output=xlsx")])
async def test_a_shared_link_needs_no_credential(link, path):
    head = {"content-disposition": "attachment; filename=\"Sales.xlsx\"; filename*=UTF-8''Daily%20Sales.xlsx"}
    async with (
        Standin(lambda a: (200, book(), head)) as files,
        Standin(lambda a: (307, "", {"location": f"{files.url}/export/abc/*/{ID}?format=xlsx"})) as google,
    ):
        source = make("plan", "sheets", {"sheet": link, "endpoint": google.url})
        source.files_host = "127.0.0.1"
        assert (await source.query('SELECT sum("Total"), max("Day") FROM daily_sales', limit=5, timeout=5)).rows == [
            [12, dt.date(2026, 1, 3)]
        ]
        await source.close()
        assert google.asked[0].target == path and files.asked[0].target == f"/export/abc/*/{ID}?format=xlsx"


@pytest.mark.parametrize(
    "location", ["{evil}/x.xlsx", "https://accounts.google.com/ServiceLogin", "https://googleusercontent.com.evil.example/x"]
)
async def test_a_redirect_to_another_host_is_not_followed(location):
    async with (
        Standin(lambda a: (200, book())) as evil,
        Standin(lambda a: (302, "", {"location": location.replace("{evil}", evil.url)})) as google,
    ):
        checked = await make(
            "plan", "sheets", {"sheet": f"https://docs.google.com/spreadsheets/d/{ID}/edit", "endpoint": google.url}
        ).check()
        assert not checked.ok and "asks for a sign-in" in checked.detail and not evil.asked
