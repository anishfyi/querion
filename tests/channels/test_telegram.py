"""Telegram against a local Bot API that follows its documentation."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

import pytest

from querion.channels.gateway import Gateway
from querion.channels.kit import ChannelError
from querion.channels.telegram import Telegram, TelegramReply
from querion.testing import FakeQuerion, sample_answer
from querion.types import Answer, File
from tests.channels.fake_telegram import FakeTelegram
from tests.channels.helpers import MemoryStore, running, settings, until


@pytest.fixture
async def fake():
    async with FakeTelegram() as fake:
        yield fake


@pytest.fixture
def gateway(fake: FakeTelegram, tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> Gateway:
    monkeypatch.setattr(TelegramReply, "pause", 0.02)
    return Gateway(FakeQuerion(delay=0.01), settings(tmp_path, {"telegram": fake.settings()}), store)


async def test_a_direct_message_streams_and_ends_as_one_rich_message(fake: FakeTelegram, gateway: Gateway) -> None:
    async with running(gateway):
        fake.say("How was last week?")
        message, = await until(lambda: fake.sent)
    question = gateway.app.asked[0]
    assert (question.person.id, question.person.name, question.thread) == ("1002", "Priya", "telegram:1002")
    assert "₹1,205,730" in message["words"] and "1 query on shop" in message["words"]
    assert message["pictures"] == ["c0"] and "<table" not in message["html"]                 # the chart already shows the table
    assert [row[0]["text"] for row in message["reply_markup"]["inline_keyboard"]][-1] == "Show the SQL"
    assert fake.drafts and len({d["draft_id"] for d in fake.drafts}) == 1 and fake.drafts[0]["can_stop"] == "true"
    assert any("Reading orders by week" in d["words"] for d in fake.drafts) and any("Delivered" in d["words"] for d in fake.drafts)
    assert fake.named("setMyCommands") and fake.named("deleteWebhook")


async def test_tables_come_along_when_there_is_no_chart(fake: FakeTelegram, gateway: Gateway) -> None:
    gateway.app.answer = sample_answer()
    gateway.app.answer.charts = []
    async with running(gateway):
        fake.say("weeks?")
        message, = await until(lambda: fake.sent)
    assert '<td align="right">138,370</td>' in message["html"] and message["html"].count("<tr>") == 9


async def test_groups(fake: FakeTelegram, gateway: Gateway) -> None:
    async with running(gateway):
        fake.say("nobody asked you", chat=-100)
        fake.say("/ask@QuerionTestBot how was last week?", chat=-100)
        await until(lambda: len(fake.sent) == 1)
        fake.say("and Pune?", chat=-100, reply_to_message={
            "message_id": 5, "date": 1, "chat": {"id": -100, "type": "supergroup"}, "from": {"id": 9, "is_bot": True, "first_name": "Q"}})
        await until(lambda: len(fake.sent) == 2)
        fake.say("hey @QuerionTestBot, in Delhi?", chat=-100, message_thread_id=7, is_topic_message=True)
        await until(lambda: len(fake.sent) == 3)
        fake.say("/status@QuerionTestBot", chat=-100)
        await until(lambda: len(fake.sent) == 4)
    assert [q.text for q in gateway.app.asked] == ["how was last week?", "and Pune?", "hey in Delhi?"]
    assert [q.thread for q in gateway.app.asked] == ["telegram:-100", "telegram:-100", "telegram:-100:7"]
    assert not fake.drafts and fake.sent[0]["reply_parameters"]["message_id"] and fake.sent[2]["message_thread_id"] == "7"
    assert "I'm ready" in fake.sent[3]["words"]


async def test_buttons_carry_their_question(fake: FakeTelegram, gateway: Gateway) -> None:
    long = "Which of the eleven warehouses in the south had the most returns in the last quarter of the year, and why?"
    gateway.app.answer = Answer("Done.", next=["Split it by product", long])
    async with running(gateway):
        fake.say("go")
        message, = await until(lambda: fake.sent)
        labels = [row[0]["text"] for row in message["reply_markup"]["inline_keyboard"]]
        fake.press(message, labels[0])
        await until(lambda: len(fake.sent) == 2)
        fake.press(message, labels[1])
        await until(lambda: len(fake.sent) == 3)
        gateway.channels["telegram"]._buttons.clear()                                          # as after a restart
        fake.press(message, labels[1])
        await until(lambda: len(fake.sent) == 4)
    assert [q.text for q in gateway.app.asked[:3]] == ["go", "Split it by product", long]
    assert long.startswith(gateway.app.asked[3].text) and len(gateway.app.asked[3].text) > 40
    assert "<blockquote>Split it by product</blockquote>" in fake.sent[1]["html"]


async def test_a_stranger_and_an_owner(fake: FakeTelegram, gateway: Gateway) -> None:
    async with running(gateway):
        fake.say("hi", user=77)
        await until(lambda: len(fake.sent) == 2)
        told = next(m for m in fake.sent if m["chat_id"] == 1001)
        fake.press(told, "Approve as sales", user=1001)
        await until(lambda: any("You're in" in m["words"] and m["chat_id"] == 77 for m in fake.sent))
        fake.say("revenue?", user=77)
        await until(lambda: gateway.app.asked)
    assert gateway.app.asked[0].person.role == "sales"


async def test_files_and_albums(fake: FakeTelegram, gateway: Gateway) -> None:
    fake.files = {"a": b"x,y\n1,2", "b": b"z", "v": b"OggS"}
    async with running(gateway):
        fake.say(caption="join these", media_group_id="g1",
                 document={"file_id": "a", "file_unique_id": "a", "file_name": "a.csv", "file_size": 7})
        fake.say(media_group_id="g1", document={"file_id": "b", "file_unique_id": "b", "file_name": "b.csv", "file_size": 1})
        await until(lambda: gateway.app.asked)
        fake.say(voice={"file_id": "v", "file_unique_id": "v", "duration": 2, "mime_type": "audio/ogg", "file_size": 4})
        await until(lambda: len(gateway.app.asked) == 2)
        fake.say(document={"file_id": "big", "file_unique_id": "z", "file_name": "big.csv", "file_size": 30_000_000})
        await until(lambda: any("larger than 20 MB" in m["words"] for m in fake.sent))
        fake.say(document={"file_id": "gone", "file_unique_id": "z", "file_name": "gone.csv", "file_size": 3})
        await until(lambda: any("didn't give me gone.csv" in m["words"] for m in fake.sent))
    first, second = gateway.app.asked
    assert first.text == "join these" and [f.path.read_bytes() for f in first.files] == [b"x,y\n1,2", b"z"]
    assert second.files[0].name == "voice.ogg" and second.files[0].media_type == "audio/ogg"


async def test_telegrams_stop_button(fake: FakeTelegram, gateway: Gateway) -> None:
    gateway.app.delay = 0.2
    async with running(gateway):
        fake.say("a long one")
        draft = await until(lambda: next((d for d in fake.drafts if "Delivered" in d["words"]), None))
        fake.push(stopped_message_generation={"chat": {"id": 1002, "type": "private"}, "draft_id": int(draft["draft_id"])})
        message, = await until(lambda: fake.sent)
    assert "Stopped." in message["words"] and "Delivered" in message["words"] and gateway.app.stopped == ["telegram:1002"]


async def test_limits_faults_and_repeats(fake: FakeTelegram, gateway: Gateway) -> None:
    fake.pauses = {"sendRichMessageDraft": [30], "sendRichMessage": [1]}
    fake.fail = {"getUpdates": [(502, "Bad Gateway")], "sendRichMessage": [(500, "Internal Server Error")]}
    async with running(gateway):
        fake.say("once?")
        fake.updates.append(fake.updates[-1] | {"update_id": 1001})
        begun = time.monotonic()
        await until(lambda: fake.sent, 8)
        assert time.monotonic() - begun < 6                                                    # a paused draft doesn't hold up the answer
        await until(lambda: fake.offsets[-1] == 1002)
    assert len(gateway.app.asked) == 1 and len(fake.sent) == 1


async def test_an_update_that_cannot_be_read_does_not_block_the_next(fake: FakeTelegram, gateway: Gateway) -> None:
    async with running(gateway):
        fake.push(message={"message_id": "odd", "chat": 5})
        fake.say("still here?")
        await until(lambda: fake.sent)
    assert [q.text for q in gateway.app.asked] == ["still here?"]


async def test_a_refused_rich_message_goes_out_plainly(fake: FakeTelegram, gateway: Gateway) -> None:
    fake.fail = {"sendRichMessage": [(400, "Bad Request: RICH_MESSAGE_INVALID")]}
    async with running(gateway):
        fake.say("go")
        await until(lambda: len(fake.sent) == 2)
    assert fake.sent[0]["words"] == "[photo]" and "₹1,205,730" in fake.sent[1]["words"] and fake.sent[1]["reply_markup"]


async def test_a_very_long_answer(fake: FakeTelegram, gateway: Gateway) -> None:
    gateway.app.answer = Answer("\n\n".join(f"Paragraph {i} & <more> " + "word " * 80 for i in range(200)), next=["More?"])
    gateway.app.delay = 0
    async with running(gateway):
        fake.say("all")
        await until(lambda: fake.sent and fake.sent[-1].get("reply_markup"))
    assert len(fake.sent) >= 3
    text = " ".join(m["words"] for m in fake.sent)
    assert all(f"Paragraph {i} & <more>" in text for i in range(200))


async def test_wrong_token_and_second_reader(fake: FakeTelegram, tmp_path: Path, store: MemoryStore) -> None:
    with pytest.raises(ChannelError, match="@BotFather"):
        Telegram(None, {"bot_token": "abc"})
    wrong = "123456789:" + "w" * 30
    gateway = Gateway(FakeQuerion(), settings(tmp_path, {"telegram": {**fake.settings(), "bot_token": wrong}}), store)
    with pytest.raises(ChannelError, match="refused the token") as caught:
        await gateway.channels["telegram"].run()
    assert wrong not in str(caught.value) and caught.value.__cause__ is None
    await gateway.channels["telegram"].close()
    gateway = Gateway(FakeQuerion(), settings(tmp_path, {"telegram": fake.settings()}), store)
    fake.fail = {"getUpdates": [(409, "Conflict: terminated by other getUpdates request")]}
    with pytest.raises(ChannelError, match="Another program is reading"):
        await gateway.channels["telegram"].run()
    await gateway.channels["telegram"].close()
    with pytest.raises(ChannelError, match="anybody can write"):
        Gateway(FakeQuerion(), settings(tmp_path, {"telegram": {**fake.settings(), "everyone": "sales"}}), store)


async def test_a_scheduled_report_with_a_file(fake: FakeTelegram, gateway: Gateway, tmp_path: Path) -> None:
    path = tmp_path / "week.xlsx"
    path.write_bytes(b"sheet")
    answer: Any = sample_answer()
    answer.files = [File("week.xlsx", path)]
    await gateway.send("telegram", "-1005", answer)
    await gateway.channels["telegram"].close()
    assert [m["chat_id"] for m in fake.sent] == [-1005, -1005] and fake.sent[1]["data"] == b"sheet"
    assert re.search(r"<figcaption>Delivered revenue by week", fake.sent[0]["html"])
