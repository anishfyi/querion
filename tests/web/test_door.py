"""Who gets in: links, passwords, invitations, keys, and requests that another site forged."""

from __future__ import annotations

import asyncio
import re
import stat
import time

import pytest
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Mount, Route

from querion.server import LockError, create
from querion.web import lock
from querion.web.gate import OPEN

from .conftest import PASSWORD, signed
from .stand import Stand, config


async def test_the_link_from_the_terminal_opens_the_page_once(here):
    link = lock.make_link(here.app.config, port=here.port)
    first, second = here.stranger(), here.stranger()
    assert (await first.get("/api/me")).status_code == 401
    got = await first.get(link)
    assert got.status_code == 303 and got.headers["location"] == "/"
    cookie = got.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie
    assert (await first.get("/api/me")).json()["manage"] is True
    assert (await second.get(link)).status_code == 403
    assert (await second.get("/api/me")).status_code == 401


async def test_a_link_that_is_old_or_changed_opens_nothing(here):
    secret = lock.read_secret(here.app.config.home)
    old = lock.seal(secret, "open", f"{int(time.time()) - 1}.abc")
    other_use = lock.seal(secret, "join", f"{int(time.time()) + 60}.abc")
    changed = lock.make_link(here.app.config).partition("key=")[2][:-2] + "xx"
    for key in (old, other_use, changed, "", "."):
        visitor = here.stranger()
        assert (await visitor.get("/open", params={"key": key})).status_code == 403
        assert (await visitor.get("/api/me")).status_code == 401


async def test_every_address_is_closed_unless_it_is_listed_as_open(there):
    """Walks over all routes, so that a new one can't be left open by mistake."""
    stranger, seen = there.stranger(), 0
    for route in there.web.routes:
        if isinstance(route, Mount) or route.path in OPEN:
            continue
        path = re.sub(r"\{tile:int\}", "0", route.path)
        path = re.sub(r"\{\w+\}", "x", path)
        for method in sorted(route.methods - {"HEAD"}):
            got = await stranger.request(method, path)
            assert got.status_code in (401, 303), (method, path, got.status_code)
            if got.status_code == 303:
                assert got.headers["location"].startswith("/login")
            seen += 1
    assert seen > 35


async def test_what_is_open_says_nothing_about_the_company(there):
    stranger = there.stranger()
    health = await stranger.get("/healthz")
    assert (health.status_code, health.text) == (200, "ok")
    assert "server" not in health.headers
    for path in ("/assets/js/main.js", "/assets/../../config.py", "/assets/%2e%2e/%2e%2e/server.py"):
        assert "Example Textiles" not in (await stranger.get(path)).text
    assert (await stranger.get("/assets/%2e%2e/%2e%2e/server.py")).status_code == 404


async def test_signing_in_and_out(there):
    visitor = there.stranger()
    assert (await visitor.get("/metrics")).headers["location"] == "/login?next=%2Fmetrics"
    assert "Sign in" in (await visitor.get("/login")).text
    wrong = await visitor.post("/login", data={"name": "owner", "password": "wrong"})
    assert wrong.status_code == 401 and "set-cookie" not in wrong.headers
    right = await visitor.post("/login?next=/metrics", data={"name": "", "password": PASSWORD})
    assert right.status_code == 303 and right.headers["location"] == "/metrics"
    await signed(visitor)
    kept = dict(visitor.cookies)
    assert (await visitor.post("/logout")).status_code == 200
    visitor.cookies.clear()
    visitor.cookies.update(kept)                    # a copied cookie is worth nothing after signing out
    assert (await visitor.get("/api/me")).status_code == 401


@pytest.mark.parametrize("next", ["https://evil.example", "//evil.example", "/\\evil.example", "javascript:alert(1)", "/a\r\nx: y"])
async def test_signing_in_never_leads_to_another_site(there, next):
    got = await there.stranger().post("/login", params={"next": next}, data={"password": PASSWORD})
    assert got.status_code == 303 and got.headers["location"] == "/"


async def test_guessing_is_slowed_down_and_an_unknown_name_looks_the_same(there):
    visitor = there.stranger()
    said = set()
    for i in range(5):
        got = await visitor.post("/login", data={"name": "owner" if i % 2 else "nobody", "password": f"guess {i}"})
        assert got.status_code == 401
        said.add(re.search(r'role="alert">(.*?)<', got.text).group(1))
    assert len(said) == 1
    got = await visitor.post("/login", data={"password": PASSWORD})         # even the right one has to wait now
    assert got.status_code == 429 and 0 < int(got.headers["retry-after"]) <= 31


async def test_many_guesses_at_the_same_moment_are_no_way_around(there):
    async def guess(i):
        return (await there.stranger().post("/login", data={"name": "owner", "password": f"wrong guess number {i}"})).status_code
    got = await asyncio.gather(*(guess(i) for i in range(60)))
    assert got.count(401) == 5 and got.count(429) == 55


async def test_only_two_passwords_are_worked_on_at_once_and_few_may_wait(monkeypatch):
    at_work, most = 0, 0

    def slow(password, stored):
        nonlocal at_work, most
        at_work += 1
        most = max(most, at_work)
        time.sleep(0.005)
        at_work -= 1
        return False
    monkeypatch.setattr(lock, "check_password", slow)
    hashing = lock.Hashing()
    got = await asyncio.gather(*(hashing.check("x", "y") for _ in range(200)), return_exceptions=True)
    assert most <= 2 and got.count(False) == 32 and sum(isinstance(g, lock.Busy) for g in got) == 168
    assert await hashing.check("x", "y") is False


async def test_a_password_can_not_be_guessed_from_inside_either(there):
    """A session that was left open on a shared computer mustn't become the password."""
    visitor = await there.member("vikram", "sales")
    async def guess(i):
        return (await visitor.post("/api/password", json={"old": f"guess {i} at it", "new": "a better password"})).status_code
    got = await asyncio.gather(*(guess(i) for i in range(40)))
    assert got.count(403) == 20 and got.count(429) == 20


def test_one_home_with_ipv6_counts_as_one_address():
    assert lock.ip_key("2001:db8:1:2:aaaa::1") == lock.ip_key("2001:db8:1:2:bbbb::9") != lock.ip_key("2001:db8:1:3::1")
    assert lock.ip_key("::ffff:203.0.113.7") == lock.ip_key("203.0.113.7") == "ip:203.0.113.7" != lock.ip_key("203.0.113.8")


def test_the_name_of_the_https_server_beside_a_container_is_the_address(tmp_path, monkeypatch):
    from querion.server import settings
    known = config(tmp_path)
    known.web = {"password": PASSWORD}
    monkeypatch.setenv("QUERION_DOMAIN", "querion.example.com")
    assert lock.web_of(known) == known.web                      # only in the container, where compose.yaml sets it
    monkeypatch.setenv("QUERION_IMAGE", "1")
    web = create(Stand(known))
    hall = web.state.hall
    assert hall.door.address == "https://querion.example.com" and hall.cookie.startswith("__Host-") and "172.16.0.0/12" in settings(web, known).forwarded_allow_ips
    known.web = {"password": PASSWORD, "address": "https://data.example.com", "proxies": "10.1.1.1"}
    assert lock.web_of(known) == known.web


def test_the_wait_doubles_and_a_name_can_take_more_tries_than_an_address():
    now = [0.0]
    tries = lock.Tries(clock=lambda: now[0])
    for _ in range(5):
        assert tries.wait("ip:1") == 0
        tries.begin("ip:1", "name:asha")
    assert tries.wait("ip:1") == 31 and tries.wait("name:asha") == 0
    now[0] += 31
    tries.begin("ip:1")
    assert tries.wait("ip:1") == 61
    now[0] += 10_000
    for _ in range(12):
        tries.begin("ip:1")
    assert tries.wait("ip:1") <= lock.Tries.LONGEST + 1
    tries.passed("ip:1")
    assert tries.wait("ip:1") == 0


def test_passwords_are_kept_as_scrypt_and_weak_ones_are_refused():
    kept = lock.hash_password(PASSWORD)
    assert kept.startswith("scrypt:32768:8:1:") and PASSWORD not in kept and "$" not in kept
    assert lock.check_password(PASSWORD, kept) and not lock.check_password(PASSWORD + " ", kept)
    assert kept != lock.hash_password(PASSWORD)
    for bad in ("", "scrypt:1", "scrypt:99999999:8:1:aa:bb", "plain"):
        assert not lock.check_password("x", bad)
    assert lock.weak("short") and lock.weak("aaaaaaaaaaaaaa") and not lock.weak(PASSWORD)


def test_it_refuses_to_open_to_others_without_a_password(tmp_path):
    for web in ({"host": "0.0.0.0"}, {"address": "https://querion.example.com"}, {"password": "short"}):
        with pytest.raises(LockError):
            create(Stand(config(tmp_path, **web)))
    door = lock.Door.of(config(tmp_path, host="0.0.0.0", address="https://querion.example.com", password=PASSWORD))
    assert not door.here_only and "querion.example.com" in door.names


async def test_another_host_name_is_refused(here):
    """A page on another site can point its own name at 127.0.0.1. The browser then sends that name."""
    visitor = await here.owner()
    assert (await visitor.get("/api/me", headers={"host": f"evil.example:{here.port}"})).status_code == 421
    behind = await visitor.get("/api/me", headers={"x-forwarded-for": "203.0.113.9"})
    assert behind.status_code == 403 and "password" in behind.json()["error"]


async def test_forged_requests_are_refused(here):
    visitor = await here.owner()
    token = visitor.headers.pop("x-querion")
    ask = {"question": "How much?"}
    forged = [
        {},                                                                         # no token
        {"x-querion": "wrong"},
        {"x-querion": token, "origin": "https://evil.example"},
        {"x-querion": token, "origin": "null"},
        {"x-querion": token, "sec-fetch-site": "cross-site"},
        {"x-querion": token, "sec-fetch-site": "same-site"},
    ]
    for headers in forged:
        assert (await visitor.post("/api/ask", json=ask, headers=headers)).status_code == 403
    assert not here.app.asked
    good = {"x-querion": token, "origin": here.at, "sec-fetch-site": "same-origin"}
    assert (await visitor.post("/api/ask", json=ask, headers=good)).status_code == 200
    # A form on another page can't send JSON, and the login form can't be sent from there either.
    assert (await visitor.post("/api/ask", data=ask, headers=good)).status_code == 415
    assert (await here.stranger().post("/login", data=ask, headers={"origin": "https://evil.example"})).status_code == 403


async def test_a_token_belongs_to_one_session(there):
    one, other = await there.sign_in("owner", PASSWORD), await there.sign_in("owner", PASSWORD)
    assert one.headers["x-querion"] != other.headers["x-querion"]
    got = await one.post("/api/ask", json={"question": "x"}, headers={"x-querion": other.headers["x-querion"]})
    assert got.status_code == 403


async def test_headers_keep_the_page_to_itself(here):
    visitor = await here.owner()
    for path in ("/", "/api/me", "/assets/js/main.js", "/nothing"):
        headers = (await visitor.get(path)).headers
        policy = headers["content-security-policy"]
        assert "default-src 'none'" in policy and "script-src 'self'" in policy and "unsafe" not in policy and "http" not in policy
        assert "require-trusted-types-for 'script'" in policy and "frame-ancestors 'none'" in policy
        assert headers["x-content-type-options"] == "nosniff"
    assert (await visitor.get("/api/me")).headers["cache-control"] == "no-store"


async def test_large_requests_are_cut_off(here):
    visitor = await here.owner()
    assert (await visitor.post("/api/ask", json={"question": "x" * 300_000})).status_code == 413

    async def endless():
        for _ in range(100):
            yield b"x" * 10_000
    got = await visitor.post("/api/ask", content=endless(), headers={"content-type": "application/json"})
    assert got.status_code == 413


async def test_an_invitation_works_once_and_the_person_gets_their_role(there):
    owner = await there.sign_in("owner", PASSWORD)
    made = (await owner.post("/api/people", json={"id": "Meera@Example.com", "name": "Meera", "role": "sales"})).json()
    path = made["link"][len(there.at):]
    visitor = there.stranger()
    assert "Meera" in (await visitor.get(path)).text
    assert (await visitor.post(path, data={"password": "short"})).status_code == 400
    assert (await visitor.post(path, data={"password": "kantha and indigo"})).status_code == 303
    me = (await visitor.get("/api/me")).json()
    assert me["person"]["role"] == "sales" and me["manage"] is False and me["roles"] == []
    assert (await there.stranger().post(path, data={"password": "kantha and indigo 2"})).status_code == 403
    await there.sign_in("meera@example.com", "kantha and indigo")
    assert (await owner.delete("/api/people/meera@example.com")).status_code == 200
    assert (await visitor.get("/api/me")).status_code == 401                # her open page is signed out at once
    assert (await owner.delete("/api/people/owner")).status_code == 400
    assert (await owner.post("/api/people", json={"id": "x", "role": "king"})).status_code == 400


async def test_only_an_owner_reaches_what_an_owner_does(there):
    member = await there.member("vikram", "sales")
    seen = 0
    for route in there.web.routes:
        if not getattr(getattr(route, "endpoint", None), "manage", False):
            continue
        path = re.sub(r"\{\w+(:int)?\}", "x", route.path)
        for method in route.methods - {"HEAD"}:
            got = await member.request(method, path, json={})
            assert got.status_code == 403, (method, path, got.status_code)
            seen += 1
    assert seen >= 9


async def test_a_key_asks_as_its_person_and_never_manages(there):
    owner = await there.sign_in("owner", PASSWORD)
    made = (await owner.post("/api/keys", json={"name": "Report script"})).json()
    program = there.stranger(headers={"authorization": f"Bearer {made['key']}"})
    got = await program.post("/api/ask", json={"question": "Revenue by week", "wait": True})
    assert got.status_code == 200 and got.json()["status"] == "done"
    assert (await program.get("/api/me")).json()["manage"] is False
    for method, path in (("GET", "/api/people"), ("GET", "/api/keys"), ("POST", "/api/keys"), ("POST", "/api/password")):
        assert (await program.request(method, path, json={})).status_code == 403
    listed = (await owner.get("/api/keys")).json()["keys"]
    assert [k["name"] for k in listed] == ["Report script"] and made["key"] not in str(listed)
    assert made["key"].encode() not in (there.app.config.home / "web.db").read_bytes()
    assert (await owner.delete(f"/api/keys/{made['id']}")).status_code == 200
    assert (await program.get("/api/me")).status_code == 401


async def test_changing_a_password_signs_out_the_other_devices(there):
    phone = await there.member("vikram", "sales")
    laptop = await there.sign_in("vikram", "vikram chose this one")
    assert (await laptop.post("/api/password", json={"old": "wrong", "new": "another good one"})).status_code == 403
    assert (await laptop.post("/api/password", json={"old": "vikram chose this one", "new": "another good one"})).status_code == 200
    assert (await phone.get("/api/me")).status_code == 401
    assert (await laptop.get("/api/me")).status_code == 200


async def test_private_files_are_readable_by_this_user_only(here):
    await here.owner()
    home = here.app.config.home
    for name in ("web.key", "web.db"):
        assert stat.S_IMODE((home / name).stat().st_mode) == 0o600


class Hooks:
    """What the gateway gives: an address for a chat app, which checks its own signature."""

    def __init__(self, path: str = "/hooks/teams") -> None:
        self.path = path

    async def _hook(self, request: Request) -> PlainTextResponse:
        return PlainTextResponse(str(len(await request.body())))

    def routes(self) -> list[Route]:
        return [Route(self.path, self._hook, methods=["POST"])]


async def test_chat_apps_reach_their_own_address_and_nothing_else(start):
    site = await start(gateway=Hooks())
    app = site.stranger(headers={"origin": "https://teams.example", "x-forwarded-for": "203.0.113.7"})
    assert (await app.post("/hooks/teams", content=b"x" * 400_000)).text == "400000"
    assert (await app.post("/hooks/teams", content=b"x" * 6_000_000)).status_code == 413
    assert (await app.post("/hooks/teams/more")).status_code in (401, 403)


def test_a_chat_app_cannot_take_an_address_of_the_page(tmp_path):
    for path in ("/api/ask", "/login", "/files/x", "/", "/{all:path}", "/d/{id}", "/assets/js/app.js"):
        with pytest.raises(LockError):
            create(Stand(config(tmp_path)), Hooks(path))


def test_a_chat_app_may_use_a_free_address_beside_the_page(tmp_path):
    """Teams posts to /api/messages, and the gateway's signed downloads are under /files."""
    for path in ("/api/messages", "/files/{until:int}/{sign}/{path:path}", "/whatsapp"):
        create(Stand(config(tmp_path)), Hooks(path))


async def test_a_second_start_only_gives_a_new_link(tmp_path, capsys):
    """`querion web` beside a running Querion opens that one. Another installation takes the next free port."""
    import asyncio
    import re
    import socket

    import httpx

    from querion.server import serve

    async def link(task: asyncio.Task[None]) -> str:
        for _ in range(200):
            await asyncio.sleep(0.05)
            if found := re.search(r"http://127\.0\.0\.1:\d+/open\?key=\S+", capsys.readouterr().out):
                return found.group(0)
            if task.done():
                task.result()
        raise AssertionError("no link")

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    mine, other = config(tmp_path / "a"), config(tmp_path / "b")
    first = asyncio.create_task(serve(Stand(mine), port=port, browser=False, socket=False))
    try:
        await link(first)
        second = asyncio.create_task(serve(Stand(config(tmp_path / "a")), port=port, browser=False, socket=False))
        fresh = await link(second)
        await asyncio.wait_for(second, 5)
        async with httpx.AsyncClient() as web:
            assert (await web.get(fresh)).status_code == 303, "the new link opens the Querion that runs"
            plain = await web.get(f"http://127.0.0.1:{port}/healthz")
            assert (plain.text, "x-querion" in plain.headers) == ("ok", False)
        with pytest.raises(LockError, match="Another program uses port"):
            await serve(Stand(other), port=port, browser=False, socket=False)
    finally:
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
