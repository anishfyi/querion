"""Slack against a local Slack that follows its documentation."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from querion.channels import slack
from querion.channels.gateway import Gateway
from querion.channels.kit import ChannelError
from querion.testing import FakeQuerion, sample_answer
from querion.types import Answer, Event, File, Question, Table
from tests.channels.fake_slack import FakeSlack
from tests.channels.helpers import MemoryStore, running, settings, until


@pytest.fixture
async def fake():
    async with FakeSlack() as fake:
        yield fake


@pytest.fixture
def gateway(fake: FakeSlack, tmp_path: Path, store: MemoryStore) -> Gateway:
    slack.SlackReply.pause = 0.02
    return Gateway(FakeQuerion(delay=0.005), settings(tmp_path, {"slack": fake.settings()}), store)


def done(fake: FakeSlack, ts: str) -> Any:
    found = fake.thread(ts)
    return found if found and not any(m["streaming"] for m in found) and fake.statuses[-1:] == ["active"] else None


async def test_a_streamed_answer(fake: FakeSlack, gateway: Gateway) -> None:
    async with running(gateway):
        ts = await fake.say("How was <@UPRIYA|priya>'s week &amp; mine?")
        message, = await until(lambda: done(fake, ts))
        await until(lambda: fake.uploads and "title" in fake.uploads["F1"])
    assert gateway.app.asked[0].text == "How was @priya's week & mine?"
    assert gateway.app.asked[0].person.name == "Priya"
    assert message["text"].rstrip() == sample_answer().text
    task, = message["tasks"].values()
    assert (task["title"], task["status"], task["output"]) == ("Reading orders by week", "complete", "8 rows from shop")
    table, actions, context = message["blocks"]
    assert table["type"] == "data_table" and len(table["rows"]) == 9
    assert table["rows"][1][1] == {"type": "raw_number", "value": 138370.0, "text": "138,370"}
    labels = [b["text"]["text"] for b in actions["elements"]]
    assert labels == ["Why was 9 November low?", "Split it by product", "Make this a slide", "Show the SQL"]
    assert context["elements"][0]["text"] == "1 query on shop"
    assert fake.uploads["F1"]["title"] == "Delivered revenue by week" and fake.uploads["F1"]["thread"] == ts and fake.uploads["F1"]["alt"]
    assert fake.statuses[0] == "processing" and fake.named("agents.sessions.setStatus")[0]["title"].startswith("How was")
    assert len(fake.named("chat.startStream")) == 1 and len(fake.acks) == 1


async def test_a_mention_in_a_channel_and_a_button(fake: FakeSlack, gateway: Gateway) -> None:
    async with running(gateway):
        ts = await fake.say("<@UBOT> revenue?", channel="C1", thread="1700000000.000001")
        await until(lambda: done(fake, "1700000000.000001"))
        assert ts and gateway.app.asked[0].text == "revenue?" and gateway.app.asked[0].thread == "slack:C1:1700000000.000001"
        assert fake.named("chat.startStream")[0]["recipient_user_id"] == "UPRIYA"
        assert fake.named("chat.startStream")[0]["recipient_team_id"] == "T1"
        first = next(iter(fake.messages))
        await fake.press(first, "Split it by product")
        await until(lambda: len(gateway.app.asked) == 2 and len(fake.messages) == 2 and done(fake, "1700000000.000001"))
    assert gateway.app.asked[1].text == "Split it by product"
    assert list(fake.messages.values())[1]["text"].startswith("> Split it by product\n\nDelivered")


async def test_messages_that_are_not_for_querion(fake: FakeSlack, gateway: Gateway) -> None:
    async with running(gateway):
        await fake.say("hi", channel="D1", bot_id="B2")
        await fake.say("hi", subtype="message_changed")
        await fake.deliver("events_api", {"type": "event_callback", "event": {
            "type": "message", "channel_type": "channel", "user": "UPRIYA", "channel": "C1", "text": "hi", "ts": "1.1"}})
        same = await fake.say("once?")
        await fake.say("once?", ts=same)
        await until(lambda: done(fake, same))
        await until(lambda: len(fake.acks) == 5)
    assert [q.text for q in gateway.app.asked] == ["once?"]


async def test_a_guest_gets_a_code_even_when_everyone_may_ask(fake: FakeSlack, tmp_path: Path, store: MemoryStore) -> None:
    gateway = Gateway(FakeQuerion(), settings(tmp_path, {"slack": {**fake.settings(), "everyone": "analyst"}}), store)
    fake.users["UNEW"] = {"team_id": "T1", "profile": {"real_name": "New"}}
    async with running(gateway):
        ts = await fake.say("hello", user="UGUEST", channel="D9")
        note, = await until(lambda: fake.thread(ts))
        assert re.search(r"Your code is \*\*[A-Z0-9]{8}\*\*", note["text"])
        owner = await until(lambda: [m for m in fake.messages.values() if m["channel"] == "DUANISH"])
        assert [b["text"]["text"] for b in owner[0]["blocks"][0]["elements"]] == ["Approve as analyst", "Approve as sales", "Refuse"]
        await fake.say("hello", user="UNEW", channel="D8")
        await until(lambda: gateway.app.asked)
    assert gateway.app.asked[0].person.role == "analyst"


async def test_a_file_comes_along(fake: FakeSlack, gateway: Gateway) -> None:
    fake.downloads["orders.csv"] = (b"a,b\n1,2\n", "text/csv")
    url = str(fake.server.make_url("/files/orders.csv"))
    async with running(gateway):
        await fake.say("what is this?", subtype="file_share", files=[
            {"id": "F9", "name": "orders.csv", "mimetype": "text/csv", "size": 8, "url_private_download": url}])
        question = await until(lambda: gateway.app.asked and gateway.app.asked[0])
        assert question.files[0].path.read_bytes() == b"a,b\n1,2\n" and question.files[0].media_type == "text/csv"
        ts = await fake.say("and this?", subtype="file_share", files=[
            {"id": "F8", "name": "x.csv", "url_private_download": "https://evil.test/x.csv"}])
        note = await until(lambda: fake.thread(ts))
        assert "isn't kept in Slack" in note[0]["text"] and len(gateway.app.asked) == 1


async def test_a_very_long_answer_uses_several_messages(fake: FakeSlack, gateway: Gateway) -> None:
    text = "\n\n".join([f"Paragraph {i} " + "word " * 60 for i in range(60)] + ["```sql\n" + "SELECT 1\n" * 1500 + "```", "The end."])
    gateway.app.answer = Answer(text, next=["More?"])
    gateway.app.delay = 0
    async with running(gateway):
        ts = await fake.say("all of it")
        messages = await until(lambda: (m := done(fake, ts)) and m[-1]["blocks"] and m, 60)              # the blocks come with the last part
    assert len(messages) >= 3 and all(len(m["text"]) <= 12_000 and m["text"].count("```") % 2 == 0 for m in messages)
    joined = "".join(m["text"] for m in messages)
    assert all(f"Paragraph {i} " in joined for i in range(60)) and joined.count("SELECT 1") == 1500 and joined.rstrip().endswith("The end.")
    assert messages[-1]["blocks"] and not messages[0]["blocks"]
    assert fake.statuses[0] == "processing" and fake.statuses[-1] == "active"


async def test_a_correction_replaces_the_streamed_text(fake: FakeSlack, gateway: Gateway) -> None:
    async def ask(question: Question, on_event: Any = None) -> Answer:
        await on_event(Event("status", "Reading shop.orders"))
        await on_event(Event("text", "Revenue was 900 last week, which is "))
        await asyncio.sleep(0.1)
        await on_event(Event("correction", "Revenue was 912 last week."))
        await asyncio.sleep(0.05)
        return Answer("Revenue was 912 last week.", next=["Why?"], notes=["The week has six days so far."])

    gateway.app.ask = ask
    async with running(gateway):
        ts = await fake.say("revenue?")
        message, = await until(lambda: done(fake, ts) if fake.named("chat.update") else None)
    assert message["text"] == "Revenue was 912 last week.\n\n- The week has six days so far." and message["blocks"][0]["type"] == "actions"


async def test_slacks_stop_button(fake: FakeSlack, gateway: Gateway) -> None:
    gateway.app.delay = 0.15
    async with running(gateway):
        ts = await fake.say("a long one")
        message = await until(lambda: next((m for m in fake.thread(ts) if m["text"]), None))
        message["streaming"] = False                                  # Slack stops the message itself
        await fake.deliver("events_api", {"type": "event_callback", "team_id": "T1", "event": {
            "type": "agent_session_stopped", "channel": "D1", "thread_ts": ts, "user": "UPRIYA", "event_ts": "9.9",
            "streaming_message_ts": []}})
        await until(lambda: message["text"].endswith("Stopped."))
        assert gateway.app.stopped == [f"slack:D1:{ts}"] and message["text"].startswith("Delivered")
        await until(lambda: fake.statuses[-1] == "active")


async def test_stop_in_words(fake: FakeSlack, gateway: Gateway) -> None:
    gateway.app.delay = 0.15
    async with running(gateway):
        ts = await fake.say("a long one")
        await until(lambda: any(m["text"] for m in fake.thread(ts)))
        await fake.say("stop", thread=ts)
        message, = await until(lambda: done(fake, ts))
    assert message["text"].endswith("\n\nStopped.") and [t["status"] for t in message["tasks"].values()][-1] in ("error", "complete")


async def test_rate_limits_do_not_lose_words(fake: FakeSlack, gateway: Gateway) -> None:
    fake.limits = {"chat.startStream": [1], "chat.stopStream": [1]}
    async with running(gateway):
        ts = await fake.say("revenue?")
        message, = await until(lambda: done(fake, ts), 8)
    assert message["text"].rstrip() == sample_answer().text and message["blocks"]


async def test_a_workspace_without_the_table_block(fake: FakeSlack, gateway: Gateway) -> None:
    fake.refuse["data_table"] = "invalid_blocks"
    async with running(gateway):
        ts = await fake.say("revenue?")
        message, = await until(lambda: done(fake, ts))
    assert message["blocks"][0]["type"] == "section" and "138,370" in message["blocks"][0]["text"]["text"]


async def test_a_lost_socket_comes_back(fake: FakeSlack, gateway: Gateway) -> None:
    async with running(gateway):
        await fake.drop()
        await until(lambda: len(fake.sockets) == 2, 15)
        ts = await fake.say("still there?")
        await until(lambda: done(fake, ts))
        await fake.sockets[-1].send_json({"type": "disconnect", "reason": "refresh_requested"})
        await until(lambda: len(fake.sockets) == 3, 15)
        ts = await fake.say("and now?")
        await until(lambda: done(fake, ts))


async def test_wrong_tokens_say_what_to_do(fake: FakeSlack, tmp_path: Path, store: MemoryStore) -> None:
    with pytest.raises(ChannelError, match="Slack needs app_token"):
        slack.Slack(None, {"bot_token": "xoxb-1"})
    gateway = Gateway(FakeQuerion(), settings(tmp_path, {"slack": {**fake.settings(), "bot_token": "xoxb-wrong-token"}}), store)
    with pytest.raises(ChannelError, match=r"refused the bot token \(invalid_auth\)"):
        await gateway.channels["slack"].run()
    gateway = Gateway(FakeQuerion(), settings(tmp_path, {"slack": {**fake.settings(), "app_token": "xapp-wrong-token"}}), store)
    with pytest.raises(ChannelError, match="refused the app token"):
        await gateway.channels["slack"].run()


async def test_a_scheduled_report_goes_to_a_person_or_channel(fake: FakeSlack, gateway: Gateway, tmp_path: Path) -> None:
    path = tmp_path / "week.xlsx"
    path.write_bytes(b"sheet")
    answer = sample_answer()
    answer.files = [File("week.xlsx", path)]
    await gateway.send("slack", "UPRIYA", answer)
    await gateway.send("slack", "C1", answer)
    assert [m["channel"] for m in fake.messages.values()] == ["DUPRIYA", "C1"]
    assert [u["name"] for u in fake.uploads.values()] == ["chart-1.png", "week.xlsx"] * 2 and fake.uploads["F2"]["data"] == b"sheet"


def test_a_big_table_stays_within_slacks_limits() -> None:
    table = Table([f"c{i}" for i in range(20)], [["some words here", 1.5] * 10 for _ in range(500)])
    block = slack.data_table(table)
    assert sum(len(c["text"]) for r in block["rows"] for c in r) <= 10_000 and "more rows" in block["caption"]
    odd = slack.data_table(Table(["a", "b"], [["", None], [float("nan"), True], [1]]))
    assert [[c["text"] for c in r] for r in odd["rows"]] == [["A", "B"], ["-", "-"], ["-", "yes"], ["1", "-"]]


def test_the_manifest_is_whole() -> None:
    manifest = yaml.safe_load(slack.MANIFEST.read_text())
    assert manifest["settings"]["socket_mode_enabled"]
    assert "agent_session_stopped" in manifest["settings"]["event_subscriptions"]["bot_events"]
    view = manifest["features"]["agent_view"]
    assert len(view["agent_description"]) <= 300 and len(view["suggested_prompts"]) <= 4
    assert len(manifest["display_information"]["description"]) <= 140


async def test_no_token_in_errors_or_logs(fake: FakeSlack, gateway: Gateway, caplog: pytest.LogCaptureFixture) -> None:
    fake.refuse["chat.startStream"] = fake.refuse["chat.postMessage"] = "channel_not_found"
    async with running(gateway):
        await fake.say("revenue?")
        await until(lambda: "could not be delivered" in caplog.text)
    assert "xoxb" not in caplog.text and "xapp" not in caplog.text and "ticket=abc" not in caplog.text
