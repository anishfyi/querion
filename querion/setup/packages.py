"""Adding an optional package, in the way this Querion was installed.

`uv tool install` writes down what a tool was made from and rebuilds it from that. So a new
package has to be named together with everything that is already there, or an update drops it.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

from querion.setup.talk import Talk


def has(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ModuleNotFoundError, ValueError):
        return False


def command(package: str, prefix: str = "") -> list[str]:
    """What to run so that `package`, such as querion[mysql] or anthropic[bedrock], is there from now on."""
    home = Path(prefix or sys.prefix)
    name, extras = _split(package)
    if (home / "uv-receipt.toml").exists():
        return _uv_tool(home / "uv-receipt.toml", package)
    if (home / "pipx_metadata.json").exists():
        return ["pipx", "install", "--force", package] if name == "querion" else ["pipx", "inject", "querion", package]
    if shutil.which("uv") and not (home / "bin" / "pip").exists():
        return ["uv", "pip", "install", "--python", str(home / "bin" / "python"), package]
    return [str(home / "bin" / "python"), "-m", "pip", "install", package]


def _split(package: str) -> tuple[str, list[str]]:
    found = re.fullmatch(r"([\w.-]+)(?:\[([\w, .-]*)\])?", package)
    if not found:
        raise ValueError(f"{package} isn't the name of a package.")
    return found.group(1), [e.strip() for e in (found.group(2) or "").split(",") if e.strip()]


def _uv_tool(receipt: Path, package: str) -> list[str]:
    held = (tomllib.loads(receipt.read_text(encoding="utf-8")).get("tool") or {}).get("requirements") or [{"name": "querion"}]
    name, extras = _split(package)
    own: dict[str, Any] = next((r for r in held if r.get("name") == "querion"), {"name": "querion"})
    others = [_written(r) for r in held if r.get("name") != "querion"]
    if name == "querion":
        own = {**own, "extras": sorted({*(own.get("extras") or []), *extras})}
    elif package not in others:
        others.append(package)
    return ["uv", "tool", "install", *(part for other in others for part in ("--with", other)), _written(own)]


def _written(need: dict[str, Any]) -> str:
    """One requirement of a uv receipt, as text."""
    extras = f"[{','.join(need['extras'])}]" if need.get("extras") else ""
    if where := need.get("url") or need.get("path") or need.get("directory"):
        return f"{need['name']}{extras} @ {where if '://' in where else Path(where).absolute().as_uri()}"
    return f"{need['name']}{extras}{need.get('specifier') or ''}"


def shown(package: str) -> str:
    return " ".join(shlex.quote(word) for word in command(package))


def offer(talk: Talk, package: str, what: str) -> bool:
    """Say that a package is missing and, when the person agrees, add it. True when it is there now."""
    if os.environ.get("QUERION_IMAGE"):
        talk.warn(
            f"{what} needs a package that this container image doesn't have. Build an image with it: "
            f"docker build --build-arg EXTRAS={','.join(_split(package)[1]) or package} ."
        )
        return False
    words = command(package)
    talk.warn(f"{what} needs one more package.")
    if not talk.asks or not talk.yes("Install it now?"):
        talk.say("You can install it with:")
        talk.code(shown(package))
        return False
    talk.note(shown(package))
    try:
        done = subprocess.run(words, capture_output=True, text=True, timeout=600, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        talk.bad(f"That didn't work ({type(exc).__name__}). Run it yourself:")
        talk.code(shown(package))
        return False
    if done.returncode:
        talk.bad("That didn't work. The last lines were:")
        talk.note("\n".join((done.stderr or done.stdout).strip().splitlines()[-6:]))
        return False
    importlib.invalidate_caches()
    talk.good("Installed.")
    return True
