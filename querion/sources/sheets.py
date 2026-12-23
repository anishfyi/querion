"""Google Sheets that answer SQL, one table for each tab.

    - name: targets
      kind: sheets
      sheet: https://docs.google.com/spreadsheets/d/...        # the link from the browser
      credentials: google-key.json                             # not needed for a sheet that anyone with the link may see
      tabs: [Targets, Costs]                                   # optional

The tabs are copied into a private DuckDB file, and read again when the copy is older than
`refresh_minutes` (5 when not set).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
from collections import Counter
from collections.abc import Sequence
from typing import Any
from urllib.parse import unquote, urlsplit

from querion.guard.http import HttpError, ReadOnlyHttp
from querion.sources._apart import Job, Made, read_apart, take
from querion.sources._common import unique
from querion.sources._duck import load_rows, table_name
from querion.sources._errors import fault
from querion.sources._reading import tidy_rows
from querion.sources._snapshot import Loader, Snapshot
from querion.sources._tokens import google, google_email
from querion.sources.base import SourceError

SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
LARGEST = 100_000_000
_LINK = re.compile(r"/spreadsheets/d/(e/)?([A-Za-z0-9_-]{20,})")
_NO_NAME = re.compile(r"(sheet|tabelle|tabellenblatt|feuille|hoja|foglio|planilha|página|blad)\s*\d*", re.I)
_START = dt.datetime(1899, 12, 30)          # Google counts days from here

Tab = tuple[str, list[str], list[list[Any]]]


class Sheets(Snapshot):
    kind = "sheets"
    proof = "The link way was tried with a public Google Sheet. The service account way is tested against a stand-in, not the real service"

    files_host = ".googleusercontent.com"

    def __init__(self, name: str, settings: dict[str, Any]) -> None:
        super().__init__(name, settings)
        self.every = float(settings.get("refresh_minutes") or 5) * 60
        self.title = ""
        self.count = 0

    async def _open(self) -> None:
        s = self.settings
        given = str(s.get("sheet") or s.get("url") or "")
        found = _LINK.search(given)
        self.id = found[2] if found else given
        self.published = bool(found and found[1])
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,}", self.id):
            raise SourceError("Set 'sheet' to the link of the Google Sheet, as it stands in the browser.")
        if self.published and s.get("credentials"):
            raise SourceError("This is the link of a published copy. With 'credentials', use the link of the sheet itself.")
        self.token = google(s, SCOPE) if s.get("credentials") else None
        if self.token:
            base = f"/v4/spreadsheets/{self.id}"
            self.http = ReadOnlyHttp(
                str(s.get("endpoint") or "https://sheets.googleapis.com"),
                headers=self.token.headers,
                secrets=self.secrets,
                allow=[base, f"{base}/values:batchGet"],
                largest=LARGEST,
            )
        else:
            self.path = f"/spreadsheets/d/e/{self.id}/pub" if self.published else f"/spreadsheets/d/{self.id}/export"
            self.http = ReadOnlyHttp(str(s.get("endpoint") or "https://docs.google.com"), allow=[self.path], largest=LARGEST)
        await super()._open()

    async def _close(self) -> None:
        await super()._close()
        await self.http.close()

    async def _changed(self) -> bool:
        return True

    async def _fill(self, loader: Loader) -> None:
        if self.token:
            tabs = await self._by_key()
            names = self._names([title for title, _, _ in tabs])

            def work() -> None:
                for title, columns, rows in tabs:
                    if title in names:
                        load_rows(loader.db, names[title], columns, rows, about=self._about(title))
        else:
            made = await self._by_link()
            names = self._names([part.title for part in made.tables])
            for part in made.tables:
                part.name, part.about = names.get(part.title, ""), self._about(part.title)
            made.tables[:] = [part for part in made.tables if part.name]

            def work() -> None:
                take(loader.db, made)
                made.clear()
        await asyncio.to_thread(work)
        self.count = len(names)

    def _names(self, titles: list[str]) -> dict[str, str]:
        """The table for each tab that is wanted."""
        wanted = [str(t) for t in self.settings.get("tabs") or []]
        missing = [t for t in wanted if t not in titles]
        if missing:
            raise SourceError(f"The sheet has no tab '{missing[0]}' with rows. It has: {', '.join(titles) or 'none'}.")
        chosen = [t for t in titles if not wanted or t in wanted]
        if not chosen:
            raise SourceError("The sheet has no rows.")
        if len(chosen) == 1 and _NO_NAME.fullmatch(chosen[0]):               # "Sheet1" says nothing
            return {chosen[0]: table_name(self.title or self.name)}
        return dict(zip(chosen, unique(table_name(t) for t in chosen)))

    def _about(self, title: str) -> str:
        return f"The tab {title} of the Google Sheet {self.title or self.name}"

    async def _by_key(self) -> list[Tab]:
        """Values come without their format, so the kind of each column is asked for apart from them. Else a date would be a number."""
        path = f"/v4/spreadsheets/{self.id}"
        try:
            about = (await self.http.get(path, {"fields": "properties(title),sheets(properties(title,hidden,sheetType))"})).json()
            self.title = about["properties"]["title"]
            titles = [
                p["title"]
                for p in (s["properties"] for s in about.get("sheets") or [])
                if not p.get("hidden") and p.get("sheetType", "GRID") == "GRID"
            ]
            if self.settings.get("tabs"):
                titles = [t for t in titles if t in self.settings["tabs"]] or titles
            places = ["'" + t.replace("'", "''") + "'" for t in titles]
            values, kinds = await asyncio.gather(
                self.http.get(
                    f"{path}/values:batchGet",
                    {
                        "ranges": places,
                        "majorDimension": "ROWS",
                        "valueRenderOption": "UNFORMATTED_VALUE",
                        "dateTimeRenderOption": "SERIAL_NUMBER",
                    },
                    timeout=60,
                ),
                self.http.get(
                    path,
                    {
                        "ranges": [f"{p}!1:30" for p in places],
                        "fields": "sheets(properties(title),data(rowData(values(effectiveFormat(numberFormat(type))))))",
                    },
                    timeout=60,
                ),
            )
        except HttpError as exc:
            who = google_email(self.settings)
            if exc.status in (403, 404) and who:
                raise fault(
                    "Google doesn't let Querion read this sheet. Share it with the service account of this source as a viewer, and turn on "
                    "the Google Sheets API in the Cloud project of that account.", f"The account is {who}."
                ) from None
            raise
        formats = {s["properties"]["title"]: s.get("data") or [] for s in kinds.json().get("sheets") or []}
        out: list[Tab] = []
        for title, part in zip(titles, values.json().get("valueRanges") or []):
            rows = part.get("values") or []
            table = await asyncio.to_thread(_dated, rows, formats.get(title) or [])
            if table:
                out.append((title, *table))
        return out

    async def _by_link(self) -> Made:
        """The Excel export holds every tab with its types. Google serves it from another host, which is followed once, as no
        credential is sent."""
        try:
            reply = await self.http.get(self.path, {"output": "xlsx"} if self.published else {"format": "xlsx"}, timeout=60)
        except HttpError as exc:
            to = urlsplit(exc.location)
            if not self._leads_to_files(exc.location):
                raise SourceError("Google asks for a sign-in to see this sheet. Share it with anyone who has the link, "
                                  "or set 'credentials' to the key of a service account and share the sheet with its address.") from None
            http = ReadOnlyHttp(f"{to.scheme}://{to.netloc}", allow=["/**"], largest=LARGEST)
            try:
                reply = await http.get(to.path + (f"?{to.query}" if to.query else ""), timeout=60)
            finally:
                await http.close()
        found = re.search(r"filename\*=UTF-8''([^;]+)", reply.headers.get("content-disposition", ""))
        self.title = unquote(found[1]).removesuffix(".xlsx") if found else self.name

        path = self.folder / "sheet.xlsx"
        try:
            await asyncio.to_thread(path.write_bytes, reply.body)
            made = (await read_apart([Job([path], "tab")], self.folder))[0]
        finally:
            path.unlink(missing_ok=True)
        if made.fault:
            made.clear()
            raise SourceError(made.fault.replace(path.name, "The Google Sheet"))
        return made

    def _leads_to_files(self, address: str) -> bool:
        """Whether a redirect goes to Google's host for files, over a line as safe as the one before."""
        to = urlsplit(address)
        return to.scheme == urlsplit(self.http.origin).scheme and (to.hostname or "").endswith(self.files_host)

    async def _facts(self) -> tuple[str, bool | None, str]:
        await self._refresh()
        about = f"The Google Sheet {self.title}, {self.count} {'tab' if self.count == 1 else 'tabs'}."
        if self.token and not self.token.limited:
            return f"{about} This sign-in isn't limited to reading. Use the key of a service account.", None, ""
        return f"{about} It is only read.", False, ""


def _dated(rows: list[list[Any]], data: Sequence[dict[str, Any]]) -> tuple[list[str], list[list[Any]]] | None:
    """Turn the day numbers of date columns into dates, then find the header."""
    seen: dict[int, Counter[str]] = {}
    for at, line in enumerate((data[0].get("rowData") if data else None) or []):
        for column, cell in enumerate(line.get("values") or []):
            if at < len(rows) and column < len(rows[at]) and _number(rows[at][column]):
                seen.setdefault(column, Counter())[((cell.get("effectiveFormat") or {}).get("numberFormat") or {}).get("type", "")] += 1
    for column, kinds in seen.items():
        kind = kinds.most_common(1)[0][0]
        if kind in ("DATE", "DATE_TIME", "TIME"):
            for row in rows:
                if column < len(row) and _number(row[column]):
                    row[column] = _moment(kind, row[column])
    return tidy_rows(rows)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _moment(kind: str, days: float) -> Any:
    try:
        moment = _START + dt.timedelta(seconds=round(days * 86400, 3))
    except OverflowError:
        return None
    return moment.date() if kind == "DATE" else moment.time() if kind == "TIME" and days < 1 else moment
