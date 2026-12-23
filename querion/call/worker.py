"""LiveKit's worker inside Querion's own process: it waits for rooms and answers one call in each."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import math
import os
import socket
from collections.abc import Awaitable, Callable
from typing import Any

from querion.config import Config

# LiveKit loads its own turn detector (450 MB, with a licence that isn't open) into every worker unless this is set first.
os.environ["LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE"] = "0"

from livekit.agents import AgentServer, JobContext, JobExecutorType, JobRequest  # noqa: E402

log = logging.getLogger("querion")


class _Discreet(logging.Filter):
    """LiveKit marks what somebody said with lk.pii. That never reaches a log, since it could be the code. What the WebRTC
    library says about its own work helps nobody who runs Querion."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.getMessage().startswith(("libwebrtc", "livekit_ffi")):
            return False
        for name in [n for n in record.__dict__ if n.startswith("lk.pii")]:
            del record.__dict__[name]
        return record.levelno > logging.DEBUG


_discreet = _Discreet()


def discreet() -> None:
    names = ["livekit", "livekit.agents", *(n for n in logging.root.manager.loggerDict if n.startswith("livekit"))]
    for name in dict.fromkeys(names):
        logger = logging.getLogger(name)
        if _discreet not in logger.filters:
            logger.addFilter(_discreet)
        if logger.getEffectiveLevel() < logging.WARNING:
            logger.setLevel(logging.WARNING)


def agent_name(config: Config, chosen: str = "") -> str:
    """One name for this Querion, so that two of them on one LiveKit project don't take each other's calls."""
    where = f"{socket.gethostname()}:{config.home.expanduser().resolve()}"
    return chosen or f"querion-{hashlib.sha256(where.encode()).hexdigest()[:8]}"


class Worker:
    def __init__(self, name: str, answer: Callable[[JobContext], Awaitable[None]], *, url: str, key: str, secret: str) -> None:
        discreet()
        self.name = name
        self.server = AgentServer(
            job_executor_type=JobExecutorType.THREAD, num_idle_processes=1, ws_url=url, api_key=key, api_secret=secret,
            host="127.0.0.1", port=0,                                       # its health page is nobody else's business
            # A busy laptop must not refuse its owner's call, nor a second room that comes while the first is still starting.
            load_fnc=lambda: 0.0, load_threshold=math.inf,
            drain_timeout=2, session_end_timeout=5.0, shutdown_process_timeout=5.0,
        )
        self.server.rtc_session(answer, agent_name=name, on_request=_accept)
        self.up = asyncio.Event()
        self.server.on("worker_registered", lambda *_: self.up.set())

    async def run(self) -> None:
        """Until it is cancelled. LiveKit's client connects again by itself; when it gives up, this raises."""
        try:
            await self.server.run()
        finally:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(8):
                    await self.server.aclose()


async def _accept(request: JobRequest) -> None:
    said: Any = None
    with contextlib.suppress(ValueError):
        said = json.loads(request.job.metadata or "null")
    identity = said.get("querion_agent") if isinstance(said, dict) else None
    await request.accept(name="Querion", identity=str(identity or f"agent-{request.id}"))
