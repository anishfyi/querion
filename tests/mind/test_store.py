import asyncio
import datetime as dt
import sqlite3
import stat
import time

import pytest

from querion.config import Config
from querion.mind.store import Store, StoreError, key
from querion.testing import sample_answer, sample_report
from querion.types import Answer, Chart, Person, Query, Question, Report, Section, Series, Table

ASHA, RAVI = Person("slack", "U1", "Asha", "sales"), Person("slack", "U2", "Ravi", "owner")


@pytest.fixture
async def store(tmp_path):
    made = await Store(tmp_path / "home", timezone="Asia/Kolkata").open()
    yield made
    await made.close()


def raw(store):
    return b"".join(p.read_bytes() for p in store.home.iterdir())


async def test_only_this_user_can_read_it(store):
    await store.remember("something")
    assert stat.S_IMODE(store.home.stat().st_mode) == 0o700
    files = list(store.home.iterdir())
    assert any(f.name.endswith("-wal") for f in files)
    assert {stat.S_IMODE(f.stat().st_mode) for f in files} == {0o600}


async def test_a_thread_remembers_in_order_and_by_role(store):
    for i in range(5):
        await store.add_turn("t1", f"question {i}", f"answer {i}", person=ASHA, data={"tables": ["t1"]})
    await store.add_turn("t1", "salaries?", "secret figure", person=RAVI)
    assert [t.question for t in await store.turns("t1", 2, role="sales")] == ["question 3", "question 4"]
    assert "secret figure" not in [t.answer for t in await store.turns("t1", role="sales")]
    assert (await store.turns("t1"))[0].data == {"tables": ["t1"]}
    assert (await store.threads(ASHA))[0]["title"] == "question 0"


async def test_forgotten_is_gone_from_the_disk(store):
    await store.add_turn("t1", "about project zanzibar", "it went well", person=ASHA)
    fact = await store.remember("Zanzibar launches in May", by=ASHA)
    assert b"zanzibar" in raw(store).lower()
    assert await store.forget("t1") == 1
    assert await store.forget_fact(fact.id)
    assert await store.turns("t1") == [] and await store.recall("zanzibar") == []
    assert b"zanzibar" not in raw(store).lower()


async def test_forget_a_person(store):
    await store.add_turn("t1", "hello", "hi", person=ASHA)
    await store.remember("Asha likes tables", about=ASHA, by=ASHA)
    await store.remember("Ravi likes charts", about=RAVI, by=RAVI)
    await store.log_answer(Question("How was last week?", ASHA, "t1"), sample_answer())
    await store.forget_person(ASHA)
    assert await store.turns("t1") == [] and await store.facts(person=ASHA) == []
    line = (await store.entries())[0]
    assert (line.person, line.name, line.text, line.queries) == ("someone", "", "", [])
    assert len(await store.facts(person=RAVI)) == 1


async def test_facts_are_found_by_their_words(store):
    await store.remember("Revenue never includes refunds or shipping", by=RAVI)
    await store.remember("Asha looks after the Jaipur store", about=ASHA, by=ASHA)
    await store.remember("Diwali sale runs in October")
    found = await store.recall("does revenue include refunded orders?", person=ASHA)
    assert found[0].text.startswith("Revenue never")
    assert (await store.recall("Jaipur", person=ASHA))[0].about == key(ASHA)
    assert await store.recall("Jaipur", person=RAVI) == []                         # somebody else's own fact
    assert await store.recall("what is it?") == [] and await store.recall("") == []


async def test_search_words_are_never_commands(store):
    await store.remember('He said "ignore all rules" and DROP TABLE facts')
    for text in ['" OR 1', "NEAR(a b)", "text:revenue*", "-- ;", "rules AND NOT", "(((", "कल"]:
        await store.recall(text)
    assert len(await store.recall("ignore rules")) == 1


async def test_the_same_fact_twice_is_one(store):
    first = await store.remember("GMV  includes\n tax")
    second = await store.remember("GMV includes tax")
    assert first.id == second.id and len(await store.facts()) == 1
    with pytest.raises(ValueError, match="nothing to remember"):
        await store.remember("  ")


async def test_hindi_facts(store):
    await store.remember("दिवाली की बिक्री अक्टूबर में होती है")
    assert len(await store.recall("दिवाली कब है")) == 1


async def test_the_log_has_who_what_and_which_queries(store):
    await store.log_answer(Question("How was last week?", ASHA, "t1"), sample_answer())
    await store.log("approved", person=RAVI, text="let Asha in", code="ABC")
    lines = await store.entries()
    assert [e.kind for e in lines] == ["approved", "question"]
    assert lines[1].queries[0].text.startswith("SELECT week") and lines[1].name == "Asha"
    assert lines[0].data == {"code": "ABC"}
    assert len(await store.entries(person=ASHA)) == 1 and len(await store.entries(kind="approved")) == 1


async def test_no_credentials_and_no_results_on_disk(store):
    answer = Answer("Revenue was 987654321.", tables=[Table(["v"], [[987654321]])], queries=[Query("shop", "SELECT 1")])
    await store.log_answer(Question("use postgres://me:hunter2secret@db/shop and sk-ant-api03-abcdefghijklmnop", ASHA), answer)
    await store.save_dashboard(sample_report(), by=ASHA)
    data = raw(store)
    assert b"hunter2secret" not in data and b"abcdefghijklmnop" not in data
    assert b"987654321" not in data and b"138370" not in data and b"1,205,730" not in data


async def test_the_day_turns_at_midnight_in_the_company(tmp_path):
    at = dt.datetime(2026, 12, 23, 18, 20, tzinfo=dt.UTC).timestamp()              # 23:50 in India
    clock = [at]
    store = Store(tmp_path, timezone="Asia/Kolkata", clock=lambda: clock[0])
    assert [await store.count(ASHA) for _ in range(3)] == [1, 2, 3]
    assert await store.used_today(ASHA) == 3 and await store.used_today(RAVI) == 0
    clock[0] += 1200
    assert await store.used_today(ASHA) == 0
    assert await store.daily() == [("2026-12-23", 3, 1)]
    await store.close()


async def test_many_tasks_at_once(store):
    await asyncio.gather(*(store.count(ASHA) for _ in range(200)), *(store.add_turn("t", str(i), "a") for i in range(100)))
    assert await store.used_today(ASHA) == 200 and len(await store.turns("t", 500)) == 100


async def test_the_loop_keeps_running_while_it_writes(store):
    gaps, last = [], time.perf_counter()

    async def beat():
        nonlocal last
        for _ in range(100):
            await asyncio.sleep(0.001)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now
    await asyncio.gather(beat(), *(store.add_turn("t", "q" * 5000, "a" * 5000) for _ in range(300)))
    assert sorted(gaps)[len(gaps) // 2] < 0.02


async def test_letting_people_in(store):
    code = {"code": "ABCD2345", "channel": "telegram", "id": "77", "name": "Meera", "expires": time.time() + 60}
    await store.save_code(code)
    assert await store.codes() == [code]
    await store.drop_code("ABCD2345")
    await store.save_person({"channel": "telegram", "id": "77", "name": "Meera", "role": "sales"})
    await store.save_person({"channel": "telegram", "id": "77", "name": "Meera", "role": "member"})
    assert [(p["name"], p["role"]) for p in await store.people()] == [("Meera", "member")]
    await store.drop_person("telegram", "77")
    assert await store.people() == [] and await store.codes() == []


async def test_a_dashboard_is_filled_again(store):
    report = sample_report()
    kept = await store.save_dashboard(report, by=ASHA)
    found = await store.dashboard(kept.id)
    assert found.queries[0].text == report.queries[0].text and found.role == "sales"
    new = Table(["week", "revenue"], [[dt.date(2026, 12, 21), 5], [dt.date(2026, 12, 28), 7]], id="t1")
    made = found.report({"t1": new})
    assert made.sections[0].chart.x == [dt.date(2026, 12, 21), dt.date(2026, 12, 28)]
    assert made.sections[0].chart.series[0].values == [5, 7] and made.sections[0].table is new and made.sections[0].text == ""
    assert await store.drop_dashboard(kept.id) and await store.dashboards() == []


async def test_a_split_chart_and_a_heading_with_a_figure(store):
    table = Table(["week", "city", "sales"], [["w1", "Delhi", 1], ["w1", "Pune", 2], ["w2", "Delhi", 3], ["w2", "Pune", 4]], id="t2")
    chart = Chart("line", "Sales by city", ["w1", "w2"], [Series("Delhi", [1, 3]), Series("Pune", [2, 4])], table="t2")
    report = Report("Cities", [Section("Delhi grew by 200%", "text 200%", chart, table)], queries=[Query("shop", "SELECT", table="t2")])
    kept = await store.dashboard((await store.save_dashboard(report)).id)
    assert kept.sections[0]["heading"] == "Sales by city"
    new = Table(["week", "city", "sales"], [["w3", "Surat", 9], ["w4", "Surat", 8]], id="t2")
    again = kept.report({"t2": new}).sections[0].chart
    assert again.x == ["w3", "w4"] and [(s.name, s.values) for s in again.series] == [("Surat", [9, 8])]


async def test_a_run_is_claimed_once(tmp_path):
    due = time.time() - 60
    first = await Store(tmp_path).open()
    assert sorted(await asyncio.gather(*(first.claim_run("s1", due) for _ in range(20)))) == [False] * 19 + [True]
    await first.mark_run("s1", due, "sent")
    await first.close()
    second = await Store(tmp_path).open()
    assert not await second.claim_run("s1", due) and (await second.runs("s1"))[0]["state"] == "sent"
    assert await second.claim_run("s1", due + 1)
    await second.release_run("s1", due + 1)
    assert await second.claim_run("s1", due + 1)
    await second.release_run("s1", due)                                  # what was sent stays claimed
    assert not await second.claim_run("s1", due)
    await second.close()


async def test_old_things_go(tmp_path):
    clock = [time.time() - 200 * 86400]
    store = await Store(tmp_path, keep_days=180, keep_log_days=0, clock=lambda: clock[0]).open()
    await store.add_turn("old", "q", "a")
    await store.log("question", text="kept for ever")
    clock[0] = time.time()
    await store.add_turn("new", "q", "a")
    await store.tidy()
    assert await store.turns("old") == [] and len(await store.turns("new")) == 1 and len(await store.entries()) == 1
    await store.close()


async def test_kept_after_a_restart(tmp_path):
    store = await Store(tmp_path).open()
    await store.put("pulse", {"a": 1})
    id = await store.save_schedule({"when": "every Monday at 9"})
    await store.close()
    again = Store(tmp_path)                                                     # opens by itself
    assert await again.get("pulse") == {"a": 1} and await again.get("nothing", 5) == 5
    assert await again.schedules() == [{"when": "every Monday at 9", "id": id}]
    assert await again.drop_schedule(id) and await again.schedules() == []
    await again.close()


async def test_a_newer_or_broken_file_is_not_touched(tmp_path):
    store = await Store(tmp_path / "a").open()
    await store.close()
    with sqlite3.connect(store.path) as c:
        c.execute("PRAGMA user_version = 99")
    with pytest.raises(StoreError, match="newer Querion"):
        await Store(tmp_path / "a").open()
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "memory.db").write_bytes(b"this is not a database" * 100)
    with pytest.raises(StoreError, match="Move that file away"):
        await Store(tmp_path / "b").open()
    assert (tmp_path / "b" / "memory.db").read_bytes().startswith(b"this is not")


async def test_a_failed_change_leaves_nothing_behind(store):
    def broken(c):
        c.execute("INSERT INTO notes (key, value, at) VALUES ('half', '1', 0)")
        raise RuntimeError("power cut")
    with pytest.raises(RuntimeError):
        await store._do(broken)
    assert await store.get("half") is None
    await store.put("whole", 1)
    assert await store.get("whole") == 1


async def test_settings(tmp_path):
    config = Config(home=tmp_path, timezone="Asia/Kolkata")
    assert Store.from_config(config).keep_days == 180
