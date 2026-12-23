"""Discord with the real library against a local API and gateway."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from querion.channels.discord import Discord, DiscordReply, batches
from querion.channels.gateway import Gateway
from querion.channels.kit import ChannelError
from querion.testing import FakeQuerion, sample_answer
from querion.types import Answer, File
from tests.channels.fake_discord import BOT_ROLE, DM, ME, SALES, THREAD, TOKEN, FakeDiscord
from tests.channels.helpers import MemoryStore, running, settings, until


@pytest.fixture
async def fake():
    async with FakeDiscord() as fake:
        yield fake


@pytest.fixture
def gateway(fake: FakeDiscord, tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> Gateway:
    monkeypatch.setattr(DiscordReply, "pause", 0.02)
    config = settings(tmp_path, {"discord": {"bot_token": TOKEN, "groups": {str(SALES): "sales", "*": "analyst"}}})
    gateway = Gateway(FakeQuerion(delay=0.02), config, store)
    gateway.channels["discord"].file_hosts = {"127.0.0.1"}
    gateway.channels["discord"].options = {"guild_ready_timeout": 0.05}
    return gateway


async def test_a_direct_message_fills_one_message(fake: FakeDiscord, gateway: Gateway) -> None:
    async with running(gateway):
        await fake.say("How was last week?")
        message, = await until(lambda: (m := fake.done()) and m[-1]["components"] and m)
    question = gateway.app.asked[0]
    assert (question.person.name, question.person.role, question.thread) == ("Priya", "sales", f"discord:{DM + 2}")
    extra = fake.extra[message["id"]]
    assert extra["edited"] and sample_answer().text in message["content"] and "\n-# " in message["content"]
    assert [name for name, _ in extra["uploaded"]] == ["chart-1.png"] and extra["uploaded"][0][1].startswith(b"\x89PNG")
    assert [b["label"] for row in message["components"] for b in row["components"]][-1] == "Show the SQL"
    assert ("POST", f"/channels/{DM + 2}/typing", None) in fake.calls
    assert fake.identified[0]["intents"] & (1 << 15) == 0                                          # no right to read everything
    assert message["flags"] & 4                                                                     # no previews of links


async def test_a_server_answers_only_when_named(fake: FakeDiscord, gateway: Gateway) -> None:
    async with running(gateway):
        await fake.say("just talking", channel=SALES)
        await fake.say(f"<@{ME}> how is <@5001> doing?", who=5001, channel=SALES)
        await until(lambda: len(gateway.app.asked) == 1 and fake.done() and fake.done()[-1]["components"])
        await fake.say(f"<@&{BOT_ROLE}> and by week?", who=5001, channel=THREAD)
        await until(lambda: len(gateway.app.asked) == 2 and fake.done(2) and fake.done(2)[-1]["components"])
    first, second = gateway.app.asked
    assert first.text == "how is Anish doing?" and first.person.role != "owner"                    # the channel's narrow role
    assert second.text == "and by week?" and second.thread == f"discord:{THREAD}" and second.person.role == first.person.role
    assert fake.extra[fake.order[0]]["asked"]["message_reference"]["channel_id"] == SALES


async def test_buttons_and_a_restart(fake: FakeDiscord, gateway: Gateway) -> None:
    long = "How did " + "every single region " * 8 + "do?"
    gateway.app.answer = Answer("One.", next=["Split it by product", long])
    async with running(gateway):
        await fake.say("first")
        message, = await until(lambda: (m := fake.done()) and m[-1]["components"] and m)
        await fake.press(message, "Split it by product")
        await until(lambda: len(gateway.app.asked) == 2 and fake.done(2) and fake.done(2)[-1]["components"])
        label = message["components"][0]["components"][1]["label"]
        await fake.press(message, label)
        await until(lambda: len(gateway.app.asked) == 3 and fake.done(3) and fake.done(3)[-1]["components"])
        gateway.channels["discord"]._questions.clear()
        await fake.press(message, label)
        await until(lambda: len(gateway.app.asked) == 4)
    assert [q.text for q in gateway.app.asked[1:3]] == ["Split it by product", long]
    assert gateway.app.asked[3].text.startswith("How did every single region") and len(fake.acked) == 3
    assert fake.messages[fake.order[1]]["content"].startswith("> Split it by product\n")


async def test_the_line_drops_and_nothing_is_lost_or_doubled(fake: FakeDiscord, gateway: Gateway) -> None:
    async with running(gateway):
        await fake.say("one")
        await until(lambda: fake.done() and fake.done()[-1]["components"])
        await fake.cut()
        body = await fake.say("two")                                                               # said while nobody listens
        await until(lambda: len(gateway.app.asked) == 2, 10)
        await fake.event("MESSAGE_CREATE", body)                                                   # and delivered again
        await fake.quiet()
    assert [q.text for q in gateway.app.asked] == ["one", "two"] and fake.resumed and len(fake.identified) == 1


async def test_limits_and_a_send_that_was_cut_off(fake: FakeDiscord, gateway: Gateway) -> None:
    async with running(gateway):
        fake.fail = [(429, {"message": "slow", "retry_after": 0.05, "global": False}, False), (502, {"message": "bad gateway"}, True)]
        await gateway.send("discord", "5002", Answer("Good morning"))
        await fake.quiet()
        await gateway.send("discord", str(SALES), Answer("To all"))
    assert [(m["channel_id"], m["content"]) for m in fake.messages.values()] == [(str(DM + 2), "Good morning"), (str(SALES), "To all")]


async def test_a_long_answer_with_files(fake: FakeDiscord, gateway: Gateway, tmp_path: Path) -> None:
    path = tmp_path / "week.xlsx"
    path.write_bytes(b"workbook")
    text = "\n\n".join([f"Paragraph {i} " + "word " * 60 for i in range(20)]
                       + ["```sql\n" + "SELECT 1\n" * 400 + "```", "The end, <@5001> @everyone."])
    gateway.app.answer, gateway.app.delay = Answer(text, files=[File("week.xlsx", path)], next=["More?"]), 0
    async with running(gateway):
        await fake.say("all")
        messages = await until(lambda: (m := fake.done(3)) and m[-1]["components"] and m, 20)
    whole = "\n".join(m["content"] for m in messages)
    assert all(f"Paragraph {i} " in whole for i in range(20)) and whole.count("SELECT 1") == 400 and "The end" in whole
    assert all(m["content"].count("```") % 2 == 0 for m in messages)
    uploaded = [fake.extra[m["id"]]["uploaded"] for m in messages]
    assert uploaded[-1] == [("week.xlsx", b"workbook")] and not any(uploaded[:-1])


async def test_stopping_and_a_deleted_message(fake: FakeDiscord, gateway: Gateway) -> None:
    gateway.app.delay = 0.2
    async with running(gateway):
        await fake.say("a long one")
        await until(lambda: fake.order and fake.messages[fake.order[0]]["content"].startswith("Delivered"))
        await fake.say("stop")
        await until(lambda: "Stopped." in fake.messages[fake.order[0]]["content"])
        gateway.app.delay = 0.05
        await fake.say("again")
        await until(lambda: len(fake.order) >= 2 and "Stopped." not in fake.messages[fake.order[-1]]["content"])
        gone = fake.messages.pop(fake.order.pop())
        await until(lambda: fake.order and fake.messages[fake.order[-1]]["components"], 10)
    assert sample_answer().text in fake.messages[fake.order[-1]]["content"] and gone["id"] not in fake.messages


async def test_files_from_people(fake: FakeDiscord, gateway: Gateway) -> None:
    fake.files["orders.csv"] = b"a,b\n1,2"

    def file(name: str, size: int = 7, url: str = "") -> dict[str, Any]:
        return {"id": fake.id(), "filename": name, "size": size, "url": url or str(fake.server.make_url(f"/files/{name}")), "proxy_url": "",
                "content_type": "text/csv"}

    async with running(gateway):
        await fake.say("what is this?", attachments=[file("orders.csv")])
        question = await until(lambda: gateway.app.asked and gateway.app.asked[0])
        await until(lambda: fake.done() and fake.done()[-1]["components"])
        await fake.say("and this?", attachments=[file("huge.csv", size=10**9)])
        await until(lambda: fake.done(2))
        await fake.say("and this?", attachments=[file("odd.csv", url="http://localhost:1/odd.csv")])
        await until(lambda: fake.done(3))
    assert question.files[0].path.read_bytes() == b"a,b\n1,2" and len(gateway.app.asked) == 1
    texts = [fake.messages[i]["content"] for i in fake.order]
    assert "huge.csv is larger than 25 MB" in texts[1] and "isn't on Discord's own server" in texts[2]


async def test_strangers_get_a_code(fake: FakeDiscord, gateway: Gateway) -> None:
    async with running(gateway):
        await fake.say("hello", who=5009)
        messages = await until(lambda: fake.done(2))
        told = next(m for m in messages if "wants to use" in m["content"])
        assert "Your code is" in next(m for m in messages if m is not told)["content"] and told["channel_id"] == str(DM + 1)
        await fake.press(told, "Approve as analyst", who=5001)
        await until(lambda: len(fake.order) >= 3)
        await fake.quiet()
        await fake.say("hello again", who=5009)
        await until(lambda: gateway.app.asked)
    assert gateway.app.asked[0].person.name == "Zoe" and gateway.app.asked[0].person.role == "analyst"


async def test_a_wrong_token_is_said_plainly(fake: FakeDiscord, gateway: Gateway) -> None:
    with pytest.raises(ChannelError, match="Discord needs bot_token"):
        Discord(None, {"bot_token": "abc"})
    fake.refuse_token = True
    with pytest.raises(ChannelError, match="Discord refused the token") as caught:
        await gateway.channels["discord"].run()
    assert TOKEN not in str(caught.value)


def test_files_are_shared_out_over_messages() -> None:
    mega = b"x" * (13 * 1024 * 1024)
    assert [len(b) for b in batches([(mega, "a", ""), (mega, "b", ""), *[(b"x", "c", "")] * 12])] == [1, 10, 3]
