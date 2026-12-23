"""Any other web API, described in the settings. Only GET, and only the paths you list.

    - name: warehouse
      kind: http
      base_url: https://api.example.com
      headers: {Authorization: "Bearer ${EXAMPLE_KEY}"}    # or user and password, or params: {key: ...}
      allow:
        - /v1/orders                                       # exactly this path
        - path: /v1/orders/*                               # one more step, such as an id
          about: One order with its lines
        - /v1/reports/**                                   # all below
      docs: docs/warehouse.md                              # a file, or the text itself
      paging: {param: cursor, next: meta.next_cursor}      # only when Querion doesn't find the next page by itself

With no `allow` list nothing may be read. Querion 0.1 called the list `safe_get`, and that name still works.
"""

from __future__ import annotations

import base64
import csv
import io
import itertools
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from querion.guard.address import private
from querion.guard.http import ReadOnlyHttp, Refused, Reply
from querion.sources._api import ApiSource, Found, Read, Records, dig
from querion.sources._common import MOST_COLUMNS, flat
from querion.sources._errors import fault
from querion.sources.base import SourceError

LONGEST_DOCS = 8_000
MOST_PAGES = 200
MOST_READ = 50_000_000          # bytes of all pages together
_ROWS = ("data", "items", "results", "records", "rows", "value", "entries", "list", "result", "response")
_NEXT = (
    "next",
    "next_page_url",
    "next_url",
    "nextLink",
    "@odata.nextLink",
    "links.next",
    "links.next.href",
    "_links.next.href",
    "paging.next",
    "paging.next.link",
    "pagination.next",
    "pagination.next_url",
    "meta.next",
    "meta.next_page_url",
)
_MORE = ("has_more", "hasMore", "has_next", "hasNext", "more")


class Http(ApiSource):
    kind = "http"
    proof = "Tested against a local web server and tried with the public API of GitHub"
    read_only_login = "Make a key that can only read, if the API has such keys."

    def _reads(self) -> list[Read]:
        self.rules, abouts = [], []
        for one in self.settings.get("allow") or self.settings.get("safe_get") or []:
            rule, about = (one.get("path"), one.get("about")) if isinstance(one, Mapping) else (one, "")
            if not rule:
                raise SourceError(f"An entry under 'allow' of {self.name} has no path.")
            self.rules.append(str(rule))
            abouts.append(f"{rule} ({about})" if about else str(rule))
        given = str(self.settings.get("base_url") or "")
        host = urlsplit(given if "://" in given else f"//{given}").hostname or ""
        text = f"Read from {self.name if not host or private(host) else host} by GET. Allowed paths, where * is one step and ** is all below: "
        text += ", ".join(abouts) + "."
        if docs := self._docs():
            text += f"\n{docs}"
        return [
            Read(
                "get",
                text,
                self._get,
                {
                    "path": {
                        "type": "string",
                        "description": "The path with its values filled in, such as /v1/orders/123, without the address and without '?'.",
                    },
                    "params": {"type": "object", "description": 'Filters that go behind the \'?\', such as {"status": "paid"}.'},
                    "rows": {
                        "type": "string",
                        "description": "Where the list of rows is in the answer, such as data.orders. Only needed when the answer "
                                       "holds several lists.",
                    },
                },
                ("path",),
            )
        ]

    def _docs(self) -> str:
        docs = str(self.settings.get("docs") or "").strip()
        if docs and "\n" not in docs and len(docs) < 300:
            path = Path(self.settings.get("base_dir") or ".") / docs
            if path.is_file():
                docs = path.read_text(encoding="utf-8", errors="replace").strip()
            elif docs.endswith((".md", ".txt")):
                raise fault(f"There is no file '{path.name}' for the docs of {self.name}.", f"It should be at {path}.")
        return docs if len(docs) <= LONGEST_DOCS else docs[:LONGEST_DOCS] + " [cut]"

    async def _open(self) -> None:
        s = self.settings
        if not s.get("base_url"):
            raise SourceError("Set 'base_url' to the address of the API, such as https://api.example.com.")
        if not self.rules:
            raise SourceError(
                "No paths are allowed yet. Querion 0.1 allowed every path when there was no list, and 1.0 allows none. List the "
                "paths that only read "
                "under 'allow' of this source, for example:\n  allow:\n    - /v1/orders\n    - /v1/orders/*"
            )
        headers = {str(k): str(v) for k, v in (s.get("headers") or {}).items()}
        if given := str(s.get("auth_header") or ""):
            name, colon, value = given.partition(":")
            if not colon or not value.strip():
                raise SourceError("Write 'auth_header' as a name and a value, such as \"Authorization: Bearer ${KEY}\".")
            headers[name.strip()] = value.strip()
        if s.get("user"):
            headers["Authorization"] = "Basic " + base64.b64encode(f"{s['user']}:{s.get('password') or ''}".encode()).decode()
        if any("\n" in v or "\r" in v for v in headers.values()):
            raise SourceError("A header can't hold a line break. Check the value that comes from the environment.")
        self.fixed = {str(k): str(v) for k, v in (s.get("params") or {}).items()}
        self.http = ReadOnlyHttp(
            str(s["base_url"]),
            allow=self.rules,
            headers=headers,
            params=self.fixed,
            secrets=[*self.secrets, *headers.values(), *self.fixed.values()],
        )
        self.paging = s.get("paging") or {}

    async def _close(self) -> None:
        await self.http.close()

    async def _get(self, arguments: dict[str, Any], most: int) -> Found:
        path, params = arguments["path"], dict(arguments.get("params") or {})
        if "?" in path:
            raise SourceError("Leave the '?' and what follows out of 'path', and give it as 'params'.")
        if taken := set(params) & set(self.fixed):
            raise SourceError(f"The parameter '{taken.pop()}' is set by the settings of this source.")
        out: Records = []
        seen: set[str] = set()
        size = 0
        reply = await self.http.get(path, params)
        for _ in range(MOST_PAGES):
            body = self._body(reply, most)
            rows = _records(body, arguments.get("rows") or self.settings.get("rows"), most)
            out += rows
            size += len(reply.body)
            following, more = self._next(reply, body, params, rows)
            if len(out) >= most or following is None or str(following) in seen:
                return out, more
            seen.add(str(following))
            if size > MOST_READ:
                return out, True, f"Only the first {len(out)} rows, as the pages are larger than {MOST_READ // 1_000_000} MB together"
            if isinstance(following, str):
                try:
                    reply = await self.http.follow(following)
                except Refused as exc:                                      # GitHub, for one, gives the next page under another path
                    return out, True, f"Only the first {len(out)} rows, as the next page wasn't read. {str(exc).rstrip('.')}"
            else:
                params |= following
                reply = await self.http.get(path, params)
        return out, True

    @staticmethod
    def _body(reply: Reply, most: int) -> Any:
        if "csv" not in reply.headers.get("content-type", ""):
            return reply.json()
        lines = csv.reader(io.StringIO(reply.text.removeprefix("\ufeff")))
        try:
            names = next(lines, [])
            if len(names) > MOST_COLUMNS:
                raise SourceError(f"The answer has {len(names):,} columns, and Querion reads at most {MOST_COLUMNS:,}.")
            return [{k: _cell(v) for k, v in zip(names, line)} for line in itertools.islice(filter(None, lines), most)]
        except csv.Error:
            raise SourceError("The answer isn't a readable CSV table.") from None

    def _next(self, reply: Reply, body: Any, params: Mapping[str, Any], rows: Records) -> tuple[str | dict[str, Any] | None, bool]:
        """The next page as an address or as parameters, and whether the API says that there is more."""
        name = self.paging.get("param")
        if name and self.paging.get("next"):
            value = dig(body, str(self.paging["next"]))
            return ({str(name): value}, True) if value and rows else (None, False)
        if name:                                                            # a page number, or with 'step' an offset
            step = int(self.paging.get("step") or 1)
            first = int(self.paging.get("start") or (1 if step == 1 else 0))
            return ({str(name): int(params.get(name, first)) + step}, True) if rows else (None, False)
        if reply.next_link:
            return reply.next_link, True
        for place in _NEXT if isinstance(body, Mapping) else ():
            value = dig(body, place)
            if isinstance(value, str) and value.startswith(("http://", "https://", "/")):
                return value, True
        return None, isinstance(body, Mapping) and any(body.get(k) is True for k in _MORE)

    async def _facts(self) -> tuple[str, bool | None, str]:
        about = f"{self.http.host}, {len(self.rules)} allowed {'path' if len(self.rules) == 1 else 'paths'}."
        fixed = str(self.settings.get("check_path") or next((r for r in self.rules if r.startswith("/") and "*" not in r), ""))
        if fixed:
            await self.http.get(fixed)
            about += f" {fixed} answered."
        else:
            about += " Nothing was read, as every path needs a value. Set 'check_path' to one that can be tried."
        return f"{about} Querion sends only GET to the paths on the list. It can't see what the key itself may change.", None, ""


def _records(body: Any, place: Any = None, most: int = 1_000_000) -> Records:
    """The rows in an answer: the list that is asked for, or the one that stands where lists of rows usually do."""
    if place:
        body = dig(body, str(place))
        if body is None:
            raise SourceError(f"The answer has nothing at '{place}'.")
    elif isinstance(body, Mapping):
        found = next((body[k] for k in _ROWS if isinstance(body.get(k), list)), None)
        if found is None:
            inner = next((body[k] for k in _ROWS if isinstance(body.get(k), Mapping)), None)
            lists = [v for part in (body, inner or {}) for v in part.values() if isinstance(v, list) and v and isinstance(v[0], Mapping)]
            found = lists[0] if len(lists) == 1 else None
        if found is None and any(isinstance(body.get(k), list) for k in _ROWS):
            found = []
        body = body if found is None else found
    if isinstance(body, Mapping):
        return [flat(body)]
    if not isinstance(body, list):
        return [] if body is None else [{"value": body}]
    return [flat(one) if isinstance(one, Mapping) else {"value": one} for one in body[:most]]


def _cell(text: Any) -> Any:
    """Numbers in a CSV answer become numbers, except codes such as 007."""
    if not isinstance(text, str) or not text:
        return text or None
    digits = text.lstrip("-")
    if digits.isdecimal() and digits.isascii() and (digits == "0" or not digits.startswith("0")) and len(digits) < 18:
        return int(text)
    whole, dot, part = digits.partition(".")
    if dot and whole.isdecimal() and part.isdecimal() and text.isascii() and (whole == "0" or not whole.startswith("0")):
        return float(text)
    return text
