"""`querion doctor`: looks at each part of the installation, says how it is in plain words, and how to fix it."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table
from rich.text import Text

from querion import __version__
from querion.config import Config, ConfigError
from querion.setup import packages
from querion.setup.book import tidy
from querion.setup.keys import without_value
from querion.setup.talk import GOLD
from querion.web import lock
from querion.web.port import answers, on_port

MARKS = {"ok": ("✓", "green"), "warn": ("!", f"bold {GOLD}"), "bad": ("✗", "bold red"), "off": ("·", "dim")}


@dataclass(frozen=True)
class Finding:
    part: str
    state: str  # "ok", "warn", "bad", or "off" for what isn't used
    words: str
    fix: str = ""

    @property
    def person(self) -> bool:
        """The fix asks for something that only a person knows, so a script or a coding agent can't do it."""
        return bool(re.match(r"querion (setup --(?!answers|page|fastdive)|web\b)", self.fix))


async def examine(path: str | Path | None = None) -> list[Finding]:
    """Everything, at the same time. One part that breaks doesn't hide the others."""
    out = [Finding("Querion", "ok", f"Version {__version__} on Python {sys.version_info.major}.{sys.version_info.minor}.")]
    try:
        config = Config.load(path)
    except ConfigError as exc:
        return [*out, Finding("Settings", "bad", str(exc), "querion setup")]
    except Exception as exc:
        return [*out, Finding("Settings", "bad", f"The settings can't be read: {type(exc).__name__}.", "Compare the file with querion.example.yaml.")]
    out += _settings(config)
    jobs: list[tuple[str, Awaitable[list[Finding]]]] = [
        ("What thinks", _brain(config)),
        *((s.name, _source(config, s)) for s in config.sources),
        ("Meaning", _meaning(config)),
        *((_title(name), _chat(config, name)) for name in config.channels),
        ("Web page", _page(config)),
        ("Calls", _calls(config)),
    ]
    if not config.sources:
        out.append(Finding("Data", "bad", "No source is set up, so there is nothing to ask about.", "querion setup --source"))
    found = await asyncio.gather(*(job for _, job in jobs), return_exceptions=True)
    for (part, _), result in zip(jobs, found):
        if isinstance(result, BaseException):
            out.append(Finding(part, "bad", f"The check itself broke ({type(result).__name__}).", "Run querion -v doctor to see where."))
        else:
            out += result
    try:
        out += await _roles(config)  # after the sources, since some files can't be opened twice at once
    except Exception as exc:
        out.append(Finding("Roles", "bad", f"The check itself broke ({type(exc).__name__}).", "Run querion -v doctor to see where."))
    return [*out, *await asyncio.to_thread(_service, config), *_folder(config), *_fastdive()]


def _title(name: str) -> str:
    from querion.channels import TITLES

    return TITLES.get(name, name)


def _settings(config: Config) -> list[Finding]:
    place = tidy(config.path) if config.path else "the settings"
    out = []
    missing = list(getattr(config, "missing", []))
    if missing:
        out.append(
            Finding(
                "Settings",
                "bad",
                f"{place} asks for {', '.join(missing)}, and {'it has' if len(missing) == 1 else 'they have'} no value.",
                "querion setup --keys",
            )
        )
    try:
        _roles_of_chats(config)
    except Exception as exc:
        out.append(Finding("Settings", "bad", str(exc), "Correct it in the settings."))
    if not out:
        out.append(Finding("Settings", "ok", f"{place} is complete."))
    env = config.path.parent / ".env" if config.path else None
    if env and env.exists() and env.stat().st_mode & 0o077:
        out.append(Finding("Keys", "warn", f"Other users of this computer can read {tidy(env)}.", f"chmod 600 {env}"))
    return out


def _roles_of_chats(config: Config) -> None:
    from querion.channels.people import check_roles

    check_roles(config)


def _waits(config: Config, part: str, name: str) -> list[Finding]:
    """A part whose key has no value yet. Trying it would only bring a misleading error."""
    names = without_value(config, part, name)
    if not names:
        return []
    return [Finding(name if part == "sources" else _title(name), "bad", f"It waits for {', '.join(names)}.", "querion setup --keys")]


async def _brain(config: Config) -> list[Finding]:
    from querion.brain.claude_api import REFUSED
    from querion.setup.thinking import NOBODY, try_brain

    found = await try_brain(config.brain)
    if found.works:
        return [Finding("What thinks", "ok", found.words)]
    alone = not (config.channels or config.call or config.schedules or config.web.get("address") or config.web.get("host"))
    if alone and found.words == NOBODY:
        return [
            Finding("What thinks", "off", "There is no Claude API key, so Querion works only inside your own Claude Code.", "querion setup --brain")
        ]
    fix = "querion setup --brain"
    if found.words == NOBODY and config.missing:
        fix = "querion setup --keys"
    elif found.words == REFUSED:
        fix = "querion setup --keys ANTHROPIC_API_KEY"
    return [Finding("What thinks", "bad", found.words, fix)]


async def _source(config: Config, source: Any) -> list[Finding]:
    from querion.setup.data import try_source

    part = source.name
    if waits := _waits(config, "sources", part):
        return waits
    found = await try_source(source.name, source.kind, source.settings, config.path.parent if config.path else Path.cwd())
    if not found.works:
        return [
            Finding(
                part, "bad", found.words, packages.shown(found.needs) if found.needs else "Correct it in the settings, or run querion setup --source."
            )
        ]
    if found.can_write:
        words = found.words if "change data" in found.words else f"{found.words} Its login can change data."
        return [Finding(part, "warn", words, f"querion setup --read-only {source.name}")]
    return [Finding(part, "ok", found.words)]


async def _roles(config: Config) -> list[Finding]:
    """A rule with a typing mistake hides nothing, and nobody would notice."""
    if not any(r.tables or r.hide for r in config.roles.values()) or not config.sources:
        return []
    from querion.library import Library

    library = Library(config)
    try:
        idle = await library.idle_rules()
        down = [name for name in library.shelves if library.fault(name)]
    finally:
        await library.close()
    if down:
        words = f"The rules for {', '.join(down)} couldn't be compared with the data, because it can't be reached."
        return [Finding("Roles", "warn", words, "Run querion doctor again when it answers."), *_idle(idle)]
    if not idle:
        return [Finding("Roles", "ok", "Every rule about what a role may see matches something.")]
    return _idle(idle)


def _idle(rules: list[str]) -> list[Finding]:
    return [Finding("Roles", "bad" if "`hide:" in rule else "warn", rule, "Correct it under people.roles in the settings.") for rule in rules]


async def _meaning(config: Config) -> list[Finding]:
    if not config.sources or not packages.has("querion.mind.meaning"):
        return []
    from querion.mind.meaning import Meaning

    meaning = await asyncio.to_thread(Meaning.from_config, config)
    metrics = list(getattr(meaning, "metrics", []))
    if not metrics:
        return [
            Finding(
                "Meaning", "warn", "Querion hasn't learned what your numbers mean yet. It works, but answers get better with it.", "querion learn"
            )
        ]
    guesses = sum(1 for m in metrics if not m.confirmed)
    words = f"{len(metrics)} {'metric' if len(metrics) == 1 else 'metrics'}"
    if guesses:
        return [Finding("Meaning", "warn", f"{words}, and nobody has confirmed {guesses} of them.", "querion web, then Metrics")]
    return [Finding("Meaning", "ok", f"{words}, all confirmed.")]


async def _chat(config: Config, name: str) -> list[Finding]:
    from querion.setup import chats

    part, settings = _title(name), config.channels[name] or {}
    if settings.get("on") is False:
        return [Finding(part, "off", "Switched off in the settings.")]
    if waits := _waits(config, "channels", name):
        return waits
    chat = chats.CHATS.get(name)
    if chat is None:
        return [Finding(part, "bad", f"There is no chat app called {name}.", f"It can be: {', '.join(chats.CHATS)}.")]
    if chat.module and not packages.has(chat.module):
        return [Finding(part, "bad", "It needs one more package.", packages.shown(f"querion[{name}]"))]
    if chat.address and not config.web.get("address") and not settings.get("socket_mode"):
        return [Finding(part, "bad", "It needs a public address, and there is none under web.address.", f"querion setup --chat {name}")]
    lacking = [
        f.key for f in chat.fields if not str(settings.get(f.key) or "").strip() and not (f.key == "client_secret" and settings.get("certificate"))
    ]
    if lacking:
        return [Finding(part, "bad", f"It lacks {', '.join(lacking)}.", f"querion setup --chat {name}")]
    works, words = await chats.hello(name, settings)
    return [Finding(part, "ok" if works else "bad", words, "" if works else f"querion setup --chat {name}")]


async def _page(config: Config) -> list[Finding]:
    try:
        door = lock.Door.of(config)
    except lock.LockError as exc:
        return [Finding("Web page", "bad", str(exc), "querion setup --password")]
    port, secret = lock.port_of(config), lock.read_secret(config.home)
    state = await asyncio.to_thread(on_port, port, secret)
    if state == "other":
        return [Finding("Web page", "bad", f"Another program uses port {port}.", "Set another one under web.port in the settings.")]
    if door.here_only:
        words = "It runs, on this computer only." if state == "this" else "It opens on this computer only."
        return [Finding("Web page", "ok", words, "" if state == "this" else "querion web")]
    if state == "free":
        return [Finding("Web page", "ok", "It is set up for sign-in, and isn't running at the moment.", "querion gateway")]
    if not door.address:
        return [Finding("Web page", "ok", "It runs, and people sign in.")]
    if not await asyncio.to_thread(answers, door.address, secret):
        return [
            Finding(
                "Web page",
                "warn",
                f"It runs here, but {door.address} doesn't lead to it.",
                f"Pass that address on to port {port} in your web server or tunnel.",
            )
        ]
    if not door.address.startswith("https://"):
        return [Finding("Web page", "warn", f"{door.address} works, but passwords travel in the open.", "Use an address that starts with https.")]
    return [Finding("Web page", "ok", f"It runs at {door.address}, and people sign in.")]


async def _calls(config: Config) -> list[Finding]:
    if not config.call or config.call.get("on") is False:
        return []
    from querion.setup.calls import NOT_YET, ready, try_livekit

    if not ready():
        return [Finding("Calls", "bad", NOT_YET, "Take `call:` out of the settings until they are.")]
    from querion.call.run import check

    if os.environ.get("QUERION_IMAGE"):
        return [Finding("Calls", "bad", "This image doesn't take calls.", "Install Querion without Docker for them, or set `call.on: false`.")]
    if not packages.has("livekit.agents"):
        return [Finding("Calls", "bad", "The packages for calls aren't installed.", packages.shown("querion[call]"))]
    if lacks := check(config):  # a code, the number that somebody calls from, Node.js, a key
        waits = without_value(config, "call", "")
        return [Finding("Calls", "bad", " ".join(lacks), "querion setup --keys" if waits else "querion setup --calls")]
    works, words = await try_livekit()
    return [Finding("Calls", "ok" if works else "bad", words, "" if works else "querion setup --calls")]


def _service(config: Config) -> list[Finding]:
    """Whether Querion goes on when nobody looks after it."""
    from querion.service import service

    try:
        state = service(config).state()
    except ConfigError:  # a container, or a computer with another way of starting programs
        return []
    if state.known:
        return [Finding("Service", "ok" if state.runs else "bad", state.words, "" if state.runs else "querion service log")]
    needed = config.channels or config.call or config.schedules
    return [
        Finding(
            "Service",
            "off",
            "Querion runs only while a terminal is open" + (", so the chat apps stop with it." if needed else "."),
            "querion service on",
        )
    ]


def _folder(config: Config) -> list[Finding]:
    home = config.home
    try:
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        pass
    if not os.access(home, os.W_OK):
        return [Finding("Memory", "bad", f"Querion can't write to {tidy(home)}, where it keeps its memory.", f"Give the user {_user()} the folder.")]
    free = shutil.disk_usage(home).free / 1e9
    if free < 1:
        return [Finding("Memory", "warn", f"The disk with {tidy(home)} has {free:.1f} GB left.", "Free some space.")]
    return [Finding("Memory", "ok", f"Kept in {tidy(home)}.")]


def _user() -> str:
    import getpass

    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return str(os.getuid())


def _fastdive() -> list[Finding]:
    from querion.setup.fastdive import home

    place = home() / "fastdive.json"
    if not place.exists():
        return []
    try:
        program = json.loads(place.read_text(encoding="utf-8"))["command"]
    except (OSError, ValueError, KeyError, TypeError):
        program = ""
    if not program or not Path(program).exists():
        return [Finding("Fastdive", "warn", "It looks for Querion in a place where it no longer is.", "querion setup --fastdive")]
    return [Finding("Fastdive", "ok", "It knows how to ask this Querion.")]


# Showing


def show(found: list[Finding], console: Console) -> None:
    grid = Table.grid(padding=(0, 1))
    grid.add_column(no_wrap=True)
    grid.add_column(no_wrap=True, max_width=32)
    grid.add_column(ratio=1)
    for f in found:
        mark, style = MARKS[f.state]
        words = Text(f.words, style="dim" if f.state == "off" else "")
        if f.fix and f.state != "ok":
            words.append("\nFix: ", style=GOLD).append(f.fix, style="bold")
        grid.add_row(Text(mark, style=style), Text(f.part, style="bold"), words)
    console.print(grid)
    bad, warn = (sum(1 for f in found if f.state == s) for s in ("bad", "warn"))
    console.print()
    if bad:
        console.print(
            Text(f"{bad} {'thing needs' if bad == 1 else 'things need'} fixing." + (f" {warn} more could be better." if warn else ""), style="bold")
        )
    else:
        console.print(
            Text("Everything works." if not warn else f"It works. {warn} {'thing' if warn == 1 else 'things'} could be better.", style="bold")
        )


def _outside(found: list[Finding], console: Console) -> None:
    if os.environ.get("QUERION_IMAGE") and any(f.fix.startswith("querion ") for f in found if f.state != "ok"):
        console.print(Text("From outside the container, write: docker compose run --rm querion setup, and so on.", style="dim"))


def run(
    path: str | Path | None = None,
    *,
    as_json: bool = False,
    console: Console | None = None,
    examine: Callable[..., Awaitable[list[Finding]]] = examine,
) -> int:
    """For `querion doctor`. Returns 1 when something is broken."""
    console = console or Console(highlight=False)
    if as_json:
        found = asyncio.run(examine(path))
        print(json.dumps([{**asdict(f), "person": f.person} for f in found], indent=2, ensure_ascii=False))
    else:
        with console.status("Looking at each part", spinner="dots", spinner_style=GOLD):
            found = asyncio.run(examine(path))
        show(found, console)
        _outside(found, console)
    return int(any(f.state == "bad" for f in found))
