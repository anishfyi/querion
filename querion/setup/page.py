"""The web page, passwords, the public address, and who may see what."""

from __future__ import annotations

import os
import re
import sys
from typing import Any
from urllib.parse import urlsplit

from querion.setup.book import Book
from querion.setup.talk import Option, Talk
from querion.web import lock

PROXY = """querion.example.com {
    reverse_proxy 127.0.0.1:8686
}"""


def in_image() -> bool:
    """In a container the page is reached through a published port, so it can't be open to this computer only."""
    return bool(os.environ.get("QUERION_IMAGE"))


def listen(book: Book) -> None:
    """In a container, take what comes through the published port, and let the https server beside it say who the visitor is."""
    now = dict(book.data.get("web") or {})
    if in_image():
        book.put("web", {"host": "0.0.0.0", **({"proxies": lock.PRIVATE} if now.get("address") else {}), **now})  # noqa: S104


def ask_page(talk: Talk, book: Book) -> None:
    now = dict(book.data.get("web") or {})
    if in_image():
        talk.say("Querion runs in a container, so its web page always asks for a password.")
        listen(book)
        ask_password(talk, book)
        if talk.yes("Will other people open it from their own computers?", default=bool(now.get("address"))):
            ask_address(talk, book)
            listen(book)
            team_role(book)
        book.save()
        talk.good("Sign in with the name owner and this password.")
        return
    others = bool(now.get("address")) or str(now.get("host") or "127.0.0.1") not in lock.LOCAL_NAMES
    who = talk.choose(
        "Who opens Querion's web page?",
        [
            Option("me", "Only I, on this computer", "no password; a link that works once opens it"),
            Option("team", "Other people too, from their own computers", "needs an address and a password"),
        ],
        "team" if others else "me",
    )
    if who == "me":
        if others:
            for key in ("address", "host"):
                now.pop(key, None)
            book.put("web", now or None)
            book.save()
        talk.good("Open it any time with: querion web")
        return
    ask_address(talk, book)
    ask_password(talk, book)
    team_role(book)
    book.save()
    talk.good("Sign in with the name owner and this password. Invite the others in the page, under People.")


def ask_address(talk: Talk, book: Book, *, needed: bool = True) -> str:
    """The https address that leads to this Querion. Sets a password too, because it is then on the internet."""
    now = dict(book.data.get("web") or {})
    talk.say(
        "Which address leads to this computer? Give Querion a name of its own, such as https://querion.example.com, and let a web server "
        "pass it on to port 8686. With Caddy the whole file is this, and the certificate comes by itself:"
    )
    talk.code(PROXY)
    talk.note("Behind a firewall, a tunnel such as Cloudflare Tunnel or Tailscale Funnel does the same.")
    given = talk.ask("Address", str(now.get("address") or ""), optional=not needed, check=address)
    if not given:
        return ""
    book.put("web", {**now, "address": given})
    book.save()
    if not needed:
        if not now.get("password"):
            talk.say("The web page is then on the internet as well, so it needs a password.")
            ask_password(talk, book)
        team_role(book)
        book.save()
    return given


def address(given: str) -> str:
    given = given.strip().rstrip("/")
    if "://" not in given:
        given = f"https://{given}"
    at = urlsplit(given)
    if at.scheme not in ("https", "http") or not at.hostname or at.path or at.query or not re.fullmatch(r"[\w.-]+", at.hostname):
        raise ValueError("Write the whole address and nothing after it, for example https://querion.example.com")
    if at.scheme == "http" and at.hostname not in lock.LOCAL_NAMES and not re.match(r"(10|192\.168|172\.(1[6-9]|2\d|3[01]))\.", at.hostname):
        raise ValueError("Passwords would go over the internet in the open. Use an address that starts with https.")
    return given


def ask_password(talk: Talk, book: Book) -> None:
    def strong(given: str) -> str:
        if reason := lock.weak(given):
            raise ValueError(reason)
        return given

    while True:
        first = talk.ask(f"A password for you, at least {lock.SHORTEST} characters", hidden=True, check=strong)
        if first == talk.ask("The same password again", hidden=True):
            break
        talk.warn("Those two weren't the same.")
    keep_password(book, first)


def keep_password(book: Book, password: str) -> None:
    """Only its scrypt hash is kept."""
    if reason := lock.weak(password):
        raise ValueError(reason)
    hashed = password if lock.is_hash(password) else lock.hash_password(password)
    book.put("web", {**(book.data.get("web") or {}), "password": book.secret("QUERION_WEB_PASSWORD", hashed)})


def password_from_input(book: Book) -> None:
    """`querion setup --password` on a server: one line from a pipe, so that it is in no list of processes."""
    given = sys.stdin.readline().rstrip("\r\n") or os.environ.get("QUERION_SETUP_PASSWORD", "")
    if not given:
        raise ValueError("Give the password on one line, for example: querion setup --password < password.txt")
    keep_password(book, given)


# People


def team_role(book: Book) -> None:
    """A role for colleagues: they see all sources and can't change anything in Querion."""
    people: dict[str, Any] = dict(book.data.get("people") or {})
    roles = dict(people.get("roles") or {})
    if "team" in roles:
        return
    book.put("people", {**people, "roles": {**roles, "team": {"sources": [], "hide": []}}})


def owner_id(book: Book, channel: str, id: str) -> None:
    """Remember who the owner is in one chat app."""
    people: dict[str, Any] = dict(book.data.get("people") or {})
    members = [dict(m) for m in people.get("members") or []]
    owner = next((m for m in members if m.get("role") == "owner"), None)
    if owner is None:
        members.insert(0, owner := {"name": "Owner", "role": "owner"})
    owner[channel] = id
    book.put("people", {**people, "members": members})
