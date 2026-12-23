"""What every data source does. A source can only read.

Add one by subclassing Source and listing it in KINDS in `querion/sources/__init__.py`.
SQL sources get text that `querion.guard.sql` has already parsed and allowed, and must
still open a read-only session of their own. Never trust a single layer.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from querion.types import Table


class SourceError(RuntimeError):
    """Something a person can act on. The message never holds a credential."""


@dataclass
class ColumnInfo:
    name: str
    type: str
    nullable: bool = True
    about: str = ""
    samples: list[Any] = field(default_factory=list)


@dataclass
class Link:
    """A foreign key, or a join that Querion found: columns here point at another table."""

    columns: list[str]
    table: str
    to: list[str]


@dataclass
class TableInfo:
    name: str                       # as it is written in SQL, with a schema when needed
    columns: list[ColumnInfo]
    keys: list[str] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    rows: int | None = None         # an estimate is fine
    about: str = ""
    newest: str = ""                # latest value of the main date column, when cheap to know


@dataclass
class Check:
    ok: bool
    detail: str = ""
    can_write: bool | None = None   # True is a fault, except for apps that offer no read-only key


@dataclass
class Action:
    """One allowed read on an API or an MCP server."""

    name: str
    about: str
    parameters: dict[str, Any]      # JSON Schema of the arguments


class Source(ABC):
    kind: str = ""
    dialect: str = ""               # sqlglot dialect; empty when it does not speak SQL
    proof: str = ""                 # one honest line: how this source was tested
    read_only_login: str = ""       # how to make a login or key that can only read

    def __init__(self, name: str, settings: dict[str, Any]) -> None:
        self.name = name
        self.settings = settings
        self.about: str = settings.get("about", "")

    async def open(self) -> None:  # noqa: B027
        """Connect and keep the connection warm. Called once."""

    async def close(self) -> None:  # noqa: B027
        """Let go of everything."""

    @abstractmethod
    async def check(self) -> Check: ...

    async def tables(self) -> list[TableInfo]:
        """For SQL sources: what is there."""
        return []

    def stored(self, column: str) -> str:
        """The exact name of a column in the database, when `tables` shows it in another way."""
        return column

    async def query(self, sql: str, *, limit: int, timeout: float) -> Table:
        """Run one read. Return at most `limit` rows and set `truncated` when there were more."""
        raise SourceError(f"{self.name} does not take SQL")

    def actions(self) -> list[Action]:
        """For APIs and MCP servers: the reads it offers."""
        return []

    async def fetch(self, action: str, arguments: dict[str, Any], *, limit: int, timeout: float) -> Table:
        """Run one allowed read and return it as rows."""
        raise SourceError(f"{self.name} has no such read")
