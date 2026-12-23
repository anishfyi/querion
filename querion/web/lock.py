"""Who is at the door: passwords, sessions, one-time links, API keys and limits on tries.

The page opens without a password only on this computer, and only through a link that
works once. Everywhere else a person signs in. Programs use a key that belongs to a person.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import os
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from querion.config import Config

N, R, P = 2**15, 8, 1           # scrypt: about 32 MB and 60 ms for one try
OWNER = "owner"             # the sign-in name of the person whose Querion this is
SHORTEST = 10                   # characters in a password
LINK_SECONDS = 600
INVITE_SECONDS = 7 * 86400
SESSION_SECONDS = 30 * 86400
LOCAL_NAMES = {"127.0.0.1", "localhost", "::1"}

class LockError(RuntimeError):
    """Something the owner has to set right before the page can open."""


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return ":".join(["scrypt", str(N), str(R), str(P), _b64(salt), _b64(_scrypt(password, salt, N, R, P))])


def is_hash(value: str) -> bool:
    return value.startswith("scrypt:") and value.count(":") == 5


def check_password(password: str, stored: str) -> bool:
    try:
        name, n, r, p, salt, digest = stored.split(":")
        if name != "scrypt" or int(n) > 2**18 or len(password) > 1024:
            return False
        return hmac.compare_digest(_scrypt(password, _unb64(salt), int(n), int(r), int(p)), _unb64(digest))
    except (ValueError, TypeError):
        return False


class Busy(RuntimeError):
    """More people are signing in at this moment than Querion can check."""


class Hashing:
    """Each hash needs 32 MB of memory and a moment of the processor. Two run at once, over all addresses, and few may wait."""

    AT_ONCE, WAITING = 2, 30

    def __init__(self) -> None:
        self._turns, self.inside = asyncio.Semaphore(self.AT_ONCE), 0

    async def _run(self, work: Callable[..., Any], *values: str) -> Any:
        if self.inside >= self.AT_ONCE + self.WAITING:
            raise Busy("Many people are signing in at this moment. Try again in a few seconds.")
        self.inside += 1
        try:
            async with self._turns:
                return await asyncio.to_thread(work, *values)
        finally:
            self.inside -= 1

    async def check(self, password: str, stored: str) -> bool:
        return bool(await self._run(check_password, password, stored))

    async def make(self, password: str) -> str:
        return str(await self._run(hash_password, password))


def weak(password: str) -> str:
    """Why a password can't be used, or nothing."""
    if len(password) < SHORTEST:
        return f"Use at least {SHORTEST} characters."
    if len(password) > 1024:
        return "Use at most 1,024 characters."
    if len(set(password.lower())) < 5:
        return "Use more different characters."
    return ""


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r, dklen=32)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# Signing

def read_secret(home: Path) -> bytes:
    """The key that signs cookies and links. Made once, readable by this user alone."""
    path = home / "web.key"
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        found = path.read_bytes()
        if len(found) >= 32:
            return found
    except FileNotFoundError:
        pass
    made = secrets.token_bytes(32)
    path.unlink(missing_ok=True)
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:             # another process made it a moment ago
        return path.read_bytes()
    with os.fdopen(handle, "wb") as file:
        file.write(made)
    return made


def sign(secret: bytes, use: str, text: str) -> str:
    return _b64(hmac.new(secret, f"{use}\n{text}".encode(), hashlib.sha256).digest())


def seal(secret: bytes, use: str, text: str) -> str:
    return f"{text}.{sign(secret, use, text)}"


def unseal(secret: bytes, use: str, sealed: str) -> str | None:
    text, dot, mark = sealed.rpartition(".")
    if not dot or not hmac.compare_digest(mark.encode(), sign(secret, use, text).encode()):
        return None
    return text


def make_link(config: Config, *, port: int | None = None) -> str:
    """An address that opens the page on this computer once, in the next ten minutes.

    It needs no running server: the server knows the same key file.
    """
    ticket = seal(read_secret(config.home), "open", f"{int(time.time()) + LINK_SECONDS}.{secrets.token_urlsafe(12)}")
    return f"http://127.0.0.1:{port or port_of(config)}/open?key={ticket}"


def read_ticket(secret: bytes, use: str, sealed: str) -> str | None:
    """The unique part of a link that is still in time, or None."""
    text = unseal(secret, use, sealed)
    if text is None:
        return None
    until, _, unique = text.partition(".")
    return unique if until.isdigit() and int(until) >= time.time() else None


def port_of(config: Config) -> int:
    return int(config.web.get("port") or 8686)


def host_of(config: Config) -> str:
    """In a container, 127.0.0.1 would be reached by nobody, so there the usual place is every address, with a password."""
    return str(config.web.get("host") or ("0.0.0.0" if os.environ.get("QUERION_IMAGE") else "127.0.0.1"))  # noqa: S104


PRIVATE = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"     # where the https server beside a container is


def web_of(config: Config) -> dict[str, Any]:
    """The settings of the page. compose.yaml passes on the name that its https server has, and that is the address when none is set.

    Without an address the cookie would also go over http, and all visitors would share one count of wrong passwords.
    """
    name = os.environ.get("QUERION_DOMAIN", "").strip() if os.environ.get("QUERION_IMAGE") else ""
    if not name or config.web.get("address"):
        return config.web
    return {"proxies": PRIVATE, **config.web, "address": f"https://{name}"}


# Where the page may be opened

@dataclass
class Door:
    """What this installation asks of a visitor."""

    password: str           # the owner's, as a hash; empty when none is set
    address: str            # the public address, without a slash at the end
    here_only: bool         # opened by a one-time link on this computer
    names: set[str]         # host names a request may carry; empty means any

    @classmethod
    def of(cls, config: Config) -> Door:
        address = str(config.web.get("address") or "").rstrip("/")
        name = (urlsplit(address).hostname or "").lower() if address else ""
        if address and not name:
            raise LockError("web.address should be a full address, for example https://querion.example.com.")
        password = str(config.web.get("password") or "")
        if password and not is_hash(password):
            if reason := weak(password):
                raise LockError(f"The password in web.password is too weak. {reason}")
            password = hash_password(password)
        here = host_of(config) in LOCAL_NAMES and (not name or name in LOCAL_NAMES)
        if not here and not password:
            raise LockError("Querion can be reached from other computers with these settings, so it needs a password. Run: querion setup --password")
        extra = {str(n).lower() for n in config.web.get("names") or []}
        names = LOCAL_NAMES | {name} | extra if (here or name) else set()
        return cls(password=password, address=address, here_only=here and not password, names=names - {""})


# Limits on tries

class Tries:
    """Slows down guessing. After a few wrong tries the wait is half a minute, and it doubles each time.

    One address gets five tries. One name gets twenty, over all addresses, so that a
    stranger can't easily keep the real person out. A try counts from the moment it comes in,
    before its password is looked at, so that many at the same moment gain nothing.
    """

    LONGEST = 900.0

    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self.wrong: dict[str, tuple[int, float]] = {}

    def wait(self, *keys: str) -> int:
        """Seconds until the next try is allowed. Zero means now."""
        now = self.clock()
        return max((int(until - now) + 1 for key in keys if (until := self.wrong.get(key, (0, 0.0))[1]) > now), default=0)

    def begin(self, *keys: str) -> int:
        """Counts a try, or gives the seconds to wait when no more are left. Nothing may be awaited between the two."""
        if wait := self.wait(*keys):
            return wait
        now = self.clock()
        if len(self.wrong) > 10_000:        # forget old ones before the list grows without end
            self.wrong = {k: v for k, v in self.wrong.items() if v[1] > now}
        for key in keys:
            count = self.wrong.get(key, (0, 0.0))[0] + 1
            free = 20 if key.startswith("name:") else 5
            pause = 0.0 if count < free else min(self.LONGEST, 30.0 * 2 ** min(count - free, 10))
            self.wrong[key] = (count, now + pause)
        return 0

    def passed(self, *keys: str) -> None:
        for key in keys:
            self.wrong.pop(key, None)


def ip_key(client: str) -> str:
    """One line on the internet. With IPv6 a home gets billions of addresses, so there its network counts."""
    try:
        at = ipaddress.ip_address(client.partition("%")[0])
    except ValueError:
        return f"ip:{client}"
    if isinstance(at, ipaddress.IPv6Address):
        return f"ip:{at.ipv4_mapped or ipaddress.ip_network((at, 64), strict=False)}"
    return f"ip:{at}"


# API keys: long random words, so a plain hash is enough

def new_key() -> tuple[str, str]:
    """The key to show once, and the hash to keep."""
    key = "qk_" + secrets.token_urlsafe(32)
    return key, hash_key(key)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()
