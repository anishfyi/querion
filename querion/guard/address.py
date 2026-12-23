"""Where a request without encryption may go.

With https the certificate proves that the other side is the host that was asked for. With
plain http nothing does: whoever answers for the name decides where the request goes, and may
answer differently from one moment to the next. So a name is looked up, its addresses are
judged, and the requests of the next minutes go to one of exactly those.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
import urllib.request
from typing import Any

from querion.sources.base import SourceError

KEEP = 300.0            # seconds


def private(host: str) -> bool:
    """Whether a name or an address belongs to this computer or the network it is in, where plain http is normal."""
    if host == "localhost" or "." not in host and ":" not in host or host.endswith((".local", ".internal", ".localhost")):
        return True
    try:
        return not _ip(host).is_global
    except ValueError:
        return False


def _ip(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """An IPv4 address may come dressed as IPv6, and is judged as what it is."""
    ip = ipaddress.ip_address(address.partition("%")[0])
    return getattr(ip, "ipv4_mapped", None) or ip


def proxied(host: str) -> bool:
    """Whether the environment sends plain http for this host through a proxy. It never does for a private one."""
    return not private(host) and bool(urllib.request.getproxies().get("http")) and not urllib.request.proxy_bypass(host)


class Pinned:
    """A transport for httpx and httpx2 in front of the usual one, for plain http.

    With a credential, every address of the name has to be private. Without one, a name that began as public has to stay public,
    so that its owner can't point Querion at the inside of your network later.
    """

    def __init__(self, inner: Any, *, keyed: bool, unreachable: type[Exception]) -> None:
        self._inner, self._keyed, self._unreachable = inner, keyed, unreachable
        self._public: set[str] = set()
        self._known: dict[str, tuple[float, list[str]]] = {}

    async def handle_async_request(self, request: Any) -> Any:
        if request.url.scheme != "http":
            return await self._inner.handle_async_request(request)
        host, port = request.url.host, request.url.port or 80
        while True:
            since, addresses = self._known.get(host, (0.0, []))
            again = bool(addresses) and time.monotonic() - since < KEEP
            if not again:
                addresses = await self._judged(host, port)
                self._known[host] = time.monotonic(), addresses
            failed: Exception = self._unreachable("the name has no address")
            for address in addresses:
                request.url = request.url.copy_with(host=address)           # the Host header still holds the name
                try:
                    return await self._inner.handle_async_request(request)
                except self._unreachable as exc:
                    failed = exc
            self._known.pop(host, None)                                     # it may have moved
            if not again:
                raise failed

    async def _judged(self, host: str, port: int) -> list[str]:
        try:
            found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            raise self._unreachable("the name isn't known") from None
        addresses = list(dict.fromkeys(str(one[4][0]) for one in found))
        outside = [a for a in addresses if _ip(a).is_global]
        if outside and self._keyed:
            raise SourceError("The address of this source leads out of your network without encryption, so a credential would be readable "
                              "on the way. Use https.")
        if not private(host) and any(_ip(a).is_link_local for a in addresses):
            raise SourceError("The address of this source leads to a service of the machine itself. Querion stopped.")
        if host in self._public and len(outside) < len(addresses):
            raise SourceError("The address of this source led out of your network before, and now leads into it. Querion stopped. "
                              "If that is right, start Querion again.")
        if outside:
            self._public.add(host)
        return addresses

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def __aenter__(self) -> Pinned:
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self._inner.__aexit__(*args)
