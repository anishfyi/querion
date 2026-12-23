"""The runner: with stand-ins, with the real Querion and a scripted brain, and with a fake 0.1."""

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

import httpx2 as httpx
import pytest

from evals import record, report, run
from evals.old import OldQuerion, OldTrouble
from evals.purse import METER, Purse, listen
from evals.standins import StandIn
from querion import demo
from querion.app import Querion
from querion.brain.claude_api import ClaudeApi
from querion.config import BrainSettings, Config
from querion.library import Library
from querion.types import Answer

from .company import TODAY, folder, questions

ITEMS = {i.id: i for i in questions()[0]}
OLD = Path.home() / "code" / "anishfyi" / "querion"


def plan(tmp_path, **more):
    made = run.Plan(tmp_path, {"name": "t", "version": "1", "commit": "abc", "model": "m", "effort": "", "meaning": True, "today": str(TODAY)}, pause=0, say=lambda text: None, **more)
    run.begin(made)
    return made


def lines(of):
    return record.load(of.folder)[1]


async def test_right_answers_score_everything_and_wrong_ones_nothing(tmp_path):
    items = list(ITEMS.values())
    for how, share in (("right", 100.0), ("wrong", 0.0)):
        of = plan(tmp_path / how, at_once=8)
        assert await run.go(StandIn(items, TODAY, how=how), items, of, Purse(100)) == ""
        found = report.summary(of.folder)
        assert (found["all"]["right"], found["all"]["questions"]) == (share, 120)
        assert len(found["groups"]) == 17


async def test_a_run_goes_on_where_it_stopped(tmp_path):
    items = record.spread(list(ITEMS.values()))
    of = plan(tmp_path)
    first = StandIn(items, TODAY)
    await run.go(first, items[:10], of, Purse(100))
    with of.lines.open("a") as out:
        out.write('{"id": "cut off in the mid')                     # the machine went down while writing
    again = StandIn(items, TODAY)
    await run.go(again, items[:12], of, Purse(100), repeat=2)
    assert len(first.asked) >= 10
    done = [(x["id"], x["repeat"]) for x in lines(of)]
    assert len(done) == len(set(done)) == 24


def test_a_run_never_mixes_two_settings(tmp_path):
    of = plan(tmp_path)
    run.begin(of)
    of.head = {**of.head, "model": "another"}
    with pytest.raises(SystemExit, match="model was m and is another"):
        run.begin(of)


def test_a_sample_covers_the_groups_and_a_larger_one_contains_it():
    items = list(ITEMS.values())
    small, large = (run.pick(items, groups=[], ids=[], sample=n) for n in (17, 40))
    assert len({i.group for i in small}) == 17 and large[:17] == small
    assert {i.group for i in run.pick(items, groups=["why"], ids=[], sample=None)} == {"why"}
    with pytest.raises(SystemExit, match="no group or question"):
        run.pick(items, groups=["nonsense"], ids=[], sample=None)


async def test_no_question_begins_that_the_dollars_may_not_cover(tmp_path):
    items = run.pick(list(ITEMS.values()), groups=["single"], ids=[], sample=None)
    of, purse = plan(tmp_path, each=0.5, at_once=3), Purse(2.0)
    why = await run.go(StandIn(items, TODAY, dollars=0.4), items, of, purse)
    assert "may cost up to $0.50" in why
    assert purse.spent <= 2.0 and len(lines(of)) == 4 and purse.held == 0


class Spender:
    """Goes on paying for requests, whatever its limit says."""

    async def ask(self, question, on_event=None):
        for _ in range(100):
            METER.get().add(dollars=0.1, read=10, cached=0, written=1)
            await asyncio.sleep(0)
        return Answer("Done.")

    async def close(self): ...


async def test_everything_stops_at_once_when_the_limit_is_reached(tmp_path):
    items = run.pick(list(ITEMS.values()), groups=["single"], ids=[], sample=4)
    of, purse = plan(tmp_path, each=0.2), Purse(1.0)
    why = await run.go(Spender(), items, of, purse)
    assert "limit of $1.00 is reached" in why and purse.spent < 1.5
    lost = [json.loads(x) for x in of.errors.read_text().splitlines()]
    assert sum(x["dollars"] for x in lost) == pytest.approx(purse.spent)
    assert run.spent_before(of.folder) == pytest.approx(purse.spent), "the next start must know what is gone"


class Flaky(StandIn):
    def __init__(self, *args, fail, text):
        super().__init__(*args)
        self.fail, self.text = fail, text

    async def ask(self, question, on_event=None):
        if self.fail:
            self.fail -= 1
            return Answer(self.text, "error")
        return await super().ask(question, on_event)


async def test_trouble_with_the_service_is_no_wrong_answer(tmp_path):
    items = [ITEMS["single-net-sales"]]
    of = plan(tmp_path)
    app = Flaky(items, TODAY, fail=2, text="Claude is busy or down at the moment. Try again shortly.")
    assert await run.go(app, items, of, Purse(9)) == ""
    assert lines(of)[0]["right"] and lines(of)[0]["attempt"] == 3
    assert len(of.errors.read_text().splitlines()) == 2


async def test_a_bad_key_ends_the_run_at_once(tmp_path):
    items = run.pick(list(ITEMS.values()), groups=["single"], ids=[], sample=None)
    of = plan(tmp_path, at_once=1)
    app = Flaky(items, TODAY, fail=99, text="Claude didn't accept the key. Type it again with: querion setup --keys ANTHROPIC_API_KEY")
    assert "didn't accept the key" in await run.go(app, items, of, Purse(9))
    assert app.fail == 98 and lines(of) == []
    assert report.summary(of.folder)["not_answered_for_other_reasons"] == 1


async def test_an_answer_that_took_too_long_for_querion_itself_is_wrong(tmp_path):
    items = [ITEMS["single-net-sales"]]
    of = plan(tmp_path)
    await run.go(Flaky(items, TODAY, fail=1, text="This took longer than I may spend on one question."), items, of, Purse(9))
    assert lines(of)[0]["right"] is False


async def test_answers_are_graded_again_without_asking(tmp_path):
    items = [ITEMS["single-net-sales"], ITEMS["chart-channels"], ITEMS["follow-month-before"]]
    of = plan(tmp_path)
    await run.go(StandIn(items, TODAY), items, of, Purse(9))
    head, kept = record.read(of.lines)
    for x in kept:
        x["right"] = False
    record.write(of.lines, head, kept)
    assert run.regrade(of.folder, items) == 3 and all(x["right"] for x in lines(of))


async def test_the_command_as_a_whole(tmp_path, capsys, monkeypatch):
    shutil.copytree(folder(), tmp_path / "company")
    ask = ["--stand-in", "right", "--today", str(TODAY), "--name", str(tmp_path), "--sample", "20"]
    assert await run.main(ask) == 0
    said = capsys.readouterr().out
    assert "20 questions, 1 times each" in said and "| **Right answers** | **100%" in said and "exactly as it was" in said
    assert json.loads((tmp_path / "summary.json").read_text())["data_untouched"] is True
    monkeypatch.setattr(run.bank, "load", lambda folder, today: questions())       # worked out once above, and the same both times
    assert await run.main([*ask[:-1], "22"]) == 0
    assert "of 2 " in capsys.readouterr().out, "only the two new ones are asked"
    assert await run.main(["--regrade", "--name", str(tmp_path)]) == 0
    assert "0 verdicts changed" in capsys.readouterr().out
    assert report.main([str(tmp_path), "--json", str(tmp_path / "out.json")]) == 0
    assert json.loads((tmp_path / "out.json").read_text())[0]["all"]["questions"] == 22


async def test_nothing_is_asked_without_a_limit(tmp_path):
    with pytest.raises(SystemExit, match="how much this may cost"):
        await run.main(["--name", str(tmp_path)])
    with pytest.raises(SystemExit, match="goes by the clock"):
        await run.main(["--name", str(tmp_path), "--dollars", "1", "--today", "2026-01-01"])


class Service:
    """Stands in for the Claude API: the first reply reads with one query, the second writes the answer into the
    answer tool, a few letters at a time. Everything between it and the runner is the real thing."""

    def __init__(self, sql, says):
        self.sql, self.says, self.asked = sql, says, []

    def brain(self):
        client = httpx.AsyncClient(transport=httpx.MockTransport(self.reply))
        return ClaudeApi(BrainSettings(settings={"api_key": "none", "base_url": "http://claude.test", "http_client": client, "max_retries": 0}))

    async def reply(self, request):
        body = json.loads(request.content)
        self.asked.append(body)
        results = [b for m in body["messages"] if m["role"] == "user" and isinstance(m["content"], list) for b in m["content"] if b["type"] == "tool_result"]
        if not results:
            call = "query", {"source": "shop", "sql": self.sql, "title": "Net sales"}
        else:
            call = "answer", {"text": results[0]["content"] if results[0].get("is_error") else self.says}
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Reply(body["model"], *call))


class Reply(httpx.AsyncByteStream):
    def __init__(self, model, tool, given):
        self.model, self.tool, self.given = model, tool, json.dumps(given)

    async def __aiter__(self):
        usage = {"input_tokens": 1000, "cache_read_input_tokens": 8000, "cache_creation_input_tokens": 0, "output_tokens": 1}
        yield self.event("message_start", message={"id": "msg_1", "type": "message", "role": "assistant", "model": self.model, "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage})
        yield self.event("content_block_start", index=0, content_block={"type": "tool_use", "id": f"toolu_{self.tool}", "name": self.tool, "input": {}})
        for at in range(0, len(self.given), 12):
            yield self.event("content_block_delta", index=0, delta={"type": "input_json_delta", "partial_json": self.given[at:at + 12]})
            await asyncio.sleep(0.01)
        yield self.event("content_block_stop", index=0)
        yield self.event("message_delta", delta={"stop_reason": "tool_use", "stop_sequence": None}, usage={"output_tokens": 200})
        yield self.event("message_stop")

    @staticmethod
    def event(kind, **more):
        return f"event: {kind}\ndata: {json.dumps({'type': kind, **more})}\n\n".encode()


NET = ("SELECT SUM(subtotal - discount) AS net FROM orders WHERE status <> 'cancelled' AND NOT is_test "
       "AND placed_at + INTERVAL 330 MINUTE >= DATE '2026-11-01' AND placed_at + INTERVAL 330 MINUTE < DATE '2026-12-01'")


@pytest.mark.parametrize("sql, says, right, asked", [
    (NET, "Net sales in November 2026 were ₹82.8 lakh.", True, 2),
    (NET, "Net sales in November 2026 were ₹87.2 lakh.", False, 3),            # Querion sends a figure back that it never read
    ("DELETE FROM orders", "Net sales in November 2026 were ₹82.8 lakh.", False, 2),
])  # fmt: skip
async def test_the_real_querion_answers_from_the_real_files(tmp_path, sql, says, right, asked):
    shutil.copytree(folder(), tmp_path / "company")
    files = [tmp_path / "company" / demo.SHOP, tmp_path / "company" / demo.OFFICE_FILE]
    before = record.digest(files)
    config = Config.load(tmp_path / "company" / demo.SETTINGS)
    config.home = tmp_path / "home"
    listen()
    service = Service(sql, says)
    app = Querion(config, Library(config), service.brain())
    await app.library.open()
    of = plan(tmp_path / "run")
    try:
        assert await run.go(app, [ITEMS["single-net-sales"]], of, Purse(5)) == ""
    finally:
        await app.close()
    found = lines(of)[0]
    assert found["right"] == right, found["turns"][0]["grade"]
    assert len(service.asked) == found["rounds"] == asked, "every request is counted"
    assert found["tokens"] == {"read": 9000 * asked, "cached": 8000 * asked, "written": 200 * asked} and found["models"] == [config.brain.model]
    assert found["dollars"] == pytest.approx(asked * (1000 * 4 + 200 * 20 + 8000 * 0.2) / 1e6, abs=1e-5)
    assert 0 < found["first_words"] < found["seconds"], "the clock for the first words stops while the answer is still being written"
    assert record.digest(files) == before


FAKE = '''#!{python}
import json, re, sys
said, asked = sys.stdin.read(), " ".join(sys.argv)
assert "--disallowed-tools" in asked and "sarees" in asked
text = "It failed." if "[result 1" in said else "Let me look.\\n```run-sql\\nSELECT 1\\n```"
print(json.dumps({{"is_error": {broken}, "result": text, "total_cost_usd": 0.02, "usage": {{"input_tokens": 5, "output_tokens": 7}}, "modelUsage": {{"x": {{}}}}}}))
'''


@pytest.fixture
def old(tmp_path):
    """0.1 with its packages taken from this test's own Python, and no database behind it."""
    if not (OLD / "querion" / "engine.py").exists():
        pytest.skip("there is no checkout of version 0.1 on this machine")
    pytest.importorskip("requests")
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (stubs / "psycopg2.py").write_text("def connect(*a, **k): raise RuntimeError('no database in this test')\n")

    def make(broken=False, dollars=1.0):
        claude = tmp_path / "claude"
        claude.write_text(FAKE.format(python=sys.executable, broken=broken))
        claude.chmod(0o755)
        python = tmp_path / "old" / "env" / "bin" / "python"
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_text(f'#!/bin/sh\nPYTHONPATH="{stubs}" exec "{sys.executable}" "$@"\n')
        python.chmod(0o755)
        return OldQuerion.set_up(OLD, tmp_path / "old", folder(), "postgresql://reader:secret-word@127.0.0.1:1/shop", model="m", dollars=dollars, claude=str(claude))
    return make


@pytest.mark.skipif(os.name == "nt", reason="uses shell scripts")
async def test_version_0_1_is_asked_in_its_own_process(tmp_path, old):
    of, purse = plan(tmp_path / "run"), Purse(5)
    assert await run.go(old(), [ITEMS["single-net-sales"]], of, purse) == ""
    found = lines(of)[0]
    assert found["right"] is False and found["turns"][0]["answer"]["text"] == "It failed."
    assert found["dollars"] == pytest.approx(0.04) == pytest.approx(purse.spent)
    assert found["tokens"] == {"read": 10, "cached": 0, "written": 14} and found["models"] == ["x"]
    kept = "".join(p.read_text() for p in (tmp_path / "old").glob("*.*") if p.is_file())
    assert "secret-word" not in kept and "Net sales" in kept, "the address stays out of the files, the meanings are in them"


@pytest.mark.docker
async def test_version_0_1_answers_from_postgres(tmp_path, capsys):
    if not (OLD / "querion" / "engine.py").exists():
        pytest.skip("there is no checkout of version 0.1 on this machine")
    claude = tmp_path / "claude"
    claude.write_text(FAKE_NET.replace("PYTHON", sys.executable))
    claude.chmod(0o755)
    args = ["--old", str(OLD), "--claude", str(claude), "--dollars", "1", "--id", "single-net-sales", "--name", str(tmp_path / "run")]
    assert await run.main(args) == 0
    assert "| **Right answers** | **100%" in capsys.readouterr().out


FAKE_NET = '''#!PYTHON
import json, re, sys
found = re.findall(r"^\\s*([\\d.]+)\\s*$", sys.stdin.read(), re.M)
sql = ("SELECT SUM(subtotal - discount) AS net FROM orders WHERE status <> 'cancelled' AND NOT is_test AND placed_at + interval '330 minutes' >= date_trunc('month', now()) "
       "- interval '1 month' AND placed_at + interval '330 minutes' < date_trunc('month', now())")
text = f"Net sales were {float(found[-1]):,.0f} rupees." if found else f"Let me look.\\n```run-sql\\n{sql}\\n```"
print(json.dumps({"is_error": False, "result": text, "total_cost_usd": 0.02, "usage": {}, "modelUsage": {}}))
'''


@pytest.mark.skipif(os.name == "nt", reason="uses shell scripts")
async def test_version_0_1_stops_at_its_dollars_and_a_broken_command_is_trouble(old):
    from querion.types import Person, Question

    ask = Question("What were our net sales?", Person("eval", "x"))
    short = await old(dollars=0.01).ask(ask)
    assert short.status == "error" and "used up" in short.text and short.dollars == pytest.approx(0.02)
    with pytest.raises(OldTrouble):
        await old(broken=True).ask(ask)
