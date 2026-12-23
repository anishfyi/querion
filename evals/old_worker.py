"""Answers one question with version 0.1 and prints what happened as JSON lines.

It runs in its own process with 0.1's own packages, because both versions are called
`querion`. Nothing of 0.1 is changed: its call to Claude is only watched, for the tokens
and the cost, and stopped when a question has used up its dollars.

    python -P old_worker.py CHECKOUT SETTINGS DOLLARS     (the question comes on stdin)
"""

import json
import subprocess
import sys
import time

checkout, settings, dollars = sys.argv[1], sys.argv[2], float(sys.argv[3])
sys.path.insert(0, checkout)

from querion import engine, knowledge, llm, sources  # noqa: E402
from querion.config import QuerionConfig  # noqa: E402

OUT = sys.stdout
sys.stdout = sys.stderr
spent = 0.0
broken = ""


def say(**line):
    OUT.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
    OUT.flush()


class Watched:
    """Stands in for `subprocess` inside 0.1's llm module, to see what the `claude` command returned."""

    TimeoutExpired = subprocess.TimeoutExpired

    @staticmethod
    def run(*args, **kwargs):
        global spent, broken
        if spent >= dollars:
            raise llm.LLMError("the dollars for this question are used up")
        try:
            done = subprocess.run(*args, **kwargs)
        except FileNotFoundError:
            broken = "the claude command was not found"
            raise
        try:
            data = json.loads(done.stdout)
        except ValueError:
            data = {}
        if done.returncode != 0 or data.get("is_error"):
            broken = str(data.get("result") or done.stderr or f"the claude command failed with code {done.returncode}").strip()[:300]
        usage = data.get("usage") or {}
        cached, made = usage.get("cache_read_input_tokens") or 0, usage.get("cache_creation_input_tokens") or 0
        cost = float(data.get("total_cost_usd") or 0)
        spent += cost
        say(
            spent=cost,
            read=(usage.get("input_tokens") or 0) + cached + made,
            cached=cached,
            written=usage.get("output_tokens") or 0,
            models=sorted(data.get("modelUsage") or {}),
        )
        return done


llm.subprocess = Watched
config = QuerionConfig.load(settings)
known = knowledge.build_knowledge(config)
question = sys.stdin.read()
began = time.perf_counter()
found = engine.run(config, known, sources.build_registry(config), question, render_charts=False)
say(result=found, seconds=time.perf_counter() - began, broken=broken)
