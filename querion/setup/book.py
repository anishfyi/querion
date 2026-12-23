"""The two files that setup writes: `querion.yaml` with the settings and `.env` with the secrets.

People edit both by hand. So a change here replaces or adds one part and leaves the other
lines, their comments and their order alone. After each change the text is read again, and
if it doesn't hold what was meant, the old file is kept as `.bak` and the settings are
written afresh.
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from querion.config import Config, ConfigError

HEAD = """# Settings of Querion. Everything that can be set: https://querion.velofy.co/docs/settings/
# Keys and passwords are in .env beside this file, and ${NAME} takes them from there.
"""

ABOUT = {
    "company": "Who asks",
    "brain": "What thinks",
    "sources": "Where the data is. Querion only reads.",
    "channels": "Chat apps",
    "call": "Calls on FaceTime",
    "web": "The web page",
    "people": "Who may see what",
    "outputs": "How numbers and files look",
    "home": "Where Querion keeps its memory, its files and its log",
}


ORDER = (
    "company",
    "about",
    "currency",
    "timezone",
    "week_starts",
    "year_starts",
    "language",
    "brain",
    "sources",
    "channels",
    "call",
    "web",
    "people",
    "schedules",
    "outputs",
    "limits",
    "home",
)


class _Dumper(yaml.SafeDumper):
    def increase_indent(self, flow: bool = False, indentless: bool = False) -> Any:
        return super().increase_indent(flow, False)  # list items stand in from their name, as people write them

    def ignore_aliases(self, data: Any) -> bool:
        return True


def _text(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|" if "\n" in value else None)


_Dumper.add_representer(str, _text)


def dump(value: Any) -> str:
    return yaml.dump(value, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=110)


class Book:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.env_path = path.parent / ".env"
        self.is_new = not path.exists()
        self.ordered = self.is_new  # a file that people have ordered themselves gets new parts at its end
        self.text = HEAD if self.is_new else path.read_text(encoding="utf-8")
        self.lines = self.env_path.read_text(encoding="utf-8").splitlines() if self.env_path.exists() else []

    @staticmethod
    def place(given: str | Path | None = None) -> Path:
        """The settings file to work on: the one in use, or the place for a new one."""
        named = given or os.environ.get("QUERION_CONFIG")
        if named:
            return Path(named).expanduser().resolve()
        try:
            return Config.find().resolve()
        except ConfigError:
            return Path.home() / ".querion" / "querion.yaml"

    # Settings

    @property
    def data(self) -> dict[str, Any]:
        try:
            found = yaml.safe_load(self.text)
        except yaml.YAMLError as exc:
            raise ConfigError(f"{self.path} is not valid YAML, so I can't change it. {str(exc).splitlines()[0]}") from exc
        if found is None:
            return {}
        if not isinstance(found, dict):
            raise ConfigError(f"{self.path} should hold settings by name.")
        return found

    def put(self, name: str, value: Any) -> None:
        """Set one part, such as `company` or `brain`. None takes it out."""
        want = {**self.data, name: value}
        if value is None:
            want.pop(name, None)
        block = dump({name: value}) if value is not None else ""
        start, end = self._block(name)
        if start < 0:
            text = self._with_new(name, block)
        else:
            tail = self.text[end:]
            text = self.text[:start] + block + tail
        self._settle(text, want)

    def add(self, name: str, item: Any, key: str = "") -> None:
        """Add to a list such as `sources`, or to named things such as `channels` under `key`."""
        now = self.data
        held = now.get(name)
        whole: Any = {**(held or {}), key: item} if key else [*(held or []), item]
        start, end = self._block(name)
        if start < 0 or not held or (key and key in held):
            self.put(name, whole)
            return
        body = self.text[start:end]
        first = re.search(r"^( *)" + (r"- " if not key else r"[\w'\"-]+:"), body[body.index("\n") + 1 :], re.MULTILINE)
        pad = first.group(1) if first else "  "
        block = dump({key: item} if key else [item])
        text = self.text[:start] + body.rstrip("\n") + "\n" + "".join(f"{pad}{line}\n" for line in block.splitlines()) + self._gap(end)
        self._settle(text, {**now, name: whole})

    def _gap(self, end: int) -> str:
        tail = self.text[end:]
        return f"\n{tail}" if tail.strip() and not tail.startswith("\n") else tail

    def _with_new(self, name: str, block: str) -> str:
        head = f"# {ABOUT[name]}\n" if name in ABOUT else ""
        if self.ordered and name in ORDER:
            for later in ORDER[ORDER.index(name) + 1 :]:
                start, _ = self._block(later)
                if start >= 0:
                    start -= len(f"# {ABOUT[later]}\n") if later in ABOUT else 0
                    return self.text[:start] + head + block + ("\n" if head or later in ABOUT else "") + self.text[start:]
        base = self.text.rstrip("\n") + "\n"
        simple = "\n" not in block.strip()
        last = [line for line in base.splitlines() if line.strip()][-1:]
        near = simple and not head and last and not last[0].startswith(("#", " "))  # one-line settings stay together
        return base + ("" if near else "\n") + head + block

    def _block(self, name: str) -> tuple[int, int]:
        """Where a part starts and ends in the text. Comments and empty lines after it belong to what follows."""
        found = re.search(rf"^{re.escape(name)}[ \t]*:", self.text, re.MULTILINE)
        if not found:
            return -1, -1
        end = self.text.find("\n", found.end()) + 1 or len(self.text)
        place = end
        while place < len(self.text):
            stop = self.text.find("\n", place) + 1 or len(self.text)
            line = self.text[place:stop]
            if line.strip() and not line.startswith((" ", "\t", "#", "- ")):
                break
            place = stop
            if line.strip() and not line.startswith("#"):
                end = place
        return found.start(), end

    def _settle(self, text: str, want: dict[str, Any]) -> None:
        try:
            right = yaml.safe_load(text) == want
        except yaml.YAMLError:
            right = False
        if not right:
            if not self.is_new:
                _write(self.path.with_name(self.path.name + ".bak"), self.text, 0o600)
            text = HEAD + "\n" + dump(want)
        self.text = text

    # Secrets

    def secret(self, name: str, value: str) -> str:
        """Keep a value in .env and return what the settings say instead."""
        if "\n" in value or "\r" in value:
            raise ValueError("A secret has to be one line. Keep a key of several lines in a file of its own.")
        line = f"{name}={_quoted(value)}"
        at = next((i for i, held in enumerate(self.lines) if re.match(rf"\s*(export\s+)?{re.escape(name)}\s*=", held)), None)
        if at is None:
            self.lines.append(line)
        else:
            self.lines[at] = line
        os.environ[name] = value  # what was typed now is what the next test should use
        return f"${{{name}}}"

    def mark(self) -> Callable[[], None]:
        """Remember the secrets as they are now. The result puts them back, for when the new ones turn out wrong."""
        lines, was = list(self.lines), dict(os.environ)

        def back() -> None:
            for name in {held.removeprefix("export ").partition("=")[0].strip() for held in self.lines if held not in lines}:
                os.environ.pop(name, None)
                if name in was:
                    os.environ[name] = was[name]
            self.lines = lines

        return back

    def free_name(self, wanted: str) -> str:
        """A name for a secret that no other secret has."""
        base = re.sub(r"\W+", "_", wanted).strip("_").upper()
        taken = {m.group(2) for held in self.lines if (m := re.match(r"\s*(export\s+)?(\w+)\s*=", held))} | set(os.environ)
        name, n = base, 2
        while name in taken:
            name, n = f"{base}_{n}", n + 1
        return name

    # Writing

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.lines:
            _write(self.env_path, "\n".join(self.lines) + "\n", 0o600)
        kept = self.path.stat().st_mode & 0o777 if self.path.exists() else 0o600
        _write(self.path, self.text, kept)
        self.is_new = False

    def config(self) -> Config:
        """The settings as Querion will read them."""
        return Config.load(self.path)


def _quoted(value: str) -> str:
    """As `read_env` takes it back. Single quotes also keep Docker Compose from filling in $NAMES."""
    if re.fullmatch(r"[\w@%+=:,./~-]*", value):
        return value
    return f"'{value}'" if "'" not in value or '"' in value else f'"{value}"'


def _write(path: Path, text: str, mode: int) -> None:
    """Whole or not at all, and never readable by others for a moment."""
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        os.fchmod(handle, mode)
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def tidy(path: Path) -> str:
    """A path as people write it."""
    inside = path.is_relative_to(Path.home()) and path != Path.home() and not os.environ.get("QUERION_IMAGE")
    return f"~/{path.relative_to(Path.home())}" if inside else str(path)
