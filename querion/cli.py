"""The `querion` command."""

from __future__ import annotations

import argparse
import asyncio
import importlib
import logging
import os
import re
import signal
import subprocess
import sys
from collections.abc import Awaitable, Callable, Sequence
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markdown import Markdown
from rich.table import Table as Grid

from querion import __version__
from querion.config import Config, ConfigError
from querion.desk import cell
from querion.service import WORDS
from querion.types import Answer, Event, Person, Question, Table
from querion.web import lock
from querion.web.port import on_port

out = Console(highlight=False)
err = Console(stderr=True, highlight=False)
log = logging.getLogger("querion")

COMMANDS: dict[str, tuple[str, str]] = {
    "setup": ("Set Querion up on this computer or server", "start"),
    "demo": ("Try it with a made-up company, without any set-up of your own data", "start"),
    "chat": ("Talk to Querion here in the terminal", "ask"),
    "ask": ("Ask one question and get the answer", "ask"),
    "web": ("Open the web app", "ask"),
    "call": ("Take calls on FaceTime, or talk to Querion in a browser with --here", "ask"),
    "gateway": ("Run everything that is switched on: chat apps, web app, schedules", "run"),
    "service": ("Keep Querion running on this computer: on, off, restart, status or log", "run"),
    "mcp": ("Serve Querion to another agent on this computer, such as Fastdive or Claude Code", "run"),
    "learn": ("Read the tables of a source and draft what they mean", "teach"),
    "approve": ("Let a person in with the code they were given", "teach"),
    "check": ("Test every source and say how each was proven", "care"),
    "doctor": ("Check the whole installation and say how to fix what is wrong", "care"),
    "refuse": ("Turn a person away who asked to come in", "teach"),
    "remove": ("Take back what a code gave a person", "teach"),
    "forget": ("Delete what Querion remembers about a thread or a person", "care"),
    "version": ("Show the version", "care"),
}
CALLS = find_spec("querion.call.run") is not None       # calls come as a part of their own
if not CALLS:
    del COMMANDS["call"]


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="querion", description="Querion, the data analyst you can message. It only reads.",
                                  epilog="Documentation: https://querion.velofy.co/docs/")
    top.add_argument("--config", metavar="FILE", help="the settings file (default: ./querion.yaml, then ~/.querion/querion.yaml)")
    top.add_argument("--version", action="version", version=f"querion {__version__}")
    top.add_argument("-v", "--verbose", action="store_true", help="show more of what happens")
    subs = top.add_subparsers(dest="command", metavar="COMMAND")
    made = {name: subs.add_parser(name, help=text, description=text) for name, (text, _) in COMMANDS.items()}
    made["ask"].add_argument("question", nargs="+")
    made["ask"].add_argument("--json", action="store_true", help="print the answer with its queries as JSON")
    made["ask"].add_argument("--as", dest="role", default="owner", help="answer as this role sees the data")
    made["ask"].add_argument("--save", metavar="FOLDER", help="save the charts and files here")
    made["chat"].add_argument("--as", dest="role", default="owner", help="see the data as this role")
    made["demo"].add_argument("question", nargs="*", help="ask this instead of opening the chat")
    made["demo"].add_argument("--web", action="store_true", help="open the web app instead of the chat")
    made["web"].add_argument("--port", type=int)
    made["web"].add_argument("--host")
    made["web"].add_argument("--no-browser", action="store_true")
    if CALLS:
        made["call"].add_argument("--here", action="store_true", help="talk to Querion in a browser on this computer, without a phone")
    made["service"].add_argument("what", nargs="?", choices=WORDS, default="status")
    made["mcp"].add_argument("--tools", action="store_true", help="serve the reading tools themselves, for use in your own Claude Code")
    made["learn"].add_argument("source", nargs="?", help="the source to read (default: all)")
    made["approve"].add_argument("code")
    made["approve"].add_argument("--role", help="the role this person gets")
    made["refuse"].add_argument("code")
    made["remove"].add_argument("name", help="their name or id")
    made["forget"].add_argument("thread")
    made["doctor"].add_argument("--json", action="store_true")
    return top


def main(argv: Sequence[str] | None = None) -> int:
    top = parser()
    given = list(sys.argv[1:] if argv is None else argv)
    after = _after_setup(given)                     # setup has options of its own, and says more about them than argparse could
    args = top.parse_args(given[:after])
    args.rest = given[after:]
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore", "anthropic"):            # these can log addresses that carry a key
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if not args.command:
        return _welcome()
    if args.command == "version":
        out.print(f"querion {__version__}")
        return 0
    run = globals()[f"do_{args.command}"]
    try:
        return int(asyncio.run(run(args)) or 0) if asyncio.iscoroutinefunction(run) else int(run(args) or 0)
    except KeyboardInterrupt:
        return 130
    except ConfigError as exc:
        err.print(f"[red]{_plain(str(exc))}[/]")
        return 2
    except Exception as exc:
        if args.verbose:
            raise
        err.print(f"[red]{_plain(str(exc)) or type(exc).__name__}[/]\nRun it again with -v to see more, or run: querion doctor")
        return 1


def _after_setup(given: list[str]) -> int:
    """Where the words after `setup` begin, or the end when the command is another one."""
    at = 0
    while at < len(given) and given[at].startswith("-"):
        at += 2 if given[at] == "--config" else 1
    return at + 1 if given[at:at + 1] == ["setup"] else len(given)


def _plain(text: str) -> str:
    return text.replace("[", "\\[")


def _welcome() -> int:
    out.print(f"[bold]Querion {__version__}[/], the data analyst you can message.\n")
    for group, title in (("start", "Start"), ("ask", "Ask"), ("run", "Run"), ("teach", "Teach"), ("care", "Look after")):
        out.print(f"[bold yellow]{title}[/]")
        for name, (text, of) in COMMANDS.items():
            if of == group:
                out.print(f"  querion {name:<9} {text}")
        out.print()
    try:
        Config.find()
    except ConfigError:
        out.print("New here? Run [bold]querion demo[/] to try it, or [bold]querion setup[/] to connect your own data.")
    return 0


# Asking

async def do_ask(args: argparse.Namespace) -> int:
    from querion.app import Querion
    config = Config.load(args.config)
    app = await Querion.open(config)
    try:
        return await _one(app, " ".join(args.question), args.role, as_json=args.json, save=args.save)
    finally:
        await app.close()


async def _one(app: Any, text: str, role: str = "owner", *, as_json: bool = False, save: str | None = None) -> int:
    question = Question(text, Person("cli", os.environ.get("USER", "me"), role=role), thread="cli-ask", channel="cli")
    if as_json:
        import json
        answer = await app.ask(question)
        print(json.dumps(as_dict(answer), ensure_ascii=False, indent=2, default=str))
    else:
        with out.status("Thinking", spinner="dots") as status:
            async def on(event: Event) -> None:
                if event.kind == "status":
                    status.update(event.text)
            answer = await app.ask(question, on)
        show(answer)
    if save:
        _save(answer, Path(save))
    return 0 if answer.status in ("done", "unsure") else 1


async def do_chat(args: argparse.Namespace) -> int:
    from querion.app import Querion
    config = Config.load(args.config)
    app = await Querion.open(config)
    try:
        return await _chat(app, args.role)
    finally:
        await app.close()


async def _chat(app: Any, role: str = "owner") -> int:
    person = Person("cli", os.environ.get("USER", "me"), role=role)
    out.print(f"[bold]Querion[/] knows {app.config.company}. Ask anything. /new starts afresh, /sql shows the queries, /quit ends.\n")
    last: Answer | None = None
    while True:
        try:
            text = (await asyncio.to_thread(out.input, "[bold yellow]>[/] ")).strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if not text:
            continue
        if text in ("/quit", "/exit"):
            return 0
        if text == "/new":
            await app.forget("cli-chat")
            out.print("Started afresh.")
            continue
        if text == "/sql":
            for query in last.queries if last else []:
                out.print(f"[dim]{query.source}, {query.rows:,} rows, {query.seconds:.2f} s[/]\n{_plain(query.text)}\n")
            continue
        if text.isdigit() and last and 1 <= int(text) <= len(last.next):
            text = last.next[int(text) - 1]
        with out.status("Thinking", spinner="dots") as status:
            async def on(event: Event, status: Any = status) -> None:
                if event.kind == "status":
                    status.update(event.text)
                elif event.kind == "agent":
                    status.update(f"{event.text}: {event.data['state']}")
            task = asyncio.create_task(app.ask(Question(text, person, thread="cli-chat", channel="cli"), on))
            loop = asyncio.get_running_loop()
            loop.add_signal_handler(signal.SIGINT, lambda: asyncio.ensure_future(app.stop("cli-chat")))
            try:
                last = await task
            finally:
                loop.remove_signal_handler(signal.SIGINT)
        show(last)


def show(answer: Answer) -> None:
    out.print()
    if answer.status in ("error", "stopped"):
        out.print(f"[red]{_plain(answer.text)}[/]")
        return
    out.print(Markdown(answer.text))
    for chart in answer.charts:
        out.print()
        out.print(_bars(chart))
    for file in answer.files:
        out.print(f"\n[bold]{_plain(file.name)}[/]  {_plain(str(file.path))}")
    for note in answer.notes:
        out.print(f"[dim]{_plain(note)}[/]")
    if answer.next:
        out.print()
        for i, text in enumerate(answer.next, 1):
            out.print(f"[dim]{i}[/] {_plain(text)}")
    reads = len(answer.queries)
    out.print(f"[dim]{answer.seconds:.1f} s, {reads} {'read' if reads == 1 else 'reads'}, ${answer.dollars:.3f}[/]\n")


def _bars(chart: Any) -> Grid:
    """A chart in the terminal: honest bars, one line for each value."""
    grid = Grid(title=_plain(chart.title), title_justify="left", title_style="bold", box=None, show_header=len(chart.series) > 1, pad_edge=False)
    top = max((abs(v) for s in chart.series for v in s.values if v is not None), default=0) or 1
    grid.add_column("")
    for series in chart.series[:3]:
        grid.add_column(_plain(series.name))
    for i, x in list(enumerate(chart.x))[:24]:
        cells = []
        for series in chart.series[:3]:
            value = series.values[i]
            width = 0 if value is None else round(abs(value) / top * (36 // min(3, len(chart.series))))
            shown = "" if value is None else f"{value:,.6g}" if abs(value) < 1e6 else f"{value:,.0f}"
            cells.append(f"[yellow]{'━' * width}[/] {shown}" if shown else "")
        grid.add_row(_plain(cell(x)), *cells)
    return grid


def as_dict(answer: Answer) -> dict[str, Any]:
    def table(t: Table) -> dict[str, Any]:
        return {"id": t.id, "title": t.title, "columns": t.columns, "rows": t.rows, "truncated": t.truncated, "source": t.source}
    return {
        "text": answer.text, "status": answer.status, "next": answer.next, "notes": answer.notes, "seconds": round(answer.seconds, 2),
        "dollars": round(answer.dollars, 4), "tables": [table(t) for t in answer.tables], "charts": [c.as_dict() for c in answer.charts],
        "files": [str(f.path) for f in answer.files],
        "queries": [{"source": q.source, "text": q.text, "rows": q.rows, "seconds": round(q.seconds, 3)} for q in answer.queries],
    }


def _save(answer: Answer, folder: Path) -> None:
    from querion.outputs import draw
    folder.mkdir(parents=True, exist_ok=True)
    for i, chart in enumerate(answer.charts, 1):
        name = re.sub(r"[^\w]+", "-", chart.title.lower()).strip("-")[:60] or "chart"
        (folder / f"{i}-{name}.png").write_bytes(draw.png(draw.svg(chart, 1200, 720), scale=2))
    for file in answer.files:
        (folder / file.name).write_bytes(file.path.read_bytes())
    out.print(f"Saved in {folder}")


# Looking after it

async def do_check(args: argparse.Namespace) -> int:
    from querion.library import Library
    config = Config.load(args.config)
    library = Library(config)
    bad, hints = 0, []
    grid = Grid("Source", "Kind", "State", "Can it write?", "How this connector was tested", box=None, pad_edge=False)
    try:
        for name, shelf in library.shelves.items():
            try:
                async with asyncio.timeout(60):
                    await shelf.source.open()
                    found = await shelf.source.check()
            except Exception as exc:
                bad += 1
                grid.add_row(name, shelf.source.kind, f"[red]{_plain(str(exc)[:160])}[/]", "", getattr(shelf.source, "proof", ""))
                continue
            fault = bool(found.can_write and shelf.source.dialect)       # an app may offer no key that can only read
            bad += 0 if found.ok and not fault else 1
            hints += [(name, shelf.source.read_only_login)] if found.can_write and shelf.source.read_only_login else []
            state = "[green]ready[/]" if found.ok else f"[red]{_plain(found.detail)}[/]"
            yes = "[red]yes, give it a read-only login[/]" if fault else "[yellow]its key can[/]"
            write = {True: yes, False: "no", None: "not known"}[found.can_write]
            grid.add_row(name, shelf.source.kind, state, write, getattr(shelf.source, "proof", ""))
        idle = await library.idle_rules()
    finally:
        await library.close()
    out.print(grid if library.shelves else "No sources yet. Run: querion setup")
    for name, how in hints:
        out.print(f"\nA read-only login for {name}:\n[dim]{_plain(how)}[/]")
    for rule in idle:
        out.print(f"\n[red]{_plain(rule)}[/] Until it does, it hides nothing." if "`hide:" in rule else f"\n[yellow]{_plain(rule)}[/]")
    return 1 if bad or idle else 0


async def do_learn(args: argparse.Namespace) -> int:
    from querion.app import Querion
    from querion.mind.learn import learn
    app = await Querion.open(Config.load(args.config))
    try:
        for name in [args.source] if args.source else list(app.library.shelves):
            with out.status(f"Reading {name}", spinner="dots") as status:
                async def on(event: Event, status: Any = status) -> None:
                    status.update(event.text)
                found = await learn(app, name, on, think=app.brain.think)
            out.print(Markdown(found.text))
        out.print(f"The draft is in {app.meaning.path}. Edit it, or confirm the metrics in the web app.")
    finally:
        await app.close()
    return 0


async def _with_people(args: argparse.Namespace, work: Callable[[Any], Awaitable[int]]) -> int:
    from querion.channels.people import People
    from querion.mind.store import Store
    config = Config.load(args.config)
    store = Store.from_config(config)
    await store.open()
    try:
        return await work(People(config, store))
    finally:
        await store.close()


async def do_approve(args: argparse.Namespace) -> int:
    async def work(people: Any) -> int:
        found = await people.approve(args.code, args.role or "", by="cli")
        out.print(f"{_plain(found.name or 'This person')} can now ask Querion on {found.channel}, as {found.role}.")
        return 0
    return await _with_people(args, work)


async def do_refuse(args: argparse.Namespace) -> int:
    async def work(people: Any) -> int:
        found = await people.refuse(args.code, by="cli")
        out.print(f"{_plain(found.name or 'This person')} stays out.")
        return 0
    return await _with_people(args, work)


async def do_remove(args: argparse.Namespace) -> int:
    async def work(people: Any) -> int:
        gone = await people.remove(args.name, by="cli")
        out.print(f"{_plain(args.name)} can no longer ask Querion." if gone
                  else f"Nobody called {_plain(args.name)} came in with a code. People in the settings file are removed there.")
        return 0 if gone else 1
    return await _with_people(args, work)


async def do_forget(args: argparse.Namespace) -> int:
    from querion.mind.store import Store
    store = Store.from_config(Config.load(args.config))
    await store.open()
    try:
        gone = await store.forget(args.thread)
    finally:
        await store.close()
    name = _plain(args.thread)
    out.print(f"Deleted {gone} {'answer' if gone == 1 else 'answers'} of {name}." if gone else f"There is no thread called {name}.")
    return 0 if gone else 1


# Running

async def do_web(args: argparse.Namespace) -> int:
    from querion.app import Querion
    return await _serve(await Querion.open(Config.load(args.config)), channels=False, host=args.host or "", port=args.port or 0,
                        browser=not args.no_browser)


async def do_gateway(args: argparse.Namespace) -> int:
    from querion.app import Querion
    return await _serve(await Querion.open(Config.load(args.config)), channels=True)


async def _serve(app: Any, *, channels: bool, host: str = "", port: int = 0, browser: bool | None = False) -> int:
    """One process for the web app, the chat apps, the schedules and the calls. When one part fails, the others go on."""
    from querion.channels.gateway import Gateway
    from querion.server import serve
    gateway = Gateway(app, app.config if channels else _without_channels(app.config), app.store)
    tasks = [asyncio.create_task(serve(app, gateway, host=host, port=port, browser=browser), name="web")]
    if channels:
        tasks.append(asyncio.create_task(gateway.run(), name="chat"))
        if app.config.call and app.config.call.get("on") is not False:
            tasks.append(asyncio.create_task(_part("querion.call.run").run(app, app.config), name="calls"))
    try:
        schedule = _part("querion.mind.schedule")
        app.scheduler = gateway.scheduler = schedule.Scheduler(app, gateway)
        tasks.append(asyncio.create_task(gateway.scheduler.run(), name="schedules"))
    except ConfigError as exc:
        log.warning("%s", exc)
    try:
        web, *rest = tasks
        while not web.done():
            done, _ = await asyncio.wait([t for t in (web, *rest) if not t.done()], return_when=asyncio.FIRST_COMPLETED)
            for task in done - {web}:
                if task.exception():
                    err.print(f"[red]The part '{task.get_name()}' stopped: {_plain(str(task.exception()))}[/]")
        web.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await app.close()
    return 0


def do_service(args: argparse.Namespace) -> int:
    from querion import service
    config = Config.load(args.config)
    kept = service.service(config)
    if args.what == "log":
        return subprocess.run(kept.log(), check=False).returncode
    port, secret = lock.port_of(config), lock.read_secret(config.home)
    if args.what == "on" and not kept.state().runs and (who := on_port(port, secret)) != "free":
        raise ConfigError("Querion already runs in a terminal. Stop it there with Control-C, then repeat: querion service on" if who == "this" else
                          f"Another program uses port {port}. Stop it, or set `web.port` to another number in {config.path}.")
    if args.what in ("on", "off", "restart"):
        words = getattr(kept, args.what)()
        if args.what == "off":
            out.print(_plain(words))
            return 0
        if not service.up(kept, port, secret):
            out.print("Querion didn't start. These are its last words:\n")
            subprocess.run(kept.log(), check=False)
            return 1
        out.print(_plain(words))
        return 0
    state = kept.state()
    if not state.known:
        out.print("Querion doesn't run by itself on this computer. Switch it on with: querion service on")
        return 3
    out.print(_plain(state.words) + (f" The web page is at http://127.0.0.1:{port}" if state.runs and on_port(port, secret) == "this" else ""))
    return 0 if state.runs else 3


def _without_channels(config: Config) -> Config:
    from dataclasses import replace
    return replace(config, channels={})


async def do_mcp(args: argparse.Namespace) -> int:
    from querion.mcp_server import main as serve_tools
    return await serve_tools(args.config, tools=args.tools)


async def do_call(args: argparse.Namespace) -> int:
    from querion.app import Querion
    calls = _part("querion.call.run")
    app = await Querion.open(Config.load(args.config))
    try:
        return int(await (calls.here(app, app.config) if args.here else calls.run(app, app.config)) or 0)
    finally:
        await app.close()


# Starting

async def do_demo(args: argparse.Namespace) -> int:
    from querion.app import Querion
    from querion.demo import create
    folder = Path.home() / ".querion" / "demo"
    with out.status("Making a company with two years of data", spinner="dots"):
        path = await asyncio.to_thread(create, folder)
    config = Config.load(path)
    if not _has_key(config):
        out.print("Querion thinks with Claude, so the demo needs a key.\nGet one at https://platform.claude.com/settings/keys, then run:\n\n"
                  "  export ANTHROPIC_API_KEY=your-key\n  querion demo")
        return 2
    app = await Querion.open(config)
    if args.web:
        return await _serve(app, channels=False, browser=True)
    try:
        if args.question:
            return await _one(app, " ".join(args.question))
        out.print(f"This is an invented company. Its files are in {folder}.")
        return await _chat(app)
    finally:
        await app.close()


def _has_key(config: Config) -> bool:
    """A key, a cloud provider, or a sign-in made with Anthropic's own `ant` tool."""
    if config.brain.provider != "anthropic" or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    return (Path.home() / ".config" / "anthropic").is_dir()


def do_setup(args: argparse.Namespace) -> int:
    return int(_part("querion.setup").main(args.rest, config=args.config) or 0)


def do_doctor(args: argparse.Namespace) -> int:
    return int(_part("querion.setup").doctor(args.config, as_json=args.json) or 0)


def _part(module: str) -> Any:
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as exc:
        missing = exc.name or ""
        if missing.startswith("querion"):
            raise ConfigError(f"This version has no {module.rsplit('.', 1)[-1]} part.") from exc
        raise ConfigError(f"This needs {missing}. Run: uv tool install 'querion[all]'") from exc


if __name__ == "__main__":
    sys.exit(main())
