"""A model on the company's own servers. The stand-in is a real server on this computer that speaks the Messages API the way
vLLM, Ollama and llama.cpp document it: a smaller part of it, with their small differences."""
import json
import os
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace as NS

import pytest

from querion.brain.base import Bounds, BrainError, Result, Tool
from querion.brain.claude_api import ClaudeApi
from querion.config import BrainSettings, Config
from querion.demo import create
from querion.setup.thinking import try_brain

SHAPE = {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}


@pytest.fixture
def server():
    """Give it replies: text, (tool, arguments), or a number for an HTTP error. `stop` is what it says at the end of each."""
    made = []

    def start(*plans, stop=None, usual=None, to=""):
        seen, left = [], list(plans)

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                seen.append(NS(path=self.path, headers={k.lower(): v for k, v in self.headers.items()}, body=body))
                plan = left.pop(0) if left else usual
                if to or isinstance(plan, int):
                    self.send_response(307 if to else plan)
                    if to:
                        self.send_header("location", to + self.path)
                    said = json.dumps({"type": "error", "error": {"type": "x", "message": "window too small"}}).encode()
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(said)))
                    self.end_headers()
                    self.wfile.write(said)
                    return
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                blocks = plan if isinstance(plan, list) else [plan]
                used = any(isinstance(b, tuple) for b in blocks)

                def tell(kind, **more):
                    self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **more})}\n\n".encode())
                tell("message_start", message={"id": "m", "type": "message", "role": "assistant", "model": body["model"], "content": [],
                                               "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 900, "output_tokens": 0}})
                for i, block in enumerate(blocks):
                    if isinstance(block, tuple):
                        tell("content_block_start", index=i, content_block={"type": "tool_use", "id": f"call_{len(seen)}_{i}", "name": block[0], "input": {}})
                        tell("content_block_delta", index=i, delta={"type": "input_json_delta", "partial_json": json.dumps(block[1])})
                    else:
                        tell("content_block_start", index=i, content_block={"type": "text", "text": ""})
                        tell("content_block_delta", index=i, delta={"type": "text_delta", "text": block})
                    tell("content_block_stop", index=i)
                tell("message_delta", delta={"stop_reason": stop or ("tool_use" if used else "end_turn"), "stop_sequence": None}, usage={"output_tokens": 40})
                tell("message_stop")

        http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        made.append(http)
        return NS(url=f"http://127.0.0.1:{http.server_port}", seen=seen)
    yield start
    for http in made:
        http.shutdown()
        http.server_close()


def own(url, **more):
    return BrainSettings(provider="own", model="house-model", settings={"base_url": url, **more})


async def talk(brain, *, live=True):
    async def run(_):
        return Result("t1: 7 rows")
    opened = await brain.talk(["Rules", "Tables"], [Tool("query", "Read", {"type": "object"}, run)], model="", effort="low", live=live)
    seen = []

    async def on_text(text):
        seen.append(text)
    return await opened.say("How was last week?", on_text, Bounds()), "".join(seen)


@pytest.mark.parametrize("stop", [None, "end_turn"])
async def test_a_question_goes_round_with_an_own_model(server, stop):
    """Also when the server calls it the end of the turn although the model asked for a tool."""
    there = server([("query", {"sql": "select 1"})], [("answer", {"text": "It was 7."})], stop=stop)
    turn, seen = await talk(ClaudeApi(own(there.url + "/v1/")))
    assert turn.text == seen == "It was 7." and turn.end == "done"
    assert turn.spent.dollars == 0 and turn.spent.written == 80
    back = there.seen[1].body["messages"][-1]["content"][0]
    assert back["type"] == "tool_result" and back["content"] == "t1: 7 rows" and back["tool_use_id"] == "call_1_0"


async def test_a_model_that_writes_its_answer_as_plain_text_is_understood(server):
    turn, seen = await talk(ClaudeApi(own(server([("query", {})], "It was 7.").url)))
    assert turn.text == seen == "It was 7."


async def test_only_the_common_part_of_the_api_is_used(server, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.setenv(name, "sk-ant-secret-of-this-computer")
    there = server([("answer", {"text": "Seven."})], usual=[("give", {"word": "ready"})])
    brain = ClaudeApi(own(there.url, max_tokens=5000))
    await talk(brain)
    assert await brain.think("Rules", "Say ready.", SHAPE) == {"word": "ready"}
    for one in there.seen:
        assert one.path.split("?")[0] == "/v1/messages" and set(one.body) <= {"model", "max_tokens", "system", "messages", "tools", "stream"}
        assert one.body["model"] == "house-model" and one.body["max_tokens"] == 5000
        assert "cache_control" not in json.dumps(one.body) and "eager" not in json.dumps(one.body)
        assert "anthropic-beta" not in one.headers and "sk-ant" not in str(one.headers)


async def test_its_own_key_is_sent(server):
    there = server([("answer", {"text": "Seven."})])
    await talk(ClaudeApi(own(there.url, api_key="house-key")))
    assert there.seen[0].headers["authorization"] == "Bearer house-key"


@pytest.mark.parametrize("plan", [[("give", {"word": "yes"})], 'Sure:\n```json\n{"word": "yes"}\n```'])
async def test_a_shape_comes_back_from_a_tool_or_from_text(server, plan):
    there = server("No idea.", [("give", {"wrong": 1})], plan)
    assert await ClaudeApi(own(there.url)).think("Rules", "Say yes.", SHAPE) == {"word": "yes"}
    with pytest.raises(BrainError, match="good at calling tools"):
        await ClaudeApi(own(server(usual="No idea.").url)).think("Rules", "Say yes.", SHAPE)


async def test_what_setup_says_about_a_server(server):
    fine = await try_brain(own(server(usual=[("give", {"word": "ready"})]).url))
    assert fine.works and "house-model" in fine.words and "nothing goes to Claude" in fine.words
    mute = await try_brain(own(server(usual='{"word": "ready"}').url))
    assert not mute.works and "--enable-auto-tool-choice" in mute.words
    for plan, said in ((404, "no model called house-model"), (401, "didn't accept the key"), (400, "window too small"), (500, "busy or has a problem")):
        found = await try_brain(own(server(usual=plan).url))
        assert not found.works and said in found.words and "Claude" not in found.words
    gone = await try_brain(own("http://127.0.0.1:9"))
    assert not gone.works and "can't be reached" in gone.words


async def test_a_redirect_never_takes_the_data_elsewhere(server):
    other = server(usual=[("give", {"word": "ready"})])
    assert not (await try_brain(own(server(to=other.url).url))).works and not other.seen


def test_settings_that_would_not_work_are_said_at_once():
    with pytest.raises(BrainError, match="base_url"):
        ClaudeApi(BrainSettings(provider="own", model="house-model"))
    with pytest.raises(BrainError, match="brain.model"):
        ClaudeApi(BrainSettings(provider="own", settings={"base_url": "http://127.0.0.1:1"}))
    assert own("http://x").fast_model == "house-model"
    assert BrainSettings(provider="own", model="a", fast_model="b").fast_model == "b" and BrainSettings().fast_model.startswith("claude-")


def test_a_whole_question_leaves_nothing_but_this_computer(server, tmp_path):
    """The real program, a real database and an own model: every connection that Python opens is written down, and all stay here."""
    there = server([("query", {"source": "shop", "sql": "SELECT count(*) AS stores FROM stores", "title": "Stores"})], [("answer", {"text": "You have 8 stores."})],
                   usual=[("answer", {"text": "You have 8 stores."})])
    place = create(tmp_path / "company")
    folder = place if place.is_dir() else place.parent
    settings = folder / "querion.yaml"
    settings.write_text(settings.read_text() + f"\nbrain:\n  provider: own\n  model: house-model\n  settings:\n    base_url: {there.url}\n")
    assert Config.load(settings).brain.fast_model == "house-model"
    log = tmp_path / "went.txt"
    run = textwrap.dedent(f"""
        import sys
        went = open({str(log)!r}, "a", buffering=1)
        def hook(event, args):
            if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
                went.write(f"{{event}} {{args[1] if event != 'socket.getaddrinfo' else args[0]!r}}\\n")
        sys.addaudithook(hook)
        from querion.cli import main
        sys.exit(main(["--config", {str(settings)!r}, "ask", "How many stores do we have?"]))
    """)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")} | {"HOME": str(tmp_path), "QUERION_HOME": str(tmp_path / "home")}
    done = subprocess.run([sys.executable, "-c", run], capture_output=True, text=True, timeout=100, env=env, cwd=tmp_path, check=False)
    assert done.returncode == 0 and "8 stores" in done.stdout, done.stdout + done.stderr
    lines = log.read_text().splitlines()
    assert len(there.seen) >= 2 and lines and all("127.0.0.1" in line for line in lines), lines
