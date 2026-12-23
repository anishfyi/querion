"""Stands in for Chert's connector: started as `fake_connector.py PLAN dev --agent NAME --json`, it prints the records that
Chert's guide documents. PLAN is a JSON file with one entry for each time that it is started. What it was given and
which signals it got is written beside the plan."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

plan = Path(sys.argv[1])
diary = plan.with_suffix(".diary")


def note(**what: object) -> None:
    with diary.open("a") as file:
        file.write(json.dumps({"pid": os.getpid(), **what}) + "\n")


if "--inner" not in sys.argv:
    turn = sum(1 for row in diary.read_text().splitlines() if "argv" in json.loads(row)) if diary.exists() else 0
    runs = json.loads(plan.read_text())
    run = runs[min(turn, len(runs) - 1)]
    note(argv=sys.argv[2:], environ=dict(os.environ), cwd=str(Path.cwd()))
else:
    run = json.loads(plan.read_text())[0]

if run.get("wrapped") and "--inner" not in sys.argv:            # npx starts the program and waits for it
    child = subprocess.Popen([sys.executable, *sys.argv, "--inner"])
    signal.signal(signal.SIGINT, lambda *_: None)
    if run.get("leaves"):
        sys.exit(1)
    sys.exit(child.wait())

stopping: list[int] = []


def told(number: int, _: object) -> None:
    note(signal=signal.Signals(number).name)
    stopping.append(number)


signal.signal(signal.SIGINT, told)
if run.get("stubborn"):
    signal.signal(signal.SIGTERM, told)
for row in run.get("out", []):
    print(row if isinstance(row, str) else json.dumps({"at": "2026-12-24T09:00:00Z", **row}), flush=True)
for row in run.get("err", []):
    print(row if isinstance(row, str) else json.dumps(row), file=sys.stderr, flush=True)
if run.get("stays"):
    more, seen = plan.with_suffix(".more"), 0                   # a test writes records here while the program runs
    while not stopping or run.get("stubborn"):
        for row in more.read_text().splitlines()[seen:] if more.exists() else []:
            print(row, flush=True)
            seen += 1
        time.sleep(0.02)
    time.sleep(run.get("release", 0.05))
    print(json.dumps({"code": "dev_stopped", "retained": False}), flush=True)
note(ended=True)
sys.exit(130 if stopping else run.get("exit", 0))
