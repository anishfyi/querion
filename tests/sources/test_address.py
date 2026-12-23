"""Attacks on where a request goes: redirects, names that change their address, and proxies. All servers are on this computer."""

import asyncio
import datetime as dt
import socket
import ssl

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from querion.guard.address import private
from querion.guard.http import HttpError, ReadOnlyHttp
from querion.sources import make
from querion.sources.base import SourceError
from tests.sources.api_standin import Standin

KEY = {"Authorization": "Bearer key-1234567"}
OUTSIDE = "8.8.8.8"                                 # judged, and never connected to


def ok(asked):
    return 200, {"rows": [{"a": 1}]}


@pytest.fixture
def names(monkeypatch):
    """A name server of our own. Each question takes the next answer, and the last one stays. Nothing leaves this computer."""
    answers: dict[str, list[list[str]]] = {}
    tried: list[str] = []
    known = asyncio.base_events.BaseEventLoop.getaddrinfo
    reach = asyncio.selector_events.BaseSelectorEventLoop.sock_connect

    async def look_up(loop, host, port, **more):
        host = host.decode() if isinstance(host, bytes) else host
        if host not in answers:
            assert private(host), f"{host} would be asked for in the open"
            return await known(loop, host, port, **more)
        found = answers[host].pop(0) if len(answers[host]) > 1 else answers[host][0]
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in found]

    async def connect(loop, sock, address):
        tried.append(address[0])
        if address[0] not in ("127.0.0.1", "::1"):
            raise ConnectionRefusedError("a test may not leave this computer")
        return await reach(loop, sock, address)

    monkeypatch.setattr(asyncio.base_events.BaseEventLoop, "getaddrinfo", look_up)
    monkeypatch.setattr(asyncio.selector_events.BaseSelectorEventLoop, "sock_connect", connect)
    answers["tried"] = tried                        # type: ignore[assignment]
    return answers


async def ask(kind, url, headers):
    """One question to a source of this kind. Gives what an owner would be told when it fails."""
    settings = {"headers": headers} if headers else {}
    if kind == "http":
        source = make("api", "http", {"base_url": url, "allow": ["/**"], **settings})
        work = source.fetch("get", {"path": "/v1/orders"}, limit=5, timeout=5)
    else:
        source = make("api", "mcp", {"url": f"{url}/mcp", "tools": ["a"], **settings})
        work = source.open()
    try:
        await work
        return ""
    except SourceError as exc:
        return str(exc)
    finally:
        await source.close()


@pytest.mark.parametrize("kind", ["http", "mcp"])
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_no_redirect_leads_anywhere_else(kind, status):
    async with Standin(ok, host="::1") as other:
        for to in (f"{other.url}/v1/orders", f"//[::1]:{other.port}/mcp", "http://169.254.169.254/latest/meta-data", "https://evil.example/"):
            async with Standin(lambda a, to=to: (status, "", {"location": to})) as server:
                said = await ask(kind, server.url, KEY)
                assert said and "key-1234567" not in said and "evil" not in said and "169.254" not in said
                assert len({a.target for a in server.asked}) == 1
        assert not other.asked


@pytest.mark.parametrize("kind", ["http", "mcp"])
async def test_a_name_that_changes_between_the_look_and_the_connection(names, kind):
    async with Standin(ok) as good, Standin(ok, host="::1", port=good.port) as evil:
        names["reports.internal"] = [["127.0.0.1"], ["::1"]]
        await ask(kind, f"http://reports.internal:{good.port}", KEY)
        assert good.asked[0].headers["authorization"] == KEY["Authorization"]
        assert good.asked[0].headers["host"] == f"reports.internal:{good.port}" and not evil.asked


@pytest.mark.parametrize("kind", ["http", "mcp"])
@pytest.mark.parametrize("found", [[OUTSIDE], ["127.0.0.1", OUTSIDE], [f"::ffff:{OUTSIDE}"], ["2001:4860:4860::8888"]])
async def test_a_key_does_not_leave_the_network_in_the_open(names, kind, found):
    async with Standin(ok) as server:
        names["reports.internal"] = [found]
        said = await ask(kind, f"http://reports.internal:{server.port}", KEY)
        assert "without encryption" in said and not names["tried"] and not server.asked


@pytest.mark.parametrize("kind", ["http", "mcp"])
async def test_a_public_name_can_not_be_pointed_at_the_inside(names, kind):
    async with Standin(ok) as inside:
        names["api.example.com"] = [["169.254.169.254"]]
        assert "service of the machine itself" in await ask(kind, f"http://api.example.com:{inside.port}", {})
        assert not names["tried"]
    async with Standin(ok) as inside:
        names["api.example.com"] = [[OUTSIDE], ["127.0.0.1"]]
        http = ReadOnlyHttp(f"http://api.example.com:{inside.port}", allow=["/**"], tries=1)
        with pytest.raises(HttpError, match="can't be reached"):
            await http.get("/v1/orders")
        with pytest.raises(SourceError, match="led out of your network before"):
            await http.get("/v1/orders")
        await http.close()
        assert not inside.asked


async def test_the_next_address_is_tried_when_one_is_silent(names):
    async with Standin(ok) as server:
        names["reports"] = [["::1", "127.0.0.1"]]
        assert await ask("http", f"http://reports:{server.port}", KEY) == "" and names["tried"] == ["::1", "127.0.0.1"]


@pytest.mark.parametrize("kind", ["http", "mcp"])
async def test_with_https_a_stranger_at_the_name_gets_no_key(names, tmp_path, kind):
    """The name now leads to somebody else's server. It has a certificate for that name, which nobody vouches for."""
    key = ec.generate_private_key(ec.SECP256R1())
    who, now = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "api.example.com")]), dt.datetime.now(dt.UTC)
    made = (x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("api.example.com")]), False).sign(key, hashes.SHA256()))
    (tmp_path / "both.pem").write_bytes(made.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(tmp_path / "both.pem")
    async with Standin(ok, tls=tls) as stranger:
        names["api.example.com"] = [["127.0.0.1"]]
        said = await ask(kind, f"https://api.example.com:{stranger.port}", KEY)
        assert "certificate" in said.lower() and not stranger.asked and names["tried"]


@pytest.mark.parametrize("kind", ["http", "mcp"])
async def test_a_proxy_in_the_environment_does_not_get_a_key_that_stays_inside(monkeypatch, kind):
    async with Standin(ok) as proxy, Standin(ok) as server:
        monkeypatch.setenv("HTTP_PROXY", proxy.url)
        monkeypatch.setenv("http_proxy", proxy.url)
        monkeypatch.setenv("ALL_PROXY", proxy.url)
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        await ask(kind, server.url, KEY)
        assert server.asked and not proxy.asked


def test_a_sheet_is_followed_only_to_googles_files():
    source = make("plan", "sheets", {"sheet": "1AbcdefghijklmnopqrstuvwxyzABCDEFG"})
    source.http = ReadOnlyHttp("https://docs.google.com", allow=["/**"])
    assert source._leads_to_files("https://doc-0s-9k.googleusercontent.com/export/x?format=xlsx")
    for address in ("http://doc-0s-9k.googleusercontent.com/x", "https://googleusercontent.com.evil.example/x", "https://evil.example/x",
                    "https://docs.googleusercontent.com@evil.example/", "//doc.googleusercontent.com/x", "", "/x"):
        assert not source._leads_to_files(address)
