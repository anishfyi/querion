import asyncio
import datetime as dt
import gzip
import time

import pytest
from api_standin import Standin

from querion.guard.http import HttpError, ReadOnlyHttp, Refused, clean_path

LISTED = ["/v1/charges", "/v1/charges/*", "/v1/reports/**"]


def ok(asked):
    return 200, {"ok": True}


@pytest.mark.parametrize(("raw", "clean"), [
    ("/v1/charges", "/v1/charges"),
    ("/v1/charges/", "/v1/charges/"),
    ("/v1//charges", "/v1/charges"),
    ("/v1/./charges", "/v1/charges"),
    ("/v1/x/../charges", "/v1/charges"),
    ("/v1/%63harges", "/v1/charges"),
    ("/v1/charges/../payouts/po_1/cancel", "/v1/payouts/po_1/cancel"),
    ("/v1/charges/%2e%2e/payouts", "/v1/payouts"),
    ("/v1/charges/%252e%252e/payouts", "/v1/payouts"),
    ("/v1/charges%2f..%2fpayouts", "/v1/payouts"),
    ("/v1/charges%252f..%252fpayouts", "/v1/payouts"),
    ("/v1/नमस्ते", "/v1/नमस्ते"),
])
def test_a_path_is_brought_to_its_simplest_form(raw, clean):
    assert clean_path(raw) == clean


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "v1/charges",
        "https://evil.example/v1/charges",
        "//evil.example/v1",
        "/%2fevil.example/v1",
        "/..",
        "/v1/../../x",
        "/%2e%2e",
        "/v1\\charges",
        "/v1/%5c..%5cpayouts",
        "/v1/charges\r\nX-Evil: 1",
        "/v1/charges%0d%0aX",
        "/v1/charges%00",
        "/v1/charges/..;/payouts",
        "/v1/charges/..%3b/payouts",
        "/v1/charges/%2e%2e%3bx/payouts",
        "/v1/charges/．．/payouts",
        "/v1/charges／x",
        "/v1/\u202epayouts",
        "/v1/charges%3fx",
        "/v1/charges%23x",
        "/v1/charges/%c0%ae%c0%ae/payouts",
        "/v1/%25252525252525252e",
        "/v1/ .. /x",
        "/v1/;x/y",
        "/" + "a" * 3000,
    ],
)
def test_a_path_that_hides_something_is_refused(raw):
    with pytest.raises(Refused):
        clean_path(raw)


ATTACKS = [
    "/v1/charges/../payouts/po_1/cancel",
    "/v1/charges/%2e%2e/payouts/po_1/cancel",
    "/v1/charges/%252e%252e/payouts/po_1/cancel",
    "/v1/charges/..%2fpayouts%2fpo_1%2fcancel",
    "/v1/charges/..;/payouts",
    "/v1/charges\\..\\payouts",
    "//evil.example/v1/charges",
    "/v1/charges/ch_1/refund",
    "/v1/payouts",
    "/V1/charges",
    "/v1/charges%0a",
    "/x/v1/charges",
    "/v1/chargesx",
    "/v1/charges?x=1#/v1/payouts",
]


@pytest.mark.parametrize("raw", ATTACKS)
async def test_nothing_is_sent_for_a_path_that_is_not_listed(raw):
    async with Standin(ok) as server:
        http = ReadOnlyHttp(server.url, allow=LISTED, headers={"Authorization": "Bearer sk_secret_1"})
        with pytest.raises(Refused):
            await http.get(raw)
        await http.close()
        assert server.asked == []


@pytest.mark.parametrize(("raw", "wire"), [
    ("/v1/charges", "/v1/charges"),
    ("/v1/x/../charges/ch%5F1", "/v1/charges/ch_1"),
    ("/v1/charges/a%20b", "/v1/charges/a%20b"),
    ("/v1/reports/2026/नमस्ते", "/v1/reports/2026/%E0%A4%A8%E0%A4%AE%E0%A4%B8%E0%A5%8D%E0%A4%A4%E0%A5%87"),
    ("/v1/charges?limit=2&created[gte]=5", "/v1/charges?limit=2&created%5Bgte%5D=5"),
    ("/v1/charges?next=/../payouts", "/v1/charges?next=%2F..%2Fpayouts"),
])
async def test_what_was_checked_is_what_is_sent(raw, wire):
    async with Standin(ok) as server:
        http = ReadOnlyHttp(server.url, allow=LISTED)
        await http.get(raw)
        await http.close()
        assert [a.target for a in server.asked] == [wire]


async def test_the_part_of_the_path_in_the_address_stays_in_front():
    async with Standin(ok) as server:
        http = ReadOnlyHttp(server.url + "/api/v2/", allow=["/orders"])
        await http.get("/orders", {"day": dt.date(2026, 12, 1), "open": True, "id": [1, 2], "none": None})
        with pytest.raises(Refused):
            await http.get("/../../admin")
        await http.close()
        assert [a.target for a in server.asked] == ["/api/v2/orders?day=2026-12-01&open=true&id=1&id=2"]


async def test_without_a_list_nothing_is_allowed():
    async with Standin(ok) as server:
        http = ReadOnlyHttp(server.url)
        with pytest.raises(Refused, match="Allowed: none"):
            await http.get("/")
        with pytest.raises(Refused):
            await http.post("/v1/charges", {})
        await http.close()
        assert server.asked == []


async def test_a_get_rule_does_not_allow_a_post():
    async with Standin(ok) as server:
        http = ReadOnlyHttp(server.url, allow=["/v1/charges"], post=["/v1/search"])
        with pytest.raises(Refused):
            await http.post("/v1/charges", {})
        with pytest.raises(Refused):
            await http.get("/v1/search")
        with pytest.raises(Refused):
            await http.get("/v1/charges", {"_method": "DELETE"})
        await http.post("/v1/search", {"a": 1})
        await http.close()
        assert [(a.method, a.json) for a in server.asked] == [("POST", {"a": 1})]


async def test_old_patterns_must_match_the_whole_path():
    async with Standin(ok) as server:
        http = ReadOnlyHttp(server.url, allow=["^/v1/charges"])
        await http.get("/v1/charges")
        with pytest.raises(Refused):
            await http.get("/v1/charges/../payouts/x/cancel")
        with pytest.raises(Refused):
            await http.get("/v1/charges/ch_1/refund")
        await http.close()
        assert len(server.asked) == 1


async def test_a_redirect_is_refused_and_the_credential_stays():
    async with Standin(ok) as other, Standin(lambda a: (302, "", {"location": f"{other.url}/v1/charges?token=abc"})) as server:
        http = ReadOnlyHttp(server.url, allow=LISTED, headers={"Authorization": "Bearer sk_secret_1"})
        with pytest.raises(HttpError, match="redirect") as error:
            await http.get("/v1/charges")
        await http.close()
        assert "abc" not in str(error.value)
        assert other.asked == []


async def test_the_next_page_must_be_on_the_same_host():
    async with Standin(ok) as other, Standin(ok) as server:
        http = ReadOnlyHttp(server.url + "/api", allow=LISTED, headers={"Authorization": "Bearer sk_secret_1"})
        await http.follow(f"{server.url}/api/v1/charges?page=2")
        await http.follow("/api/v1/charges?page=3")
        for address in (
            f"{other.url}/api/v1/charges",
            "//evil.example/v1/charges",
            f"{server.url}/api/v1/payouts",
            f"{server.url}@evil.example/v1/charges",
        ):
            with pytest.raises(Refused):
                await http.follow(address)
        await http.close()
        assert [a.target for a in server.asked] == ["/api/v1/charges?page=2", "/api/v1/charges?page=3"]
        assert other.asked == []


async def test_a_large_answer_is_cut_off_even_when_it_is_packed():
    packed = gzip.compress(b"0" * 5_000_000)
    async with Standin(lambda a: (200, packed, {"content-encoding": "gzip"})) as server:
        http = ReadOnlyHttp(server.url, allow=LISTED, largest=1_000_000)
        with pytest.raises(HttpError, match="larger than 1 MB"):
            await http.get("/v1/charges")
        await http.close()


async def test_it_waits_as_long_as_the_api_asks_and_tries_again():
    answers = [(429, {"error": "slow"}, {"retry-after": "0.2"}), (503, "busy", {"retry-after": "0"}), (200, {"ok": True})]
    async with Standin(lambda a: answers[len(server.asked) - 1]) as server:
        http = ReadOnlyHttp(server.url, allow=LISTED)
        start = time.monotonic()
        reply = await http.get("/v1/charges")
        await http.close()
        assert reply.json() == {"ok": True} and len(server.asked) == 3
        assert time.monotonic() - start >= 0.2


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 422])
async def test_other_errors_are_not_tried_again(status):
    async with Standin(lambda a: (status, {"error": {"message": "No such charge, key sk_secret_1"}})) as server:
        http = ReadOnlyHttp(server.url, allow=LISTED, headers={"Authorization": "Bearer sk_secret_1"})
        with pytest.raises(HttpError, match="No such charge") as error:
            await http.get("/v1/charges")
        await http.close()
        assert len(server.asked) == 1 and error.value.status == status
        assert "sk_secret_1" not in str(error.value)


async def test_a_wait_longer_than_the_time_left_is_not_begun():
    async with Standin(lambda a: (429, "", {"retry-after": "60"})) as server:
        http = ReadOnlyHttp(server.url, allow=LISTED)
        start = time.monotonic()
        with pytest.raises(HttpError, match="60 seconds"):
            await http.get("/v1/charges", timeout=5)
        await http.close()
        assert time.monotonic() - start < 1 and len(server.asked) == 1


async def test_the_time_limit_covers_the_whole_read():
    async def slow(asked):
        await asyncio.sleep(5)
        return 200, {}
    async with Standin(slow) as server:
        http = ReadOnlyHttp(server.url, allow=LISTED)
        with pytest.raises(HttpError, match="within 0.2 seconds"):
            await http.get("/v1/charges", timeout=0.2)
        await http.close()


async def test_cookies_do_not_carry_over():
    async with Standin(lambda a: (200, {}, {"set-cookie": "session=1"})) as server:
        http = ReadOnlyHttp(server.url, allow=LISTED)
        await http.get("/v1/charges")
        await http.get("/v1/charges")
        await http.close()
        assert all("cookie" not in a.headers for a in server.asked)


@pytest.mark.parametrize(
    "address", ["https://user:pass@api.example.com", "ftp://api.example.com", "https://", "https://api.example.com?key=1"]
)
def test_a_wrong_address_is_refused(address):
    with pytest.raises(Exception, match="address"):
        ReadOnlyHttp(address)


def test_a_credential_needs_encryption_outside_the_own_network():
    with pytest.raises(Exception, match="https"):
        ReadOnlyHttp("http://api.example.com", headers={"Authorization": "Bearer x"})
    ReadOnlyHttp("http://192.168.1.4:8080", headers={"Authorization": "Bearer x"})
    ReadOnlyHttp("http://metabase:3000", headers={"Authorization": "Bearer x"})
