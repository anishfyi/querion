"""The only way Querion talks to a web API: it reads, from one host, from paths that are listed.

A path is brought into its simplest form first (`..`, `%2e`, `%252e`, `//`), the whole of
that form is matched against the list, and exactly that form is sent. So what was checked is
what the server gets. Redirects are refused, and the credential never leaves its own host.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import email.utils
import json
import random
import re
import time
import unicodedata
import zlib
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast
from urllib.parse import parse_qsl, quote, unquote_to_bytes, urlencode, urlsplit

import httpx

from querion import __version__
from querion.guard.address import Pinned, private, proxied
from querion.sources._common import mask, short
from querion.sources._errors import one_line
from querion.sources.base import SourceError

LARGEST_REPLY = 25_000_000
LONGEST_WAIT = 30.0
_AGAIN = {429, 500, 502, 503, 504}
_SAFE = "/:@!$&'()*+,=~-._"
_SPECIAL = "./\\%?#;"
_MISSING = object()

Headers = Mapping[str, str] | Callable[[], Awaitable[Mapping[str, str]]]


class Refused(SourceError):
    """The guard stopped a request before it was sent."""


class HttpError(SourceError):
    """The API answered with an error."""

    def __init__(self, message: str, status: int = 0, body: bytes = b"", location: str = "", more: str = "") -> None:
        super().__init__(message)
        self.for_owner = f"{message} {more}".strip()                        # an address is only for whoever set this up
        self.status = status
        self.body = body
        self.location = location                                            # where a redirect pointed; it isn't followed


def clean_path(raw: str) -> str:
    """The one simplest form of a path, or Refused when it hides something."""
    if not isinstance(raw, str) or not raw.startswith("/"):
        raise Refused("The path should start with '/', for example /v1/orders, without the address of the API.")
    if len(raw) > 2000:
        raise Refused("The path is too long.")
    path = raw
    for _ in range(6):
        try:
            decoded = unquote_to_bytes(path).decode("utf-8")
        except UnicodeDecodeError:
            raise Refused("The path holds characters that aren't valid text.") from None
        if decoded == path:
            break
        path = decoded
    else:
        raise Refused("The path is encoded too many times.")
    if path.startswith("//"):
        raise Refused("The path can't start with '//', as that means another host.")
    if "\\" in path:
        raise Refused("The path can't hold a backslash.")
    if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Cs") for c in path):
        raise Refused("The path can't hold control characters or line breaks.")
    if any(c in path for c in "?#%"):
        raise Refused("The path can't hold an encoded '?', '#' or '%'. Send filters as parameters.")
    folded = unicodedata.normalize("NFKC", path)
    if any(folded.count(c) != path.count(c) for c in _SPECIAL):
        raise Refused("The path holds a character that some servers read as '.' or '/'.")
    parts: list[str] = []
    for part in path.split("/"):
        bare = part.split(";", 1)[0].strip()
        if bare != part and bare in (".", "..", ""):
            raise Refused("The path holds a hidden '..' step.")
        if part == "..":
            if not parts:
                raise Refused("The path climbs above the start of the API.")
            parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    return "/" + "/".join(parts) + ("/" if path.endswith("/") and parts else "")


def pattern(rule: str) -> re.Pattern[str]:
    """`/v1/orders`, `/v1/orders/*` (one step), `/v1/reports/**` (all below), or a regular expression that starts with '^'."""
    rule = rule.strip()
    if rule.startswith("^"):
        try:
            return re.compile(rule)
        except re.error as exc:
            raise SourceError(f"The allowed path '{rule}' isn't a valid pattern: {exc}") from exc
    if not rule.startswith("/"):
        raise SourceError(f"The allowed path '{rule}' should start with '/', for example /v1/orders.")
    steps = {"**": ".+", "*": "[^/]+"}
    return re.compile("".join(steps.get(piece) or re.escape(piece) for piece in re.split(r"(\*\*|\*)", rule)))


@dataclass
class Reply:
    status: int
    headers: httpx.Headers
    body: bytes = field(repr=False)

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except (ValueError, RecursionError):
            raise HttpError("The API didn't answer with JSON.", self.status) from None

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    @property
    def next_link(self) -> str:
        """The address of the next page from a Link header, or nothing."""
        for part in self.headers.get("link", "").split(","):
            address, _, rest = part.partition(";")
            if re.search(r'rel="?next"?', rest):
                return address.strip().strip("<>")
        return ""


class ReadOnlyHttp:
    """Reads from one API. `allow` lists the GET paths, `post` the few searches that an API takes as POST."""

    def __init__(self, base_url: str, *, allow: Sequence[str] = (), post: Sequence[str] = (), headers: Headers | None = None,
                 params: Mapping[str, str] | None = None, secrets: Iterable[str] = (), largest: int = LARGEST_REPLY, tries: int = 4,
                 at_once: int = 6, transport: httpx.AsyncBaseTransport | None = None) -> None:
        url = urlsplit(base_url if "://" in base_url else f"https://{base_url}")
        if url.scheme not in ("http", "https") or not url.hostname:
            raise SourceError("The address of the API should look like https://api.example.com")
        if url.username or url.password:
            raise SourceError("Take the user name and password out of the address and put them in a header.")
        if url.query or url.fragment:
            raise SourceError("The address of the API can't hold '?' or '#'. Put fixed parameters under 'params'.")
        self.host = url.hostname
        self.origin = f"{url.scheme}://{url.netloc}"
        self.prefix = clean_path(url.path or "/").rstrip("/")
        self.headers = headers
        self.params = dict(params or {})
        self.secrets = [
            *secrets,
            *(p for v in (headers.values() if isinstance(headers, Mapping) else ()) for p in v.split() if len(p) >= 6),
        ]
        keyed = bool(headers or self.params)
        if url.scheme == "http" and keyed and not private(self.host):
            raise SourceError(f"{self.host} is reached without encryption, so a credential would be readable on the way. Use https.")
        self.largest = largest
        self.tries = tries
        self._allow = {"GET": [pattern(p) for p in allow], "POST": [pattern(p) for p in post]}
        self._rules = [*allow, *post]
        self._gate = asyncio.Semaphore(at_once)
        limits = httpx.Limits(max_connections=at_once, keepalive_expiry=60.0)
        if url.scheme == "http" and not transport and not proxied(self.host):
            transport = cast(httpx.AsyncBaseTransport, Pinned(httpx.AsyncHTTPTransport(limits=limits, trust_env=False), keyed=keyed,
                                                              unreachable=httpx.ConnectError))
        self._client = httpx.AsyncClient(
            follow_redirects=False, transport=transport, trust_env=not private(self.host),
            timeout=httpx.Timeout(30.0, connect=10.0), limits=limits,
            headers={"User-Agent": f"querion/{__version__}", "Accept": "application/json",
                     "Accept-Encoding": "gzip"},
        )

    async def close(self) -> None:
        await self._client.aclose()

    def permitted(self, method: str, raw: str) -> str:
        """The clean form of a path that is on the list."""
        path = clean_path(raw)
        if not any(rule.fullmatch(path) for rule in self._allow.get(method, [])):
            listed = ", ".join(self._rules[:12]) or "none"
            raise Refused(f"The path {short(path, 200)} isn't on the list of allowed reads. Allowed: {listed}.")
        return path

    async def get(self, path: str, params: Any = None, *, timeout: float = 30.0) -> Reply:
        path, _, query = path.partition("?")
        if "#" in path + query:
            raise Refused("The path can't hold '#'.")
        return await self._send("GET", path, [*parse_qsl(query, keep_blank_values=True), *_pairs(params)], None, timeout)

    async def post(self, path: str, body: Any, *, params: Any = None, timeout: float = 30.0) -> Reply:
        """For searches that an API only takes as POST. The caller fixes the path in `post`. Text is sent as it is, all else as JSON."""
        content = body.encode() if isinstance(body, str) else json.dumps(body, default=str).encode()
        return await self._send("POST", path, _pairs(params), content, timeout)

    async def follow(self, address: str, *, timeout: float = 30.0) -> Reply:
        """Read the next page an API points to, but only on the same host and on an allowed path."""
        if address.startswith("/") and not address.startswith("//"):
            path = address
        else:
            url = urlsplit(address)
            if f"{url.scheme}://{url.netloc}".lower() != self.origin.lower():
                raise Refused("The API pointed to a next page on another host, so Querion stopped.")
            path = url.path + (f"?{url.query}" if url.query else "")
        if self.prefix and path.startswith(self.prefix + "/"):
            path = path[len(self.prefix):]
        return await self.get(path, timeout=timeout)

    async def _send(self, method: str, raw: str, query: list[tuple[str, str]], body: bytes | None, timeout: float) -> Reply:
        path = self.permitted(method, raw)
        if any(name.lower() in ("_method", "x-http-method-override") for name, _ in query):
            raise Refused("A parameter that turns a read into another request isn't allowed.")
        target = quote(self.prefix + path, safe=_SAFE)
        fixed = [(k, v) for k, v in query if k not in self.params] + list(self.params.items())
        if fixed:
            target += "?" + urlencode(fixed)
        url = httpx.URL(self.origin).copy_with(raw_path=target.encode("ascii"))
        if url.host != httpx.URL(self.origin).host or url.raw_path != target.encode("ascii"):
            raise Refused("The request would differ from the one that was checked.")
        ends = time.monotonic() + timeout
        try:
            async with asyncio.timeout(timeout), self._gate:
                for attempt in range(1, self.tries + 1):
                    reply = await self._once(method, url, body)
                    if reply.status < 300:
                        return reply
                    wait = _wait(reply, attempt)
                    if reply.status not in _AGAIN or attempt == self.tries or time.monotonic() + wait > ends:
                        raise self._failed(reply, wait)
                    await asyncio.sleep(wait)
        except TimeoutError:
            raise HttpError(f"{self.host} didn't answer within {timeout:g} seconds.") from None
        except zlib.error:
            raise HttpError(f"{self.host} gave an answer that can't be unpacked.") from None
        except httpx.HTTPError as exc:
            detail = short(mask(str(exc), self.secrets), 200) or type(exc).__name__
            raise HttpError(f"{self.host} can't be reached: {detail}") from None
        raise HttpError(f"{self.host} didn't answer.")                      # tries was 0

    async def _once(self, method: str, url: httpx.URL, body: bytes | None) -> Reply:
        headers = dict(await self.headers() if callable(self.headers) else self.headers or {})
        if body is not None:
            headers.setdefault("Content-Type", "application/json")
        async with self._client.stream(method, url, headers=headers, content=body) as response:
            self._client.cookies.clear()                                    # nothing carries over between people
            if 300 <= response.status_code < 400:
                to = urlsplit(response.headers.get("location", "")).hostname or "another page"
                raise HttpError(
                    f"{self.host} answered with a redirect, and Querion doesn't follow redirects. Set the address that the API really uses.",
                    response.status_code,
                    more=f"It points to {short(to, 100)}.",
                    location=response.headers.get("location", ""),
                )
            packed = response.headers.get("content-encoding", "identity").strip().lower()
            if packed not in ("", "identity", "gzip"):
                raise HttpError(f"{self.host} answered in a form that Querion didn't ask for ({short(packed, 40)}).", 415)
            unpack = zlib.decompressobj(zlib.MAX_WBITS | 16) if packed == "gzip" else None
            chunks, size = [], 0
            async for chunk in response.aiter_raw():
                if unpack:                                                  # a small answer can unpack to a very large one
                    chunk = unpack.decompress(chunk, self.largest + 1 - size)
                size += len(chunk)
                if size > self.largest:
                    raise HttpError(
                        f"The answer is larger than {self.largest // 1_000_000} MB. Ask for fewer rows or a shorter period.", 413
                    )
                chunks.append(chunk)
            if unpack and size and not unpack.eof:
                raise HttpError(f"{self.host} broke off in the middle of its answer.")
            return Reply(response.status_code, response.headers, b"".join(chunks))

    def _failed(self, reply: Reply, wait: float) -> HttpError:
        said = short(mask(one_line(_message(reply.body)), self.secrets), 400)
        status = reply.status
        if status in (401, 403):
            text = f"{self.host} refused the credential ({status}). Check that it is right and may read this."
        elif status == 404:
            text = f"{self.host} has nothing at this address (404)."
        elif status == 429:
            text = f"{self.host} asks to slow down (429). Try again in {wait:.0f} seconds."
        elif status >= 500:
            text = f"{self.host} has a problem of its own ({status}). Try again later."
        else:
            text = f"{self.host} didn't accept the request ({status})."
        return HttpError(f"{text} It says: {said}" if said else text, status, reply.body)


def _pairs(params: Any) -> list[tuple[str, str]]:
    """Parameters as text. Lists repeat the name, and empty values are left out."""
    if not params:
        return []
    out: list[tuple[str, str]] = []
    for name, value in params.items() if isinstance(params, Mapping) else params:
        for one in value if isinstance(value, (list, tuple)) else [value]:
            if one is None:
                continue
            if isinstance(one, bool):
                one = "true" if one else "false"
            elif isinstance(one, (dict, list)):
                raise Refused(f"The parameter '{name}' should be a single value.")
            out.append((str(name), one.isoformat() if isinstance(one, (dt.date, dt.datetime)) else str(one)))
    return out


def _wait(reply: Reply, attempt: int) -> float:
    asked = reply.headers.get("retry-after", "").strip()
    if asked:
        try:
            return max(0.0, float(asked))
        except ValueError:
            try:
                then = email.utils.parsedate_to_datetime(asked)
                return max(0.0, (then - dt.datetime.now(dt.UTC)).total_seconds())
            except (ValueError, TypeError):
                pass
    return min(LONGEST_WAIT, 0.5 * 2 ** (attempt - 1)) * random.uniform(0.75, 1.25)  # noqa: S311


def _message(body: bytes) -> str:
    """The sentence in an error reply that helps a person. APIs put it in many places."""
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        text = body[:2000].decode("utf-8", "replace")
        return "" if "<html" in text.lower() or "<!doctype" in text.lower() else text
    for _ in range(4):
        if isinstance(data, list):
            data = data[0] if data else ""
        if isinstance(data, str):
            return data
        if not isinstance(data, dict):
            return ""
        found = next(
            (
                data[k]
                for k in ("error", "errors", "message", "description", "error_description", "detail", "title", "exception")
                if data.get(k)
            ),
            _MISSING,
        )
        if found is _MISSING:
            return ""
        if isinstance(found, str) and isinstance(data.get("error_description") or data.get("message"), str):
            return data.get("error_description") or data["message"]
        data = found
    return ""
