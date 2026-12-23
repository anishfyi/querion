"""The offer of Fastdive on a Mac: asked once, checked against its checksum, and put in place without touching what's there."""

from __future__ import annotations

import hashlib
import json
import plistlib
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from querion.setup import fastdive, main
from querion.setup.book import Book
from tests.web.test_setup import Script, home, standin  # noqa: F401

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Fastdive is for the Mac")


@pytest.fixture(scope="module")
def image(tmp_path_factory) -> bytes:
    """A disk image with a small signed app that has Fastdive's name."""
    folder = tmp_path_factory.mktemp("image")
    app = folder / "in" / "Fastdive.app" / "Contents"
    (app / "MacOS").mkdir(parents=True)
    (app / "MacOS" / "Fastdive").write_bytes(Path("/usr/bin/true").read_bytes())
    (app / "MacOS" / "Fastdive").chmod(0o755)
    (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "co.velofy.fastdive", "CFBundleExecutable": "Fastdive", "CFBundlePackageType": "APPL"}))
    subprocess.run(["codesign", "--force", "--sign", "-", str(app.parent)], check=True, capture_output=True)
    subprocess.run(["hdiutil", "create", "-quiet", "-volname", "Fastdive", "-srcfolder", str(folder / "in"), str(folder / "Fastdive-mac.dmg")], check=True)
    return (folder / "Fastdive-mac.dmg").read_bytes()


@pytest.fixture
def github(standin, monkeypatch):  # noqa: F811
    def serve(image: bytes, digest: str = "") -> None:
        sums = f"{digest or hashlib.sha256(image).hexdigest()}  Fastdive-mac.dmg\n".encode()
        files = {"/SHA256SUMS": sums, "/real/Fastdive-mac.dmg": image}
        base = standin(lambda path, *_: (302, {}, {"location": "/real/Fastdive-mac.dmg"}) if path == "/Fastdive-mac.dmg" else (200, files[path])).url
        monkeypatch.setattr(fastdive.download, "__defaults__", (f"{base}/",))
    return serve


@pytest.fixture
def book(home, monkeypatch) -> Book:  # noqa: F811
    monkeypatch.setattr(fastdive, "fits", lambda: True)
    assert main(["--no-input", "--no-learn", "--company", "Acme"], talk=Script()) == 1      # no data yet, which the doctor says
    return Book(Book.place())


def test_it_is_downloaded_checked_and_copied(book, image, github, tmp_path):
    github(image)
    target = tmp_path / "Applications"
    target.mkdir()
    talk = Script("y")
    assert fastdive.offer(talk, book, target=target), talk.text
    assert "Apple hasn't notarised" in talk.flat and "You decide on each" in talk.flat
    app = target / "Fastdive.app"
    assert subprocess.run(["codesign", "--verify", "--strict", str(app)], capture_output=True).returncode == 0
    marked = subprocess.run(["xattr", "-p", "com.apple.quarantine", str(app)], capture_output=True, text=True).stdout
    assert "Querion" in marked, "macOS has to be able to do its own check"
    assert sorted(p.name for p in target.iterdir()) == ["Fastdive.app"], "nothing is left behind"

    link = Path.home() / ".querion" / "fastdive.json"
    assert stat.S_IMODE(link.stat().st_mode) == 0o600
    told = json.loads(link.read_text())
    assert told["version"] == 1 and Path(told["command"]).is_absolute()
    assert told["args"] == ["--config", str(book.path), "mcp"] and told["socket"].endswith(".sock")


def test_an_older_copy_is_replaced_only_after_a_yes(book, image, github, tmp_path):
    github(image)
    old = tmp_path / "Applications" / "Fastdive.app"
    old.mkdir(parents=True)
    (old / "mine").write_text("keep me")
    fastdive.offer(Script("y", "n"), book, target=old.parent)
    assert (old / "mine").exists() and (Path.home() / ".querion" / "fastdive.json").exists()
    fastdive.offer(Script("y"), book, again=True, agreed=True, target=old.parent)
    assert not (old / "mine").exists() and (old / "Contents").exists()


def test_a_wrong_checksum_stops_it(book, image, github, tmp_path):
    github(image, digest="0" * 64)
    talk = Script("y")
    (tmp_path / "Applications").mkdir()
    assert not fastdive.offer(talk, book, target=tmp_path / "Applications")
    assert "doesn't match its checksum" in talk.flat
    assert not list((tmp_path / "Applications").iterdir()) and not (Path.home() / ".querion" / "fastdive.json").exists()


def test_it_is_asked_once(book, tmp_path):
    assert not fastdive.offer(Script("n"), book)
    assert not fastdive.offer(Script(), book), "a no is remembered, so there is no second question"


def test_no_fastdive_takes_the_link_away(book, tmp_path):
    fastdive.connect(Script(), book)
    assert main(["--no-fastdive"], talk=Script()) == 0
    assert not (Path.home() / ".querion" / "fastdive.json").exists() and fastdive.was_asked()


def test_a_download_that_leaves_github_is_refused():
    with pytest.raises(fastdive.Failed, match="isn't GitHub"):
        fastdive.fetch("https://example.com/Fastdive-mac.dmg", most=10)
    with pytest.raises(fastdive.Failed, match="isn't GitHub"):
        fastdive.fetch("http://github.com/x", most=10)
