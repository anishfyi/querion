"""Who uses a port on this computer. A second Querion shouldn't start beside the first one.

The health page signs a random word with this installation's own secret. So one Querion knows
itself from another, such as the demo, and a stranger who asks learns nothing.
"""

from __future__ import annotations

import hmac
import secrets
import socket

import httpx

from querion.web import lock


def signed(secret: bytes, word: str) -> str:
    return lock.sign(secret, "health", word[:64])


def answers(address: str, secret: bytes) -> bool:
    """Whether this very installation is behind an address."""
    word = secrets.token_urlsafe(16)
    try:
        reply = httpx.get(f"{address}/healthz", params={"n": word}, timeout=5, follow_redirects=False)
    except httpx.HTTPError:
        return False
    return reply.status_code == 200 and hmac.compare_digest(reply.headers.get("x-querion", "").encode(), signed(secret, word).encode())


def on_port(port: int, secret: bytes) -> str:
    """Who answers there: "free", "this" installation, or "other" for any other program."""
    if _open(port):
        return "this" if answers(f"http://127.0.0.1:{port}", secret) else "other"
    return "free"


def next_free(port: int) -> int:
    return next((p for p in range(port + 1, port + 50) if not _open(p)), 0)


def _open(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0
