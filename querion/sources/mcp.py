"""Tools of any MCP server, on this computer or on the web. Only the tools that you list.

    - name: tracker
      kind: mcp
      url: https://mcp.example.com/mcp        # or a program: command: [npx, -y, some-mcp-server]
      headers: {Authorization: "Bearer ${TRACKER_TOKEN}"}
      env: {API_KEY: "${API_KEY}"}            # for a program. It gets these and the usual PATH and HOME, not all of Querion's
      tools: [list_issues, get_issue]         # what may be called. Without a list, nothing

An MCP server can do anything with a call, so the list is the only protection here. Put on it
only tools that read. The server can't ask Querion for a model answer, for files or for input.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import shlex
import tempfile
import time
from collections.abc import AsyncIterator, Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx2
from mcp import Client, ConnectionClosedError, MCPError, SessionNotFoundError, StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

from querion.guard.address import Pinned, private, proxied
from querion.sources._common import mask, short, table_of
from querion.sources._errors import Discreet, fault, for_owner, one_line
from querion.sources.base import Action, Check, Source, SourceError
from querion.sources.http import _records
from querion.types import Table

LARGEST = 25_000_000
MOST_TOOLS = 1_000
LONGEST_ABOUT = 2_000


class MCP(Source):
    kind = "mcp"
    proof = "Tested against MCP servers on this computer, as a program and over HTTP"
    read_only_login = "Give the server a key that can only read, if the service behind it has such keys."

    def __init__(self, name: str, settings: dict[str, Any]) -> None:
        super().__init__(name, settings)
        self._said = Discreet(name, settings)
        self.secrets = self._said.secrets
        given = settings.get("tools") or settings.get("allow") or []
        self.allowed = [str(t) for t in (given if isinstance(given, (list, tuple)) else [given])]
        self.tools: dict[str, Any] = {}
        self._opening = asyncio.Lock()
        self._holder: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._client: Client | None = None
        self._log: Any = None

    # The connection lives in a task of its own, as MCP asks that the task that opens it also closes it.
    async def _hold(self, ready: asyncio.Future[Client]) -> None:
        try:
            async with Client(self._server(), client_info=None, read_timeout_seconds=60) as client:
                self._client = client
                if not ready.done():
                    ready.set_result(client)
                await self._stop.wait()
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(self._why(exc))
        finally:
            self._client = None

    def _server(self) -> Any:
        s = self.settings
        if s.get("url"):
            url = urlsplit(str(s["url"]))
            headers = {str(k): str(v) for k, v in (s.get("headers") or {}).items()}
            if url.scheme not in ("http", "https") or not url.hostname or url.username:
                raise SourceError(
                    "Set 'url' to the address of the MCP server, such as https://mcp.example.com/mcp, and put a login under 'headers'."
                )
            if url.scheme == "http" and headers and not private(url.hostname):
                raise SourceError(f"{url.hostname} is reached without encryption, so a credential would be readable on the way. Use https.")
            return _over_http(str(s["url"]), headers)
        command = s.get("command")
        parts = shlex.split(command) if isinstance(command, str) else [str(c) for c in command or []]
        if not parts:
            raise SourceError("Set 'url' to the address of an MCP server, or 'command' to the program that is one.")
        self._log = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")  # noqa: SIM115  it lives as long as the program
        env = {str(k): str(v) for k, v in (s.get("env") or {}).items()}
        return stdio_client(
            StdioServerParameters(command=parts[0], args=[*parts[1:], *map(str, s.get("args") or [])], env=env, cwd=s.get("base_dir")),
            errlog=self._log,
        )

    def _why(self, exc: BaseException) -> SourceError:
        while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
            exc = exc.exceptions[0]
        if isinstance(exc, SourceError):
            return self._said(exc)
        if isinstance(exc, FileNotFoundError):
            return self._said(fault("The program of the MCP server isn't installed.",
                                    f"It is {exc.filename or self.settings.get('command')}."))
        said = ""
        if self._log and not self._log.closed:
            self._log.seek(0)
            lines = [line.strip() for line in self._log.read()[-4000:].splitlines() if line.strip()]
            said = f" It said: {lines[-1]}" if lines else ""
        if isinstance(exc, httpx2.HTTPStatusError) and exc.response.status_code in (401, 403):
            return self._said(f"The MCP server refused the credential ({exc.response.status_code}).")
        return self._said(fault(f"The MCP server can't be reached: {one_line(exc) or type(exc).__name__}.", f"{exc}{said}"))

    async def _ready(self) -> Client:
        async with self._opening:
            if self._client and self._holder and not self._holder.done():
                return self._client
            await self._let_go()
            self._stop = asyncio.Event()
            ready: asyncio.Future[Client] = asyncio.get_running_loop().create_future()
            self._holder = asyncio.create_task(self._hold(ready))
            try:
                async with asyncio.timeout(60):
                    client = await ready
                    tools, cursor = [], None
                    while True:
                        page = await client.list_tools(cursor=cursor)
                        tools += page.tools
                        cursor = page.next_cursor
                        if not cursor or len(tools) > MOST_TOOLS:
                            break
            except TimeoutError:
                await self._let_go()
                raise SourceError(f"{self.name} didn't answer within 60 seconds.") from None
            except SourceError:
                await self._let_go()
                raise
            except Exception as exc:
                await self._let_go()
                raise self._why(exc) from None
            offered = {t.name: t for t in tools}
            names = ", ".join(offered) or "none"
            strange = [t for t in self.allowed if t not in offered]
            if strange or not self.allowed:
                await self._let_go()
                raise SourceError(
                    f"The MCP server has no tool '{strange[0]}'. It has: {names}."
                    if strange
                    else f"No tools are allowed yet. List those that only read under 'tools' of this source. The server has: {names}."
                )
            self.tools = {name: offered[name] for name in self.allowed}
            return client

    async def _let_go(self) -> None:
        holder, self._holder = self._holder, None
        if holder:
            self._stop.set()
            _, late = await asyncio.wait([holder], timeout=5)
            for task in late:
                task.cancel()
            await asyncio.gather(holder, return_exceptions=True)
        if self._log:
            self._log.close()
            self._log = None

    async def open(self) -> None:
        try:
            await self._ready()
        except SourceError as exc:
            raise self._said(exc, 1500) from None

    async def close(self) -> None:
        async with self._opening:
            await self._let_go()

    async def check(self) -> Check:
        try:
            await self.open()
        except SourceError as exc:
            return Check(False, for_owner(exc))
        about = f"MCP server with {len(self.tools)} allowed {'tool' if len(self.tools) == 1 else 'tools'}: {', '.join(self.tools)}."
        writes = [
            n for n, t in self.tools.items() if t.annotations and (t.annotations.read_only_hint is False or t.annotations.destructive_hint)
        ]
        if writes:
            return Check(True, f"{about} The server says that {writes[0]} changes things. Take it off the list under 'tools'.", True)
        return Check(True, f"{about} Querion can't see what a tool does inside, so list only tools that read.", None)

    def actions(self) -> list[Action]:
        """What the server says about its tools. It is known after `open`."""
        return [
            Action(n, short(mask(t.description or t.title or n, self.secrets), LONGEST_ABOUT), dict(t.input_schema))
            for n, t in self.tools.items()
        ]

    async def fetch(self, action: str, arguments: dict[str, Any], *, limit: int, timeout: float) -> Table:
        if action not in self.allowed:
            raise SourceError(
                f"The tool '{action}' of {self.name} isn't on the list of allowed tools. Allowed: {', '.join(self.allowed) or 'none'}."
            )
        start = time.perf_counter()
        try:
            async with asyncio.timeout(timeout):
                try:
                    found = await (await self._ready()).call_tool(action, dict(arguments or {}), read_timeout_seconds=timeout)
                except (
                    ConnectionClosedError,
                    SessionNotFoundError,
                ):  # the server was started again; listed tools only read, so asking twice does no harm
                    async with self._opening:
                        await self._let_go()
                    found = await (await self._ready()).call_tool(action, dict(arguments or {}), read_timeout_seconds=timeout)
        except TimeoutError:
            raise SourceError(f"{self.name} took longer than {timeout:g} seconds.") from None
        except SourceError as exc:
            raise self._said(exc, 1500) from None
        except ConnectionClosedError:
            async with self._opening:
                await self._let_go()
            raise SourceError(f"{self.name} stopped while it answered. Ask again.") from None
        except MCPError as exc:
            raise self._said(f"{self.name} said: {one_line(exc)}") from None
        except Exception as exc:
            raise self._why(exc) from None
        texts = [c.text for c in found.content if getattr(c, "type", "") == "text"]
        if found.is_error:
            raise self._said(f"{self.name} said: {one_line(chr(10).join(texts)) or 'the tool failed'}")
        rows = _rows(found.structured_content, texts, limit + 1)
        asked = f"{action} {json.dumps(arguments or {}, ensure_ascii=False, default=str)}"
        return table_of(rows, limit, source=self.name, query=asked, seconds=time.perf_counter() - start)


@contextlib.asynccontextmanager
async def _over_http(url: str, headers: dict[str, str]) -> AsyncIterator[Any]:
    at = urlsplit(url)
    host = at.hostname or ""
    transport: Any = None
    if at.scheme == "http" and not proxied(host):
        transport = Pinned(httpx2.AsyncHTTPTransport(trust_env=False), keyed=bool(headers), unreachable=httpx2.ConnectError)
    async with httpx2.AsyncClient(headers={**headers, "Accept-Encoding": "identity"}, event_hooks={"response": [_limited]},
                                  timeout=httpx2.Timeout(30.0, read=300.0), follow_redirects=False, transport=transport,
                                  trust_env=not private(host)) as http:
        async with streamable_http_client(url, http_client=http, max_sse_event_size=LARGEST) as streams:
            yield streams


async def _limited(response: httpx2.Response) -> None:
    """The library reads an answer that isn't a stream of events in one piece. Packed answers aren't asked for, as they may be small only
    on the way."""
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise httpx2.DecodingError("The answer is packed, which wasn't asked for.")
    if "event-stream" not in response.headers.get("content-type", ""):
        response.stream = _Counted(response.stream)


class _Counted(httpx2.AsyncByteStream):
    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def __aiter__(self) -> AsyncIterator[bytes]:
        size = 0
        async for chunk in self._inner:
            size += len(chunk)
            if size > LARGEST:
                raise httpx2.ReadError(f"The answer is larger than {LARGEST // 1_000_000} MB.")
            yield chunk

    async def aclose(self) -> None:
        await self._inner.aclose()


def _rows(structured: Any, texts: list[str], most: int) -> list[dict[str, Any]]:
    """The structured result when there is one, else the text, which often is JSON too."""
    if structured is not None:
        inner = structured.get("result") if isinstance(structured, Mapping) and set(structured) == {"result"} else structured
        if not isinstance(inner, str):
            return _records(inner, most=most)
        texts = [inner]
    out: list[dict[str, Any]] = []
    for text in texts:
        try:
            found = json.loads(text)
        except (ValueError, RecursionError):
            found = None
        out += _records(found, most=most) if isinstance(found, (dict, list)) else [{"text": text}]
    return out
