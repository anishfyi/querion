"""Fastdive, the voice companion for the Mac, for people who want it beside Querion.

It is offered once. The disk image comes from Fastdive's own releases and has to match the
checksum there. The app is marked as downloaded, as a browser would do it, so that macOS
does its own check and the person decides. Setup touches no privacy permission.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from querion.setup.book import Book, _write, tidy
from querion.setup.talk import Talk
from querion.setup.thinking import command_line

FROM = "https://github.com/velofy/fastdive/releases/latest/download/"
HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
IMAGE, SUMS = "Fastdive-mac.dmg", "SHA256SUMS"
LARGEST = 400 * 1024 * 1024
QUESTION = "Do you want Fastdive too? It works your Mac by voice, and can ask Querion for numbers."


class Failed(Exception):
    """Something about the download or the copy went wrong. The words say what."""


def home() -> Path:
    return Path.home() / ".querion"


def fits() -> bool:
    """A Mac with Apple silicon and macOS 26 or later."""
    if sys.platform != "darwin":
        return False
    chip = (
        platform.machine() == "arm64"
        or subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True, check=False).stdout.strip() == "1"
    )
    version = platform.mac_ver()[0].partition(".")[0]
    return chip and version.isdigit() and int(version) >= 26


def was_asked() -> bool:
    try:
        return "fastdive" in json.loads((home() / "setup.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False


def _remember(answer: str) -> None:
    home().mkdir(parents=True, exist_ok=True, mode=0o700)
    _write(home() / "setup.json", json.dumps({"fastdive": answer}), 0o600)


def offer(talk: Talk, book: Book, *, again: bool = False, agreed: bool = False, target: Path = Path("/Applications")) -> bool:
    """Ask once, and only where it runs. True when Fastdive is there and knows this Querion."""
    if not fits():
        if again:
            talk.say("Fastdive needs a Mac with Apple silicon and macOS 26 or later.")
        return False
    if was_asked() and not again:
        return False
    if not agreed and not talk.yes(QUESTION, default=False):
        _remember("no")
        talk.note("Fine. If you change your mind: querion setup --fastdive")
        return False
    _remember("yes")
    there = _found(target)
    if there and not talk.yes(f"Fastdive is already in {tidy(there.parent)}. Replace it with the newest one?", default=False):
        connect(talk, book)
        return True
    try:
        with tempfile.TemporaryDirectory(prefix="querion-fastdive-") as folder:
            image = download(talk, Path(folder))
            app = copy(talk, image, there.parent if there else target)
    except Failed as exc:
        talk.bad(str(exc))
        talk.say("You can get it by hand at https://fastdive.velofy.co")
        return False
    talk.good(f"Fastdive is in {tidy(app.parent)}. Its download matched the checksum.")
    talk.say()
    talk.warn("Apple hasn't notarised Fastdive, so macOS blocks its first start. If you want to run it:")
    talk.steps(
        [
            "Open Fastdive. macOS says that it can't check it.",
            "Open System Settings, Privacy & Security, scroll down and choose Open Anyway.",
            "Fastdive asks for the microphone, Accessibility and Screen Recording. You decide on each. I haven't changed any of them.",
        ]
    )
    talk.say()
    connect(talk, book)
    return True


def _found(target: Path) -> Path | None:
    return next((place for place in (target / "Fastdive.app", Path.home() / "Applications" / "Fastdive.app") if place.exists()), None)


# Getting it


def download(talk: Talk, folder: Path, base: str = FROM) -> Path:
    from rich.progress import BarColumn, DownloadColumn, Progress, TextColumn

    wanted = ""
    for line in fetch(base + SUMS, most=64 * 1024).decode("utf-8", "replace").splitlines():
        digest, _, name = line.partition(" ")
        if name.strip(" *") == IMAGE and len(digest) == 64:
            wanted = digest.lower()
    if not wanted:
        raise Failed("The release has no checksum for the download, so I stopped.")
    place, seen = folder / IMAGE, hashlib.sha256()
    with (
        Progress(
            TextColumn("Downloading Fastdive"),
            BarColumn(complete_style="#b8893f"),
            DownloadColumn(),
            console=talk.console,
            transient=True,
            disable=not talk.asks,
        ) as shown,
        place.open("wb") as out,
    ):
        task = shown.add_task("", total=None)

        def take(part: bytes, whole: int) -> None:
            seen.update(part)
            out.write(part)
            shown.update(task, advance=len(part), total=whole or None)

        fetch(base + IMAGE, most=LARGEST, take=take)
    if seen.hexdigest() != wanted:
        place.unlink()
        raise Failed("The download doesn't match its checksum, so I deleted it. Try again later.")
    return place


def fetch(url: str, *, most: int, take=None) -> bytes:
    """Read from GitHub's own hosts only, and never more than expected."""
    held = bytearray()
    local = urlsplit(url).hostname == "127.0.0.1"  # the tests' stand-in for GitHub
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as web:
            for _ in range(5):
                at = urlsplit(url)
                if not local and (at.scheme != "https" or at.hostname not in HOSTS):
                    raise Failed(f"The download was sent on to {at.hostname}, which isn't GitHub, so I stopped.")
                with web.stream("GET", url) as reply:
                    if reply.is_redirect:
                        url = urljoin(url, reply.headers.get("location", ""))
                        continue
                    if reply.status_code != 200:
                        raise Failed(f"GitHub doesn't have the download at the moment ({reply.status_code}).")
                    whole, size = int(reply.headers.get("content-length") or 0), 0
                    for part in reply.iter_bytes(256 * 1024):
                        size += len(part)
                        if size > most:
                            raise Failed("The download is far larger than it should be, so I stopped.")
                        if take:
                            take(part, whole)
                        else:
                            held += part
                    return bytes(held)
            raise Failed("The download was sent on too many times.")
    except httpx.HTTPError as exc:
        raise Failed(f"GitHub can't be reached ({type(exc).__name__}). Check the internet connection.") from None


# Putting it in place


def copy(talk: Talk, image: Path, target: Path) -> Path:
    """Copy the app out of the disk image. An older copy stays until the new one is whole."""
    if not os.access(target, os.W_OK):
        target = Path.home() / "Applications"
        target.mkdir(exist_ok=True)
    while _runs(target / "Fastdive.app"):
        if not talk.asks:
            raise Failed("Fastdive is running. Quit it and try again.")
        talk.pause("Fastdive is running. Quit it, then press Enter.")
    mount = Path(tempfile.mkdtemp(prefix="querion-image-"))
    _run(
        ["/usr/bin/hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", str(mount), str(image)],
        "macOS couldn't open the disk image.",
    )
    new = target / ".Fastdive.new.app"
    try:
        app = mount / "Fastdive.app"
        if not app.is_dir() or app.is_symlink():
            raise Failed("The disk image doesn't hold Fastdive.")
        with (app / "Contents" / "Info.plist").open("rb") as told:
            if plistlib.load(told).get("CFBundleIdentifier") != "co.velofy.fastdive":
                raise Failed("The disk image holds another app.")
        _run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], "The app isn't whole: its signature doesn't match its files.")
        shutil.rmtree(new, ignore_errors=True)
        _run(["/usr/bin/ditto", str(app), str(new)], f"I couldn't copy it to {target}.")
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", str(mount), "-quiet"], capture_output=True, check=False)
        shutil.rmtree(mount, ignore_errors=True) if not os.path.ismount(mount) else None
    _run(
        ["/usr/bin/xattr", "-r", "-w", "com.apple.quarantine", f"0081;{int(time.time()):x};Querion;", str(new)],
        "I couldn't mark the app as downloaded.",
    )
    place, old = target / "Fastdive.app", target / ".Fastdive.old.app"
    shutil.rmtree(old, ignore_errors=True)
    if place.exists():
        place.rename(old)
    try:
        new.rename(place)
    except OSError as exc:
        if old.exists():
            old.rename(place)
        raise Failed(f"I couldn't put it in {target}.") from exc
    shutil.rmtree(old, ignore_errors=True)
    return place


def _runs(app: Path) -> bool:
    found = subprocess.run(["/usr/bin/pgrep", "-f", f"^{app}/Contents/MacOS/"], capture_output=True, check=False)
    return found.returncode == 0


def _run(words: list[str], wrong: str) -> None:
    if subprocess.run(words, capture_output=True, check=False).returncode:
        raise Failed(wrong)


# Telling it about Querion. The file is described in notes/fastdive.md.


def connect(talk: Talk, book: Book) -> None:
    from querion.mcp_server import socket_path

    program, *arguments = command_line(book)
    told = {"version": 1, "command": program, "args": [*arguments, "mcp"], "socket": str(socket_path(book.config()))}
    home().mkdir(parents=True, exist_ok=True, mode=0o700)
    place = home() / "fastdive.json"
    _write(place, json.dumps(told, indent=2) + "\n", 0o600)
    talk.good(f"{tidy(place)} tells Fastdive how to ask this Querion. It works once your version of Fastdive reads that file.")


def disconnect(talk: Talk) -> None:
    _remember("no")
    (home() / "fastdive.json").unlink(missing_ok=True)
    talk.good("Fastdive can no longer ask Querion. The app itself is still on this Mac.")
