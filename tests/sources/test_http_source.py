"""Any web API from the settings, against a small local server."""

from __future__ import annotations

import datetime as dt

import pytest
from api_standin import Asked, Standin

from querion.sources import make
from querion.sources.base import SourceError

ORDERS = [{"id": i, "customer": {"name": "Asha", "city": None}, "created": "2026-12-01T10:00:00Z", "tags": ["a"]} for i in range(5)]


def api(url: str, **more):
    return make(
        "shop",
        "http",
        {"base_url": url, "headers": {"Authorization": "Bearer key-12345678"}, "allow": ["/v1/orders", "/v1/orders/*"], **more},
    )


async def test_rows_from_an_answer():
    async with Standin(lambda a: (200, {"object": "list", "data": ORDERS} if a.path == "/v1/orders" else ORDERS[0])) as server:
        source = api(server.url)
        table = await source.fetch("get", {"path": "/v1/orders", "params": {"status": "paid", "limit": 5}}, limit=3, timeout=5)
        assert table.columns == ["id", "customer_name", "customer_city", "created", "tags"] and len(table.rows) == 3 and table.truncated
        assert table.rows[0] == [0, "Asha", None, dt.datetime(2026, 12, 1, 10, tzinfo=dt.UTC), '["a"]']
        assert (
            server.asked[0].target == "/v1/orders?status=paid&limit=5" and server.asked[0].headers["authorization"] == "Bearer key-12345678"
        )
        assert len((await source.fetch("get", {"path": "/v1/orders/7"}, limit=3, timeout=5)).rows) == 1
        await source.close()


@pytest.mark.parametrize(
    "path",
    [
        "/v1/refunds",
        "/v1/orders/1/cancel",
        "/v1/orders/../admin",
        "/v1/orders/%2e%2e/admin",
        "/v1/orders/..%2fadmin",
        "//evil.example/v1/orders",
        "https://evil.example/v1/orders",
        "/v1/orders/1%2fcancel",
        "/v1/orders/1?x=1",
        "/v1/orders\\..\\admin",
        "/V1/orders",
        "v1/orders",
        "",
    ],
)
async def test_other_paths_are_refused_before_anything_is_sent(path):
    async with Standin(lambda a: (200, [])) as server:
        source = api(server.url)
        with pytest.raises(SourceError):
            await source.fetch("get", {"path": path}, limit=3, timeout=5)
        assert not server.asked
        await source.close()


async def test_nothing_is_allowed_without_a_list():
    old = make("shop", "http", {"base_url": "https://api.example.com", "auth_header": "Authorization: Bearer key-12345678"})
    with pytest.raises(SourceError, match="Querion 0.1 allowed every path") as said:
        await old.fetch("get", {"path": "/v1/orders"}, limit=3, timeout=5)
    assert "allow:\n    - /v1/orders" in str(said.value)
    checked = await old.check()
    assert not checked.ok and "allow:" in checked.detail


async def test_settings_of_the_first_version_still_work():
    async with Standin(lambda a: (200, ORDERS)) as server:
        source = make(
            "shop",
            "http",
            {"base_url": f"{server.url}/api", "auth_header": "X-Api-Key: key-12345678", "safe_get": ["^/v1/orders(/[0-9]+)?$"]},
        )
        await source.fetch("get", {"path": "/v1/orders/12"}, limit=3, timeout=5)
        assert server.asked[0].target == "/api/v1/orders/12" and server.asked[0].headers["x-api-key"] == "key-12345678"
        with pytest.raises(SourceError, match="isn't on the list"):
            await source.fetch("get", {"path": "/v1/orders/12/cancel"}, limit=3, timeout=5)
        await source.close()


def by_link(a: Asked, url: str):
    page = int(a.query.get("page", 1))
    return 200, ORDERS[page * 2 - 2:page * 2], {"link": f'<{url}/v1/orders?page={page + 1}>; rel="next"'} if page < 3 else {}


def by_url(a: Asked, url: str):
    page = int(a.query.get("page", 1))
    return 200, {"items": ORDERS[page * 2 - 2:page * 2], "next": f"/v1/orders?page={page + 1}" if page < 3 else None}


def by_cursor(a: Asked, url: str):
    at = int(a.query.get("cursor", 0))
    return 200, {"results": ORDERS[at:at + 2], "meta": {"next_cursor": str(at + 2) if at + 2 < 5 else None}}


def by_page(a: Asked, url: str):
    page = int(a.query.get("page", 1))
    return 200, {"records": ORDERS[page * 2 - 2:page * 2]}


def by_offset(a: Asked, url: str):
    at = int(a.query.get("skip", 0))
    return 200, ORDERS[at:at + 2]


@pytest.mark.parametrize(
    ("answer", "paging"),
    [
        (by_link, None),
        (by_url, None),
        (by_cursor, {"param": "cursor", "next": "meta.next_cursor"}),
        (by_page, {"param": "page"}),
        (by_offset, {"param": "skip", "step": 2}),
    ],
)
async def test_all_pages_are_read(answer, paging):
    async with Standin(lambda a: answer(a, server.url)) as server:
        source = api(server.url, paging=paging)
        table = await source.fetch("get", {"path": "/v1/orders", "params": {"status": "paid"}}, limit=100, timeout=5)
        assert [r[0] for r in table.rows] == [0, 1, 2, 3, 4] and not table.truncated
        table = await source.fetch("get", {"path": "/v1/orders"}, limit=3, timeout=5)
        assert len(table.rows) == 3 and table.truncated
        await source.close()


async def test_a_next_page_somewhere_else_is_not_read():
    async with Standin(lambda a: (200, [])) as evil:
        for following in (f"{evil.url}/v1/orders?page=2", "/v1/admin?page=2"):
            async with Standin(lambda a, following=following: (200, {"data": ORDERS, "next": following})) as server:
                source = api(server.url)
                table = await source.fetch("get", {"path": "/v1/orders"}, limit=100, timeout=5)
                assert len(table.rows) == 5 and table.truncated and "the next page wasn't read" in table.query and len(server.asked) == 1
                await source.close()
        assert not evil.asked


async def test_more_rows_that_can_not_be_reached_are_reported():
    async with Standin(lambda a: (200, {"data": ORDERS, "has_more": True})) as server:
        source = api(server.url)
        assert (await source.fetch("get", {"path": "/v1/orders"}, limit=100, timeout=5)).truncated
        await source.close()


async def test_fixed_parameters_and_csv():
    async with Standin(
        lambda a: (200, "id,code,total,name\n1,007,2.50,Asha\n2,,3,\n", {"content-type": "text/csv; charset=utf-8"})
    ) as server:
        source = make(
            "shop",
            "http",
            {
                "base_url": server.url,
                "params": {"key": "s3cret-key"},
                "allow": [{"path": "/export", "about": "All orders"}],
                "docs": "Orders are in rupees.",
            },
        )
        table = await source.fetch("get", {"path": "/export"}, limit=10, timeout=5)
        assert table.rows == [[1, "007", 2.5, "Asha"], [2, None, 3, None]]
        assert server.asked[0].query == {"key": "s3cret-key"}
        with pytest.raises(SourceError, match="set by the settings"):
            await source.fetch("get", {"path": "/export", "params": {"key": "other"}}, limit=10, timeout=5)
        about = source.actions()[0].about
        assert "/export (All orders)" in about and "Orders are in rupees." in about and "s3cret-key" not in about
        await source.close()


async def test_check_and_a_key_that_is_refused(tmp_path):
    (tmp_path / "shop.md").write_text("The orders of the shop.")
    async with Standin(
        lambda a: (200, []) if a.headers.get("authorization") == "Bearer key-12345678" else (401, {"error": "bad key wrong-key-1"})
    ) as server:
        source = api(server.url, docs="shop.md", base_dir=str(tmp_path))
        checked = await source.check()
        assert (
            checked.ok
            and checked.can_write is None
            and "/v1/orders answered" in checked.detail
            and "The orders of the shop." in source.actions()[0].about
        )
        checked = await api(server.url, headers={"Authorization": "Bearer wrong-key-1"}).check()
        assert not checked.ok and "refused the credential" in checked.detail and "wrong-key-1" not in checked.detail
        await source.close()
