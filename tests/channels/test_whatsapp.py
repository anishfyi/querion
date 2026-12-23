"""WhatsApp against a local Cloud API that follows Meta's documentation."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from querion.channels.gateway import Gateway
from querion.channels.kit import ChannelError
from querion.channels.whatsapp import WhatsApp, WhatsAppReply
from querion.testing import FakeQuerion, sample_answer
from querion.types import Answer, File
from tests.channels.fake_meta import NUMBER, VERIFY, FakeMeta, client
from tests.channels.helpers import MemoryStore, running, settings, until


@pytest.fixture
async def fake():
    async with FakeMeta() as fake:
        yield fake


@pytest.fixture
def gateway(fake: FakeMeta, tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> Gateway:
    monkeypatch.setattr(WhatsAppReply, "pause", 0.01)
    return Gateway(FakeQuerion(), settings(tmp_path, {"whatsapp": fake.settings(template="querion_report")}), store)


async def test_the_handshake(gateway: Gateway) -> None:
    async with client(gateway) as web:
        asked = {"hub.mode": "subscribe", "hub.challenge": "1158201444", "hub.verify_token": VERIFY}
        good = await web.get("/whatsapp", params=asked)
        assert (good.status_code, good.text) == (200, "1158201444")
        assert (await web.get("/whatsapp", params={**asked, "hub.verify_token": "guess"})).status_code == 403
        assert (await web.get("/whatsapp", params={**asked, "hub.challenge": "<script>"})).status_code == 403
        assert (await web.get("/whatsapp")).status_code == 403


async def test_an_answer_is_one_message(fake: FakeMeta, gateway: Gateway) -> None:
    async with running(gateway):
        id = await fake.say(gateway, "How was last week?")
        await until(lambda: fake.sent)
    message, = fake.sent
    content = message["interactive"]
    assert message["to"] == "+919800000002" and fake.typed == [id]
    assert content["body"]["text"].startswith("Delivered revenue") and content["header"]["image"]["id"] == "m1"
    assert content["footer"]["text"] == "1 query on shop" and len(content["action"]["buttons"]) == 3
    assert (gateway.app.asked[0].person.name, gateway.app.asked[0].thread) == ("Priya", "whatsapp:919800000002")


async def test_bad_signatures_are_refused(fake: FakeMeta, gateway: Gateway) -> None:
    value = {"messages": [{"from": "919800000002", "id": "x", "timestamp": str(int(time.time())), "type": "text", "text": {"body": "hi"}}]}
    async with running(gateway):
        assert (await fake.call(gateway, value, secret="wrong")).status_code == 401
        assert (await fake.call(gateway, value, sign=False)).status_code == 401
        async with client(gateway) as web:
            assert (await web.post("/whatsapp", content=b"{}", headers={"X-Hub-Signature-256": "sha256=é".encode()})).status_code == 401
            assert (await web.post("/whatsapp", content=b"x" * 5_000_000)).status_code == 413
    assert not gateway.app.asked and not fake.sent


async def test_a_repeated_delivery_and_an_old_one(fake: FakeMeta, gateway: Gateway) -> None:
    async with running(gateway):
        for _ in range(3):
            await fake.say(gateway, "once?", id="wamid.same")
        await fake.say(gateway, "from yesterday", at=time.time() - 90_000)
        await until(lambda: fake.sent)
        await fake.say(gateway, "twice?")
        await until(lambda: len(fake.sent) == 2)
    assert [q.text for q in gateway.app.asked] == ["once?", "twice?"]


async def test_buttons_and_lists_ask_the_whole_question(fake: FakeMeta, gateway: Gateway) -> None:
    long = "Which of the eleven warehouses in the south had the most returns in the last quarter? " * 3
    gateway.app.answer = Answer("word " * 400, next=["Split it by product", long.strip()])
    async with running(gateway):
        await fake.say(gateway, "go")
        await until(lambda: fake.sent)
        rows = fake.sent[0]["interactive"]["action"]["sections"][0]["rows"]
        assert fake.sent[0]["interactive"]["type"] == "list" and rows[0]["title"] == "Split it by product"
        await fake.say(gateway, type="interactive", interactive={"type": "list_reply", "list_reply": rows[1]})
        await until(lambda: len(gateway.app.asked) == 2)
        await fake.say(gateway, type="interactive", interactive={"type": "button_reply", "button_reply": {"id": "t:Why?", "title": "Why?"}})
        await until(lambda: len(gateway.app.asked) == 3)
    assert [q.text for q in gateway.app.asked[1:]] == [long.strip(), "Why?"]


async def test_somebody_without_a_phone_number(fake: FakeMeta, gateway: Gateway) -> None:
    async with running(gateway):
        await fake.call(gateway, {"contacts": [{"profile": {"name": "Sam", "username": "sam"}, "user_id": "IN.77"}], "messages": [
            {"from_user_id": "IN.77", "id": "w1", "timestamp": str(int(time.time())), "type": "text", "text": {"body": "hello"}}]})
        await until(lambda: len(fake.sent) == 2)
    code = next(m for m in fake.sent if m.get("recipient") == "IN.77")
    told = next(m for m in fake.sent if m.get("to") == "+919800000001")
    assert "Your code is" in code["text"]["body"] and "Sam (IN.77) on WhatsApp wants" in told["interactive"]["body"]["text"]
    assert [b["reply"]["title"] for b in told["interactive"]["action"]["buttons"]] == ["Approve as analyst", "Approve as sales", "Refuse"]


async def test_files(fake: FakeMeta, gateway: Gateway) -> None:
    fake.media = {"d1": (b"a,b\n1,2", ""), "d2": (b"zzz", "https://evil.test/file")}
    async with running(gateway):
        await fake.say(gateway, type="document",
                       document={"id": "d1", "filename": "orders.csv", "mime_type": "text/csv", "caption": "what is this?"})
        question = await until(lambda: gateway.app.asked and gateway.app.asked[0])
        assert question.text == "what is this?" and question.files[0].path.read_bytes() == b"a,b\n1,2"
        await until(lambda: fake.sent)
        await fake.say(gateway, type="document", document={"id": "d2", "filename": "x.csv", "mime_type": "text/csv"})
        await until(lambda: len(fake.sent) == 2)
        await fake.say(gateway, who="4477", type="document", document={"id": "d1", "filename": "orders.csv"})
        await until(lambda: len(fake.sent) == 4)                       # a code for them, and a note for the owner
    assert "couldn't fetch x.csv" in fake.sent[1]["text"]["body"] and fake.downloads == ["d1"] and len(gateway.app.asked) == 1


async def test_a_long_answer_with_files(fake: FakeMeta, gateway: Gateway, tmp_path: Path) -> None:
    answer = sample_answer()
    answer.text = "\n\n".join(f"Paragraph {i} " + "word " * 60 for i in range(40))
    (tmp_path / "week.csv").write_bytes(b"a,b")
    (tmp_path / "board.html").write_bytes(b"<p>")
    answer.files = [File("week.csv", tmp_path / "week.csv"), File("board.html", tmp_path / "board.html")]
    gateway.app.answer = answer
    async with running(gateway):
        await fake.say(gateway, "all")
        await until(lambda: fake.sent and fake.sent[-1]["type"] == "document")
    kinds = [m["type"] for m in fake.sent]
    assert kinds[0] == "image" and set(kinds[1:-2]) == {"text"} and kinds[-2:] == ["interactive", "document"]
    text = " ".join(m["text"]["body"] if m["type"] == "text" else m["interactive"]["body"]["text"] for m in fake.sent[1:-1])
    assert all(f"Paragraph {i} " in text for i in range(40)) and "board.html: https://data.example.com/files/" in text


async def test_limits_and_faults(fake: FakeMeta, gateway: Gateway, monkeypatch: pytest.MonkeyPatch) -> None:
    from querion.channels import whatsapp
    monkeypatch.setattr(whatsapp, "Slow", lambda s, m: whatsapp.ChannelError(m))
    gateway.app.answer = Answer("Fine.")
    async with running(gateway):
        fake.errors = [(400, 130429), (400, 130429), (500, 131000)]
        await gateway.send("whatsapp", "+91 98000 00002", Answer("Hello"))
    assert [m["text"]["body"] for m in fake.sent] == ["Hello"]


async def test_outside_the_window_a_template_opens_the_report(fake: FakeMeta, gateway: Gateway) -> None:
    fake.closed.add("+919800000002")
    async with running(gateway):
        await gateway.send("whatsapp", "919800000002", sample_answer())
        template, = fake.sent
        assert template["type"] == "template" and template["template"]["name"] == "querion_report"
        payload = template["template"]["components"][1]["parameters"][0]["payload"]
        fake.closed.clear()
        await fake.say(gateway, who="919800000001", type="button", button={"payload": payload, "text": "Show me"}, from_user_id="IN.9")
        await until(lambda: len(gateway.app.asked) == 1 and not gateway._work)               # another member's press doesn't open it
        assert "Delivered revenue" not in str(fake.sent[1:]) or gateway.app.asked[0].person.name == "Anish"
        fake.sent[1:], gateway.app.asked = [], []
        await fake.say(gateway, type="button", button={"payload": payload, "text": "Show me"})
        await until(lambda: len(fake.sent) == 2)
        assert fake.sent[1]["interactive"]["header"] and not gateway.app.asked
        gateway.channels["whatsapp"].settings.pop("template")
        fake.closed.add("+919800000002")
        with pytest.raises(ChannelError, match="only takes an approved template"):
            await gateway.send("whatsapp", "919800000002", Answer("Hi"))


async def test_a_message_that_fails_later_is_sent_as_a_template(fake: FakeMeta, gateway: Gateway) -> None:
    async with running(gateway):
        await gateway.send("whatsapp", "919800000002", sample_answer())
        await fake.call(gateway, {"statuses": [{"id": "wamid.1", "status": "failed", "timestamp": "1", "recipient_id": "919800000002",
                                                "errors": [{"code": 131047, "title": "Re-engagement message"}]}]})
        await until(lambda: len(fake.sent) == 2)
        await fake.call(gateway, {"statuses": [{"id": "wamid.1", "status": "failed", "errors": [{"code": 131047}]}]})
    assert fake.sent[1]["type"] == "template" and len(fake.sent) == 2


async def test_settings_and_tokens(fake: FakeMeta, tmp_path: Path, store: MemoryStore) -> None:
    with pytest.raises(ChannelError, match="WhatsApp needs app_secret"):
        WhatsApp(None, {"phone_number_id": NUMBER, "token": "t"})
    with pytest.raises(ChannelError, match="isn't the phone number"):
        WhatsApp(None, fake.settings(phone_number_id="+91 98"))
    assert "India" in WhatsApp.warning and "wabp_aiprovider@meta.com" in (WhatsApp.__doc__ or "")
    gateway = Gateway(FakeQuerion(), settings(tmp_path, {"whatsapp": fake.settings(token="EAAwrong-token-here")}), store)
    with pytest.raises(ChannelError, match="Meta refused the token") as caught:
        await gateway.channels["whatsapp"].run()
    assert "EAAwrong" not in str(caught.value)
    await gateway.channels["whatsapp"].close()
