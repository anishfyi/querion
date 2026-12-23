"""The talk with Claude, with a stand-in for its stream: what a person sees, and what goes back to Claude."""
import asyncio
import json
from types import SimpleNamespace as NS

import anthropic
import httpx2 as httpx
import pytest

from querion.brain.base import Bounds, BrainError, Result, Tool
from querion.brain.claude_api import ClaudeApi
from querion.config import BrainSettings

ANY = {"type": "object"}


def reply(*blocks, stop=""):
    """What Claude sends: text, or (tool, arguments)."""
    content = [NS(type="text", text=b) if isinstance(b, str) else NS(type="tool_use", id=f"c{i}", name=b[0], input=b[1]) for i, b in enumerate(blocks)]
    return content, stop or ("tool_use" if any(b.type == "tool_use" for b in content) else "end_turn")


class Stream:
    def __init__(self, plan, pause=0.0):
        self.plan, self.pause = plan, pause

    async def __aenter__(self):
        if isinstance(self.plan, Exception):
            raise self.plan
        return self

    async def __aexit__(self, *_):
        return None

    async def __aiter__(self):
        for block in self.plan[0]:
            yield NS(type="content_block_start", content_block=block)
            if block.type == "text":
                for word in block.text.split(" "):
                    yield NS(type="text", text=word + " ")
                yield NS(type="content_block_stop", content_block=block)
                continue
            raw = json.dumps(block.input)
            for at in range(0, len(raw), 5):
                await asyncio.sleep(0)
                yield NS(type="input_json", partial_json=raw[at:at + 5])
            yield NS(type="content_block_stop", content_block=block)
            await asyncio.sleep(self.pause)

    async def get_final_message(self):
        use = NS(input_tokens=1000, output_tokens=100, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        return NS(content=self.plan[0], stop_reason=self.plan[1], usage=use)


class Client:
    def __init__(self, *plans):
        self.plans, self.sent, self.pause = list(plans), [], 0.0
        self.beta = NS(messages=NS(stream=self.stream))

    def stream(self, **request):
        self.sent.append(json.loads(json.dumps(request["messages"], default=vars)))
        return Stream(self.plans.pop(0), self.pause)


async def start(*plans, live=True, before=None, slow=0.0):
    ran = []

    def tool(name, last=False, error=False):
        async def run(a):
            ran.append(name)
            await asyncio.sleep(slow)
            return Result(f"{name} done", error)
        return Tool(name, name, ANY, run, last)
    brain = ClaudeApi(BrainSettings(settings={"api_key": "none"}))
    brain.client = Client(*plans)
    talk = await brain.talk(["Rules"], [tool("query"), tool("chart", True), tool("bad", True, True)], model="", effort="low", before=before, live=live)
    seen, notes = [], []

    async def on_text(text):
        seen.append(text)

    async def on_note(text):
        notes.append(text)

    async def say(text, bounds=None):
        return await talk.say(text, on_text, bounds or Bounds(), on_note)
    return NS(talk=talk, say=say, seen=seen, notes=notes, ran=ran, client=brain.client)


def results(message):
    return {b["tool_use_id"]: b["content"] for b in message["content"] if b["type"] == "tool_result"}


async def test_the_answer_is_seen_while_it_is_written():
    text = 'Sales rose to ₹12.4 lakh.\n\n- "Pune" led 🎉'
    t = await start(reply("Let me look.", ("query", {})), reply(("answer", {"text": text, "next": ["Why?", "And Delhi?", "x"]})))
    turn = await t.say("How was it?")
    assert turn.text == text and turn.end == "done" and turn.asks == ["Why?", "And Delhi?"] and turn.spent.steps == 2
    assert "".join(t.seen) == text and len(t.seen) > 5
    assert t.notes == ["Let me look."]


async def test_the_next_question_brings_the_result_of_the_answer_along():
    t = await start(reply(("answer", {"text": "One."})), reply(("answer", {"text": "Two."})))
    await t.say("a")
    await t.say("b")
    last = t.client.sent[1][-1]
    assert last["role"] == "user" and "seen" in results(last)["c0"] and last["content"][-1]["text"] == "b"
    assert [m["role"] for m in t.client.sent[1]] == ["user", "assistant", "user"]


async def test_a_chart_goes_out_with_the_answer_in_one_round():
    t = await start(reply(("chart", {}), ("answer", {"text": "Here."})))
    turn = await t.say("a")
    assert turn.text == "Here." and t.ran == ["chart"] and len(t.client.sent) == 1


@pytest.mark.parametrize("other", ["query", "bad", "unknown"])
async def test_it_goes_on_when_something_beside_the_answer_needs_a_look(other):
    t = await start(reply(("answer", {"text": "First."}), (other, {})), reply(("answer", {"text": "More."})))
    turn = await t.say("a")
    assert turn.text == "First.\n\nMore." and "only what is new" in results(t.client.sent[1][-1])["c0"]


async def test_it_may_end_without_adding_anything():
    t = await start(reply(("answer", {"text": "First."}), ("query", {})), reply())
    assert (await t.say("a")).text == "First."
    assert t.talk.messages[-1]["content"], "Claude refuses a turn that is empty"


async def test_an_answer_without_text_is_asked_for_again():
    t = await start(reply(("answer", {"next": ["Why?"]})), reply(("answer", {"text": "Yes."})))
    assert (await t.say("a")).text == "Yes." and "no text" in results(t.client.sent[1][-1])["c0"]


async def test_plain_text_at_the_end_is_an_answer_too():
    t = await start(reply(("query", {})), reply("All good."))
    assert (await t.say("a")).text == "All good." and "".join(t.seen).strip() == "All good."


async def test_an_answer_that_is_cut_off_keeps_what_was_seen_and_the_talk_goes_on():
    t = await start(reply(("answer", {"text": "Half of"}), stop="max_tokens"), reply(("answer", {"text": "Two."})))
    turn = await t.say("a")
    assert turn.end == "cut" and turn.text == "Half of"
    assert (await t.say("b")).text == "Two." and "Not run" in results(t.client.sent[1][-1])["c0"]


async def test_stopping_leaves_the_talk_as_it_was():
    t = await start(reply(("answer", {"text": "One."})), reply(("query", {})), reply(("answer", {"text": "Three."})), slow=0.2)
    await t.say("a")
    size = len(t.talk.messages)
    task = asyncio.create_task(t.say("b"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(t.talk.messages) == size
    await t.say("c")
    last = t.client.sent[-1][-1]
    assert results(last)["c0"] and last["content"][-1]["text"] == "c"


async def test_earlier_turns_come_back_as_answers():
    t = await start(reply(("answer", {"text": "Now."})), before=[("q1", "a1"), ("q2", "")])
    await t.say("q3")
    sent = t.client.sent[0]
    assert [m["role"] for m in sent] == ["user", "assistant", "user", "assistant", "user"]
    assert sent[1]["content"][0]["input"] == {"text": "a1"} and results(sent[2]) and results(sent[4])


async def test_a_helper_writes_plain_text():
    t = await start(reply(("query", {})), reply("Found 3 in t1."), live=False)
    turn = await t.say("a")
    assert turn.text == "Found 3 in t1." and "answer" not in [o["name"] for o in t.talk.offered]


async def test_a_read_begins_while_the_next_one_is_still_being_written():
    t = await start(reply(("query", {}), ("chart", {}), ("query", {})), reply(("answer", {"text": "Done."})), slow=0.1)
    t.client.pause = 0.1
    task = asyncio.create_task(t.say("a"))
    await asyncio.sleep(0.05)
    assert t.ran == ["query"]
    await task
    assert sorted(t.ran) == ["chart", "query", "query"], "each ran once, and the chart waited for the whole reply"
    assert not t.talk.early


async def test_reads_that_began_stop_when_the_reply_is_cut_off():
    t = await start(reply(("query", {}), stop="max_tokens"), slow=5)
    assert (await t.say("a")).end == "cut" and not t.talk.early


async def test_too_many_rounds_end_with_a_reason():
    t = await start(*[reply(("query", {})) for _ in range(4)])
    turn = await t.say("a", Bounds(steps=3))
    assert turn.end == "steps" and turn.text == ""
    assert "last round" in t.client.sent[2][-1]["content"][-1]["text"]


async def test_a_lost_connection_is_tried_again(monkeypatch):
    lost = anthropic.APIConnectionError(request=httpx.Request("POST", "https://x.test"))
    pause = asyncio.sleep
    monkeypatch.setattr("querion.brain.claude_api.asyncio.sleep", lambda _: pause(0))
    t = await start(lost, reply(("answer", {"text": "Here."})))
    assert (await t.say("a")).text == "Here."
    t = await start(lost, lost, lost)
    with pytest.raises(BrainError, match="reached"):
        await t.say("a")
