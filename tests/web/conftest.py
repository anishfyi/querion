from __future__ import annotations

import asyncio
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from querion.server import create, settings
from querion.web.lock import make_link

from .stand import Stand, config

PASSWORD = "indigo throw on a hook"


class Site:
    """The real server on a real port, and people who visit it."""

    def __init__(self, app: Any, port: int, web: Any) -> None:
        self.app, self.port, self.web = app, port, web
        self.hall = web.state.hall
        self.at = f"http://127.0.0.1:{port}"
        self.visitors: list[httpx.AsyncClient] = []

    def stranger(self, **more: Any) -> httpx.AsyncClient:
        made = httpx.AsyncClient(base_url=self.at, timeout=20, **more)
        self.visitors.append(made)
        return made

    async def owner(self) -> httpx.AsyncClient:
        """Somebody who opened the link that the terminal shows."""
        visitor = self.stranger()
        await visitor.get(make_link(self.app.config, port=self.port))
        return await signed(visitor)

    async def sign_in(self, name: str, password: str) -> httpx.AsyncClient:
        visitor = self.stranger()
        got = await visitor.post("/login", data={"name": name, "password": password})
        assert got.status_code == 303, got.text
        return await signed(visitor)

    async def member(self, name: str, role: str) -> httpx.AsyncClient:
        """Somebody the owner invited, who chose a password with the link."""
        owner = await self.sign_in("owner", PASSWORD)
        made = await owner.post("/api/people", json={"id": name, "name": name.title(), "role": role})
        assert made.status_code == 200, made.text
        path = made.json()["link"].partition("/join?")[2]
        visitor = self.stranger()
        got = await visitor.post(f"/join?{path}", data={"password": f"{name} chose this one"})
        assert got.status_code == 303, got.text
        return await signed(visitor)


async def signed(visitor: httpx.AsyncClient) -> httpx.AsyncClient:
    me = await visitor.get("/api/me")
    assert me.status_code == 200, me.text
    visitor.headers["x-querion"] = me.json()["csrf"]
    return visitor


Start = Callable[..., Awaitable[Site]]


@pytest.fixture
async def start(tmp_path: Path) -> AsyncIterator[Start]:
    running: list[tuple[uvicorn.Server, asyncio.Task[None], Site]] = []

    async def go(app: Any = None, gateway: Any = None, *, delay: float = 0.0, **web: Any) -> Site:
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        made = tmp_path / "made"
        made.mkdir(exist_ok=True)
        app = app or Stand(config(tmp_path / "home", port=port, **web), delay=delay, files=made)
        await app.library.open()
        page = create(app, gateway)
        server = uvicorn.Server(settings(page, app.config))
        task = asyncio.create_task(server.serve())
        while not server.started:                   # noqa: ASYNC110
            await asyncio.sleep(0.005)
        site = Site(app, port, page)
        running.append((server, task, site))
        return site

    yield go
    for server, task, site in running:
        for visitor in site.visitors:
            await visitor.aclose()
        server.should_exit = True
        await task


@pytest.fixture
async def here(start: Start) -> Site:
    """Querion on somebody's own computer, without a password."""
    return await start()


@pytest.fixture
async def there(start: Start) -> Site:
    """Querion on a server, where people sign in."""
    return await start(password=PASSWORD)
