"""The way from Chert's FaceTime line into a room.

Chert is an outside service. On a laptop Querion starts Chert's published connector as a program of its own and reads
the records that it prints. On a server Chert sends each call to a web address (`doorbell.py`). Both use only what
Chert documents: https://app.chert.dev/skills.md and https://docs.chert.dev.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
import re
import shlex
import shutil
import signal
import subprocess
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from querion.call.line import Line
from querion.config import ConfigError
from querion.setup.calls import CHERT

log = logging.getLogger("querion")

API = "https://app.chert.dev/api/v1"
HOSTS = ("app.chert.dev",)                      # the key goes nowhere else

# What the connector gets from Querion's surroundings: enough to run Node behind a proxy, and no key but LiveKit's.
_PASSED = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "SYSTEMROOT", "APPDATA",
           "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "no_proxy", "all_proxy", "NODE_EXTRA_CA_CERTS",
           "SSL_CERT_FILE", "SSL_CERT_DIR", "npm_config_cache", "npm_config_registry", "NPM_CONFIG_CACHE", "NPM_CONFIG_REGISTRY", "NVM_DIR",
           "VOLTA_HOME", "FNM_DIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "CHERT_HOME")
_STEADY = 120.0                                 # seconds after which a new failure starts with a short pause again


class ChertError(RuntimeError):
    pass


class Project:
    """The person's own Chert project, asked with the person's own key."""

    def __init__(self, project_id: str, api_key: str, *, api: str = API) -> None:
        at = urlsplit(api)
        if not (at.scheme == "https" and at.netloc in HOSTS) and at.hostname != "127.0.0.1":
            raise ConfigError("Chert's address must be app.chert.dev, because the key may go nowhere else.")
        self._web = httpx.AsyncClient(base_url=api, timeout=5, follow_redirects=False,
                                      headers={"Authorization": f"Bearer {api_key}", "X-Chert-Project-Id": project_id})

    async def call(self, call_id: str) -> dict[str, Any]:
        got = await self._web.get(f"/calls/{quote(call_id, safe='')}")
        if got.status_code != 200:
            raise ChertError(f"Chert answered {got.status_code}")
        body = got.json()
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise ChertError("Chert's answer has no call in it")
        return data

    async def caller(self, call_id: str) -> str:
        """The phone number or email address that calls, or nothing when Chert doesn't know it."""
        for wait in (0.3, 0.6, 1.0, 0.0):               # the call can be younger than its record
            with contextlib.suppress(httpx.HTTPError, ChertError, ValueError):
                if found := origin((await self.call(call_id)).get("from")):
                    return found
            await asyncio.sleep(wait)
        return ""

    async def is_there(self, call_id: str) -> bool | None:
        """Whether the caller is on the line. None when the call is over."""
        call = await self.call(call_id)
        if call.get("status") in ("ended", "failed", "rejected"):
            return None
        events = call.get("facetime_call_events") or []
        return call.get("status") == "active" and any(
            isinstance(e, dict) and e.get("event_type") == "bridge_ready" and e.get("source") == "worker" for e in events)

    async def hang_up(self, call_id: str) -> None:
        got = await self._web.post(f"/calls/{quote(call_id, safe='')}/end", json={}, headers={"Idempotency-Key": f"querion-end-{call_id}"[:200]})
        if got.status_code >= 300:
            raise ChertError(f"Chert answered {got.status_code}")

    async def close(self) -> None:
        await self._web.aclose()


def origin(given: Any) -> str:
    """The number or address in Chert's `from`, when it looks like one."""
    if not isinstance(given, dict) or given.get("type") not in ("phone_number", "email"):
        return ""
    value = str(given.get("value") or "").strip()
    looks = r"\+?[0-9][0-9 ().-]{5,24}" if given["type"] == "phone_number" else r"[^\s@]{1,64}@[^\s@]{1,190}"
    return value if re.fullmatch(looks, value) else ""


# What a person can do about it, by the code that the connector prints. {chert} is how the program is started.
_SIGN_IN = "Querion isn't signed in to Chert on this computer. Run: {chert} login"
_ADVICE = {
    "login_required": _SIGN_IN,
    "invalid_token": _SIGN_IN,
    "unsupported_runtime": "Chert's connector needs Node.js 22.12 or later, 24 or 26. Get one at https://nodejs.org.",
    "project_required": "There is no Chert project under this sign-in yet. Run: {chert} onboard",
    "project_selection_required": "You have more than one Chert project. Put the id of the right one in `call.connector.project`.",
    "project_role_insufficient": "Only an owner or admin of the Chert project can connect the line. Ask one of them, or sign in as one.",
    "line_required": "Your Chert project has no FaceTime line yet. Get one at https://app.chert.dev, or run: {chert} onboard",
    "project_requires_one_line": "The connector works with projects that have exactly one line. Use a project with one line for Querion.",
    "line_not_customer_decides": "The line isn't set to let your own agent answer. Run: {chert} setup",
    "line_paused": "The line is paused at Chert. See its page at https://app.chert.dev.",
    "shared_line_paused": "The shared line is paused at Chert. See its page at https://app.chert.dev.",
    "shared_allocation_inactive": "Your place on the shared line isn't active, perhaps because the trial or the plan has ended. "
                                  "See https://app.chert.dev.",
    "line_unacknowledged": "Chert hasn't confirmed the line yet. Querion tries again.",
    "line_offline": "The line is offline at Chert. Querion tries again.",
    "line_draining": "The line is being changed at Chert. Querion tries again.",
    "worker_unavailable": "Chert has no machine free for the line at the moment. Querion tries again.",
    "line_in_use": "Another program holds the line, perhaps Querion on another computer. Stop it there. Querion tries again.",
    "line_in_call": "The line is in a call. Querion tries again when it is over.",
    "livekit_credentials_missing": "The connector got no LiveKit keys. Set LIVEKIT_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET.",
    "livekit_credentials_invalid": "LiveKit doesn't accept the key. All three LIVEKIT values have to come from one project.",
    "livekit_url_invalid": "LIVEKIT_URL should start with wss:// and come from your project at https://cloud.livekit.io.",
    "livekit_unreachable": "LiveKit can't be reached. Querion tries again.",
    "backend_unreachable": "Chert can't be reached. Querion tries again.",
    "transport_unavailable": "The connection to Chert didn't come about. Querion tries again.",
    "env_file_unreadable": "The connector couldn't read its settings file. Run: {chert} setup",
    "invalid_dev_setup": "The connector's own settings are damaged. Run: {chert} setup",
}
_ASKS_A_PERSON = {"login_required", "invalid_token", "unsupported_runtime", "project_required", "project_selection_required",
                  "project_role_insufficient", "line_required", "project_requires_one_line", "line_not_customer_decides",
                  "shared_allocation_inactive", "livekit_credentials_missing", "livekit_credentials_invalid", "livekit_url_invalid",
                  "env_file_unreadable", "invalid_dev_setup"}


def advice(code: str, words: str = "", chert: str = CHERT) -> str:
    """One plain sentence for a person. What Querion has no words for is told in the program's own."""
    if code in _ADVICE:
        return _ADVICE[code].format(chert=chert)
    return f"Chert's connector says: {words.strip()[:300]} ({code})" if words.strip() else f"Chert's connector stopped ({code or 'no reason given'})."


def surroundings(url: str, key: str, secret: str, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    given = os.environ if environ is None else environ
    return {**{name: given[name] for name in _PASSED if given.get(name)},
            "LIVEKIT_URL": url, "LIVEKIT_API_KEY": key, "LIVEKIT_API_SECRET": secret,
            "CHERT_TELEMETRY_DISABLED": "1", "DO_NOT_TRACK": "1", "NO_COLOR": "1", "NO_UPDATE_NOTIFIER": "1"}


class Connector:
    """Keeps Chert's connector running and passes on what it says."""

    first_wait, longest_wait, person_wait = 2.0, 300.0, 300.0
    release, patience = 20.0, 5.0               # seconds it gets to give the line back, and to end when it is told once more

    def __init__(self, line: Line, agent: str, *, url: str, key: str, secret: str, tell: Callable[[str], None] | None = None) -> None:
        more = line.call.connector
        self.line, self.agent = line, agent
        self.chert = str(more.get("command") or CHERT)
        project = str(more.get("project") or "")
        self.command = [*shlex.split(self.chert), "dev", "--agent", agent, *(["--project", project] if project else []), "--json"]
        self.environ = surroundings(url, key, secret)
        self.tell = tell or (lambda words: log.warning("%s", words))
        self.number = ""
        self.up = asyncio.Event()               # callers reach Querion now
        self.starts = 0
        self._told = ""
        self._was_up = False
        self._last: tuple[str, str] = ("", "")
        self._note = Path(line.config.home) / "connector.json"

    async def run(self) -> None:
        """Until it is cancelled. Raises only when it never worked and a person has to do something first."""
        if not shutil.which(self.command[0], path=self.environ.get("PATH")):
            raise ConfigError("Chert's connector needs Node.js 22.12 or later, 24 or 26. Get one at https://nodejs.org."
                              if self.command[0] == "npx" else f"There is no program called {self.command[0]} on this computer.")
        await asyncio.to_thread(self._note.parent.mkdir, 0o700, True, True)
        await self._end_orphan()
        fails = 0
        while True:
            began = time.monotonic()
            code, words = await self._once()
            self.up.clear()
            if time.monotonic() - began > _STEADY:
                fails = 0
            said = advice(code, words, self.chert)
            for_person = code in _ASKS_A_PERSON
            if for_person and not self._was_up:
                raise ConfigError(said)
            self._say(said)
            wait = self.person_wait if for_person else min(self.longest_wait, self.first_wait * 2**fails)
            fails = min(fails + 1, 12)
            await asyncio.sleep(wait * random.uniform(0.8, 1.2))  # noqa: S311

    async def _once(self) -> tuple[str, str]:
        """One run of the program. Returns why it ended."""
        self._last = ("", "")
        self.starts += 1
        home = Path(self.line.config.home)
        try:
            child = await asyncio.create_subprocess_exec(
                *self.command, env=self.environ, cwd=home, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, limit=1 << 20, start_new_session=True)
        except OSError as exc:
            return "not_started", f"The program can't be started ({type(exc).__name__})."
        with contextlib.suppress(OSError):
            self._note.write_text(json.dumps({"pid": child.pid, "agent": self.agent, "querion": os.getpid()}))
        assert child.stdout and child.stderr
        reading = [asyncio.create_task(self._read(child.stdout)), asyncio.create_task(self._read(child.stderr))]
        try:
            await _over(child)
            await asyncio.wait(reading, timeout=2)
        finally:
            await self._end(child)
            for task in reading:
                task.cancel()
            await asyncio.gather(*reading, return_exceptions=True)
            with contextlib.suppress(OSError):
                self._note.unlink()
        code, words = self._last
        return code or f"exit_{child.returncode}", words

    async def _read(self, stream: asyncio.StreamReader) -> None:
        while True:
            try:
                row = await stream.readline()
            except ValueError:                          # a line without an end
                continue
            if not row:
                return
            try:
                record = json.loads(row)
            except ValueError:
                continue                                # npx says a word of its own now and then
            if isinstance(record, dict):
                self.take(record)

    def take(self, record: dict[str, Any]) -> None:
        """One record of the connector. Unknown ones are nothing to worry about."""
        code, call_id = str(record.get("code") or ""), str(record.get("call_id") or "")
        if code == "call_bridge_ready" and call_id:
            self.line.ready(call_id)
        elif code == "dev_ready":
            self.number = str(record.get("line") or "")
        elif code == "agent_warm":
            self.up.set()
            self._was_up = True
            self._say(f"Querion takes calls now. Call {self.number or 'your line'} on FaceTime.")
        elif code == "agent_not_warm":
            self.up.clear()
            if self._was_up:
                self._say("Querion's part for calls has left the line. It should come back within a minute.")
        elif code == "call_declined":
            log.warning("Chert declined a call: %s", str(record.get("reason") or "no reason given")[:80])
        elif code == "reconnecting":
            log.info("The connection to Chert broke. The connector is making a new one.")
        elif code == "displaced":
            self._last = ("line_in_use", "")
        elif code == "session_expiring":
            self._say(f"Your sign-in at Chert ends soon. Run: {self.chert} login")
        elif code == "release_failed":
            self._say(f"Chert didn't take the line back when the connector stopped. If calls don't work afterwards, run: {self.chert} doctor")
        elif code == "line_state" and record.get("ok") is False:
            self._say("Chert says that the line isn't ready for calls yet. See its page at https://app.chert.dev.")
        elif "action" in record or code in _ADVICE:      # an error, which ends the program
            self._last = (code, str(record.get("action") or ""))

    def _say(self, words: str) -> None:
        if words != self._told:                         # the same trouble again needs no new line
            self._told = words
            self.tell(words)

    async def _end(self, child: asyncio.subprocess.Process) -> None:
        """Stop it as Ctrl+C does, and wait while it gives the line back. Force comes only after that."""
        for how, patience in ((signal.SIGINT, self.release), (signal.SIGTERM, self.patience), (signal.SIGKILL, self.patience)):
            if child.returncode is not None and not _lives(child.pid):
                return
            _signal(child.pid, how)
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(patience):
                    await _over(child)
                    while _lives(child.pid):            # noqa: ASYNC110  # npx can end before the program that it started
                        await asyncio.sleep(0.05)

    async def _end_orphan(self) -> None:
        """A connector that an earlier Querion left behind when it was killed. It would hold the line."""
        try:
            kept = json.loads(self._note.read_text())
            pid = int(kept["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            return
        parent = await asyncio.to_thread(_parent, pid, self.agent) if pid > 1 and kept.get("agent") == self.agent else None
        if parent and parent == kept.get("querion"):
            raise ConfigError("Another Querion on this computer already takes the calls of this line. Stop it first, with Ctrl+C in its "
                              "window or with: querion service off")
        with contextlib.suppress(OSError):
            self._note.unlink()
        if not parent:
            return
        log.info("Ending the connector that an earlier Querion left behind")
        _signal(pid, signal.SIGINT)
        for _ in range(int(self.release * 5)):
            if not await asyncio.to_thread(_parent, pid, self.agent):
                return
            await asyncio.sleep(0.2)


async def _over(child: asyncio.subprocess.Process) -> None:
    """Until the program itself has ended. In Python 3.11 and 3.12 its wait() goes on while something that it started, and
    left behind, still holds its output. That is just what npx does when it is ended alone."""
    waiting = asyncio.ensure_future(child.wait())
    try:
        while child.returncode is None:
            await asyncio.wait({waiting}, timeout=0.5)
    finally:
        waiting.cancel()


def _signal(pid: int, how: signal.Signals) -> None:
    """To the program and to what it started: npx is only the first of them."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        if hasattr(os, "killpg"):
            os.killpg(pid, how)
        else:
            os.kill(pid, how)


def _lives(pid: int) -> bool:
    """Whether anything is left of the group that this process began."""
    if not hasattr(os, "killpg"):
        return False
    try:
        os.killpg(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _parent(pid: int, agent: str) -> int:
    """Who started this process, when it is the connector for this Querion. 0 when it is gone or something new under an old number."""
    try:
        found = subprocess.run(["ps", "-ww", "-o", "ppid=", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5)  # noqa: S603, S607
        parent, _, command = found.stdout.strip().partition(" ")
        return int(parent) if f"--agent {agent} " in f"{command} " else 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0
