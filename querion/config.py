"""Settings: one YAML file, with secrets taken from the environment as ${NAME}.

The file is found through --config, $QUERION_CONFIG, ./querion.yaml, then
~/.querion/querion.yaml. A `.env` file beside it is read first. Files written for
Querion 0.1 (`database:` and `sources:` with `base_url`) still work.
"""

from __future__ import annotations

import difflib
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ConfigError(RuntimeError):
    pass


@dataclass
class SourceSettings:
    name: str
    kind: str
    settings: dict[str, Any] = field(default_factory=dict)


@dataclass
class BrainSettings:
    """Claude through an API key or a cloud provider. A Claude plan can't be used here: Anthropic doesn't allow
    products to run on one. People with a plan add Querion's tools to their own Claude Code instead (`querion mcp`).

    `own` is a model on the company's own servers, behind anything that speaks the Messages API: vLLM, Ollama, llama.cpp or LM Studio."""

    model: str = "claude-opus-5-6"
    fast_model: str = "claude-sonnet-5-6"     # calls, helpers and short lookups
    effort: str = "low"               # low was as right as medium in the test set, and quicker
    provider: str = "anthropic"               # or "bedrock", "vertex", "foundry", "own"
    settings: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.provider == "own" and self.fast_model == type(self).fast_model:
            self.fast_model = self.model            # a server of your own often holds one model, and never a Claude


@dataclass
class Role:
    """What a group of people may see. Empty lists mean everything the sources offer."""

    name: str
    sources: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)     # "shop.orders", "shop.*"
    hide: list[str] = field(default_factory=list)       # "shop.users.email", "shop.salaries"
    manage: bool = False                                # may approve people, meanings and schedules


@dataclass
class Member:
    name: str
    role: str
    ids: dict[str, str] = field(default_factory=dict)   # channel -> id, for example {"slack": "U123"}


@dataclass
class Limits:
    per_day: int = 200            # questions for one person; 0 is no limit
    steps: int = 24               # rounds with the model for one question
    helpers: int = 6              # sub-agents at work at the same time
    rows: int = 5000              # rows one read may bring back
    query_seconds: float = 30.0
    answer_seconds: float = 240.0
    dollars_per_answer: float = 2.0


@dataclass
class Config:
    company: str = "your company"
    about: str = ""                                     # a few lines on the business
    currency: str = ""
    timezone: str = "UTC"
    week_starts: str = "monday"
    year_starts: int = 1                                # month the financial year begins
    language: str = ""
    brain: BrainSettings = field(default_factory=BrainSettings)
    sources: list[SourceSettings] = field(default_factory=list)
    channels: dict[str, dict[str, Any]] = field(default_factory=dict)
    call: dict[str, Any] = field(default_factory=dict)
    web: dict[str, Any] = field(default_factory=dict)   # host, port, address, password
    outputs: dict[str, Any] = field(default_factory=dict)       # numbers: indian or western
    roles: dict[str, Role] = field(default_factory=dict)
    members: list[Member] = field(default_factory=list)
    limits: Limits = field(default_factory=Limits)
    schedules: list[dict[str, Any]] = field(default_factory=list)
    memory: dict[str, Any] = field(default_factory=dict)    # keep_days, keep_log_days
    path: Path | None = None
    home: Path = field(default_factory=lambda: Path.home() / ".querion")   # memory, files, log

    @classmethod
    def find(cls, path: str | Path | None = None) -> Path:
        tried = [Path(p) for p in (path, os.environ.get("QUERION_CONFIG")) if p]
        if tried:
            if not tried[0].exists():
                raise ConfigError(f"There is no settings file at {tried[0]}.")
            return tried[0]
        for candidate in (Path("querion.yaml"), Path.home() / ".querion" / "querion.yaml"):
            if candidate.exists():
                return candidate
        raise ConfigError("Querion isn't set up here yet. Run: querion setup")

    @classmethod
    def load(cls, path: str | Path | None = None) -> Config:
        found = cls.find(path).resolve()
        read_env(found.parent / ".env")
        try:
            raw = yaml.safe_load(found.read_text()) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"{found} is not valid YAML: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"{found} should hold settings by name.")
        return cls.from_dict(raw, path=found)

    @classmethod
    def from_dict(cls, raw: dict[str, Any], *, path: Path | None = None) -> Config:
        missing: list[str] = []
        raw = _fill(raw, missing)
        _known(raw, _TOP, "the settings", quiet=_OLD)
        for name, kind in _SHAPES.items():
            if raw.get(name) is not None and not isinstance(raw[name], kind):
                raise ConfigError(f"`{name}` should {'be a list' if kind is list else 'hold settings by name'}.")
        base = path.parent if path else Path.cwd()
        brain = dict(raw.get("brain") or {})
        if isinstance(raw.get("model"), str) and "model" not in brain:          # 0.1
            brain["model"] = {"opus": "claude-opus-5-6", "sonnet": "claude-sonnet-5-6"}.get(raw["model"], raw["model"])
        limits = dict(raw.get("limits") or {})
        if "daily_per_user" in limits:                                          # 0.1
            limits["per_day"] = limits.pop("daily_per_user")
        for old in ("max_steps", "max_directives_per_step"):
            limits.pop(old, None)
        home = Path(os.environ.get("QUERION_HOME") or raw.get("home") or base / ".querion").expanduser()
        people = raw.get("people") or {}
        _known(people, ("roles", "members"), "people")
        for name, kind in (("roles", dict), ("members", list)):
            if not isinstance(people.get(name) or kind(), kind):
                raise ConfigError(f"`people.{name}` should {'be a list' if kind is list else 'hold the roles by name'}.")
        if raw.get("channels"):
            raw["channels"] = {str(name): value or {} for name, value in raw["channels"].items()}
        known = {
            key: raw[key] for key in
            ("company", "about", "currency", "timezone", "week_starts", "year_starts", "language", "channels", "call", "web", "outputs",
             "schedules", "memory")
            if raw.get(key) is not None
        }
        config = cls(
            **known,
            brain=_build(BrainSettings, brain, "brain"),
            sources=_sources(raw, base, str(raw.get("timezone") or "")),
            roles={str(name): _role(str(name), value or {}) for name, value in (people.get("roles") or {}).items()},
            members=[_member(m) for m in people.get("members") or []],
            limits=_limits(limits),
            path=path, home=home,
        )
        config.roles.setdefault("owner", Role("owner", manage=True))
        for member in config.members:
            if member.role == "member":                 # needs no line in the settings: it sees everything and manages nothing
                config.roles.setdefault("member", Role("member"))
            if member.role not in config.roles:
                raise ConfigError(f"{member.name} has the role '{member.role}', which isn't described under people.roles.")
        config.missing = sorted(set(missing))
        return config

    missing: list[str] = field(default_factory=list)    # ${NAMES} that had no value


_TOP = ("company", "about", "currency", "timezone", "week_starts", "year_starts", "language", "brain", "sources", "channels", "call", "web",
        "outputs", "people", "limits", "schedules", "memory", "home")
_OLD = ("model", "database", "trove", "claude_bin")         # 0.1
_SHAPES: dict[str, type] = {"brain": dict, "channels": dict, "call": dict, "web": dict, "outputs": dict, "people": dict, "limits": dict,
                            "schedules": list, "memory": dict, "database": dict}


def read_env(path: Path) -> None:
    """Take NAME=value lines from a .env file. What the shell already has wins."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.removeprefix("export ").partition("=")
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        os.environ.setdefault(name.strip(), value)


def _fill(value: Any, missing: list[str]) -> Any:
    if isinstance(value, str):
        def put(match: re.Match[str]) -> str:
            found = os.environ.get(match.group(1))
            if found is None:
                missing.append(match.group(1))
            return found or ""
        return _VAR.sub(put, value)
    if isinstance(value, list):
        return [_fill(v, missing) for v in value]
    if isinstance(value, dict):
        # YAML reads a bare `on:` as true, and nobody who writes `on: false` means that.
        return {{True: "on", False: "off"}.get(k, k) if isinstance(k, bool) else k: _fill(v, missing) for k, v in value.items()}
    return value


def _build(cls: type, values: dict[str, Any], where: str) -> Any:
    known = set(cls.__dataclass_fields__)
    extra = set(values) - known
    if extra:
        raise ConfigError(f"{where} doesn't know {', '.join(sorted(extra))}. It takes: {', '.join(sorted(known - {'name'}))}")
    return cls(**values)


def _known(values: dict[str, Any], names: Iterable[str], where: str, quiet: Iterable[str] = ()) -> None:
    """A name that isn't known is a typing mistake, and one in a rule about who may see what must not pass in silence."""
    for name in values:
        if name in names or name in quiet:
            continue
        close = difflib.get_close_matches(str(name), names, 1)
        raise ConfigError(f"There is no `{name}` in {where}. " + (f"Did you mean `{close[0]}`?" if close else f"It takes: {', '.join(names)}."))


def _role(name: str, values: Any) -> Role:
    where = f"people.roles.{name}"
    if not isinstance(values, dict):
        raise ConfigError(f"`{where}` should hold settings by name, such as hide or tables.")
    made: Role = _build(Role, {"name": name, **values}, where)
    for kind in ("sources", "tables", "hide"):
        rules = getattr(made, kind) or []
        rules = [rules] if isinstance(rules, str) else rules        # one rule may stand without a list
        if not isinstance(rules, list) or not all(isinstance(r, str) and r.strip() for r in rules):
            raise ConfigError(f"`{where}.{kind}` should be a list of names, such as [shop.customers.phone].")
        setattr(made, kind, [r.strip() for r in rules])
    if not isinstance(made.manage, bool):
        raise ConfigError(f"`{where}.manage` should be true or false.")
    return made


def _limits(values: dict[str, Any]) -> Limits:
    made: Limits = _build(Limits, values, "limits")
    for name, usual in vars(Limits()).items():
        try:
            if isinstance(getattr(made, name), bool) or (number := type(usual)(getattr(made, name))) < 0:
                raise ValueError
        except (TypeError, ValueError):
            raise ConfigError(f"`limits.{name}` should be a number.") from None
        setattr(made, name, number)
    return made


def _member(raw: Any) -> Member:
    if not isinstance(raw, dict):
        raise ConfigError("Each of people.members needs a name and a role.")
    raw = dict(raw)
    name, role = str(raw.pop("name", "")), str(raw.pop("role", ""))
    if not name or not role:
        raise ConfigError("Each of people.members needs a name and a role.")
    return Member(name, role, {channel: str(value) for channel, value in raw.items()})


def _sources(raw: dict[str, Any], base: Path, timezone: str) -> list[SourceSettings]:
    out: list[SourceSettings] = []
    old = raw.get("database") or {}
    if old.get("dsn"):
        out.append(SourceSettings("database", "postgres", {"url": old["dsn"], "about": _text(old.get("schema_doc"), base)}))
    given = raw.get("sources") or []
    if isinstance(given, dict):                             # by name, as people often write it
        given = [{"name": name, **value} if isinstance(value, dict) else value for name, value in given.items()]
    if not isinstance(given, list) or not all(isinstance(i, dict) for i in given):
        raise ConfigError("`sources` should be a list, and each of them needs a name and a kind.")
    for item in given:
        item = dict(item)
        name = str(item.pop("name", "")).strip()
        kind = item.pop("kind", "") or item.pop("type", "") or ("http" if "base_url" in item else "")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
            raise ConfigError(f"The source name '{name}' should be one word of letters, digits and underscores.")
        if not kind:
            raise ConfigError(f"The source '{name}' needs a kind, for example postgres.")
        if name in {s.name for s in out}:
            raise ConfigError(f"Two sources are called '{name}'.")
        about = item.pop("docs", None) or item.get("about", "")
        item["about"] = _text(about, base)
        item["base_dir"] = str(base)
        if timezone:
            item.setdefault("timezone", timezone)
        out.append(SourceSettings(name, kind, item))
    return out


def _text(value: Any, base: Path) -> str:
    """`about` is either the words themselves or the path of a Markdown file."""
    if not value:
        return ""
    value = str(value)
    if len(value) < 300 and "\n" not in value and value.endswith((".md", ".txt")):
        path = base / value
        if not path.exists():
            raise ConfigError(f"There is no file at {path}.")
        return path.read_text().strip()
    return value.strip()
