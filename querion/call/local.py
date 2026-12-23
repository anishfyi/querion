"""A LiveKit server on this computer, for talking to Querion without a phone. It listens to nobody outside."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import shutil
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

log = logging.getLogger("querion")


@dataclass
class Rooms:
    """A LiveKit server or project, and the key for it."""

    url: str
    key: str
    secret: str


def there() -> bool:
    return shutil.which("livekit-server") is not None


def free_port(kind: int = socket.SOCK_STREAM) -> int:
    with socket.socket(socket.AF_INET, kind) as found:
        found.bind(("127.0.0.1", 0))
        return int(found.getsockname()[1])


@contextlib.asynccontextmanager
async def server() -> AsyncIterator[Rooms]:
    rooms = Rooms(f"ws://127.0.0.1:{free_port()}", "querion", secrets.token_hex(32))
    settings = {
        "port": int(rooms.url.rpartition(":")[2]), "bind_addresses": ["127.0.0.1"], "logging": {"level": "error"},
        "rtc": {"udp_port": free_port(socket.SOCK_DGRAM), "tcp_port": free_port(), "node_ip": "127.0.0.1", "use_external_ip": False,
                "enable_loopback_candidate": True, "stun_servers": ["127.0.0.1:9"]},          # else it names Google's to the browser
    }
    # The key goes through the environment, where other people's `ps` doesn't show it.
    environ = {"LIVEKIT_KEYS": f"{rooms.key}: {rooms.secret}", "PATH": "/usr/bin:/bin"}
    child = await asyncio.create_subprocess_exec(shutil.which("livekit-server") or "livekit-server", "--config-body", json.dumps(settings),
                                                 env=environ, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                                                 stderr=asyncio.subprocess.DEVNULL, start_new_session=True)      # Ctrl+C reaches Querion first
    try:
        async with httpx.AsyncClient(timeout=1) as web:
            for _ in range(150):
                if child.returncode is not None:
                    break
                with contextlib.suppress(httpx.HTTPError):
                    if (await web.get(rooms.url.replace("ws", "http", 1))).status_code == 200:
                        yield rooms
                        return
                await asyncio.sleep(0.1)
        raise RuntimeError("livekit-server didn't start on this computer. Try it by itself with: livekit-server --dev")
    finally:
        if child.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                child.terminate()
            try:
                async with asyncio.timeout(8):
                    await child.wait()
            except TimeoutError:
                child.kill()
                await child.wait()
