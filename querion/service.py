"""`querion service`: keeps `querion gateway` running, also after a restart of the computer.

Linux has systemd for this and macOS has launchd. Both take one small file and need no other program. On Linux
a normal user gets a service of their own, which needs no sudo; root gets one for the whole computer.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from querion.config import Config, ConfigError
from querion.web.port import on_port

NAME, LABEL = "querion", "co.velofy.querion"
WORDS = ("status", "on", "off", "restart", "log")


@dataclass(frozen=True)
class State:
    known: bool             # is there a service at all?
    runs: bool = False
    words: str = ""


def up(kept: Systemd | Launchd, port: int, secret: bytes, seconds: float = 45) -> bool:
    """Wait until Querion itself answers. A service that has been started isn't yet one that works."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if on_port(port, secret) == "this" and kept.state().runs:
            return True
        time.sleep(0.5)
    return False


def service(config: Config) -> Systemd | Launchd:
    """The one that this computer has."""
    if os.environ.get("QUERION_IMAGE"):
        raise ConfigError("Inside a container, Docker keeps Querion running: docker compose up -d")
    if sys.platform == "darwin":
        return Launchd(config)
    if shutil.which("systemctl") and Path("/run/systemd/system").is_dir():
        return Systemd(config)
    raise ConfigError("This computer has no systemd. Let its own way of starting programs run this: " + " ".join(command(config)))


def command(config: Config) -> list[str]:
    """What runs, with whole paths, because a service starts in a folder of its own and knows no short names."""
    beside = Path(sys.executable).with_name("querion")
    found = str(beside) if beside.exists() else shutil.which("querion")
    return [*([found] if found else [sys.executable, "-m", "querion.cli"]), *(["--config", str(config.path)] if config.path else []), "gateway"]


def path(config: Config) -> str:
    """Where a service looks for programs: beside Querion, where Node.js is because calls need it, and the usual places."""
    places = [str(Path(command(config)[0]).parent), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    if (node := shutil.which("node")) and str(Path(node).parent) not in places:
        places.insert(1, str(Path(node).resolve().parent))         # some managers of Node.js make a folder that goes away with the terminal
    return ":".join(p for p in dict.fromkeys(places) if ":" not in p)


class Systemd:
    def __init__(self, config: Config, *, root: bool | None = None) -> None:
        self.config = config
        self.root = os.geteuid() == 0 if root is None else root
        folder = Path("/etc/systemd/system") if self.root else Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"
        self.file = folder / f"{NAME}.service"

    def text(self) -> str:
        folder = self.config.path.parent if self.config.path else Path.home()
        return "\n".join([
            "# Written by `querion service on`.",
            "[Unit]", "Description=Querion, the data analyst you can message", "Documentation=https://querion.velofy.co/docs/server/",
            *(["Wants=network-online.target", "After=network-online.target"] if self.root else []),
            "StartLimitIntervalSec=0", "",
            "[Service]",
            f"ExecStart={' '.join(_word(w).replace('$', '$$') for w in command(self.config))}",
            f"WorkingDirectory={_percent(str(folder))}",
            f"Environment={_word('PATH=' + path(self.config))}", "Environment=PYTHONUNBUFFERED=1", "Environment=QUERION_SERVICE=1",
            "Restart=always", "RestartSec=5", "TimeoutStopSec=20", "UMask=0077", "NoNewPrivileges=true", "",
            "[Install]", f"WantedBy={'multi-user' if self.root else 'default'}.target", "",
        ])

    def on(self) -> str:
        _write(self.file, self.text())
        self._ctl("daemon-reload")
        self._ctl("enable", NAME)
        self._ctl("restart", NAME)
        if not self.root and not self._lingers():       # asking for it needs no password on many servers
            subprocess.run(["loginctl", "--no-ask-password", "enable-linger", _user()], capture_output=True, timeout=20, check=False)
            if not self._lingers():
                return f"Querion runs now. {self._leaves()}"
        return "Querion runs, and starts again by itself after an error or a restart of the computer."

    def off(self) -> str:
        if self.file.exists():
            self._ctl("disable", "--now", NAME, fails=True)
            self.file.unlink()
            self._ctl("daemon-reload")
        return "Querion no longer runs by itself. Your settings and its memory are as they were."

    def restart(self) -> str:
        self._ctl("restart", NAME)
        return "Querion was started again."

    def state(self) -> State:
        if not self.file.exists():
            return State(False)
        found = self._ctl("show", NAME, "--property=ActiveState,SubState,NRestarts", fails=True)
        said = dict(line.split("=", 1) for line in found.stdout.splitlines() if "=" in line)
        if said.get("ActiveState") == "active":
            return State(True, True, "The service runs." if self.root or self._lingers() else f"The service runs. {self._leaves()}")
        if said.get("SubState") == "auto-restart":
            return State(True, False, "The service stopped with an error and tries again every few seconds. See why: querion service log")
        return State(True, False, "The service is there and doesn't run. See why: querion service log")

    def log(self) -> list[str]:
        return ["journalctl", *([] if self.root else ["--user"]), "--unit", NAME, "--lines", "80", "--no-pager", "--output", "cat"]

    @staticmethod
    def _lingers() -> bool:
        """Whether this person's services go on without them."""
        said = subprocess.run(["loginctl", "show-user", _user(), "--property=Linger"], capture_output=True, text=True, timeout=20, check=False)
        return "Linger=yes" in said.stdout

    @staticmethod
    def _leaves() -> str:
        return f"It stops when you sign out, and doesn't start with the computer. Allow both once with: sudo loginctl enable-linger {_user()}"

    def _ctl(self, *words: str, fails: bool = False) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        if not self.root:                           # a shell opened with su or by an agent often lacks this
            env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.geteuid()}")
        whose = [] if self.root else ["--user"]
        done = subprocess.run(["systemctl", *whose, *words], capture_output=True, text=True, timeout=60, check=False, env=env)
        if done.returncode and not fails:
            said = (done.stderr or done.stdout).strip().splitlines()
            if any("connect to" in line for line in said):
                raise ConfigError(f"systemd doesn't answer for the user {_user()}. Allow it once with: sudo loginctl enable-linger {_user()}   "
                                  "Then sign in again as this user, not with su, and repeat: querion service on")
            raise ConfigError(f"systemctl {' '.join(words)} failed. {said[-1] if said else ''}".strip())
        return done


class Launchd:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.file = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        self.kept = config.home / "service.log"
        self.place = f"gui/{os.geteuid()}"

    def text(self) -> str:
        return plistlib.dumps({
            "Label": LABEL, "ProgramArguments": command(self.config),
            "WorkingDirectory": str(self.config.path.parent if self.config.path else Path.home()),
            "EnvironmentVariables": {"PATH": path(self.config), "PYTHONUNBUFFERED": "1", "QUERION_SERVICE": "1"},
            "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 5, "ProcessType": "Interactive", "Umask": 0o077,
            "StandardOutPath": str(self.kept), "StandardErrorPath": str(self.kept),
        }).decode()

    def on(self) -> str:
        self.config.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._ctl("bootout", f"{self.place}/{LABEL}", fails=True)
        _write(self.file, self.text())
        for _ in range(20):                         # the old one may need a moment to end
            done = self._ctl("bootstrap", self.place, str(self.file), fails=True)
            if done.returncode == 0:
                return ("Querion runs, and starts again by itself after an error or when you sign in. "
                        "The Mac has to stay awake: System Settings, Energy.")
            time.sleep(0.5)
        raise ConfigError(f"macOS didn't start the service. {(done.stderr or done.stdout).strip()[:200]}")

    def off(self) -> str:
        self._ctl("bootout", f"{self.place}/{LABEL}", fails=True)
        self.file.unlink(missing_ok=True)
        return "Querion no longer runs by itself. Your settings and its memory are as they were."

    def restart(self) -> str:
        self._ctl("kickstart", "-k", f"{self.place}/{LABEL}")
        return "Querion was started again."

    def state(self) -> State:
        if not self.file.exists():
            return State(False)
        said = self._ctl("print", f"{self.place}/{LABEL}", fails=True)
        if said.returncode == 0 and "state = running" in said.stdout:
            return State(True, True, "The service runs.")
        return State(True, False, "The service is there and doesn't run. See why: querion service log")

    def log(self) -> list[str]:
        return ["tail", "-n", "80", str(self.kept)]

    def _ctl(self, *words: str, fails: bool = False) -> subprocess.CompletedProcess[str]:
        done = subprocess.run(["launchctl", *words], capture_output=True, text=True, timeout=60, check=False)
        if done.returncode and not fails:
            raise ConfigError(f"launchctl {words[0]} failed. {(done.stderr or done.stdout).strip()[:200]}")
        return done


def _user() -> str:
    import pwd

    return pwd.getpwuid(os.geteuid()).pw_name


def _percent(text: str) -> str:
    if "\n" in text:
        raise ConfigError("The path of the settings has a line break in it. Move them to a simpler place.")
    return text.replace("%", "%%")


def _word(word: str) -> str:
    """One word as systemd reads it. It splits at spaces and fills in what begins with %."""
    return '"' + _percent(word).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _write(file: Path, text: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    fresh = file.with_name(f".{file.name}.new")
    fresh.write_text(text)
    fresh.chmod(0o644)
    fresh.replace(file)
