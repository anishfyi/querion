"""Claude through its API, with Querion's own loop. This is what teams and servers use.

A model on the company's own servers takes the same road: vLLM, Ollama, llama.cpp and LM Studio all speak the Messages API.
They know less of it, so `own` leaves out what only Claude has, and asks for a shape through a tool."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import anthropic
import jiter
import jsonschema

from querion.brain.base import Bounds, Brain, BrainError, OnText, Result, Spent, Talk, Tool, Turn
from querion.config import BrainSettings

# Dollars for a million tokens: input, output, cache read, cache write (5 minutes).
PRICES = {
    "claude-opus-5-6": (4.0, 20.0, 0.20, 5.0), "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-sonnet-5-6": (2.0, 10.0, 0.10, 2.5), "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-fable-5-2": (8.0, 40.0, 0.20, 10.0), "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}
_FALLBACK = "server-side-fallback-2026-07-01"
_OWN_TOKENS = 8_000             # for one reply of an own model; it has to fit into the model's window together with the question
_MAX_TOKENS = 32_000
# After a tool result, Claude's plain text only arrives when the whole reply is finished. What it writes
# into a tool arrives word by word, so a person who is watching gets the answer through this one.
_ANSWER = {
    "name": "answer",
    "description": "Give the person your answer. They see it word by word while you write it, so the answer always goes through here and never "
                   "into plain text. Call it once, as the last thing you do.",
    "input_schema": {
        "type": "object", "required": ["text"], "additionalProperties": False,
        "properties": {
            "text": {"type": "string", "description": "The whole answer"},
            "next": {"type": "array", "items": {"type": "string"}, "description":
                     "Two or three short questions the person could tap next, written the way they would ask them. Leave it out on a call."},
        },
    },
}
_GIVE = "give"
_SEEN = "The person has seen this."
_SEEN_EARLY = "The person has already seen this. If the other results add to it or one of them failed, call answer again with only what is new."
_LAST_ROUND = "This was the last round of reads. Answer now with what you have, and say plainly what is still open."


class ClaudeApi(Brain):
    def __init__(self, settings: BrainSettings) -> None:
        super().__init__(settings)
        self.first_party = settings.provider == "anthropic"
        self.own = settings.provider == "own"
        options = {"max_retries": 4, **settings.settings}
        self.most = _MAX_TOKENS
        try:
            match settings.provider:
                case "anthropic":
                    self.client: Any = anthropic.AsyncAnthropic(**options)
                case "bedrock":
                    self.client = anthropic.AsyncAnthropicBedrock(**options)
                case "vertex":
                    self.client = anthropic.AsyncAnthropicVertex(**options)
                case "foundry":
                    self.client = anthropic.AsyncAnthropicFoundry(**options)
                case "own":
                    self.most = int(options.pop("max_tokens", 0) or _OWN_TOKENS)
                    self.client = _own_client(settings.model, options)
                case other:
                    raise BrainError(f"brain.provider is '{other}'. Use anthropic, bedrock, vertex, foundry or own.")
        except (anthropic.AnthropicError, TypeError, ValueError, ImportError) as exc:
            raise BrainError(f"The {'client for your model' if self.own else 'Claude client'} didn't start: {str(exc)[:200]}") from exc

    async def talk(
        self, system: list[str], tools: list[Tool], *, model: str, effort: str, before: list[tuple[str, str]] | None = None, live: bool = False,
    ) -> Talk:
        return ApiTalk(self, system, tools, model or self.settings.model, effort, before or [], live)

    async def think(self, system: str, prompt: str, schema: dict[str, Any], *, model: str = "", effort: str = "medium") -> dict[str, Any]:
        if self.own:
            return (await self._think_by_tool(system, prompt, schema, model))[0]
        request = {
            "model": model or self.settings.model, "max_tokens": _MAX_TOKENS, "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": _closed(schema)}},
            **self.extras(),
        }
        for _ in range(2):
            try:
                async with self.client.beta.messages.stream(**request) as stream:
                    message = await stream.get_final_message()
            except anthropic.APIError as exc:
                raise BrainError(self.explain(exc)) from exc
            if message.stop_reason == "refusal":
                raise BrainError("Claude declined this request.")
            try:
                found = json.loads("".join(b.text for b in message.content if b.type == "text"))
                jsonschema.validate(found, schema)
                return found
            except (ValueError, jsonschema.ValidationError):
                continue
        raise BrainError("Claude's answer didn't have the expected shape, twice.")

    async def _think_by_tool(self, system: str, prompt: str, schema: dict[str, Any], model: str) -> tuple[dict[str, Any], bool]:
        """The shape as the arguments of a tool, since not every server can hold a model to a schema. A model that writes the
        same JSON as text is understood too. Also says whether it used the tool."""
        request: dict[str, Any] = {
            "model": model or self.settings.model, "max_tokens": self.most, "system": system,
            "messages": [{"role": "user", "content": f"{prompt}\n\nGive your answer by calling the tool `{_GIVE}` once."}],
            "tools": [{"name": _GIVE, "description": "Your answer, in the shape that is needed.", "input_schema": _closed(schema)}],
        }
        for _ in range(3):
            try:
                async with self.client.beta.messages.stream(**request) as stream:
                    message = await stream.get_final_message()
            except (anthropic.APIError, ValueError) as exc:
                raise BrainError(self.explain(exc)) from exc
            given = [b.input for b in message.content if b.type == "tool_use" and b.name == _GIVE]
            for found in (*given, _json_in("".join(b.text for b in message.content if b.type == "text"))):
                try:
                    jsonschema.validate(found, schema)
                    return found, bool(given)
                except jsonschema.ValidationError:
                    continue
        raise BrainError("Your model's answer didn't have the expected shape, three times. Querion needs a model that is good at calling tools.")

    async def check(self) -> str:
        if not self.own:
            return await super().check()
        shape = {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}
        _, by_tool = await self._think_by_tool("Answer in the given shape.", "Say ready.", shape, "")
        if not by_tool:
            raise BrainError(f"{self.settings.model} answers, but it doesn't call tools, and Querion reads your data through them. "
                             "With vLLM, start it with --enable-auto-tool-choice and the --tool-call-parser of your model.")
        return f"{self.settings.model} answers and calls tools"

    def explain(self, exc: Exception) -> str:
        return explain_own(exc, self.settings.model) if self.own else explain(exc)

    def extras(self) -> dict[str, Any]:
        """A declined request moves to another Claude model by itself. Cloud providers don't offer that."""
        return {"betas": [_FALLBACK], "fallbacks": "default"} if self.first_party else {}

    async def close(self) -> None:
        await self.client.close()


class ApiTalk(Talk):
    def __init__(
        self, brain: ClaudeApi, system: list[str], tools: list[Tool], model: str, effort: str, before: list[tuple[str, str]], live: bool,
    ) -> None:
        self.brain, self.model, self.effort, self.live = brain, model, effort, live
        self.tools = {t.name: t for t in tools}
        self.system = [{"type": "text", "text": part} for part in system if part]
        for part in [] if brain.own else self.system[-2:]:
            part["cache_control"] = {"type": "ephemeral"}
        early = {"eager_input_streaming": True} if brain.first_party else {}
        self.offered = [{"name": t.name, "description": t.about, "input_schema": t.parameters, **early} for t in tools]
        if live:
            self.offered.append({**_ANSWER, **early})
        self.messages: list[dict[str, Any]] = []
        self.owed: list[dict[str, Any]] = []        # results of the last calls, which go out with the next message
        self.early: dict[str, asyncio.Task[Result]] = {}            # reads that began while the reply was still being written
        for n, (question, answer) in enumerate(before):
            answer = answer or "(No answer was given.)"
            self._add(question)
            if live:
                self.messages.append({"role": "assistant", "content": [
                    {"type": "tool_use", "id": f"toolu_before{n}", "name": "answer", "input": {"text": answer}}]})
                self.owed = [_result(f"toolu_before{n}", Result(_SEEN))]
            else:
                self.messages.append({"role": "assistant", "content": answer})

    def _add(self, text: str) -> None:
        self.messages.append({"role": "user", "content": [*self.owed, {"type": "text", "text": text}] if self.owed else text})
        self.owed = []

    async def say(self, text: str, on_text: OnText, bounds: Bounds, on_note: OnText | None = None) -> Turn:
        mark, owed = len(self.messages), self.owed
        self._add(text)
        try:
            return await self._work(on_text, bounds, on_note)
        except BaseException:                       # a stopped or failed question leaves nothing half done behind
            self._drop_early()
            del self.messages[mark:]
            self.owed = owed
            raise

    async def _work(self, on_text: OnText, bounds: Bounds, on_note: OnText | None) -> Turn:
        spent, said, asks = Spent(), "", []
        while True:
            message, text, answered = await self._round(on_text)
            this = cost(self.model, message.usage, free=self.brain.own)
            spent.add(this)
            spent.steps += 1
            size = this.read + this.written
            calls = [b for b in message.content if b.type == "tool_use"]
            left = message.content or [{"type": "text", "text": answered or text.strip() or "(Nothing more to add.)"}]     # it can't be empty
            self.messages.append({"role": "assistant", "content": left})
            if message.stop_reason == "refusal":
                raise BrainError("Claude declined to answer this. Ask it in another way.")
            if message.stop_reason == "pause_turn":
                continue
            if answered:
                said = f"{said}\n\n{answered}".strip()
            stopped = "tool_use" if self.brain.own and calls and message.stop_reason in (None, "end_turn", "stop_sequence") else message.stop_reason
            if stopped != "tool_use":           # some servers call it the end of the turn when the model has asked for a tool
                self._drop_early()
                if text.strip() and not said:
                    said = text.strip()
                    if self.live:
                        await on_text(text)
                self._not_run(calls, "the call was cut off")        # answer it, never run it
                end = "done" if message.stop_reason in ("end_turn", "stop_sequence") else "cut"
                return Turn(said, end, spent, size, asks)
            given = [c for c in calls if self.live and c.name == "answer"]
            others = [c for c in calls if c not in given]
            for call in given:
                asks = _asks(call.input)
            if text.strip() and on_note and not said:
                await on_note(" ".join(text.split()))
            over = spent.steps > bounds.steps or spent.dollars > bounds.dollars * 1.5
            if over and not answered:
                self._drop_early()
                self._not_run(calls, "the limit for one question is reached")
                return Turn(said, "steps" if spent.steps > bounds.steps else "dollars", spent, size)
            results = await asyncio.gather(*(self._run(c) for c in others))
            content: list[dict[str, Any]] = [_result(c.id, r) for c, r in zip(others, results)]
            finished = answered and (over or all(not r.error and self.tools[c.name].last for c, r in zip(others, results)))
            seen = Result(_SEEN if finished else _SEEN_EARLY) if answered else Result("The answer had no text. Call it again with one.", True)
            content += [_result(c.id, seen) for c in given]
            if finished:
                self.owed = content
                return Turn(said, "done", spent, size, asks)
            if spent.steps >= bounds.steps - 1 or spent.dollars >= bounds.dollars:
                content.append({"type": "text", "text": _LAST_ROUND})
            self.messages.append({"role": "user", "content": content})

    def _not_run(self, calls: list[Any], why: str) -> None:
        self.owed = [_result(c.id, Result(f"Not run: {why}.", True)) for c in calls]

    def _drop_early(self) -> None:
        for task in self.early.values():
            task.cancel()
        self.early.clear()

    async def _run(self, call: Any) -> Result:
        begun = self.early.pop(call.id, None)
        if begun:
            return await begun
        tool = self.tools.get(call.name)
        if tool is None:
            return Result(f"There is no tool called {call.name}.", error=True)
        return await tool.call(call.input)

    async def _round(self, on_text: OnText) -> tuple[Any, str, str]:
        """One request: the reply, its plain text, and what it wrote into the answer tool, passed on as it arrives.
        A broken stream is tried again only if the person has seen nothing yet."""
        for attempt in range(3):
            text = answered = raw = ""
            answering = False
            self._drop_early()
            try:
                async with self.brain.client.beta.messages.stream(
                    model=self.model, max_tokens=self.brain.most, system=self.system, tools=self.offered, messages=self.messages,
                    **({} if self.brain.own else {"output_config": {"effort": self.effort}}),
                    **({"cache_control": {"type": "ephemeral"}} if self.brain.first_party else {}),
                    **self.brain.extras(),
                ) as stream:
                    async for event in stream:
                        if event.type == "content_block_stop":
                            block = event.content_block
                            tool = self.tools.get(block.name) if block.type == "tool_use" else None
                            if tool and not tool.last:          # a read: the answer needn't wait for the other calls to be written
                                self.early[block.id] = asyncio.create_task(tool.call(block.input))
                        elif event.type == "text":
                            text += event.text
                            if not self.live:
                                await on_text(event.text)
                        elif event.type == "content_block_start":
                            block = event.content_block
                            answering, raw = self.live and block.type == "tool_use" and block.name == "answer" and not answered, ""
                        elif event.type == "input_json" and answering:
                            raw += event.partial_json
                            whole = _text_so_far(raw)
                            if len(whole) > len(answered):
                                new, answered = whole[len(answered):], whole
                                await on_text(new)
                    return await stream.get_final_message(), text, answered.strip()
            except anthropic.APIStatusError as exc:
                raise BrainError(self.brain.explain(exc)) from exc         # the client has already tried again where that helps
            except (anthropic.APIConnectionError, ValueError) as exc:
                if answered or (text and not self.live) or attempt == 2:
                    raise BrainError(self.brain.explain(exc)) from exc
                await asyncio.sleep(0.5 * 2**attempt)
        raise AssertionError("not reached")


def _text_so_far(raw: str) -> str:
    """The text in a JSON object that is still being written."""
    try:
        found = jiter.from_json(raw.encode(), partial_mode="trailing-strings")
    except ValueError:
        return ""
    text = found.get("text") if isinstance(found, dict) else None
    return text if isinstance(text, str) else ""


def _asks(arguments: Any) -> list[str]:
    asks = arguments.get("next") if isinstance(arguments, dict) else None
    return [a.strip() for a in asks if isinstance(a, str) and 2 < len(a.strip()) < 120][:3] if isinstance(asks, list) else []


def _result(call: str, result: Result) -> dict[str, Any]:
    return {"type": "tool_result", "tool_use_id": call, "content": result.text or "(empty)", **({"is_error": True} if result.error else {})}


def cost(model: str, usage: Any, *, free: bool = False) -> Spent:
    """`free` is a model of your own: it costs electricity, and nobody sends a bill for the tokens."""
    new, out = usage.input_tokens or 0, usage.output_tokens or 0
    read, write = getattr(usage, "cache_read_input_tokens", 0) or 0, getattr(usage, "cache_creation_input_tokens", 0) or 0
    price = (0.0, 0.0, 0.0, 0.0) if free else PRICES.get(model) or PRICES["claude-opus-5-6"]
    dollars = (new * price[0] + out * price[1] + read * price[2] + write * price[3]) / 1e6
    return Spent(dollars, 0, new + read + write, read, out)


REFUSED = "Claude didn't accept the key. Type it again with: querion setup --keys ANTHROPIC_API_KEY"


def explain(exc: Exception) -> str:
    if isinstance(exc, anthropic.AuthenticationError):
        return REFUSED
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "This Claude account may not use this model. Choose another one under brain.model."
    if isinstance(exc, anthropic.RateLimitError):
        return "The Claude account has reached its limit for now. Try again in a minute."
    if isinstance(exc, anthropic.APIStatusError):
        text = str(getattr(exc, "message", ""))[:200]
        if "credit balance" in text.lower():
            return "The Claude account has no credit left. Add some under Billing in the Claude Console."
        if exc.status_code >= 500 or exc.status_code == 529:
            return "Claude is busy or down at the moment. Try again shortly."
        return f"Claude refused the request ({exc.status_code}): {text}"
    if isinstance(exc, anthropic.APIConnectionError):
        return "Claude can't be reached. Check the internet connection."
    return "Claude's reply broke off. Try again."


def explain_own(exc: Exception, model: str) -> str:
    """The same for a server of the company's own. Nothing here is Claude's doing, so nothing here says so."""
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return "Your model server didn't accept the key. It stands under brain.settings.api_key."
    if isinstance(exc, anthropic.NotFoundError):
        return f"Your model server has no model called {model}, or it is too old to speak the Messages API (/v1/messages)."
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code >= 500 or exc.status_code == 429:
            return "Your model server is busy or has a problem. Look at its log."
        return f"Your model server refused the request ({exc.status_code}): {str(getattr(exc, 'message', ''))[:200]}"
    if isinstance(exc, anthropic.APIConnectionError):
        return "Your model server can't be reached. Check brain.settings.base_url, and that the server runs."
    return "Your model's reply broke off. Try again."


def _own_client(model: str, options: dict[str, Any]) -> Any:
    """Only ever the address in the settings: no redirect leads the data elsewhere, and no Claude key of this computer goes there."""
    address = str(options.pop("base_url", "") or "").strip().rstrip("/").removesuffix("/v1")
    if not address.startswith(("http://", "https://")):
        raise BrainError("Your own model needs its address under brain.settings.base_url, for example http://10.0.0.5:8000")
    if not model or model.startswith("claude-"):
        raise BrainError("Write the name under which your server offers the model into brain.model.")
    key = str(options.pop("api_key", "") or "none")
    options.setdefault("http_client", anthropic.DefaultAsyncHttpxClient(follow_redirects=False))
    return anthropic.AsyncAnthropic(base_url=address, api_key=key, **options)


def _json_in(text: str) -> Any:
    """The JSON object in a text, also between code fences or after some thinking aloud."""
    start, end = text.find("{"), text.rfind("}")
    try:
        return json.loads(text[start:end + 1]) if 0 <= start < end else None
    except ValueError:
        return None


def _closed(schema: dict[str, Any]) -> dict[str, Any]:
    """The API wants additionalProperties: false on every object."""
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if isinstance(value, dict):
            out[key] = _closed(value)
        elif isinstance(value, list):
            out[key] = [_closed(v) if isinstance(v, dict) else v for v in value]
        else:
            out[key] = value
    if out.get("type") == "object":
        out.setdefault("additionalProperties", False)
    return out
