"""Real databases in Docker. Each starts once, is filled as its owner, and is removed at the end.

`QUERION_KEEP=1` keeps the containers between runs, which saves a minute while working on a source.
"""

from __future__ import annotations

import atexit
import os
import subprocess
import time

KEEP = os.environ.get("QUERION_KEEP") == "1"


def start(name: str, image: str, port: str, *options: str, command: tuple[str, ...] = ()) -> int:
    """Run a container, or use the one that is kept, and return the port on this computer."""
    full = f"querion-sources-{name}"
    running = subprocess.run(["docker", "ps", "-q", "-f", f"name=^{full}$"], capture_output=True, text=True).stdout.strip()
    atexit.register(stop, name)                                             # also when filling it fails
    if not running:
        subprocess.run(["docker", "run", "-d", "--rm", "--name", full, "-p", f"127.0.0.1::{port}", *options, image, *command],
                       check=True, capture_output=True, text=True)
    out = subprocess.run(["docker", "port", full, port], check=True, capture_output=True, text=True).stdout
    return int(out.strip().splitlines()[0].rsplit(":", 1)[1])


def stop(name: str) -> None:
    if not KEEP:
        subprocess.run(["docker", "rm", "-f", f"querion-sources-{name}"], capture_output=True)


def until(ready, seconds: float = 90.0):
    """Try until it works; the last error is the one that is shown."""
    end = time.monotonic() + seconds
    while True:
        try:
            return ready()
        except Exception:
            if time.monotonic() > end:
                raise
            time.sleep(0.5)
