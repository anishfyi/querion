"""`querion setup`: asks a few questions, tests each answer, and writes `querion.yaml` and `.env`.

    querion setup                       everything, or one part when Querion is already set up
    querion setup --source              one part: --brain --source --chat --page --password --fastdive
    querion setup --answers file.yaml   no questions, for servers and coding agents
    querion setup --keys                asks for the keys that the settings name and that have no value yet

What is done is kept after every step, so stopping halfway loses nothing.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from rich.text import Text

from querion.config import ConfigError, read_env
from querion.setup import calls, chats, company, data, fastdive, health, keys, page, thinking
from querion.setup.book import Book, tidy
from querion.setup.talk import GOLD, NeedsAnswer, Option, Quiet, Stopped, Talk, here

__all__ = ["doctor", "main"]

doctor = health.run

ASK = "?"  # a flag that was given without a value
PARTS = ("keys", "brain", "source", "chat", "calls", "page", "password", "fastdive")


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="querion setup",
        description="Set Querion up. Without options it asks. What is done is kept after every step.",
        epilog="Keys and passwords are never options, because other users of a computer can see those. Put them in the environment and write "
        "'${NAME}', or use an answers file.",
    )
    top.add_argument("--config", metavar="FILE", help=argparse.SUPPRESS)
    one = top.add_argument_group("change one part")
    one.add_argument(
        "--keys", nargs="*", metavar="NAME", help="type the keys that have no value yet, or those you name; what you type isn't shown"
    )
    one.add_argument("--brain", action="store_true", help="what thinks: a Claude API key, a cloud account, or your own Claude Code")
    one.add_argument(
        "--source", nargs="?", const=ASK, action="append", metavar="NAME=ADDRESS", help="add a data source, for example shop='${SHOP_URL}'"
    )
    one.add_argument("--read-only", metavar="NAME", help="make a login that can only read, for a source that has a stronger one")
    one.add_argument("--chat", nargs="?", const=ASK, metavar="APP", help="add a chat app: slack, telegram, whatsapp, teams, discord or imessage")
    one.add_argument("--calls", action="store_true", help="take calls on FaceTime" if calls.ready() else argparse.SUPPRESS)
    one.add_argument("--page", action="store_true", help="who opens the web page, and at which address")
    one.add_argument("--password", action="store_true", help="set the owner's password; reads one line when it comes from a pipe")
    one.add_argument("--fastdive", action="store_true", help="add Fastdive, the voice companion for the Mac")
    one.add_argument("--no-fastdive", action="store_true", help="never ask for Fastdive, and stop it from asking Querion")
    all_ = top.add_argument_group("answer beforehand")
    all_.add_argument("--answers", metavar="FILE", help="a file like querion.yaml with every answer; keys in it are moved to .env")
    all_.add_argument("--no-input", action="store_true", help="ask nothing, and take the defaults")
    for name, text in (
        ("company", "its name"),
        ("about", "what it does"),
        ("currency", "for example INR"),
        ("timezone", "for example Asia/Kolkata"),
        ("week-starts", "monday, sunday or saturday"),
        ("year-starts", "the month, for example April"),
        ("provider", "anthropic, bedrock, vertex, foundry or own"),
        ("model", "the model for answers"),
        ("address", "the public https address"),
        ("host", "the network address to listen on"),
        ("port", "the port of the web page"),
    ):
        all_.add_argument(f"--{name}", metavar=name.upper().replace("-", "_"), help=text)
    all_.add_argument("--no-learn", action="store_true", help="don't read the tables of new sources")
    return top


def main(argv: Sequence[str] | None = None, *, config: str | Path | None = None, talk: Talk | None = None) -> int:
    """Run setup. Returns 0 when everything that was asked for works."""
    args = parser().parse_args(argv)
    quiet = args.no_input or bool(args.answers)
    if talk is None:
        talk = Quiet() if quiet or not here() else Talk()
    if args.calls and not calls.ready():
        talk.bad(calls.NOT_YET)
        return 2
    try:
        book = Book(Book.place(args.config or config))
        read_env(book.env_path)  # keys that an earlier run kept
        if args.no_fastdive:
            fastdive.disconnect(talk)
            if not _parts(args) and not quiet:
                return 0
        return _run(talk, book, args, quiet)
    except (Stopped, KeyboardInterrupt):
        talk.say("Stopped. What was finished before is kept. Go on with: querion setup")
        return 130
    except NeedsAnswer as exc:
        talk.bad(f"This needs an answer: {exc}")
        talk.say("Nobody is here to ask. A person can answer with the same command in their own terminal. The answers can also come from a file:")
        talk.code("querion setup --answers answers.yaml")
        return 2
    except (ValueError, ConfigError) as exc:
        talk.bad(str(exc))
        return 2


def _parts(args: argparse.Namespace) -> list[str]:
    return [name for name in (*PARTS, "read_only") if getattr(args, name) not in (None, False, "")]


def _run(talk: Talk, book: Book, args: argparse.Namespace, quiet: bool) -> int:
    if quiet or any(source != ASK for source in args.source or []):
        return _from_answers(talk, book, args)
    asked = _parts(args)
    if not asked:
        return _what_now(talk, book) if book.data.get("sources") or book.data.get("database") else _everything(talk, book)
    return int(not all([_part(talk, book, name, args) for name in asked]))


def _part(talk: Talk, book: Book, name: str, args: argparse.Namespace | None = None) -> bool:
    """One part of the set-up. False when it was left out or doesn't work."""
    if name == "keys":
        return keys.ask_keys(talk, book, args.keys if args else ())
    if name == "brain":
        chosen = thinking.ask_brain(talk, book)
        return thinking.connect_code(talk, book) if chosen == "claude-code" else True
    if name == "source":
        made = data.add_source(talk, book)
        if made and not (args and args.no_learn):
            data.teach(talk, book, made, thinks=_thinks(book))
        return bool(made)
    if name == "read_only":
        return _read_only(talk, book, args.read_only if args else "")
    if name == "chat":
        picked = args.chat if args and args.chat != ASK else ""
        picked = {"microsoft": "teams", "microsoft teams": "teams"}.get(picked.lower(), picked.lower())
        if picked and picked not in chats.CHATS:
            raise ValueError(f"There is no chat app called {picked}. It can be: {', '.join(chats.CHATS)}.")
        return chats.add_chat(talk, book, picked or talk.choose("Which one?", chats.on_offer()))
    if name == "calls":
        return calls.add_calls(talk, book)
    if name == "page":
        page.ask_page(talk, book)
    elif name == "password":
        if talk.asks:
            page.ask_password(talk, book)
        else:
            page.password_from_input(book)
        book.save()
        talk.good("The password is set. Sign in with the name owner. Restart Querion if it is running.")
    elif name == "fastdive":
        return fastdive.offer(talk, book, again=True, agreed=True)
    return True


def _thinks(book: Book) -> bool:
    brain = book.data.get("brain") or {}
    return bool(os.environ.get("ANTHROPIC_API_KEY") or brain.get("provider") not in (None, "", "anthropic") or thinking._has_profile())


def _read_only(talk: Talk, book: Book, name: str) -> bool:
    held = [dict(s) for s in book.data.get("sources") or []]
    source = next((s for s in held if s.get("name") == name), None)
    if source is None:
        raise ValueError(f"There is no source called {name}. There is: {', '.join(str(s.get('name')) for s in held) or 'none'}.")
    if not talk.asks:
        raise ValueError(f"This makes a password, so a person runs it in a terminal of their own: querion setup --read-only {name}")
    kind, settings = str(source.get("kind")), thinking.book_values({k: v for k, v in source.items() if k not in ("name", "kind", "about")})
    changed = data._with_less_power(talk, kind, settings)
    while changed is not None:
        found = talk.working(f"Opening {name}", data.try_source(name, kind, changed, book.path.parent))
        if found.works and not found.can_write:
            for key, value in changed.items():
                if data.is_secret(kind, key, value):  # the same name in .env, so nothing else has to change
                    old = re.fullmatch(r"\$\{(\w+)\}", str(source.get(key) or ""))
                    source[key] = book.secret(old.group(1) if old else book.free_name(f"{name}_{key}"), str(value))
                else:
                    source[key] = value
            if held != book.data.get("sources"):
                book.put("sources", held)
            book.save()
            talk.good(f"{found.words} This login can only read.")
            return True
        talk.bad(found.words if not found.works else "This login can still change data.")
        if not talk.yes("Try another login?"):
            return False
        changed = data.as_login(changed, talk.ask("User"), talk.ask("Password", hidden=True))
    return False


# With a person ------------------------------------------------------------------------------------------


def _hello(talk: Talk) -> None:
    talk.console.print()
    talk.console.print(Text("Querion", style=f"bold {GOLD}"))
    talk.say("The data analyst you can message. It runs here, and it only reads your data.")


def _everything(talk: Talk, book: Book) -> int:
    _hello(talk)
    talk.say()
    if known := book.data.get("company"):
        talk.note(f"What you said before about {known} is kept, so this goes on from there. Press Enter to take the answer in [brackets].")
    else:
        talk.note("This takes about ten minutes. Press Enter to take the answer in [brackets]. You can stop with Control-C: what is done is kept.")
        talk.title("Your company", "1 of 4")
        company.ask_company(talk, book)
        _home(book)
        book.save()

    own_code = False
    if not (known and _thinks(book)):
        talk.title("What thinks", "2 of 4")
        own_code = thinking.ask_brain(talk, book) == "claude-code"

    talk.title("Your data", "3 of 4")
    while True:
        made = data.add_source(talk, book)
        if made:
            data.teach(talk, book, made, thinks=not own_code and _thinks(book))
        if not talk.yes("Add another source?" if made else "Set up another source instead?", default=False):
            break

    talk.title("Where you ask", "4 of 4")
    if own_code:
        thinking.connect_code(talk, book)
    else:
        for name in talk.choose_many("Querion always has a web page and the terminal. Which chat apps do you want too?", chats.on_offer()):
            chats.add_chat(talk, book, name)
        if (book.data.get("web") or {}).get("address") is None or page.in_image():
            page.ask_page(talk, book)
        if calls.ready() and talk.yes("Do you want to call Querion on FaceTime? You can also add this later.", default=False):
            calls.add_calls(talk, book)
    book.save()
    fastdive.offer(talk, book)
    _finish(talk, book, own_code)
    return 0


def _home(book: Book) -> None:
    """In the usual place, the memory goes beside the settings and not one folder deeper."""
    if book.path.parent == Path.home() / ".querion" and "home" not in book.data:
        book.put("home", "~/.querion")


def _what_now(talk: Talk, book: Book) -> int:
    """Querion is set up. Change one thing at a time."""
    _hello(talk)
    talk.say()
    talk.note(f"It is set up for {book.data.get('company') or 'your company'}, in {tidy(book.path)}.")
    options = [
        Option("source", "Add a data source"),
        Option("brain", "Change what thinks"),
        Option("chat", "Add a chat app"),
        *([Option("calls", "Take calls on FaceTime")] if calls.ready() else []),
        Option("page", "Change who opens the web page"),
        Option("password", "Set a new password"),
        Option("company", "Change the company, its currency or its time zone"),
        *([Option("fastdive", "Add Fastdive, or renew its link to Querion")] if fastdive.fits() else []),
        Option("done", "Nothing more"),
    ]
    while True:
        talk.say()
        picked = talk.choose("What do you want to do?", options, "done")
        if picked == "done":
            break
        if picked == "company":
            company.ask_company(talk, book)
        else:
            _part(talk, book, picked)
    talk.say("If Querion is running, restart it to use the changes. Check everything with: querion doctor")
    return 0


def _finish(talk: Talk, book: Book, own_code: bool) -> None:
    talk.title("Querion is ready")
    from rich.table import Table

    grid = Table.grid(padding=(0, 2))
    rows = (
        [("claude", "Ask in your Claude Code")]
        if own_code
        else [
            ('querion ask "How was last week?"', "Ask here"),
            ("querion web", "Open the web page"),
            ("querion gateway", f"Run everything: page, chat apps{', calls' if calls.ready() else ''} and schedules"),
        ]
    )
    for command, what in [*rows, ("querion doctor", "Check every part"), ("querion setup", "Change something")]:
        grid.add_row(Text(f"  {command}", style="bold"), Text(what))
    talk.console.print(grid)
    talk.say()
    if page.in_image():
        talk.say("These are commands inside the container. From outside, write: docker compose run --rm querion doctor")
        talk.say("To run everything: docker compose up -d")
        talk.say()
    talk.note(f"Settings: {tidy(book.path)}" + (f"   Keys, readable only by you: {tidy(book.env_path)}" if book.lines else ""))


# Without a person ------------------------------------------------------------------------------------------

_TOP = (
    "company",
    "about",
    "currency",
    "timezone",
    "week_starts",
    "year_starts",
    "language",
    "brain",
    "sources",
    "channels",
    "call",
    "web",
    "outputs",
    "people",
    "limits",
    "schedules",
    "home",
)


def _from_answers(talk: Talk, book: Book, args: argparse.Namespace) -> int:
    """Write what the file and the options say, move the secrets, test every part, and learn new sources."""
    given = _read_answers(args)
    unknown = sorted(set(given) - {*_TOP, "learn", "fastdive"})
    if unknown:
        raise ValueError(f"The answers have {', '.join(unknown)}, which Querion doesn't know. It knows: {', '.join(_TOP)}, learn, fastdive.")
    if book.is_new and not given.get("company"):
        raise NeedsAnswer("the name of the company (--company)")
    if given.get("fastdive") and not fastdive.fits():
        raise ValueError("Fastdive needs a Mac with Apple silicon and macOS 26 or later.")
    fresh = _keep(book, given)
    _home(book)
    book.save()
    talk.good(f"Wrote {tidy(book.path)}" + (f" and {tidy(book.env_path)}" if book.lines else "") + ".")

    broken = health.run(book.path, console=talk.console)
    if given.get("learn", True) and not args.no_learn and not broken:
        for name in fresh:
            data.teach(talk, book, name, thinks=_thinks(book))
    if given.get("fastdive"):
        fastdive.offer(talk, book, again=True, agreed=True)
    return broken


def _read_answers(args: argparse.Namespace) -> dict[str, Any]:
    import yaml

    given: dict[str, Any] = {}
    if args.answers:
        text = (
            sys.stdin.read()
            if args.answers == "-"
            else Path(args.answers).expanduser().read_text(encoding="utf-8")
            if Path(args.answers).expanduser().exists()
            else None
        )
        if text is None:
            raise ValueError(f"There is no file at {args.answers}.")
        try:
            read = yaml.safe_load(text) or {}
        except yaml.YAMLError as exc:
            raise ValueError(f"{args.answers} is not valid YAML. {str(exc).splitlines()[0]}") from exc
        if not isinstance(read, dict):
            raise ValueError(f"{args.answers} should hold answers by name, as querion.yaml does.")
        given = read
    for name in ("company", "about"):
        if getattr(args, name):
            given[name] = getattr(args, name)
    if args.currency:
        given["currency"] = company.currency(args.currency)
    if args.timezone or (given.get("timezone") is None and args.config is None and not Path(Book.place()).exists()):
        given["timezone"] = company.zone(args.timezone or company.time_zone())
    if args.week_starts:
        if args.week_starts.lower() not in ("monday", "sunday", "saturday"):
            raise ValueError("--week-starts is monday, sunday or saturday.")
        given["week_starts"] = args.week_starts.lower()
    if args.year_starts:
        given["year_starts"] = company.MONTHS.index(company.month(args.year_starts)) + 1
    for name in ("provider", "model"):
        if getattr(args, name):
            given["brain"] = {**(given.get("brain") or {}), name: getattr(args, name)}
    web = {name: getattr(args, name) for name in ("address", "host", "port") if getattr(args, name)}
    if web:
        if "address" in web:
            web["address"] = page.address(web["address"])
        if "port" in web:
            web["port"] = int(data._port(web["port"]))
        given["web"] = {**(given.get("web") or {}), **web}
    for words in args.source or []:
        if words == ASK:
            raise ValueError("--source needs name=address here, for example shop='${SHOP_URL}'.")
        name, kind, settings = data.from_words(words)
        given["sources"] = [*(given.get("sources") or []), {"name": data._named(set())(name), "kind": kind, **settings}]
    return given


def _keep(book: Book, given: dict[str, Any]) -> list[str]:
    """Put the answers into the two files. Returns the names of the sources that are new."""
    fresh: list[str] = []
    for key in _TOP:
        value = given.get(key)
        if value is None:
            continue
        if key == "brain":
            value = dict(value)
            api_key = value.pop("api_key", None) or value.pop("key", None)
            if api_key and not str(api_key).startswith("${"):
                book.secret("ANTHROPIC_API_KEY", thinking._key(str(api_key)))
            if value:
                book.put("brain", {**(book.data.get("brain") or {}), **value})
        elif key == "sources":
            for source in value:
                fresh += _keep_source(book, dict(source))
        elif key == "channels":
            for name, settings in value.items():
                _keep_chat(book, str(name), dict(settings or {}))
        elif key == "web":
            value = dict(value)
            password = str(value.pop("password", "") or "")
            book.put("web", {**(book.data.get("web") or {}), **value})
            if password.startswith("${"):
                book.put("web", {**(book.data.get("web") or {}), "password": password})
            elif password:
                page.keep_password(book, password)
        else:
            book.put(key, value)
    page.listen(book)
    if book.data.get("web") and (book.data["web"].get("address") or book.data["web"].get("host")):
        page.team_role(book)
    return fresh


def _keep_source(book: Book, source: dict[str, Any]) -> list[str]:
    name, kind = str(source.pop("name", "")), str(source.pop("kind", ""))
    if not name or not kind:
        raise ValueError("Each source in the answers needs a name and a kind, for example postgres.")
    held = [dict(s) for s in book.data.get("sources") or []]
    old = next((s for s in held if s.get("name") == name), None)
    if old:  # run again on the same server: the newest answer counts
        book.put("sources", [s for s in held if s is not old] or None)
    about = str(source.pop("about", "") or "")
    data.keep_source(book, name, kind, source, about, old)
    return [] if old else [name]


def _keep_chat(book: Book, name: str, settings: dict[str, Any]) -> None:
    chat = chats.CHATS.get(name)
    if chat is None:
        raise ValueError(f"There is no chat app called {name}. It can be: {', '.join(chats.CHATS)}.")
    envs = {f.key: f.env for f in chat.fields if f.env} | ({"verify_token": "WHATSAPP_VERIFY_TOKEN"} if name == "whatsapp" else {})
    for key, value in settings.items():
        if key in envs and isinstance(value, str) and value and not value.startswith("${"):
            settings[key] = book.secret(envs[key], value)
    if settings.get("everyone") == "team":
        page.team_role(book)
    book.add("channels", settings, name)
