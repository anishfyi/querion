"""Short-lived tokens for services that want more than a fixed key. Each is fetched once and renewed before it ends."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives import serialization

from querion.guard.http import ReadOnlyHttp
from querion.sources._errors import fault
from querion.sources.base import SourceError

_HIDDEN = ("assertion", "refresh_token", "client_secret")
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


class Token:
    """Gives the headers of a request, and asks for a new token when the old one has less than a minute left."""

    def __init__(self, fetch: Callable[[], Awaitable[tuple[str, float]]], extra: Mapping[str, str] | None = None, *,
                 limited: bool = False, name: str = "Authorization", before: str = "Bearer ") -> None:
        self._fetch, self._extra = fetch, dict(extra or {})
        self.limited = limited                                              # to the scope that was asked for
        self._name, self._before = name, before
        self._value, self._ends = "", 0.0
        self._turn = asyncio.Lock()

    async def headers(self) -> dict[str, str]:
        async with self._turn:
            if time.time() > self._ends - 60:
                self._value, lasts = await self._fetch()
                self._ends = time.time() + lasts
        return {self._name: f"{self._before}{self._value}", **self._extra}


async def exchange(url: str, form: Mapping[str, str], *, headers: Mapping[str, str] | None = None) -> tuple[str, float]:
    """Trade a credential for an access token at an OAuth address."""
    parts = urlsplit(url)
    http = ReadOnlyHttp(
        f"{parts.scheme}://{parts.netloc}",
        post=[parts.path],
        headers={**FORM, **(headers or {})},
        secrets=[form[k] for k in _HIDDEN if k in form],
    )
    try:
        found = (await http.post(parts.path, urlencode(form), timeout=20)).json()
    finally:
        await http.close()
    if not found.get("access_token"):
        raise SourceError(f"{parts.hostname} gave no access token.")
    return found["access_token"], float(found.get("expires_in") or 3600)


# --- Google ------------------------------------------------------------------

def google(settings: Mapping[str, Any], scope: str) -> Token:
    """A token for one read-only scope: from a service account file, a `gcloud` sign-in, or the server Querion runs on."""
    account = _account(settings)
    if account is None:
        return Token(_from_server)
    if account.get("type") == "service_account":
        url = str(account.get("token_uri") or "https://oauth2.googleapis.com/token")

        async def by_key() -> tuple[str, float]:
            now = int(time.time())
            claims = {"iss": account["client_email"], "scope": scope, "aud": url, "iat": now, "exp": now + 3600}
            signed = jwt.encode(claims, account["private_key"], algorithm="RS256", headers={"kid": account.get("private_key_id", "")})
            return await exchange(url, {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": signed})
        return Token(by_key, limited=True)
    if account.get("type") == "authorized_user":
        async def by_refresh() -> tuple[str, float]:
            return await exchange("https://oauth2.googleapis.com/token", {
                "grant_type": "refresh_token", "refresh_token": account["refresh_token"], "client_id": account["client_id"],
                "client_secret": account["client_secret"]})
        return Token(by_refresh, {"x-goog-user-project": account["quota_project_id"]} if account.get("quota_project_id") else None)
    raise SourceError("The Google credentials file should be the JSON key of a service account.")


def google_project(settings: Mapping[str, Any]) -> str:
    account = _account(settings) or {}
    return str(settings.get("project") or account.get("project_id") or account.get("quota_project_id") or "")


def google_email(settings: Mapping[str, Any]) -> str:
    """The address that a file has to be shared with."""
    return str((_account(settings) or {}).get("client_email") or "")


def _account(settings: Mapping[str, Any]) -> dict[str, Any] | None:
    """`credentials` holds the path of the key file, or the JSON itself. Without it, the usual places are tried."""
    given = settings.get("credentials") or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if isinstance(given, dict):
        return given
    if given and str(given).lstrip().startswith("{"):
        text = str(given)
    else:
        usual = Path.home() / ".config" / "gcloud" / "application_default_credentials.json"
        path = Path(settings.get("base_dir") or ".") / Path(str(given)).expanduser() if given else usual
        if not path.is_file():
            if given:
                raise fault("There is no Google credentials file where 'credentials' points.", f"It points to {path}.")
            return None
        text = path.read_text()
    try:
        return dict(json.loads(text))
    except ValueError:
        raise SourceError("The Google credentials aren't valid JSON.") from None


async def _from_server() -> tuple[str, float]:
    http = ReadOnlyHttp("http://metadata.google.internal", allow=["/computeMetadata/v1/instance/service-accounts/default/token"],
                        headers={"Metadata-Flavor": "Google"}, tries=1)
    try:
        found = (await http.get("/computeMetadata/v1/instance/service-accounts/default/token", timeout=5)).json()
    except SourceError:
        raise SourceError("Querion has no Google credentials. Set 'credentials' to the key file of a service account.") from None
    finally:
        await http.close()
    return found["access_token"], float(found["expires_in"])


# --- Snowflake ------------------------------------------------------------------

def snowflake_key(account: str, user: str, key: str, passphrase: str = "") -> Token:
    """A token signed with the user's private key, as Snowflake describes for its SQL API."""
    try:
        private = serialization.load_pem_private_key(key.encode(), passphrase.encode() or None)
    except (ValueError, TypeError):
        raise SourceError("The Snowflake private key can't be read. Check the file and its passphrase.") from None
    public = private.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    mark = "SHA256:" + base64.b64encode(hashlib.sha256(public).digest()).decode()
    short = account.split("-")[0] if ".global" in account else account.split(".")[0]
    who = f"{short}.{user}".upper()

    async def sign() -> tuple[str, float]:
        now = int(time.time())
        return jwt.encode({"iss": f"{who}.{mark}", "sub": who, "iat": now, "exp": now + 3540}, private, algorithm="RS256"), 3540.0
    return Token(sign, {"X-Snowflake-Authorization-Token-Type": "KEYPAIR_JWT"})
