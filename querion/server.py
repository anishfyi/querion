"""The web server: the page, the login, and the addresses that chat apps and calls use.

    web = create(app, gateway)          # a Starlette app
    await serve(app, gateway)           # the same, running, with the socket for Fastdive

On this computer the page opens with a link that works once. When other computers can
reach it, people sign in. `querion/web/gate.py` stands in front of every address.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import mimetypes
import os
import re
import sys
import webbrowser
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles

from querion.config import Config
from querion.web import api, lock, uploads
from querion.web.gate import Gate
from querion.web.hall import OWNER, Hall
from querion.web.lock import LockError, make_link
from querion.web.port import next_free, on_port, signed

__all__ = ["LockError", "create", "make_link", "serve"]

log = logging.getLogger("querion.web")

HERE = Path(__file__).parent / "web"
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("text/javascript", ".js")


def create(app: Any, gateway: Any = None) -> Starlette:
    """The whole web side. `app` is a Querion, `gateway` brings the routes of Teams, WhatsApp and calls."""
    app.config.web = lock.web_of(app.config)
    hall = Hall(app, gateway)
    hooks = list(gateway.routes()) if gateway is not None else []

    @contextlib.asynccontextmanager
    async def life(_: Starlette) -> AsyncIterator[None]:
        yield
        await hall.close()

    ours: list[BaseRoute] = [
        Route("/healthz", healthz, methods=["GET"]),
        Route("/login", login, methods=["GET", "POST"]),
        Route("/logout", logout, methods=["POST"]),
        Route("/open", open_link, methods=["GET"]),
        Route("/join", join, methods=["GET", "POST"]),
        Route("/favicon.ico", favicon, methods=["GET"]),
        *api.routes(),
        Mount("/assets/fonts", app=Assets(directory=HERE / "fonts")),
        Mount("/assets", app=Assets(directory=HERE / "assets")),
        *(Route(p, page, methods=["GET"]) for p in PAGES),
    ]
    for hook in hooks:
        if _taken(hook, ours):
            raise LockError(f"A chat app wants the address {getattr(hook, 'path', '')}, which belongs to the page.")
    web = Starlette(
        routes=[*hooks, *ours],
        middleware=[Middleware(Gate, hall=hall, hooks=_patterns(hooks), sizes={"/api/files": uploads.LIMIT + 1024})],
        exception_handlers={HTTPException: _refused, Exception: _broken},
        lifespan=life,
    )
    web.state.hall = hall
    web.state.checks = {}
    return web


PAGES = ["/", "/c/{id}", "/d/{id}", "/dashboards", "/metrics", "/schedules", "/people", "/sources", "/settings"]


def _taken(hook: BaseRoute, ours: list[BaseRoute]) -> bool:
    """Whether a chat app's address and one of the page's could be the same. Chat apps' addresses skip the sign-in."""
    def sample(route: Any) -> str:
        return re.sub(r"\{[^}]*\}", "1", route.path) or "/"

    for own in ours:
        if isinstance(hook, Mount) or isinstance(own, Mount):
            a, b = f"{sample(hook)}/", f"{sample(own)}/"
            if (isinstance(own, Mount) and a.startswith(b)) or (isinstance(hook, Mount) and (b.startswith(a) or a == "//")):
                return True
        elif own.path_regex.match(sample(hook)) or hook.path_regex.match(sample(own)):      # type: ignore[attr-defined]
            return True
    return False


def _patterns(hooks: list[BaseRoute]) -> list[re.Pattern[str]]:
    out = []
    for hook in hooks:
        if isinstance(hook, Mount):
            out.append(re.compile(re.escape(hook.path) + r"(/.*)?"))
        elif isinstance(hook, Route):
            out.append(re.compile(hook.path_regex.pattern.strip("^$")))
    return out


class Assets(StaticFiles):
    """The page's own files. They are checked with the server each time, so an update shows at once."""

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        path = str(args[0]) if args else ""
        response.headers["cache-control"] = "public, max-age=604800" if path.endswith(".woff2") else "no-cache"
        return response


async def _refused(request: Request, exc: Exception) -> Response:
    status = exc.status_code if isinstance(exc, HTTPException) else 500
    words = exc.detail if isinstance(exc, HTTPException) else "Something went wrong."
    words = {404: "There is nothing at this address.", 405: "This address doesn't take that kind of request."}.get(status, words) \
        if words in ("Not Found", "Method Not Allowed") else words
    return JSONResponse({"error": words}, status)


async def _broken(request: Request, exc: Exception) -> Response:
    return JSONResponse({"error": "Something went wrong inside Querion. The owner can find the reason in its log."}, 500)


# Pages

async def healthz(request: Request) -> Response:
    """Says that the server runs, and nothing about what is in it."""
    word = request.query_params.get("n", "")
    return PlainTextResponse("ok", headers={"x-querion": signed(request.app.state.hall.secret, word)} if word else None)


async def page(request: Request) -> Response:
    return FileResponse(HERE / "index.html", media_type="text/html; charset=utf-8")


async def favicon(request: Request) -> Response:
    return FileResponse(HERE / "assets" / "mark.svg", media_type="image/svg+xml")


def _door(title: str, lead: str, form: str = "", error: str = "", status: int = 200) -> Response:
    """The small page in front of the app: signing in, choosing a password, or saying what to do."""
    text = (HERE / "door.html").read_text(encoding="utf-8")
    alert = f'<p class="alert" role="alert">{html.escape(error)}</p>' if error else ""
    for name, value in {"title": html.escape(title), "lead": lead, "form": form, "alert": alert}.items():
        text = text.replace("{{" + name + "}}", value)
    return HTMLResponse(text, status)


def _next(request: Request) -> str:
    """Where to go after signing in. Only a place on this server."""
    wanted = request.query_params.get("next", "")
    return wanted if re.fullmatch(r"/(?![/\\])[^\\\x00-\x1f]*", wanted) else "/"


async def _form(request: Request) -> dict[str, str]:
    raw = parse_qs((await request.body()).decode("utf-8", "replace"), keep_blank_values=True, max_num_fields=10)
    return {k: v[0] for k, v in raw.items()}


def _enter(hall: Hall, person: str, request: Request, to: str) -> Response:
    """Starts a new session. Never one that the browser brought along."""
    id = hall.keep.start_session(person, lock.SESSION_SECONDS, request.headers.get("user-agent", ""))
    response = RedirectResponse(to, 303)
    response.set_cookie(hall.cookie, lock.seal(hall.secret, "session", id), max_age=lock.SESSION_SECONDS, path="/",
                        secure=hall.secure or request.url.scheme == "https", httponly=True, samesite="lax")
    return response


async def login(request: Request) -> Response:
    hall: Hall = request.app.state.hall
    if hall.door.here_only:
        return _door("Open Querion", "Querion is open on this computer only, and each link works once. Get a new one in the terminal:"
                     '<code class="command">querion web</code>')
    if request.state.visitor and request.method == "GET":
        return RedirectResponse(_next(request), 303)
    given = await _form(request) if request.method == "POST" else {}
    name = given.get("name", "").strip().lower()[:100]
    form = _login_form(html.escape(name, quote=True))
    company = html.escape(hall.config.company)
    lead = f"Your questions go to the data of {company}. Querion only reads."
    if request.method == "GET":
        return _door("Sign in", lead, form)
    id = name or OWNER
    client = request.client.host if request.client else "unknown"
    keys = (lock.ip_key(client), f"name:{id}")
    if wait := hall.tries.begin(*keys):
        response = _door("Sign in", lead, form, f"Too many wrong tries. Try again in {_time(wait)}.", 429)
        response.headers["retry-after"] = str(wait)
        return response
    stored = hall.door.password if id == OWNER else (hall.keep.person(id) or {}).get("password", "")
    # An unknown name costs the same time as a wrong password, so the answer doesn't tell which it was.
    try:
        right = await hall.hashing.check(given.get("password", ""), stored or NOBODY)
    except lock.Busy as exc:
        return _door("Sign in", lead, form, str(exc), 503)
    if not right or not stored or not hall.person(id):
        log.warning("A wrong sign-in for %r from %s", id, client)
        return _door("Sign in", lead, form, "That name and password don't belong together.", 401)
    hall.tries.passed(*keys)
    return _enter(hall, id, request, _next(request))


NOBODY = lock.hash_password("nobody has this password")


def _login_form(name: str) -> str:
    return (
        '<form method="post"><label for="name">Name</label>'
        f'<input id="name" name="name" autocomplete="username" autocapitalize="none" spellcheck="false" value="{name}" placeholder="owner">'
        '<label for="password">Password</label>'
        '<input id="password" name="password" type="password" autocomplete="current-password" required autofocus>'
        '<button>Sign in</button></form>'
    )


def _time(seconds: int) -> str:
    return f"{seconds} seconds" if seconds < 90 else f"{round(seconds / 60)} minutes"


async def logout(request: Request) -> Response:
    hall: Hall = request.app.state.hall
    if request.state.visitor and request.state.visitor.session:
        hall.keep.end_session(request.state.visitor.session)
    response = JSONResponse({"out": True})
    response.delete_cookie(hall.cookie, path="/", secure=hall.secure, httponly=True, samesite="lax")
    return response


async def open_link(request: Request) -> Response:
    """The link that `querion web` prints. It works once, on this computer."""
    hall: Hall = request.app.state.hall
    peer = request.client.host if request.client else ""
    if not hall.door.here_only or peer not in lock.LOCAL_NAMES | {"testclient"}:
        return RedirectResponse("/login", 303)
    ticket = lock.read_ticket(hall.secret, "open", request.query_params.get("key", ""))
    if not ticket or not hall.keep.use_ticket(ticket):
        if request.state.visitor:
            return RedirectResponse("/", 303)
        return _door("This link is used up", "Each link works once, for ten minutes. Get a new one in the terminal:"
                     '<code class="command">querion web</code>', status=403)
    return _enter(hall, OWNER, request, "/")


async def join(request: Request) -> Response:
    """Where an invited person chooses a password."""
    hall: Hall = request.app.state.hall
    ticket = lock.read_ticket(hall.secret, "join", request.query_params.get("key", ""))
    known = hall.keep.one("SELECT id, name FROM people WHERE invited = ? AND invited != ''", ticket) if ticket else None
    if not known:
        return _door("This invitation has ended", "It was used, replaced, or is older than seven days. Ask the owner for a new link.", status=403)
    lead = f"Welcome, {html.escape(known['name'])}. You will sign in as <strong>{html.escape(known['id'])}</strong>."
    form = (
        f'<form method="post"><input name="username" autocomplete="username" value="{html.escape(known["id"], quote=True)}" hidden readonly>'
        '<label for="password">New password</label>'
        f'<input id="password" name="password" type="password" autocomplete="new-password" minlength="{lock.SHORTEST}" required autofocus'
        f' aria-describedby="rule"><p id="rule" class="hint">At least {lock.SHORTEST} characters.</p><button>Save and open Querion</button></form>'
    )
    if request.method == "GET":
        return _door("Choose a password", lead, form)
    password = (await _form(request)).get("password", "")
    if reason := lock.weak(password):
        return _door("Choose a password", lead, form, reason, 400)
    try:
        hashed = await hall.hashing.make(password)
    except lock.Busy as exc:
        return _door("Choose a password", lead, form, str(exc), 503)
    person = hall.keep.join(ticket or "", hashed)
    if not person or not hall.person(person):
        return _door("This invitation has ended", "Ask the owner for a new link.", status=403)
    return _enter(hall, person, request, "/")


# Running

def settings(web: Starlette, config: Config) -> Any:
    """How the server listens. A proxy on this computer may say who the visitor is; anybody else may not."""
    import uvicorn
    return uvicorn.Config(
        web, host=lock.host_of(config), port=lock.port_of(config), log_level="warning", access_log=False, server_header=False, proxy_headers=True,
        forwarded_allow_ips=config.web.get("proxies") or "127.0.0.1", timeout_graceful_shutdown=5, limit_concurrency=500,
    )


async def serve(app: Any, gateway: Any = None, *, host: str = "", port: int = 0, browser: bool | None = None, socket: bool = True) -> None:
    """Runs until it is stopped. Refuses to start where strangers could walk in."""
    import uvicorn

    config: Config = app.config
    config.web = {**config.web, **({"host": host} if host else {}), **({"port": port} if port else {})}
    web = create(app, gateway)
    hall: Hall = web.state.hall
    port = lock.port_of(config)
    used, browser = await asyncio.to_thread(on_port, port, hall.secret), sys.stdout.isatty() if browser is None else browser
    if used == "this":                                  # `querion web` beside a running one: a new link is all that's needed
        _greet(hall, port, browser)
        return
    if used == "other":
        port = next_free(port) if hall.door.here_only and not config.web.get("port") else 0
        if not port:
            raise LockError(f"Another program uses port {lock.port_of(config)}. Set another one under web.port in the settings, or with --port.")
        config.web = {**config.web, "port": port}
    server = uvicorn.Server(settings(web, config))
    async with contextlib.AsyncExitStack() as stack:
        if socket:
            from querion.mcp_server import listen
            await stack.enter_async_context(listen(app))
        task = asyncio.create_task(server.serve())
        while not server.started and not task.done():       # noqa: ASYNC110  # uvicorn has no event for this
            await asyncio.sleep(0.02)
        if server.started:
            _greet(hall, port, browser)
        await task


def _greet(hall: Hall, port: int, browser: bool) -> None:
    if not hall.door.here_only:
        print(f"Querion is open at {hall.door.address or f'http://localhost:{port}'}", flush=True)
        return
    if os.environ.get("QUERION_SERVICE"):               # its words are kept in a log, and a link would let a reader of the log in
        print(f"Querion is open at http://127.0.0.1:{port}. To get in, run: querion web", flush=True)
        return
    link = make_link(hall.config, port=port)
    print(f"Querion is open on this computer. This link works once:\n\n  {link}\n\nFor another one, run: querion web", flush=True)
    if browser:
        with contextlib.suppress(Exception):
            webbrowser.open(link)


