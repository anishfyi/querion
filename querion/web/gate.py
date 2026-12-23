"""The gate in front of every page: right host, right size, a known person, and no forged requests.

It refuses by default. A route that nobody listed as open can't be reached without
signing in, even when its own code forgets to ask.
"""

from __future__ import annotations

import hmac
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import cookie_parser
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from querion.types import Person
from querion.web import lock

if TYPE_CHECKING:
    from querion.web.hall import Hall

log = logging.getLogger("querion.web")

OPEN = {"/healthz", "/login", "/open", "/join", "/favicon.ico"}
SMALL, WEBHOOK = 256 * 1024, 5 * 1024 * 1024
SAFE = {"GET", "HEAD", "OPTIONS"}
FORWARDED = ("x-forwarded-for", "x-forwarded-host", "forwarded", "x-real-ip")

POLICY = "; ".join([
    "default-src 'none'", "script-src 'self'", "style-src 'self'", "font-src 'self'", "img-src 'self' data: blob:", "connect-src 'self'",
    "manifest-src 'self'", "form-action 'self'", "base-uri 'none'", "frame-ancestors 'none'",
    "require-trusted-types-for 'script'", "trusted-types 'none'",      # no code here may turn text into HTML, not even by mistake
])
HEADERS = {
    "content-security-policy": POLICY,
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "same-origin",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "x-robots-tag": "noindex, nofollow",
}


@dataclass
class Visitor:
    person: Person
    manage: bool
    session: str = ""       # empty for a program with a key
    csrf: str = ""


class TooLarge(Exception):
    pass


class Gate:
    def __init__(self, app: ASGIApp, hall: Hall, hooks: list[re.Pattern[str]], sizes: dict[str, int]) -> None:
        self.app, self.hall, self.hooks, self.sizes = app, hall, hooks, sizes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":         # there are no web sockets here, so nobody may open one
            return await send({"type": "websocket.close", "code": 1008})
        headers = Headers(scope=scope)
        path = scope["path"]
        hook = any(p.fullmatch(path) for p in self.hooks)
        started = False

        async def guarded(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                out = MutableHeaders(scope=message)
                for name, value in HEADERS.items():
                    out.setdefault(name, value)
                if not path.startswith("/assets/"):
                    out.setdefault("cache-control", "no-store")
                if self.hall.door.address.startswith("https://"):
                    out.setdefault("strict-transport-security", "max-age=31536000")
            await send(message)

        limit = WEBHOOK if hook else self.sizes.get(path, SMALL)
        length = headers.get("content-length", "0")
        if not length.isdigit() or int(length) > limit:
            return await _refuse(413, "That is too large.")(scope, receive, guarded)
        size = 0

        async def counted() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > limit:
                raise TooLarge
            return message

        refusal = self._check(scope, headers, path, hook)
        if refusal:
            return await refusal(scope, receive, guarded)
        try:
            await self.app(scope, counted, guarded)
        except TooLarge:
            if not started:
                await _refuse(413, "That is too large.")(scope, receive, guarded)

    def _check(self, scope: Scope, headers: Headers, path: str, hook: bool) -> Response | None:
        door = self.hall.door
        host = _hostname(headers.get("host", ""))
        if door.names and host not in door.names and path != "/healthz":
            return _refuse(421, "Querion doesn't answer to this address. Set web.address to the address people use.")
        if hook:                            # these check the signature of the app that calls them
            return None
        if door.here_only and any(name in headers for name in FORWARDED):
            return _refuse(403, "Querion is behind another server, so it needs web.address and a password. Run: querion setup --password")
        visitor = self._who(scope, headers)
        scope.setdefault("state", {})["visitor"] = visitor
        if scope["method"] not in SAFE and (reason := self._forged(scope, headers, visitor)):
            log.warning("Refused a %s to %s: %s", scope["method"], path, reason)
            return _refuse(403, "This request didn't come from the Querion page. Reload the page and try again.")
        if path in OPEN or path.startswith("/assets/") or visitor:
            return None
        if path.startswith("/api/") or path.startswith("/files/"):
            return _refuse(401, "Sign in first.")
        back = path + ("?" + scope["query_string"].decode("latin-1") if scope.get("query_string") else "")
        return RedirectResponse("/login" + (f"?next={quote(back, safe='')}" if back != "/" else ""), 303)

    def _who(self, scope: Scope, headers: Headers) -> Visitor | None:
        hall = self.hall
        given = headers.get("authorization", "")
        if given:
            kind, _, key = given.partition(" ")
            if kind.lower() != "bearer" or not key.startswith("qk_"):
                return None
            owner = hall.keep.key_owner(lock.hash_key(key.strip()))
            person = hall.person(owner) if owner else None
            return Visitor(person, manage=False) if person else None        # a key never manages
        sealed = cookie_parser(headers.get("cookie", "")).get(hall.cookie, "")
        id = lock.unseal(hall.secret, "session", sealed) if sealed else None
        found = hall.keep.session(id) if id else None
        person = hall.person(found["person"]) if found else None
        if not found or not person:
            return None
        return Visitor(person, hall.manages(person), session=found["id"], csrf=lock.sign(hall.secret, "csrf", found["id"]))

    def _forged(self, scope: Scope, headers: Headers, visitor: Visitor | None) -> str:
        """A browser says where a request comes from, and the page adds a word that only it knows."""
        if visitor and not visitor.session:
            return ""                       # a key is sent on purpose, never by the browser on its own
        origin = headers.get("origin")
        if headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            return "another site"
        if origin is not None and urlsplit(origin).netloc.lower() != headers.get("host", "").lower():
            return "another origin"
        if visitor and scope["path"] not in OPEN and not hmac.compare_digest(headers.get("x-querion", "").encode(), visitor.csrf.encode()):
            return "no token"
        return ""


def _hostname(host: str) -> str:
    host = host.strip().lower()
    if host.startswith("["):
        return host[1:].partition("]")[0]
    return host.rpartition(":")[0] if host.count(":") == 1 else host


def _refuse(status: int, words: str) -> JSONResponse:
    return JSONResponse({"error": words}, status)


def visitor(request: Any) -> Visitor:
    found = request.state.visitor
    if found is None:
        raise RuntimeError("This page was reached without a visitor")
    return found
