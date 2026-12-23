"""Takes calls until it is stopped: `querion call`, and a part of `querion gateway`.

This file loads without LiveKit's packages, so that `check` can say that they are missing.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import os
import shutil
import sys
import webbrowser
from collections.abc import Awaitable, Callable
from typing import Any

from querion.call.settings import CLOUD, OWN, Call, lacking, read
from querion.config import Config, ConfigError
from querion.setup import packages

log = logging.getLogger("querion")

_PAUSE = (2.0, 60.0)            # seconds before the worker is started again


def check(config: Config) -> list[str]:
    """What is missing before somebody can call. Empty when all is well, or when calls are off."""
    try:
        call = read(config)
    except ConfigError as exc:
        return [str(exc)]
    if not config.call or not call.on:
        return []
    out = [] if _installed() else [_missing()]
    out += lacking(config, call)
    if call.way == "laptop":
        program = str(call.connector.get("command") or "npx").split()[0]
        if not shutil.which(program):
            out.append("Chert's connector needs Node.js 22.12 or later, 24 or 26. Get one at https://nodejs.org."
                       if program == "npx" else f"There is no program called {program} on this computer.")
    url = os.environ.get(CLOUD[0], "")
    if call.way == "server" and url and not (url.startswith("wss://") and "@" not in url):
        out.append("Chert takes only a LIVEKIT_URL that starts with wss://.")
    return out


async def run(app: Any, config: Config) -> int:
    call = read(config)
    if not call.on:
        return 0
    if not _installed():
        raise ConfigError(_missing())
    url, key, secret = (os.environ.get(name, "") for name in CLOUD)
    missing = lacking(config, call)
    if not (url and key and secret):
        raise ConfigError(missing[0])
    for words in missing:
        log.warning("%s", words)
    from querion.call.agent import entry
    from querion.call.chert import Connector, Project
    from querion.call.line import Line
    from querion.call.speech import engines, prepare
    from querion.call.worker import agent_name

    prepare(call)
    await _livekit(url, key, secret)
    project = Project(call.project_id, call.api_key) if call.api_key and call.project_id else None
    line = Line(app, config, call, book=project)
    name = agent_name(config, call.agent)
    answer = entry(line, functools.partial(engines, project=(key, secret)))
    parts: list[Callable[[asyncio.Event], Awaitable[None]]] = [lambda up: _worker(name, answer, url, key, secret, up)]
    bell: Any = None
    if call.way == "laptop":
        connector = Connector(line, name, url=url, key=key, secret=secret, tell=_tell)

        async def connect(up: asyncio.Event) -> None:
            await up.wait()
            await connector.run()

        parts.append(connect)
    else:
        from querion.call.doorbell import Doorbell
        if not call.webhook_secret or project is None:
            raise ConfigError(next(m for m in missing if "server" in m or "webhook_secret" in m))
        bell = Doorbell(line, name, project, url=url, key=key, secret=secret)
        line.ended = bell.clean
        parts.append(lambda up: _listen(bell, call, up))
    try:
        await _together(parts, line)
    finally:
        await line.close()
        if bell:
            await bell.close()
        if project:
            await project.close()
    return 0


async def here(app: Any, config: Config) -> int:
    """The next best thing to a phone: a page on this computer."""
    call = read(config)
    if not _installed():
        raise ConfigError(_missing())
    url, key, secret = (os.environ.get(name, "") for name in CLOUD)
    from querion.call import local
    if call.keys == "livekit" and not (key and secret):
        raise ConfigError("To hear and to speak, Querion needs your LiveKit project: set LIVEKIT_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET. "
                          f"With your own accounts, set `call.keys: own` and the keys, such as {OWN['deepgram']}.")
    if not local.there() and not (url and key and secret):
        raise ConfigError("There is no LiveKit server for this. Install one with `brew install livekit`, or set LIVEKIT_URL, LIVEKIT_API_KEY "
                          "and LIVEKIT_API_SECRET from your project at https://cloud.livekit.io.")
    from querion.call.agent import entry
    from querion.call.here import Booth
    from querion.call.line import Line
    from querion.call.speech import engines, prepare
    from querion.call.worker import agent_name

    prepare(call)
    line = Line(app, config, call)
    name = f"{agent_name(config, call.agent)}-here"
    async with contextlib.AsyncExitStack() as stack:
        rooms = await stack.enter_async_context(local.server()) if local.there() else local.Rooms(url, key, secret)
        booth = Booth(line, name, rooms)
        stack.push_async_callback(booth.close)
        stack.push_async_callback(line.close)
        line.ended = booth.ended
        answer = entry(line, functools.partial(engines, project=(key, secret)))
        port = local.free_port()

        async def show(up: asyncio.Event) -> None:
            await up.wait()
            await _serve(booth.app(), "127.0.0.1", port, functools.partial(_open, f"http://127.0.0.1:{port}/?k={booth.key}"))

        await _together([lambda up: _worker(name, answer, rooms.url, rooms.key, rooms.secret, up), show], line)
    return 0


def _installed() -> bool:
    return packages.has("livekit.agents") and packages.has("livekit.plugins.silero")


def _missing() -> str:
    return f"The packages for calls aren't installed. Run: {packages.shown('querion[call]')}"


def _tell(words: str) -> None:
    """What somebody who starts this wants to read, also without -v."""
    print(words, file=sys.stderr, flush=True)


def _open(link: str) -> None:
    print(f"Talk to Querion at:\n\n  {link}\n\nThe page works on this computer only. Ctrl+C ends it.", flush=True)
    if sys.stdout.isatty():
        with contextlib.suppress(Exception):
            webbrowser.open(link)


async def _livekit(url: str, key: str, secret: str) -> None:
    """A wrong key would only show as a line that never answers. A server that can't be reached now may come back."""
    from livekit import api
    client = api.LiveKitAPI(url, key, secret)
    try:
        async with asyncio.timeout(10):
            await client.room.list_rooms(api.ListRoomsRequest())
    except api.TwirpError as exc:
        if exc.status in (401, 403):
            raise ConfigError("LiveKit doesn't accept the key. LIVEKIT_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET have to come from "
                              "one project.") from None
        log.warning("LiveKit answered with an error (%s). Querion keeps trying.", exc.status)
    except Exception as exc:
        log.warning("LiveKit can't be reached (%s). Querion keeps trying.", type(exc).__name__)
    finally:
        await client.aclose()


async def _worker(name: str, answer: Any, url: str, key: str, secret: str, up: asyncio.Event) -> None:
    from querion.call.worker import Worker
    kept = {n: os.environ.get(n) for n in CLOUD}
    wait = _PAUSE[0]
    while True:
        worker = Worker(name, answer, url=url, key=key, secret=secret)
        running = asyncio.create_task(worker.run())
        ready = asyncio.create_task(worker.up.wait())
        try:
            await asyncio.wait({running, ready}, return_when=asyncio.FIRST_COMPLETED)
            for n, value in kept.items():               # LiveKit writes the room server's key into the surroundings of the whole program
                os.environ.pop(n, None) if value is None else os.environ.update({n: value})
            if worker.up.is_set():
                up.set()
                wait = _PAUSE[0]
            await running
            log.warning("The part that answers calls stopped. Starting it again.")
        except Exception as exc:
            log.warning("The part that answers calls stopped (%s). Starting it again.", type(exc).__name__)
        finally:
            ready.cancel()
            if not running.done():
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)
        await asyncio.sleep(wait)
        wait = min(_PAUSE[1], wait * 2)


async def _listen(bell: Any, call: Call, up: asyncio.Event) -> None:
    from starlette.applications import Starlette

    from querion.call.doorbell import PATH
    await up.wait()
    await _serve(Starlette(routes=bell.routes()), call.host, call.port, lambda: _tell(
        f"Querion waits for Chert's announcements at http://{call.host}:{call.port}{PATH}. Chert needs an https address that leads there."))


async def _serve(web: Any, host: str, port: int, begun: Callable[[], None]) -> None:
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(web, host=host, port=port, log_level="warning", access_log=False, lifespan="off",
                                           timeout_graceful_shutdown=2))
    server.install_signal_handlers = lambda: None       # type: ignore[attr-defined]
    server.capture_signals = contextlib.nullcontext     # type: ignore[method-assign]    # Ctrl+C belongs to the whole program
    task = asyncio.create_task(server.serve())
    try:
        while not server.started and not task.done():   # noqa: ASYNC110  # uvicorn has no event for this
            await asyncio.sleep(0.02)
        if server.started:
            begun()
        await asyncio.shield(task)
    except SystemExit:
        raise ConfigError(f"Port {port} on {host} is taken. Set another one in `call.port`.") from None
    finally:
        server.should_exit = True
        with contextlib.suppress(BaseException):
            async with asyncio.timeout(4):
                await asyncio.shield(task)


async def _together(parts: list[Callable[[asyncio.Event], Awaitable[None]]], line: Any) -> None:
    """Run all parts, the voice first. When one fails for good, the others end too, and its error is the one that is told."""
    up = asyncio.Event()
    voice, *others = [asyncio.ensure_future(part(up)) for part in parts]
    try:
        done, _ = await asyncio.wait([voice, *others], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in others:                             # the line goes back to Chert before the voice leaves
            task.cancel()
        await asyncio.gather(*others, return_exceptions=True)
        await line.leave()
        voice.cancel()
        await asyncio.gather(voice, return_exceptions=True)
