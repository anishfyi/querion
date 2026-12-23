"""Asks Querion the test questions and grades what it says.

    python -m evals.run --dollars 25                        everything, once
    python -m evals.run --dollars 5 --sample 34             34 questions, spread over the groups
    python -m evals.run --dollars 10 --group why,forecast --repeat 3
    python -m evals.run --dollars 40 --old ~/querion-0.1    version 0.1 on the same data
    python -m evals.run --stand-in right                    no model at all, to test this file

A run lives in `evals/runs/NAME`. Start it again with the same name and it goes on where it
stopped. --dollars counts over all its starts: money is set aside before a question is asked,
every request is taken off as it comes back, and at the limit everything stops at once.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from evals import bank, record, report
from evals.bank import GROUPS, HERE, Item
from evals.grade import grade
from evals.old import COMMIT, OldQuerion, OldTrouble
from evals.purse import METER, Meter, Purse, listen
from evals.standins import StandIn
from querion import demo
from querion.config import BrainSettings, Config, ConfigError
from querion.types import Answer, Event, OnEvent, Person, Question

ROOT = HERE.parent
# What Querion says when the account, the network or Claude itself failed. That is no wrong answer: it is asked again.
_TROUBLE = re.compile(r"reached its limit for now|busy or down|can't be reached|reply broke off", re.I)
_HOPELESS = re.compile(r"didn't accept the key|may not use this model|no credit left|claude refused the request|claude client didn't start", re.I)
_TRIES = 3
_IN_A_ROW = 4  # questions that fail for such a reason before the run gives up


class Trouble(RuntimeError):
    """Something other than the analyst failed."""

    def __init__(self, text: str, *, hopeless: bool = False) -> None:
        super().__init__(text)
        self.hopeless = hopeless


class Asked(Protocol):
    async def ask(self, question: Question, on_event: OnEvent | None = None) -> Answer: ...
    async def close(self) -> None: ...


@dataclasses.dataclass
class Plan:
    folder: Path
    head: dict[str, Any]
    each: float = 0.75  # dollars after which one answer is cut short
    at_once: int = 4
    ceiling: float = 330.0  # seconds for one answer, however alive the connection looks
    pause: float = 10.0  # seconds before a question is asked again after trouble
    say: Callable[[str], None] = print

    @property
    def lines(self) -> Path:
        return self.folder / "run.jsonl"

    @property
    def errors(self) -> Path:
        return self.folder / "errors.jsonl"


async def ask(app: Asked, item: Item, repeat: int, plan: Plan, meter: Meter, attempt: int = 1) -> dict[str, Any]:
    """Ask one question with its follow-ups, in a conversation of its own."""
    METER.set(meter)
    thread = f"eval-{item.id}-{repeat}-{attempt}"
    person = Person("eval", thread, "", "owner")
    turns = []
    for turn in item.turns:
        began, first = time.perf_counter(), []

        async def hear(event: Event, began: float = began, first: list[float] = first) -> None:
            if event.kind == "text" and event.text.strip() and not first:
                first.append(time.perf_counter() - began)

        try:
            async with asyncio.timeout(plan.ceiling):
                answer = await app.ask(Question(turn.ask, person, thread=thread, channel="eval"), hear)
        except TimeoutError:
            raise Trouble(f"no answer within {plan.ceiling:.0f} seconds") from None
        except OldTrouble as exc:
            raise Trouble(str(exc), hopeless=bool(re.search(r"not found|log ?in|api key|credit|usage limit", str(exc), re.I))) from exc
        seconds = time.perf_counter() - began
        meter.settle(sum(t["dollars"] for t in turns) + answer.dollars)
        if answer.status == "error" and (_TROUBLE.search(answer.text) or _HOPELESS.search(answer.text)):
            raise Trouble(answer.text, hopeless=bool(_HOPELESS.search(answer.text)))
        kept = record.pack(answer)
        turns.append(
            {
                "ask": turn.ask,
                "truth": record.truth(turn),
                "answer": kept,
                "grade": grade(turn, record.unpack(kept)).as_dict(),
                "first_words": round(first[0], 2) if first else None,
                "seconds": round(seconds, 2),
                "dollars": answer.dollars,
            }
        )
    forget = getattr(app, "forget", None)
    if forget:
        await forget(thread)
    return {
        "id": item.id,
        "group": item.group,
        "repeat": repeat,
        "right": all(t["grade"]["right"] for t in turns),
        "first_words": turns[-1]["first_words"],
        "seconds": round(sum(t["seconds"] for t in turns), 2),
        "queries": sum(len(t["answer"]["queries"]) for t in turns),
        "rounds": meter.rounds,
        "tokens": meter.tokens(),
        "dollars": round(meter.dollars, 5),
        "models": sorted(meter.models),
        "attempt": attempt,
        "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "turns": turns,
    }


async def go(app: Asked, items: list[Item], plan: Plan, purse: Purse, *, repeat: int = 1) -> str:
    """Ask everything that isn't in the file yet. Returns why it stopped early, or nothing."""
    done = {(line["id"], line["repeat"]) for line in record.read(plan.lines)[1]}
    waiting = [(item, n) for n in range(1, repeat + 1) for item in items if (item.id, n) not in done]
    total, finished, missed, in_a_row, why = len(waiting), 0, 0, 0, ""
    stop = asyncio.Event()

    async def one(item: Item, n: int) -> bool:
        nonlocal in_a_row, missed, why
        for attempt in range(1, _TRIES + 1):
            aside = plan.each * len(item.turns)
            if not await purse.take(aside):
                why = why or f"the next question may cost up to ${aside:.2f}, and ${purse.left:.2f} of ${purse.limit:.2f} is left"
                return False
            meter = Meter(pay=purse.pay)
            asking = asyncio.create_task(ask(app, item, n, plan, meter, attempt))
            purse.working.add(asking)
            try:
                line = await asking
            except asyncio.CancelledError:
                record.add(plan.errors, _error(item, n, attempt, "stopped before it was done", meter))
                raise
            except Exception as exc:
                hopeless = isinstance(exc, Trouble) and exc.hopeless
                said = str(exc) if isinstance(exc, Trouble) else f"{type(exc).__name__}: {str(exc)[:300]}"
                record.add(plan.errors, _error(item, n, attempt, said, meter))
                plan.say(f"  {item.id}: {said}")
                if hopeless:
                    why = why or said
                    return False
                if attempt < _TRIES:
                    await asyncio.sleep(plan.pause * attempt)
                continue
            finally:
                purse.working.discard(asking)
                await purse.give_back(aside)
            in_a_row = 0
            record.add(plan.lines, line)
            _tell(line)
            return True
        in_a_row += 1
        missed += 1
        if in_a_row >= _IN_A_ROW:
            why = why or f"{in_a_row} questions in a row got no answer"
            return False
        return True

    def _tell(line: dict[str, Any]) -> None:
        nonlocal finished
        finished += 1
        fault = "; ".join(f for t in line["turns"] for f in t["grade"]["failed"])
        states = {record.state(t) for t in line["turns"]}
        words = f"WRONG  {fault[:150]}" if "wrong" in states else "UNDECIDED, the model grader has to read it" if "undecided" in states else "right"
        plan.say(f"{finished:>4} of {total}  {line['id']:<30} {line['seconds']:>6.1f} s  ${line['dollars']:.3f}  {words}")

    async def work() -> None:
        while waiting and not stop.is_set():
            item, n = waiting.pop(0)
            if not await one(item, n):
                stop.set()

    async def guard() -> None:
        nonlocal why
        await purse.over.wait()
        why = why or f"the limit of ${purse.limit:.2f} is reached"

    workers = asyncio.gather(*(work() for _ in range(max(1, plan.at_once))))
    watch = asyncio.create_task(guard())
    try:
        await asyncio.wait({workers, watch}, return_when=asyncio.FIRST_COMPLETED)
        if not workers.done():
            workers.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await workers
    finally:
        workers.cancel()
        watch.cancel()
        await asyncio.gather(workers, watch, return_exceptions=True)
    return why or (f"{missed} of {total} questions got no answer, for reasons that have nothing to do with the answer" if missed else "")


def _error(item: Item, n: int, attempt: int, said: str, meter: Meter) -> dict[str, Any]:
    return {"id": item.id, "group": item.group, "repeat": n, "attempt": attempt, "error": said, "dollars": round(meter.dollars, 5)}


# Setting up


def pick(items: list[Item], *, groups: list[str], ids: list[str], sample: int | None) -> list[Item]:
    unknown = [g for g in groups if g not in GROUPS] + [i for i in ids if i not in {x.id for x in items}]
    if unknown:
        raise SystemExit(f"There is no group or question called {', '.join(unknown)}. The groups are {', '.join(GROUPS)}.")
    found = [i for i in items if (not groups and not ids) or i.group in groups or i.id in ids]
    return record.spread(found)[:sample]


def head_of(args: argparse.Namespace, today: dt.date, items: list[Item]) -> dict[str, Any]:
    """What makes two starts the same run. Anything that differs here would mix two different things."""
    code = ROOT / "querion" if not args.old else args.old.expanduser() / "querion"
    asks = "\n".join(f"{i.id} {t.ask}" for i in sorted(items, key=lambda i: i.id) for t in i.turns)
    return {
        "name": args.name,
        "version": "stand-in" if args.stand_in else "0.1" if args.old else _version(),
        "commit": _git(code, "rev-parse", "--short", "HEAD") + ("+" if _git(code, "status", "--porcelain", "--", ".") else ""),
        "code": record.digest(p for p in code.rglob("*") if p.suffix in (".py", ".yaml", ".md") and "node_modules" not in p.parts),
        "model": args.stand_in or args.model,
        "effort": "" if args.stand_in or args.old else args.effort,
        "meaning": not args.no_meaning,
        "today": today.isoformat(),
        "questions": hashlib.sha256(asks.encode()).hexdigest()[:16],
        "dollars_each": args.dollars_each,
    }


def begin(plan: Plan) -> None:
    """Write the first line, or see that this is the same run going on."""
    plan.folder.mkdir(parents=True, exist_ok=True)
    if not plan.lines.exists():
        record.add(plan.lines, {"run": {**plan.head, "started": dt.datetime.now(dt.UTC).isoformat(timespec="seconds")}})
        return
    before = record.read(plan.lines)[0]
    other = [k for k, v in plan.head.items() if before.get(k) != v]
    if other:
        told = ", ".join(f"{k} was {before.get(k)} and is {plan.head[k]}" for k in other)
        raise SystemExit(f"The run '{plan.head['name']}' began with other settings: {told}. Take another --name, or delete {plan.folder}.")


def regrade(folder: Path, items: list[Item]) -> int:
    """Grade the kept answers again with today's grader. Costs nothing. Returns how many verdicts changed."""
    head, lines = record.read(folder / "run.jsonl")
    by_id, changed, kept = {i.id: i for i in items}, 0, []
    for line in lines:
        item = by_id.get(line["id"])
        if item is None or [t["ask"] for t in line["turns"]] != [t.ask for t in item.turns]:
            print(f"  {line['id']} was asked in other words, so it is left out.")
            continue
        was = [t["grade"] for t in line["turns"]]
        for turn, part in zip(item.turns, line["turns"]):
            part["truth"] = record.truth(turn)
            part["grade"] = grade(turn, record.unpack(part["answer"])).as_dict()
        before = line["right"], any(t.get("undecided") for t in was)
        line["right"] = all(t["grade"]["right"] for t in line["turns"])
        changed += before != (line["right"], any(t["grade"]["undecided"] for t in line["turns"]))
        kept.append(line)
    record.write(folder / "run.jsonl", head, kept)
    return changed


def spent_before(folder: Path) -> float:
    total = 0.0
    for name in ("run.jsonl", "errors.jsonl", "judged.jsonl"):
        path = folder / name
        if path.exists():
            for text in path.read_text().splitlines():
                with contextlib.suppress(ValueError):
                    total += json.loads(text).get("dollars") or 0.0
    return total


def _version() -> str:
    from querion import __version__

    return __version__


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 else ""


def options() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="python -m evals.run", description="Ask Querion the test questions and grade the answers.")
    top.add_argument("--dollars", type=float, default=0.0, help="the most this run may spend, over all its starts")
    top.add_argument("--dollars-each", type=float, default=0.75, help="cut one answer short after this much (default: 0.75)")
    top.add_argument("--name", help="the folder under evals/runs (default: the version and the date)")
    top.add_argument("--group", default="", help=f"only these groups, with commas: {', '.join(GROUPS)}")
    top.add_argument("--id", default="", help="only these questions, with commas")
    top.add_argument("--sample", type=int, help="only so many questions, spread over the groups")
    top.add_argument("--repeat", type=int, default=1, help="ask each question so many times")
    top.add_argument("--at-once", type=int, default=4, help="questions at the same time (default: 4)")
    top.add_argument("--model", default=BrainSettings.model, help="default: the one Querion comes with")
    top.add_argument("--effort", default=BrainSettings.effort, choices=["low", "medium", "high", "xhigh", "max"], help="version 1.0 only (default: the one Querion comes with)")
    top.add_argument("--no-meaning", action="store_true", help="without the file that says what the company's words mean")
    top.add_argument("--judge", action="store_true", help="afterwards let the model grader decide the points that code can't, within the same dollars")
    top.add_argument("--old", type=Path, metavar="PATH", help=f"ask version 0.1, from a checkout of commit {COMMIT}")
    top.add_argument("--claude", default="", help="the claude command for --old (default: the one on the path)")
    top.add_argument("--stand-in", choices=["right", "wrong"], help="answers without a model, to test the runner")
    top.add_argument("--today", type=dt.date.fromisoformat, help="only with --stand-in or --regrade: the day the data ends")
    top.add_argument("--regrade", action="store_true", help="only grade the kept answers of --name again; asks nothing")
    return top


async def main(argv: list[str] | None = None) -> int:
    args = options().parse_args(argv)
    today = args.today or demo.today_in_india()
    if today != demo.today_in_india() and not (args.stand_in or args.regrade):
        raise SystemExit("Querion goes by the clock, so the data has to end today. Leave --today out.")
    args.name = args.name or f"{'stand-in' if args.stand_in else '0.1' if args.old else _version()}-{today}"
    folder = record.RUNS / args.name if not Path(args.name).is_absolute() else Path(args.name)
    if args.regrade:
        today = dt.date.fromisoformat(record.read(folder / "run.jsonl")[0]["today"])
    elif not args.stand_in and args.dollars <= 0:
        raise SystemExit("Say how much this may cost, for example --dollars 5.")

    company = folder / "company"
    if not (company / demo.SHOP).exists():
        demo.create(company, today)
    items, faults = bank.load(company, today)
    unsure = {f.split(":", 1)[0] for f in faults}
    for fault in faults:
        print(f"Left out, because the right answer isn't certain on this date. {fault}")
    items = [i for i in items if i.id not in unsure]
    if args.regrade:
        print(f"{regrade(folder, items)} verdicts changed.")
        report.save(folder)
        print(report.markdown([report.summary(folder)]))
        return 0

    if args.no_meaning:
        (company / demo.MEANING).unlink(missing_ok=True)
    chosen = pick(items, groups=_list(args.group), ids=_list(args.id), sample=args.sample)
    plan = Plan(folder, head_of(args, today, items), each=args.dollars_each, at_once=args.at_once)
    begin(plan)
    purse = Purse(args.dollars if not args.stand_in else 1e9, spent_before(folder))
    files = [company / demo.SHOP, company / demo.OFFICE_FILE]
    before = record.digest(files)
    print(f"{len(chosen)} questions, {args.repeat} times each, into {folder}")
    if purse.spent:
        print(f"${purse.spent:.2f} was spent on this run before.")
    why = ""
    if purse.left <= 0:
        why = f"the limit of ${purse.limit:.2f} is reached"
    else:
        async with _opened(args, plan, company, today, items) as (app, untouched):
            why = await go(app, chosen, plan, purse, repeat=args.repeat)
            clean = untouched() and record.digest(files) == before
        report.note_data(folder, clean)
        print("The data is exactly as it was." if clean else "THE DATA HAS CHANGED. This must never happen: look at the queries of this run.")
    if args.judge and purse.left > 0:
        from evals import judge

        why = await judge.over(folder, judge.Judge(), purse) or why
    report.save(folder)
    print("\n" + report.markdown([report.summary(folder)]))
    if why:
        print(f"\nNot finished: {why.rstrip('.')}.\nStart it again with the same --name to go on{', and with more --dollars' if '$' in why else ''}.")
    return 1 if why else 0


@contextlib.asynccontextmanager
async def _opened(args: argparse.Namespace, plan: Plan, company: Path, today: dt.date, items: list[Item]) -> Any:
    """Whatever answers in this run, and a check that the data it reads from stayed the same."""
    if args.stand_in:
        yield StandIn(items, today, how=args.stand_in, dollars=0.0), lambda: True
    elif args.old:
        from evals import postgres

        with postgres.copy(today) as copy:
            app = await asyncio.to_thread(
                OldQuerion.set_up, args.old, plan.folder / "old", company, copy.url,
                model=args.model, dollars=args.dollars_each, meaning=not args.no_meaning, claude=args.claude,
            )  # fmt: skip
            count = copy.writes()
            try:
                yield app, lambda: copy.writes() == count
            finally:
                await app.close()
    else:
        from querion.app import Querion

        listen()
        try:
            config = Config.load(company / demo.SETTINGS)
            config.home = plan.folder / "home"
            config.brain.model, config.brain.effort = args.model, args.effort
            config.limits.dollars_per_answer = args.dollars_each
            plan.ceiling = config.limits.answer_seconds + 90
            app = await Querion.open(config)
        except (ConfigError, RuntimeError) as exc:
            raise SystemExit(f"Querion didn't start: {exc}") from exc
        try:
            yield app, lambda: True
        finally:
            await app.close()


def _list(text: str) -> list[str]:
    return [t.strip() for t in text.split(",") if t.strip()]


__all__ = ["Plan", "Trouble", "ask", "begin", "go", "head_of", "main", "pick", "regrade"]

if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        sys.exit("\nStopped. Everything answered so far is kept. Start it again with the same --name to go on.")
