"""What the business APIs share: a list of typed reads, days as arguments, amounts in whole money, and paging."""

from __future__ import annotations

import asyncio
import datetime as dt
import decimal
import re
import time
from abc import abstractmethod
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from querion.sources._common import mask, short, table_of
from querion.sources._errors import Discreet, for_owner
from querion.sources.base import Action, Check, Source, SourceError
from querion.types import Table

Records = list[dict[str, Any]]
Found = tuple[Any, ...]                     # the rows, whether there are more, and sometimes a note about them

FROM = {"type": "string", "format": "date", "description": "First day, as YYYY-MM-DD."}
TO = {"type": "string", "format": "date", "description": "Last day, as YYYY-MM-DD. This day is included."}
DAYS = {"from": FROM, "to": TO}

# Card and payment companies count in the smallest coin of a currency.
_WHOLE = frozenset("bif clp djf gnf jpy kmf krw mga pyg rwf vnd vuv xaf xof xpf".split())
_THOUSANDTHS = frozenset("bhd iqd jod kwd lyd omr tnd".split())


@dataclass(frozen=True)
class Read:
    """One thing an API can be asked. `run` gets the arguments and the number of rows that are wanted."""

    name: str
    about: str
    run: Callable[[dict[str, Any], int], Awaitable[Found]]
    arguments: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    needed: tuple[str, ...] = ()

    @property
    def schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {k: dict(v) for k, v in self.arguments.items()},
            "required": list(self.needed),
            "additionalProperties": False,
        }


class ApiSource(Source):
    proof: str = ""                         # one honest line: how this source was tested
    read_only_login: str = ""               # how to make a key that can only read

    def __init__(self, name: str, settings: dict[str, Any]) -> None:
        super().__init__(name, settings)
        self._said = Discreet(name, settings)
        self.secrets = self._said.secrets
        try:
            self.zone = ZoneInfo(str(settings.get("timezone") or "UTC"))
        except (ZoneInfoNotFoundError, ValueError):
            raise SourceError(f"'{settings['timezone']}' isn't a time zone. Write it like Asia/Kolkata.") from None
        self.reads = {r.name: r for r in self._reads()}
        self._opening = asyncio.Lock()
        self._opened = False

    @abstractmethod
    def _reads(self) -> list[Read]: ...

    @abstractmethod
    async def _open(self) -> None: ...

    @abstractmethod
    async def _close(self) -> None: ...

    @abstractmethod
    async def _facts(self) -> tuple[str, bool | None, str]:
        """What was reached, whether the key can write, and what it can write."""

    async def open(self) -> None:
        async with self._opening:
            if not self._opened:
                try:
                    await self._open()
                except SourceError as exc:
                    raise self._said(exc) from None
                self._opened = True

    async def close(self) -> None:
        async with self._opening:
            if self._opened:
                self._opened = False
                await self._close()

    async def check(self) -> Check:
        try:
            await self.open()
            async with asyncio.timeout(45):
                about, can_write, writes = await self._facts()
        except TimeoutError:
            return Check(False, f"{self.name} took longer than 45 seconds to answer.")
        except SourceError as exc:
            return Check(False, for_owner(self._said(exc)))
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            return Check(False, f"{self.name} answered in a form that Querion doesn't know ({type(exc).__name__}).")
        if can_write:
            about += f" This key can also change data: {writes}. Querion only reads, but keep the key safe. {self.read_only_login}"
        return Check(True, short(mask(about, self.secrets)).strip(), can_write)

    def actions(self) -> list[Action]:
        return [Action(r.name, r.about, r.schema) for r in self.reads.values()]

    async def fetch(self, action: str, arguments: dict[str, Any], *, limit: int, timeout: float) -> Table:
        read = self.reads.get(action)
        if not read:
            raise SourceError(f"{self.name} has no read called '{action}'. It has: {', '.join(self.reads)}.")
        arguments = checked(arguments, read.schema)
        await self.open()
        start = time.perf_counter()
        try:
            async with asyncio.timeout(timeout):
                records, more, *note = await read.run(arguments, limit + 1)
        except TimeoutError:
            raise SourceError(f"{self.name} took longer than {timeout:g} seconds. Ask for a shorter period.") from None
        except SourceError as exc:
            raise self._said(exc) from None
        except (KeyError, TypeError, ValueError, IndexError, RecursionError) as exc:
            raise SourceError(f"{self.name} answered in a form that Querion doesn't know ({type(exc).__name__}).") from exc
        asked = " ".join([self.kind, action, *(f"{k}={v}" for k, v in arguments.items())])
        if note and note[0]:
            asked += f"\nNote: {note[0]}."
        return table_of(records, limit, source=self.name, query=asked, seconds=time.perf_counter() - start, more=more)

    def between(self, arguments: Mapping[str, Any]) -> tuple[dt.datetime | None, dt.datetime | None]:
        """The moments at which the first day begins and the last day is over, in the time zone of the business."""
        first, last = arguments.get("from"), arguments.get("to")
        if first and last and first > last:
            raise SourceError(f"'from' ({first}) is after 'to' ({last}).")
        start = dt.datetime.combine(first, dt.time(), self.zone) if first else None
        end = dt.datetime.combine(last + dt.timedelta(days=1), dt.time(), self.zone) if last else None
        return start, end

    def moment(self, seconds: Any) -> dt.datetime | None:
        """Unix time as a moment in the time zone of the business. Some APIs write 0 for nothing."""
        return dt.datetime.fromtimestamp(int(seconds), self.zone) if seconds else None


_KINDS: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


def checked(arguments: Mapping[str, Any] | None, schema: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments with days as dates, or an error that says what to change. Empty ones are left out."""
    known = schema["properties"]
    given = {k: v for k, v in (arguments or {}).items() if v is not None and v != "" and v != []}
    if strange := sorted(set(given) - set(known)):
        raise SourceError(f"There is no argument '{strange[0]}'. The arguments are: {', '.join(known) or 'none'}.")
    if missing := [n for n in schema.get("required", []) if n not in given]:
        raise SourceError(f"The argument '{missing[0]}' is missing.")
    return {name: _one(name, value, known[name]) for name, value in given.items()}


def _one(name: str, value: Any, rule: Mapping[str, Any]) -> Any:
    kind = rule.get("type", "string")
    if kind in ("integer", "number") and isinstance(value, str) and re.fullmatch(r"-?\d+(\.\d+)?", value):
        value = float(value) if "." in value else int(value)
    if kind == "string" and isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if kind == "array" and isinstance(value, str):
        value = [value]
    if not isinstance(value, _KINDS[kind]) or (isinstance(value, bool) and kind != "boolean"):
        raise SourceError(f"The argument '{name}' should be {'an' if kind[0] in 'aio' else 'a'} {kind}.")
    if kind == "array":
        if len(value) > rule.get("maxItems", 100):
            raise SourceError(f"The argument '{name}' can hold at most {rule['maxItems']} values.")
        return [_one(name, v, rule.get("items") or {}) for v in value]
    if "enum" in rule and value not in rule["enum"]:
        raise SourceError(f"The argument '{name}' should be one of: {', '.join(map(str, rule['enum']))}.")
    if rule.get("format") == "date":
        try:
            return dt.date.fromisoformat(value[:10])
        except ValueError:
            raise SourceError(f"The argument '{name}' should be a day, as in 2026-12-31.") from None
    if "pattern" in rule and not re.fullmatch(rule["pattern"], value):
        raise SourceError(f"The argument '{name}' doesn't look right. {rule.get('description', '')}".strip())
    if "minimum" in rule and value < rule["minimum"] or "maximum" in rule and value > rule["maximum"]:
        raise SourceError(f"The argument '{name}' should be between {rule.get('minimum', 'any')} and {rule.get('maximum', 'any')}.")
    return value


def money(amount: Any, currency: Any) -> decimal.Decimal | None:
    """An amount in the smallest coin (1999, usd) as people write it (19.99)."""
    if amount is None or amount == "":
        return None
    code = str(currency or "").lower()
    places = 0 if code in _WHOLE else 3 if code in _THOUSANDTHS else 2
    return decimal.Decimal(str(amount)).scaleb(-places)


def dig(record: Any, path: str) -> Any:
    """`card.brand` inside a nested record, or nothing."""
    for step in path.split("."):
        if isinstance(record, Mapping):
            record = record.get(step)
        elif isinstance(record, list) and step.isdigit() and int(step) < len(record):
            record = record[int(step)]
        else:
            return None
    return record


def chosen(record: Mapping[str, Any], columns: str) -> dict[str, Any]:
    """Columns written as `id status brand=card.brand`. A name with a path keeps its own name."""
    out = {}
    for column in columns.split():
        name, _, path = column.partition("=")
        out[name] = dig(record, path or name)
    return out


async def paged(page: Callable[[Any], Awaitable[tuple[Records, Any]]], most: int, start: Any = None) -> Found:
    """Ask for page after page until there are enough rows. `page` gives rows and the start of the next page."""
    out: Records = []
    while True:
        rows, start = await page(start)
        out += rows
        if len(out) >= most or start is None:
            return out, start is not None


async def side_by_side(parts: Iterable[Awaitable[Found]], most: int) -> Found:
    """Several periods read at the same time, put behind each other in the order they are given."""
    out: Records = []
    more = False
    for rows, rest in await asyncio.gather(*parts):
        if not more:                                                        # a gap would look like a drop in sales
            out += rows
        more = more or rest
    return out, more or len(out) > most


def slices(start: dt.datetime, end: dt.datetime, count: int) -> Sequence[tuple[dt.datetime, dt.datetime]]:
    """A period in equal parts, the newest first."""
    step = (end - start) / count
    edges = [start + step * i for i in range(count)] + [end]
    return list(zip(edges[:-1], edges[1:]))[::-1]
