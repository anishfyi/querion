"""What an error may say, and to whom.

An error reaches whoever asked the question. So it never shows a secret, an address or a
login, and of a database's own words only the line that says what is wrong: the lines after
it repeat the query and guess at names, which may be names that this person shouldn't know.
Whoever sets a source up needs the rest, so `check` shows `for_owner(error)`.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from querion.sources._common import mask, secrets_in, short
from querion.sources.base import SourceError

_GUESS = re.compile(r"[\s.;,(]*\b(?:did you mean|maybe you meant|perhaps you meant|candidate bindings|hint:).*", re.I | re.S)
_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s'\"<>)\]]+", re.I)
_HOST_AND_PORT = re.compile(r"(?<![\w.@/-])[\w-]+(?:\.[\w-]+)+:\d{2,5}(?![\w.])")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_NUMBERS = re.compile(r"(?<![\w.:])(?:\d{1,3}(?:\.\d{1,3}){3}|\[?[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}\]?)(?::\d{1,5})?(?![\w:])", re.I)
_PLACES = ("host", "server", "endpoint", "account", "base_url", "url")
_LOGINS = ("user", "username", "login")


def one_line(text: Any) -> str:
    """The line of somebody else's words that says what is wrong, without guesses and addresses."""
    lines = [line.strip() for line in str(text)[:20_000].splitlines() if line.strip()]
    line = next((one for one in lines if not one.endswith(":")), lines[0] if lines else "")[:2_000]
    return _GUESS.sub("", _HOST_AND_PORT.sub("[address]", _URL.sub("[address]", line)))


def fault(text: str, more: str = "") -> SourceError:
    """An error with a part that is only for whoever set the source up, such as a path or an address."""
    exc = SourceError(text)
    exc.for_owner = f"{text} {more}".strip()                                # type: ignore[attr-defined]
    return exc


def for_owner(exc: Exception) -> str:
    return getattr(exc, "for_owner", "") or str(exc)


class Discreet:
    """Makes the errors of one source, which it knows the secrets, the address and the login of."""

    def __init__(self, name: str, settings: Mapping[str, Any]) -> None:
        self.name = name
        self.secrets = secrets_in(settings)
        hosts, logins = set(), set()
        for key in _PLACES:
            if given := str(settings.get(key) or ""):
                parts = urlsplit(given if "://" in given else f"//{given}")
                hosts.update(filter(None, (given if "/" not in given else "", parts.hostname)))
                logins.update(filter(None, (parts.username,)))
        logins.update(str(settings[key]) for key in _LOGINS if settings.get(key))
        self._hosts = [re.compile(rf"(?:\b[a-z][a-z0-9+.-]*://)?(?<![\w.-]){re.escape(h)}(?::\d+)?(?![\w-]|\.\w)", re.I)
                       for h in sorted(hosts, key=len, reverse=True)]
        self._logins = [re.compile(rf"(?<=['\"`]){re.escape(who)}(?=['\"`@])|(?<=\buser ){re.escape(who)}\b"
                                   rf"|(?<![\w.]){re.escape(who)}(?=: )", re.I)
                        for who in sorted(logins, key=len, reverse=True)]

    def __call__(self, said: Exception | str, most: int = 600) -> SourceError:
        full = for_owner(said) if isinstance(said, Exception) else said
        exc = SourceError(short(self.hide(mask(str(said), self.secrets)), most))
        exc.for_owner = short(mask(full, self.secrets), most)               # type: ignore[attr-defined]
        return exc

    def hide(self, text: str) -> str:
        for host in self._hosts:
            text = host.sub(self.name, text)
        for login in self._logins:
            text = login.sub("[login]", text)
        return _NUMBERS.sub(_address, _EMAIL.sub("[login]", text))


def _address(found: re.Match[str]) -> str:
    """Only what really is an address: 10:30:00 and 1.2.3 aren't."""
    text = found.group()
    for part in (text, text.rpartition(":")[0]):
        try:
            ipaddress.ip_address(part.strip("[]"))
        except ValueError:
            continue
        return "[address]" if text.strip(":") else text
    return text
