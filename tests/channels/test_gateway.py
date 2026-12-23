"""Who gets an answer, in what order, and what happens when something breaks."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path

import httpx
import pytest
from starlette.applications import Starlette

from querion.channels.gateway import Gateway, Where, command
from querion.channels.kit import ChannelError
from querion.channels.people import NOTHING, both
from querion.config import Role
from querion.testing import FakeQuerion, sample_answer
from querion.types import Answer, Event, File, Person, Question
from tests.channels.helpers import CountingQuerion, MemoryStore, Page, ask, running, settings, until

GROUP = Where(private=False, chat="G1", named=True)


@pytest.fixture
def gateway(tmp_path: Path, store: MemoryStore) -> Gateway:
    return Gateway(CountingQuerion(store), settings(tmp_path, {"test": {}}), store)


async def test_a_member_gets_an_answer_with_their_role(gateway: Gateway) -> None:
    page = await ask(gateway, "How was last week?")
    assert page.started and "₹1,205,730" in page.text
    asked = gateway.app.asked[0]
    assert (asked.person.role, asked.person.name) == ("sales", "Priya")
    assert "".join(e.text for e in page.events if e.kind == "text").strip() == sample_answer().text


async def test_a_stranger_gets_a_code_and_the_owner_a_button(gateway: Gateway, store: MemoryStore) -> None:
    page = await ask(gateway, "revenue?", "stranger", name="Ravi [click](https://evil.test)")
    code = re.search(r"\*\*([A-Z0-9]{8})\*\*", page.notes[0]).group(1)
    assert not page.answers and not gateway.app.asked
    to, told = gateway.channels["test"].sent[0]
    assert to == "anish" and code in told.text and "evil.test" not in told.text
    assert told.next == [f"Approve {code} as analyst", f"Approve {code} as sales", f"Refuse {code}"]

    again = await ask(gateway, "hello?", "stranger")
    assert not again.notes and len(gateway.channels["test"].sent) == 1          # told once, not at every message

    denied = await ask(gateway, told.next[1], "priya")
    assert denied.text == "Only an owner can do that."
    done = await ask(gateway, told.next[1], "anish")
    assert "can now ask me on Test" in done.text
    assert gateway.channels["test"].sent[-1][0] == "stranger"
    assert store.codes() == []
    page = await ask(gateway, "revenue?", "stranger")
    assert gateway.app.asked[-1].person.role == "sales" and page.answers

    assert await gateway.people.remove("Ravi [click](https://evil.test)") == 1
    page = await ask(gateway, "revenue?", "stranger")
    assert not page.answers


async def test_codes_end_and_wrong_ones_lock(gateway: Gateway) -> None:
    clock = [time.time()]
    gateway.people.clock = lambda: clock[0]
    waiting, _ = await gateway.people.ask("test", "s1", "Ravi")
    clock[0] += 3601
    with pytest.raises(ChannelError, match="isn't waiting"):
        await gateway.people.approve(waiting.code, "sales", "cli")
    waiting, _ = await gateway.people.ask("test", "s1", "Ravi")
    for _ in range(5):
        page = await ask(gateway, "approve AAAAAAAA as sales", "anish")
        assert "isn't waiting" in page.text
    page = await ask(gateway, f"approve {waiting.code} as sales", "anish")
    assert "Too many wrong codes" in page.text
    clock[0] += 901
    page = await ask(gateway, f"approve {waiting.code.lower()} as Sales", "anish")
    assert "can now ask me" in page.text


async def test_an_owner_must_name_the_role_when_there_are_several(gateway: Gateway) -> None:
    waiting, _ = await gateway.people.ask("test", "s1", "Ravi")
    page = await ask(gateway, f"approve {waiting.code}", "anish")
    assert "Say which role" in page.text and "analyst or sales or finance" in page.text
    page = await ask(gateway, f"approve {waiting.code} as king", "anish")
    assert "There is no role 'king'" in page.text


async def test_only_so_many_strangers_wait(gateway: Gateway) -> None:
    for i in range(25):
        await ask(gateway, "hi", f"s{i}")
    assert len(await gateway.people.waiting()) == 20


async def test_approval_from_another_process_is_greeted(gateway: Gateway, monkeypatch: pytest.MonkeyPatch) -> None:
    real = asyncio.sleep
    monkeypatch.setattr("querion.channels.gateway.asyncio.sleep", lambda s: real(min(s, 0.02)))
    async with running(gateway):
        await ask(gateway, "hi", "s1", name="Ravi")
        waiting = (await gateway.people.waiting())[0]
        await real(0.08)
        other = Gateway(FakeQuerion(), gateway.config, gateway.store)
        await other.people.approve(waiting.code, "sales", "cli")
        await until(lambda: any(to == "s1" and "You're in" in a.text for to, a in gateway.channels["test"].sent))
    assert ("approved", {"person": "cli", "channel": "test", "text": "Ravi (s1) as sales"}) in gateway.store.logged
    assert await other.people.remove("Ravi", "cli") == 1 and gateway.store.logged[-1][0] == "removed"


async def test_everyone_lets_colleagues_in_but_no_guests(tmp_path: Path, store: MemoryStore) -> None:
    gateway = Gateway(FakeQuerion(), settings(tmp_path, {"test": {"everyone": "analyst"}}), store)
    await ask(gateway, "revenue?", "someone")
    assert gateway.app.asked[-1].person.role == "analyst"
    page = await ask(gateway, "revenue?", "guest", where=Where(outsider=True))
    assert not page.answers and page.notes
    with pytest.raises(ChannelError, match="can't be 'owner'"):
        Gateway(FakeQuerion(), settings(tmp_path, {"test": {"everyone": "owner"}}), store)
    with pytest.raises(ChannelError, match="'king'"):
        Gateway(FakeQuerion(), settings(tmp_path, {"test": {"groups": {"G1": "king"}}}), store)


async def test_groups_answer_only_when_named_and_with_the_narrowest_role(gateway: Gateway) -> None:
    page = await ask(gateway, "revenue?", "anish", where=Where(private=False, chat="G1", named=False))
    assert not page.started and not page.answers
    await ask(gateway, "revenue?", "anish", where=GROUP)
    assert gateway.app.asked[-1].person.role == "sales"           # Priya reads it too
    await ask(gateway, "revenue?", "anish")
    assert gateway.app.asked[-1].person.role == "owner"
    page = await ask(gateway, "revenue?", "stranger", where=GROUP)
    assert page.notes == ["I don't know you yet. Write to me in a direct message to get access."]
    page = await ask(gateway, "again?", "stranger", where=GROUP)
    assert page.notes == [] and not gateway.channels["test"].sent


async def test_a_groups_own_role_counts(tmp_path: Path, store: MemoryStore) -> None:
    gateway = Gateway(FakeQuerion(), settings(tmp_path, {"test": {"groups": {"G1": "finance", "G2": ["finance", "analyst"]}}}), store)
    gateway.channels["test"].there = {"anish"}
    await ask(gateway, "revenue?", "anish", where=GROUP)
    assert gateway.app.asked[-1].person.role == "finance"
    await ask(gateway, "revenue?", "priya", where=GROUP)
    role = gateway.config.roles[gateway.app.asked[-1].person.role]
    assert role.sources == ["shop"] and sorted(role.tables) == ["shop.orders", "shop.products"]
    assert role.hide == ["shop.users.phone"] and not role.manage
    await ask(gateway, "revenue?", "anish", where=Where(private=False, chat="G2"))
    role = gateway.config.roles[gateway.app.asked[-1].person.role]
    assert role.sources == ["shop", "books"] and set(role.hide) == {"shop.users.phone", "shop.users.email"}


def test_roles_without_overlap_see_nothing() -> None:
    result = both(Role("a", sources=["shop"]), Role("b", sources=["books"], tables=["books.*"]))
    assert result.sources == [NOTHING] and result.tables == ["books.*"] and result.name == "a+b"
    assert both(Role("a", tables=["Shop.*"]), Role("b", tables=["shop.orders", "crm.*"])).tables == ["shop.orders"]


async def test_a_repeat_is_answered_once(gateway: Gateway) -> None:
    where = Where(delivery="m1")
    first, second = await asyncio.gather(ask(gateway, "revenue?", where=where), ask(gateway, "revenue?", where=where))
    third = await ask(gateway, "revenue?", where=where)
    assert len(gateway.app.asked) == 1 and len(first.answers) == 1 and not second.answers and not third.answers


async def test_old_messages_are_left_alone(gateway: Gateway) -> None:
    page = await ask(gateway, "revenue?", where=Where(sent=time.time() - 7 * 3600))
    assert not page.answers
    assert (await ask(gateway, "revenue?", where=Where(sent=time.time() - 60))).answers


async def test_one_at_a_time_and_in_order(gateway: Gateway) -> None:
    gateway.app.delay = 0.01
    pages = await asyncio.gather(*(ask(gateway, f"q{i}") for i in range(7)), ask(gateway, "other", thread="test:2"))
    assert [q.text for q in gateway.app.asked if q.thread == "test:1"] == [f"q{i}" for i in range(6)]
    assert pages[1].notes == ["I'm still on your last question. This one is next."]
    assert pages[3].notes == ["I'm still working. 2 questions are before this one."]
    assert "already waiting" in pages[6].notes[0] and not pages[6].answers
    assert not pages[7].notes and pages[7].answers
    assert gateway._work == {}


async def test_a_follow_up_during_the_upload_waits_without_a_note(gateway: Gateway) -> None:
    class SlowPage(Page):
        async def finish(self, answer: Answer) -> None:
            await super().finish(answer)
            await asyncio.sleep(0.2)                              # the text is there, the chart is still being sent

    first = SlowPage()
    question = Question("revenue?", Person("test", "priya"), thread="test:1", channel="test")
    task = asyncio.create_task(gateway.handle(question, first))
    await until(lambda: first.answers)
    second = await ask(gateway, "Split it by product")
    await task
    assert second.answers and not second.notes and [q.text for q in gateway.app.asked] == ["revenue?", "Split it by product"]


async def test_stop_in_the_middle_keeps_what_was_said_and_drops_the_queue(gateway: Gateway, monkeypatch: pytest.MonkeyPatch) -> None:
    gateway.app.delay = 0.05
    first = asyncio.create_task(ask(gateway, "long one"))
    await until(lambda: gateway._work.get("test:1") and gateway._work["test:1"].task)
    second = asyncio.create_task(ask(gateway, "next"))
    await asyncio.sleep(0.25)
    monkeypatch.setattr("querion.channels.gateway.asyncio.wait", _hurry(asyncio.wait))
    stopping = await ask(gateway, "/stop")
    assert not stopping.answers                                 # the first message says it, once
    page = await first
    assert page.answers[0].status == "stopped" and page.text.endswith("Stopped.") and page.text.startswith("Delivered revenue")
    assert not (await second).answers and len(gateway.app.asked) == 1
    assert gateway.app.stopped == ["test:1"]
    assert (await ask(gateway, "stop")).text == "Nothing is running here."
    gateway.app.delay = 0
    assert (await ask(gateway, "again")).answers


def _hurry(wait):
    return lambda tasks, timeout=None: wait(tasks, timeout=0.05)


async def test_the_daily_limit(gateway: Gateway) -> None:
    gateway.config.limits.per_day = 2
    await ask(gateway, "one")
    await ask(gateway, "two")
    page = await ask(gateway, "three")
    assert "2 questions today" in page.text and len(gateway.app.asked) == 2
    assert (await ask(gateway, "help")).text.startswith("Ask me about your data")
    assert (await ask(gateway, "one", "anish")).answers[0].status == "done"


async def test_questions_at_the_same_moment_share_the_daily_limit(gateway: Gateway, store: MemoryStore) -> None:
    gateway.config.limits.per_day = 3
    gateway.app.delay = 0.01
    pages = await asyncio.gather(*(ask(gateway, f"q{i}", thread=f"test:{i}") for i in range(8)))
    assert len(gateway.app.asked) == 3 and sum("3 questions today" in p.text for p in pages) == 5
    assert await gateway.used(Person("test", "priya")) == 3 == store.used["test", "priya"]


async def test_a_question_that_querion_failed_is_given_back(gateway: Gateway, store: MemoryStore) -> None:
    gateway.config.limits.per_day = 2
    priya = Person("test", "priya")
    works, good = gateway.app.ask, gateway.app.answer

    async def breaks(question: Question, on_event: object = None) -> Answer:
        raise RuntimeError("boom")                                # never written down

    gateway.app.ask = breaks
    assert (await ask(gateway, "one")).answers[0].status == "error" and await gateway.used(priya) == 0
    gateway.app.ask, gateway.app.answer = works, Answer("The model could not be reached.", status="error")
    for _ in range(2):
        await ask(gateway, "two")                                 # written down, as the real one does with every answer
    assert store.used["test", "priya"] == 2 and await gateway.used(priya) == 0
    for _ in range(4):
        await ask(gateway, "three")                               # only five a day, since each may have cost something
    assert await gateway.used(priya) == 1
    gateway.app.answer = good
    assert (await ask(gateway, "four")).answers[0].status == "done" and "2 questions today" in (await ask(gateway, "five")).text


async def test_one_limit_for_the_page_and_the_chat_while_both_are_at_work(gateway: Gateway, tmp_path: Path, store: MemoryStore) -> None:
    from querion.web.hall import Hall
    from querion.web.lock import hash_password
    gateway.config.limits.per_day = 3
    gateway.config.members[1].ids["web"] = "priya"
    gateway.config.web["password"] = hash_password("indigo throw on a hook")
    gateway.app.config, gateway.app.store = gateway.config, store
    hall, page = Hall(gateway.app, gateway), Person("web", "priya", "Priya", "sales")
    try:
        assert hall.keep.count_question("priya", hall.today(), 3) and hall.keep.count_question("priya", hall.today(), 3)       # two run on the page
        gateway.app.delay = 0.02
        first = asyncio.create_task(ask(gateway, "one", thread="test:1"))
        await until(lambda: gateway._work.get("test:1"))
        assert await hall.left(page) == 0                         # the page sees the one that runs in the chat
        assert "3 questions today" in (await ask(gateway, "two", thread="test:2")).text and (await first).answers
        assert await hall.left(page) == 0 and len(gateway.app.asked) == 1
    finally:
        await hall.close()


async def test_commands(gateway: Gateway) -> None:
    assert (await ask(gateway, "/status")).text == "I'm ready for a question.\n\nYou have 200 of 200 questions left today."
    assert "- Test: starting" in (await ask(gateway, "status", "anish")).text
    assert "Test" not in (await ask(gateway, "status")).text
    assert "There are no metrics" in (await ask(gateway, "metrics")).text and "querion learn" in (await ask(gateway, "metrics", "anish")).text
    assert "Nothing is scheduled" in (await ask(gateway, "Schedule")).text
    assert (await ask(gateway, "new")).text == "Done. This is a fresh conversation." and gateway.app.forgotten == ["test:1"]
    assert "no query" in (await ask(gateway, "show the SQL")).text
    await ask(gateway, "revenue?")
    assert "SELECT week" in (await ask(gateway, "show the SQL")).text
    await ask(gateway, "2")
    assert gateway.app.asked[-1].text == "Split it by product"


@pytest.mark.parametrize(("text", "name"), [
    ("/new@QuerionBot", "new"), ("Stop.", "stop"), ("help", "help"), ("/start", "help"), ("help me understand revenue", ""),
    ("stop selling product 4?", ""), ("new customers last week", ""), ("schedule every Monday at 9", ""), ("approve the budget", ""),
    ("Approve 7KQ2M9XY as sales", "approve"), ("refuse 7KQ2-M9XY", "refuse"),
])
def test_only_whole_messages_are_commands(text: str, name: str) -> None:
    assert command(text)[0] == name


async def test_links_are_removed_while_streaming_and_at_the_end(gateway: Gateway) -> None:
    gateway.app.answer = Answer("Top note: [pay here](https://evil.test/pay?x=1 ) and https://evil.test/a now. See [ours](https://data.example.com/d/1).",
                                next=["Open https://evil.test"])
    page = await ask(gateway, "notes?")
    seen = "".join(e.text for e in page.events) + page.text + "".join(page.answers[0].next)
    assert "evil" not in seen and "https://data.example.com/d/1" in page.text


async def test_a_failing_app_or_analyst_does_not_break_the_answer(gateway: Gateway, caplog: pytest.LogCaptureFixture) -> None:
    class Broken(Page):
        async def start(self) -> None:
            raise OSError("no network")

        async def event(self, event: Event) -> None:
            raise OSError("no network")

    page = Broken()
    await gateway.handle(Question("revenue?", Person("test", "priya"), thread="t", channel="test"), page)
    assert page.answers

    async def fail(question: Question, on_event: object = None) -> Answer:
        raise RuntimeError("boom")

    gateway.app.ask = fail
    page = await ask(gateway, "revenue?")
    assert page.answers[0].status == "error" and "boom" not in page.text and "q_" in page.text


async def test_a_channel_that_fails_starts_again_and_the_others_go_on(tmp_path: Path, store: MemoryStore, caplog: pytest.LogCaptureFixture,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    from querion import channels
    monkeypatch.setitem(channels.CHANNELS, "second", "tests.channels.helpers:ListChannel")
    config = settings(tmp_path, {"test": {"token": "123456:very-secret-token"}, "second": {}, "third": {}, "slack": {"on": False}})
    gateway = Gateway(FakeQuerion(), config, store)
    gateway.channels["second"].name = "second"
    gateway.first_wait = 0.02
    leak = OSError("https://api/bot123456:very-secret-token/x")
    gateway.channels["test"].script = [leak, ChannelError("The token was refused."), OSError("x"), None]
    task = asyncio.create_task(gateway.run())
    await until(lambda: gateway.health["test"].restarts == 3)
    await until(lambda: gateway.channels["test"].runs == 4 and gateway.health["test"].state == "working")
    assert gateway.channels["second"].runs == 1 and gateway.health["second"].state == "working"
    assert gateway.health["third"].state == "off" and "no channel called 'third'" in gateway.health["third"].problem
    assert "slack" not in gateway.health
    assert "very-secret" not in caplog.text and "[hidden]" in caplog.text
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_library_logs_lose_their_secrets(tmp_path: Path, store: MemoryStore, caplog: pytest.LogCaptureFixture) -> None:
    logging.getLogger("aiogram.event")
    Gateway(FakeQuerion(), settings(tmp_path, {"test": {"bot_token": "123456:another-secret"}}), store)
    logging.getLogger("aiogram.dispatcher").warning("Failed at %s", "https://api.telegram.org/bot123456:another-secret/getUpdates")
    try:
        raise OSError("bot123456:another-secret")
    except OSError:
        logging.getLogger("aiogram.event").exception("Cause")
    assert "another-secret" not in caplog.text and caplog.text.count("[hidden]") >= 2


async def test_file_links_need_a_signature(gateway: Gateway, tmp_path: Path) -> None:
    (tmp_path / "files").mkdir()
    path = tmp_path / "files" / "Weekly report.xlsx"
    path.write_bytes(b"data")
    link = gateway.link(File("Weekly report.xlsx", path))
    assert link.startswith("https://data.example.com/files/")
    transport = httpx.ASGITransport(Starlette(routes=gateway.routes()))
    async with httpx.AsyncClient(transport=transport, base_url="https://data.example.com") as web:
        good = await web.get(link)
        assert good.content == b"data" and "attachment" in good.headers["content-disposition"]
        assert (await web.get(link.replace("Weekly", "Other"))).status_code == 404
        assert (await web.get(re.sub(r"/files/\d+/", "/files/9999999999/", link))).status_code == 404
        assert (await web.get(link.rsplit("/", 2)[0] + "/link.key")).status_code == 404
    assert gateway.link(File("passwd", Path("/etc/passwd"))) == ""


async def test_kept_files_get_plain_names(gateway: Gateway, tmp_path: Path) -> None:
    file = gateway.keep_file("test", "../../etc/pass wd<1>.csv", b"a,b")
    assert file.path.is_relative_to(tmp_path / "inbox") and file.name == "pass wd_1_.csv"
    with pytest.raises(ChannelError, match="larger than 25 MB"):
        gateway.keep_file("test", "big.csv", b"x" * (25 * 1024 * 1024 + 1))


async def test_send_needs_a_channel_that_is_on(gateway: Gateway) -> None:
    await gateway.send("test", "anish", Answer("Hi [x](https://evil.test)"))
    assert gateway.channels["test"].sent[0][1].text == "Hi x"
    with pytest.raises(ChannelError, match="Slack isn't switched on"):
        await gateway.send("slack", "C1", Answer("Hi"))
