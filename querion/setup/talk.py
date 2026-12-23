"""Questions in the terminal.

`Talk` asks a person. `Quiet` is for servers and scripts: it takes the default, and says
which answer is missing when there is none. The rest of setup doesn't know which one it has.
"""

from __future__ import annotations

import asyncio
import getpass
import sys
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from rich.console import Console
from rich.padding import Padding
from rich.rule import Rule
from rich.text import Text

T = TypeVar("T")
GOLD = "#b8893f"  # readable on a black and on a white terminal
WIDEST = 88


class Stopped(Exception):
    """The person pressed Control-C or closed the input."""


class NeedsAnswer(Exception):
    """A question without a default, and nobody there to answer it."""


@dataclass(frozen=True)
class Option:
    key: str
    label: str
    hint: str = ""


class Talk:
    """A conversation with a person at a terminal."""

    asks = True

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console(highlight=False)
        if self.console.width > WIDEST:
            self.console.width = WIDEST

    # Saying

    def title(self, text: str, place: str = "") -> None:
        self.console.print()
        head = Text(f"{place}  ", style="dim") if place else Text()
        self.console.print(Rule(Text.assemble(head, (text, f"bold {GOLD}")), align="left", style="dim", characters="─"))
        self.console.print()

    def say(self, text: str = "") -> None:
        self.console.print(Text(text))

    def note(self, text: str) -> None:
        self.console.print(Text(text, style="dim"))

    def good(self, text: str) -> None:
        self._marked("✓", "green", text)

    def warn(self, text: str) -> None:
        self._marked("!", f"bold {GOLD}", text)

    def bad(self, text: str) -> None:
        self._marked("✗", "bold red", text)

    def _marked(self, mark: str, style: str, text: str) -> None:
        from rich.table import Table

        grid = Table.grid(padding=(0, 1))
        grid.add_row(Text(mark, style=style), Text(text))
        self.console.print(grid)
        if self.asks:
            self.console.print()

    def steps(self, lines: Sequence[str]) -> None:
        from rich.table import Table

        grid = Table.grid(padding=(0, 1))
        for n, line in enumerate(lines, 1):
            grid.add_row(Text(f"{n}.", style=GOLD), Text(line))
        self.console.print(Padding(grid, (0, 0, 0, 1)))

    def code(self, text: str) -> None:
        """Something to copy. It is never wrapped, so that a copied line stays one line."""
        self.console.print()
        for line in text.strip("\n").splitlines():
            self.console.print(Text(f"  {line}", style="bold"), soft_wrap=True, no_wrap=True, overflow="ignore", crop=False)
        self.console.print()

    # Asking

    def ask(
        self, question: str, default: str = "", *, hidden: bool = False, optional: bool = False, check: Callable[[str], str] | None = None
    ) -> str:
        """One line. `check` returns the tidy value, or raises ValueError with what is wrong."""
        while True:
            line = Text(question)
            if default:
                line.append(f"  [{default}]", style="dim")
            elif optional and "press enter" not in question.lower():
                line.append("  (press Enter to skip)", style="dim")
            self.console.print(line)
            given = self._read(hidden).strip() or default
            if not given and not optional:
                self.warn("This one is needed.")
                continue
            if given and check:
                try:
                    given = check(given)
                except ValueError as exc:
                    self.warn(str(exc))
                    continue
            if hidden and given:
                self.note(f"  {len(given)} characters taken. They aren't shown.")
            self.console.print()
            return given

    def yes(self, question: str, default: bool = True) -> bool:
        while True:
            self.console.print(Text(question).append("  [Y/n]" if default else "  [y/N]", style="dim"))
            given = self._read().strip().lower()
            if given in ("", "y", "yes", "n", "no"):
                self.console.print()
                return default if not given else given.startswith("y")
            self.warn("Please answer y or n.")

    def choose(self, question: str, options: Sequence[Option], default: str = "") -> str:
        """The key of one option, picked by its number or by its name."""
        self._list(question, options)
        named = next((str(n) for n, o in enumerate(options, 1) if o.key == default), "")
        while True:
            self.console.print(Text("Type its number", style="dim").append(f"  [{named}]" if named else "", style="dim"))
            found = self._picked(self._read().strip() or named, options)
            if found:
                self.console.print()
                return found
            self.warn(f"Type a number from 1 to {len(options)}.")

    def choose_many(self, question: str, options: Sequence[Option]) -> list[str]:
        self._list(question, options)
        while True:
            self.console.print(Text("Type one or more numbers, for example 1 3, or press Enter for none", style="dim"))
            given = self._read().replace(",", " ").split()
            found = [self._picked(word, options) for word in given]
            if all(found):
                self.console.print()
                return list(dict.fromkeys(f for f in found if f))
            self.warn(f"Type numbers from 1 to {len(options)}, with spaces between them.")

    def pause(self, text: str) -> None:
        self.console.print(Text(text, style="dim"))
        self._read()

    def _list(self, question: str, options: Sequence[Option]) -> None:
        from rich.table import Table

        self.console.print(Text(question))
        grid = Table.grid(padding=(0, 1))
        for n, option in enumerate(options, 1):
            grid.add_row(Text(f"{n:>3}", style=GOLD), Text(option.label), Text(f" {option.hint}", style="dim"))
        self.console.print(grid)

    @staticmethod
    def _picked(given: str, options: Sequence[Option]) -> str:
        if given.isdigit() and 1 <= int(given) <= len(options):
            return options[int(given) - 1].key
        return next((o.key for o in options if given.lower() in (o.key.lower(), o.label.lower())), "")

    def _read(self, hidden: bool = False) -> str:
        try:
            self.console.file.flush()
            if hidden:
                return getpass.getpass("> ")
            return input("> ")
        except (EOFError, KeyboardInterrupt):
            self.console.print()
            raise Stopped from None

    # Working

    def working(self, text: str, work: Coroutine[Any, Any, T]) -> T:
        """Do something that takes a moment, with a sign that it goes on."""
        with self.console.status(Text(text), spinner="dots", spinner_style=GOLD):
            return asyncio.run(work)

    def watching(self, text: str, work: Callable[[Callable[[str], None]], Coroutine[Any, Any, T]]) -> T:
        """The same for longer work, which says what it is doing."""
        with self.console.status(Text(text), spinner="dots", spinner_style=GOLD) as status:
            return asyncio.run(work(lambda now: status.update(Text(now))))


class Quiet(Talk):
    """Nobody to ask: takes defaults and prints plain lines."""

    asks = False

    def ask(
        self, question: str, default: str = "", *, hidden: bool = False, optional: bool = False, check: Callable[[str], str] | None = None
    ) -> str:
        if default:
            return check(default) if check else default
        if optional:
            return ""
        raise NeedsAnswer(question)

    def yes(self, question: str, default: bool = True) -> bool:
        return default

    def choose(self, question: str, options: Sequence[Option], default: str = "") -> str:
        if default == "again":  # the same answers would fail again, for ever
            raise ValueError("Nobody is here to correct this. A person can do it with the same command in a terminal of their own.")
        if default:
            return default
        raise NeedsAnswer(question)

    def choose_many(self, question: str, options: Sequence[Option]) -> list[str]:
        return []

    def pause(self, text: str) -> None: ...

    def working(self, text: str, work: Coroutine[Any, Any, T]) -> T:
        self.note(text)
        return asyncio.run(work)

    def watching(self, text: str, work: Callable[[Callable[[str], None]], Coroutine[Any, Any, T]]) -> T:
        self.note(text)
        return asyncio.run(work(self.note))


def here() -> bool:
    """Whether a person can answer."""
    return sys.stdin.isatty() and sys.stdout.isatty()
