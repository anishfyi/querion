"""Asking, streaming, coming back, stopping, files and dashboards, as different people."""

from __future__ import annotations

import asyncio
import io
import json
import time
import zipfile

import pytest

from querion.config import Member, SourceSettings
from querion.mind.meaning import Metric
from querion.mind.store import Store
from querion.types import Answer, Chart, File, Person, Question, Series, Table
from querion.web import shapes, tiles, uploads

from .conftest import PASSWORD


async def read(response, *, until: int = 0) -> list[dict]:
    """The events of a stream, with their ids."""
    out, id = [], ""
    async for line in response.aiter_lines():
        if line.startswith("id: "):
            id = line[4:]
        if line.startswith("data: "):
            out.append({"id": id, **json.loads(line[6:])})
            if until and len(out) >= until:
                break
    return out


async def ask(visitor, question: str, **more) -> dict:
    got = await visitor.post("/api/ask", json={"question": question, "wait": True, **more})
    assert got.status_code == 200, got.text
    return got.json()


async def test_an_answer_arrives_piece_by_piece(start):
    site = await start(delay=0.05)
    visitor = await site.owner()
    began, first = time.monotonic(), 0.0
    async with visitor.stream("POST", "/api/ask", json={"question": "Revenue by week"}, headers={"accept": "text/event-stream"}) as got:
        assert got.headers["content-type"].startswith("text/event-stream")
        kinds = []
        async for line in got.aiter_lines():
            if line.startswith("data: "):
                first = first or time.monotonic() - began
                kinds.append(json.loads(line[6:])["kind"])
    whole = time.monotonic() - began
    assert first < whole / 2
    assert kinds[0] == "status" and kinds[-1] == "answer" and {"query", "text", "chart"} <= set(kinds)


async def test_a_page_that_lost_its_connection_gets_what_it_missed(start):
    site = await start(delay=0.03)
    visitor = await site.owner()
    started = (await visitor.post("/api/ask", json={"question": "Revenue by week"})).json()
    path = f"/api/answers/{started['id']}/events"
    async with visitor.stream("GET", path) as got:
        before = await read(got, until=3)
    after_ = []
    async with visitor.stream("GET", path, headers={"last-event-id": before[-1]["id"]}) as got:
        after_ = await read(got)
    async with visitor.stream("GET", path) as got:
        whole = await read(got)
    assert before + after_ == whole and whole[-1]["kind"] == "answer"
    kept = (await visitor.get(f"/api/threads/{started['thread']}")).json()["answers"][0]
    assert kept == whole[-1]["data"] and kept["status"] == "done"


async def test_the_work_goes_on_when_the_page_is_closed(start):
    site = await start(delay=0.03)
    visitor = await site.owner()
    async with visitor.stream("POST", "/api/ask", json={"question": "Revenue by week"}, headers={"accept": "text/event-stream"}) as got:
        await read(got, until=2)
    for _ in range(100):
        found = (await visitor.get("/api/threads")).json()["threads"]
        if not found[0]["working"]:
            break
        await asyncio.sleep(0.05)
    assert (await visitor.get(f"/api/threads/{found[0]['id']}")).json()["answers"][0]["status"] == "done"


async def test_stop_ends_the_answer(here):
    visitor = await here.owner()
    started = (await visitor.post("/api/ask", json={"question": "wait for me"})).json()
    async with visitor.stream("GET", f"/api/answers/{started['id']}/events") as got:
        await read(got, until=2)
    again = await visitor.post("/api/ask", json={"question": "and this", "thread": started["thread"]})
    assert again.status_code == 409
    assert (await visitor.post(f"/api/answers/{started['id']}/stop")).json() == {"stopped": True}
    assert (await visitor.get(f"/api/answers/{started['id']}")).json()["status"] == "stopped"
    assert (await visitor.post(f"/api/answers/{started['id']}/stop")).json() == {"stopped": False}


async def test_a_failure_shows_no_detail_and_the_log_hides_the_password(here, caplog):
    visitor = await here.owner()
    got = await ask(visitor, "break it")
    assert got["status"] == "error" and "hunter2" not in json.dumps(got) and "postgres" not in json.dumps(got)
    assert "RuntimeError" in caplog.text and "hunter2" not in caplog.text


async def test_limits_on_questions(start):
    site = await start()
    site.app.config.limits.per_day = 3
    visitor = await site.owner()
    assert (await visitor.post("/api/ask", json={"question": "  "})).status_code == 400
    assert (await visitor.post("/api/ask", json={"question": "x" * 9000})).status_code == 413
    assert (await visitor.post("/api/ask", json={"question": "x", "role": "owner"})).status_code == 400
    for _ in range(3):
        await ask(visitor, "Revenue by week")
    got = await visitor.post("/api/ask", json={"question": "one more"})
    assert got.status_code == 429 and "3 questions" in got.json()["error"]
    assert (await visitor.get("/api/me")).json()["left"] == 0


async def test_deleting_conversations_gives_no_more_questions(there):
    there.app.config.limits.per_day = 2
    visitor, got = await there.member("vikram", "sales"), []
    for _ in range(4):
        answer = await visitor.post("/api/ask", json={"question": "Revenue by week", "wait": True})
        got.append(answer.status_code)
        for thread in (await visitor.get("/api/threads")).json()["threads"]:
            assert (await visitor.delete(f"/api/threads/{thread['id']}")).status_code == 200
    assert got == [200, 200, 429, 429] and (await visitor.get("/api/me")).json()["left"] == 0
    owner = await there.sign_in("owner", PASSWORD)
    assert (await owner.get("/api/me")).json()["left"] == 2


async def test_one_person_has_one_limit_on_the_page_and_in_the_chat_apps(start, tmp_path):
    """The settings say that Asha on Slack and asha on the page are the same person. A name alone wouldn't."""
    from querion.channels.gateway import Gateway
    site = await start(password=PASSWORD)
    app = site.app
    app.config.limits.per_day = 3
    app.config.members.append(Member("Asha", "sales", {"web": "asha", "slack": "U1"}))
    app.store = Store.from_config(app.config)
    await app.store.open()
    asha, vikram = await site.member("asha", "sales"), await site.member("vikram", "sales")
    slack = Person("slack", "U1", "Asha", "sales")
    await app.store.log_answer(Question("How are sales?", slack), Answer("Good."))
    assert (await asha.get("/api/me")).json()["left"] == 2 and (await vikram.get("/api/me")).json()["left"] == 3
    for _ in range(2):
        question = await ask(asha, "Revenue by week")
        await app.store.log_answer(Question(question["question"], Person("web", "asha", "Asha", "sales")), Answer("Good."))     # as the app does
    assert (await asha.post("/api/ask", json={"question": "One more"})).status_code == 429
    gateway = Gateway(app, app.config, app.store)
    assert await gateway.used(slack) == 3 and await gateway.used(Person("slack", "U2", "Asha", "sales")) == 0


async def test_only_so_many_answers_at_once(here):
    visitor = await here.owner()
    made = [(await visitor.post("/api/ask", json={"question": "wait"})).json() for _ in range(4)]
    assert (await visitor.post("/api/ask", json={"question": "wait"})).status_code == 429
    here.app.halt.set()
    for one in made:
        await visitor.post(f"/api/answers/{one['id']}/stop")


async def test_people_see_only_what_is_theirs(there):
    owner, other = await there.sign_in("owner", PASSWORD), await there.member("vikram", "sales")
    mine = await ask(owner, "Which products sold most?")
    file = (await owner.post("/api/files?name=a.csv", content=b"a,b\n1,2\n")).json()
    assert (await other.get("/api/threads")).json()["threads"] == []
    for method, path in (
        ("GET", f"/api/answers/{mine['id']}"), ("GET", f"/api/answers/{mine['id']}/events"), ("GET", f"/api/threads/{mine['thread']}"),
        ("DELETE", f"/api/threads/{mine['thread']}"), ("GET", f"/files/{file['id']}"), ("GET", f"/api/answers/{mine['id']}/tables/t2.csv"),
        ("POST", f"/api/answers/{mine['id']}/make"),
    ):
        got = await other.request(method, path, **({"json": {"kind": "dashboard"}} if method == "POST" else {}))
        assert got.status_code == 404, (method, path, got.status_code)
    assert (await other.post("/api/ask", json={"question": "x", "thread": mine["thread"]})).status_code == 404
    assert (await other.post("/api/ask", json={"question": "x", "files": [file["id"]]})).status_code == 400
    assert there.app.asked[0].person.role == "owner"


async def test_a_dashboard_runs_its_queries_as_the_person_who_looks(there):
    owner, sales = await there.sign_in("owner", PASSWORD), await there.member("vikram", "sales")
    shop = there.app.library.shelves["shop"].source
    boards = {}
    for name, question in (("open", "Which products sold most?"), ("secret", "Who has which salary?")):
        answer = await ask(owner, question)
        boards[name] = (await owner.post(f"/api/answers/{answer['id']}/make", json={"kind": "dashboard"})).json()["dashboard"]
    assert (await sales.get(f"/api/dashboards/{boards['open']}")).status_code == 404            # not shared yet
    for id in boards.values():
        assert (await owner.patch(f"/api/dashboards/{id}", json={"shared": True})).status_code == 200
    shop.ran.clear()
    seen = (await sales.get(f"/api/dashboards/{boards['open']}/tiles/0")).json()
    assert seen["chart"]["kind"] == "bar" and seen["chart"]["x"][0] == "Indigo throw" and len(shop.ran) == 1
    hidden = (await sales.get(f"/api/dashboards/{boards['secret']}/tiles/0")).json()
    assert "Your role" in hidden["error"] and "salar" not in hidden["error"].lower() and len(shop.ran) == 1
    frame = (await sales.get(f"/api/dashboards/{boards['secret']}")).json()
    assert "SELECT" not in json.dumps(frame) and [t["title"] for t in frame["tiles"]] == ["Not for your role"] and hidden["title"] == "Not for your role"
    assert [t["title"] for t in (await sales.get(f"/api/dashboards/{boards['open']}")).json()["tiles"]] == [seen["title"]] != ["Not for your role"]
    assert (await owner.get(f"/api/dashboards/{boards['secret']}/tiles/0")).json()["table"]["rows"][0] == ["Asha", 90000]
    for change in ({"title": "x"}, {"tiles": [0]}):
        assert (await sales.patch(f"/api/dashboards/{boards['open']}", json=change)).status_code == 403
    assert (await sales.delete(f"/api/dashboards/{boards['open']}")).status_code == 403


async def test_a_dashboard_shows_fresh_numbers(here):
    visitor = await here.owner()
    answer = await ask(visitor, "Which products sold most?")
    board = (await visitor.post(f"/api/answers/{answer['id']}/make", json={"kind": "dashboard"})).json()["dashboard"]
    here.app.library.shelves["shop"].source.db.execute("INSERT INTO orders VALUES ('2026-12-14', 'Silk stole', 5000000)")
    here.app.library._recent.clear()            # results are reused for a few seconds
    tile = (await visitor.get(f"/api/dashboards/{board}/tiles/0")).json()
    assert tile["chart"]["x"][0] == "Silk stole" and tile["chart"]["series"][0]["values"][0] == 5000000


async def test_files_are_taken_and_given_back(here):
    visitor = await here.owner()
    raw = "name,amount\nAsha,12\n".encode("utf-8-sig")
    kept = (await visitor.post("/api/files", params={"name": "../../etc/sales \"dec\".csv"}, content=raw)).json()
    assert kept["name"] == "sales dec .csv"
    await ask(visitor, "What is in this file?", files=[kept["id"]])
    given = here.app.asked[-1].files[0]
    assert given.path.read_bytes() == raw and given.path.is_relative_to(here.app.config.home)
    got = await visitor.get(f"/files/{kept['id']}")
    assert got.content == raw and got.headers["content-disposition"].startswith("attachment;")
    thread = here.app.asked[-1].thread
    assert (await visitor.delete(f"/api/threads/{thread}")).status_code == 200
    assert not given.path.exists() and (await visitor.get(f"/files/{kept['id']}")).status_code == 404
    assert here.app.forgotten == [thread]


def _book(names: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as book:
        for name, value in names.items():
            book.writestr(name, value)
    return out.getvalue()


async def test_files_that_are_not_tables_are_refused(here, monkeypatch):
    visitor = await here.owner()

    async def send(name: str, content: bytes) -> tuple[int, str]:
        got = await visitor.post("/api/files", params={"name": name}, content=content)
        return got.status_code, got.json().get("error", "")
    assert (await send("run.sh", b"echo"))[0] == 415
    assert (await send("old.xls", b"\xd0\xcf"))[0] == 415
    assert (await send("a.xlsx", b"not a zip"))[0] == 415
    assert (await send("a.xlsx", _book({"word/document.xml": b"x"})))[0] == 415
    assert (await send("a.csv", b"\x00\x01\x02"))[0] == 415
    assert (await send("a.csv", b""))[0] == 400
    assert (await send("ok.xlsx", _book({"xl/workbook.xml": b"<x/>"})))[0] == 200
    code, words = await send("bomb.xlsx", _book({"xl/workbook.xml": b"0" * 50_000_000}))
    assert code == 415 and words.startswith("bomb.xlsx"), words
    monkeypatch.setattr(uploads, "LIMIT", 1000)
    assert (await send("big.csv", b"a,b\n" * 500))[0] == 413
    left = [p for p in here.app.config.home.joinpath("uploads").rglob("*") if p.is_file()]
    assert len(left) == 1                       # nothing stays behind when a file is refused


async def test_the_room_of_one_person_ends(here, monkeypatch):
    monkeypatch.setattr(uploads, "EACH_PERSON", 100)
    visitor = await here.owner()
    assert (await visitor.post("/api/files?name=a.csv", content=b"a" * 80)).status_code == 200
    assert (await visitor.post("/api/files?name=a.csv", content=b"a" * 30)).status_code == 413


async def test_a_table_as_csv_can_not_start_a_formula(here):
    visitor = await here.owner()
    answer = await ask(visitor, "something odd")
    got = await visitor.get(f"/api/answers/{answer['id']}/tables/t5.csv")
    assert got.headers["content-type"].startswith("text/csv")
    assert "'=HYPERLINK" in got.text and "\n=HYPERLINK" not in got.text and '\n"=HYPERLINK' not in got.text


async def test_an_owner_confirms_exactly_the_draft_they_saw(there):
    owner, known = await there.sign_in("owner", PASSWORD), there.app.meaning
    seen = (await owner.get("/api/metrics")).json()["drafts"]
    draft = next(d for d in seen if d["name"] == "Best week")
    held = next(m for m in known.metrics if m.name == "Best week")
    assert draft["item"]["sql"] == held.sql and not held.confirmed
    where = f"/api/drafts/{draft['id']}"
    for wrong in ({}, {"hash": ""}, {"hash": "0" * 64}):
        assert (await owner.post(where, json={**wrong, "keep": True})).status_code == 409
    right, held.sql = held.sql, "SELECT 1 AS value"                      # somebody changes it while the page is open
    assert (await owner.post(where, json={"hash": draft["hash"], "keep": True})).status_code == 409 and not held.confirmed
    held.sql = right
    assert (await owner.post(where, json={"hash": draft["hash"], "keep": True})).status_code == 200
    assert next(m for m in known.metrics if m.name == "Best week").confirmed and "confirmed: true" in known.path.read_text()
    assert (await owner.post(where, json={"hash": draft["hash"], "keep": True})).status_code == 404


async def test_what_was_said_in_a_chat_waits_with_all_that_it_would_change(there):
    owner, sales, known = await there.sign_in("owner", PASSWORD), await there.member("vikram", "sales"), there.app.meaning
    old = next(m for m in known.metrics if m.name == "Revenue").sql
    known.propose("metric", {"name": "Revenue", "sql": "SELECT SUM(amount) / 2 AS value FROM orders"}, by="Vikram", said="Revenue is half of it")
    known.propose("term", {"word": "VIP", "means": "spent more than \u202e000,01\u202c rupees"}, by="Vikram")
    revenue, vip = (d for d in (await owner.get("/api/metrics")).json()["drafts"] if d.get("by"))
    assert revenue["old"]["sql"] == old and revenue["item"]["sql"].startswith("SELECT SUM(amount) / 2") and revenue["said"] == "Revenue is half of it"
    assert revenue["item"]["about"] == revenue["old"]["about"]                      # it keeps the rest, and the page says so
    assert vip["item"]["means"] == "spent more than [U+202E]000,01[U+202C] rupees"  # the letters that turn a text around are shown
    assert (await sales.get("/api/metrics")).json()["drafts"] == []
    assert (await sales.post(f"/api/drafts/{vip['id']}", json={"hash": vip["hash"], "keep": True})).status_code == 403
    known.proposed[0].item["sql"] = "SELECT 0 AS value"
    assert (await owner.post(f"/api/drafts/{revenue['id']}", json={"hash": revenue["hash"], "keep": True})).status_code == 409
    assert next(m for m in known.metrics if m.name == "Revenue").sql == old
    assert (await owner.post(f"/api/drafts/{vip['id']}", json={"hash": vip["hash"], "keep": False})).status_code == 200
    assert not known.terms or all(t.word != "VIP" for t in known.terms)


async def test_an_edited_metric_is_the_one_that_was_opened(there):
    owner = await there.sign_in("owner", PASSWORD)
    async def mark(name):
        return next(m["hash"] for m in (await owner.get("/api/metrics")).json()["metrics"] if m["name"] == name)
    assert (await owner.patch("/api/metrics/Best week", json={"confirmed": True})).status_code == 409
    seen = await mark("Best week")
    got = await owner.patch("/api/metrics/Best week", json={"confirmed": True, "about": "By revenue", "hash": seen})
    assert got.json()["confirmed"] is True and "By revenue" in there.app.meaning.path.read_text()
    assert (await owner.patch("/api/metrics/Best week", json={"about": "Other", "hash": seen})).status_code == 409
    assert (await owner.patch("/api/metrics/Best week", json={"about": "Other", "hash": got.json()["hash"]})).status_code == 200
    for bad in ({"good": "sideways"}, {"synonyms": [1]}, {"name": "x"}, {"confirmed": "yes"}):
        assert (await owner.patch("/api/metrics/Revenue", json={**bad, "hash": await mark("Revenue")})).status_code == 400
    assert (await owner.patch("/api/metrics/None", json={"unit": "%"})).status_code == 404


async def test_people_see_only_the_metrics_their_role_could_run(there):
    owner, sales = await there.sign_in("owner", PASSWORD), await there.member("vikram", "sales")
    assert [m["name"] for m in (await owner.get("/api/metrics")).json()["metrics"]] == ["Revenue", "Best week", "Payroll"]
    seen = (await sales.get("/api/metrics")).json()
    assert [m["name"] for m in seen["metrics"]] == ["Revenue", "Best week"] and seen["metrics"][0]["about"]
    assert "sql" not in seen["metrics"][0] and "Payroll" not in json.dumps(seen)


async def test_sources_and_reports_are_shown_by_role(there):
    config, library = there.app.config, there.app.library
    config.sources.append(SourceSettings("payroll", "postgres", {"about": "Salaries and bonuses"}))
    config.roles["sales"].sources = ["shop"]
    config.schedules = [
        {"name": "Salaries for the board", "when": "every Monday at 9:00", "to": "slack:#board"},
        {"name": "Sales of the week", "when": "every Monday at 9:00", "to": "slack:#sales", "role": "sales"},
    ]
    library.shelves["shop"].fault = "FATAL: no pg_hba.conf entry for host 10.1.2.3, column salary"
    owner, sales = await there.sign_in("owner", PASSWORD), await there.member("vikram", "sales")
    checked = (await owner.post("/api/sources/shop/check")).json()
    assert checked["can_write"] is True

    all_ = (await owner.get("/api/sources")).json()["sources"]
    assert [s["name"] for s in all_] == ["shop", "payroll"] and "pg_hba" in all_[0]["fault"] and all_[0]["tables"] == 2
    seen = (await sales.get("/api/sources")).json()["sources"]
    assert [(s["name"], s["tables"]) for s in seen] == [("shop", 1)] and set(seen[0]["check"]) == {"ok", "at"}
    assert "pg_hba" not in seen[0]["fault"] and seen[0]["fault"]
    assert (await sales.get("/api/me")).json()["sources"] == ["shop"]
    assert (await owner.get("/api/me")).json()["sources"] == ["shop", "payroll"]

    assert [s["what"] for s in (await owner.get("/api/schedules")).json()["schedules"]] == ["Salaries for the board", "Sales of the week"]
    assert [s["what"] for s in (await sales.get("/api/schedules")).json()["schedules"]] == ["Sales of the week"]


async def test_a_link_serves_only_the_file_it_was_made_for(there):
    """The analyst names a file by its title. The next one with that title must not come out of the first link."""
    visitor, folder = await there.sign_in("owner", PASSWORD), there.app.config.home / "files" / "w_1"
    folder.mkdir(parents=True)
    links = []
    for words in ("deck of the first question", "deck of the second"):
        path = folder / "report.pptx"
        path.write_text(words)
        there.app.answer_with = Answer("Here is the deck.", files=[File("report.pptx", path)])
        links.append((await ask(visitor, "make a deck"))["files"][0]["id"])
    got = [(await visitor.get(f"/files/{id}")).text for id in links]
    assert got == ["deck of the first question", "deck of the second"]


@pytest.mark.parametrize(("quota", "sent", "kept", "refused"), [(2500, 12, 2, 413), (10**6, 7, 5, 429)])
async def test_files_sent_at_the_same_moment_share_one_quota(there, monkeypatch, quota, sent, kept, refused):
    monkeypatch.setattr(uploads, "LIMIT", 1000)
    monkeypatch.setattr(uploads, "EACH_PERSON", quota)
    visitor, gate = await there.member("vikram", "sales"), asyncio.Event()

    async def send(i):
        async def slowly():
            yield b"a,b\n"
            await gate.wait()
            yield b"1,2\n" * 200
        return (await visitor.post("/api/files", params={"name": f"{i}.csv"}, content=slowly())).status_code
    sending = [asyncio.create_task(send(i)) for i in range(sent)]
    await asyncio.sleep(0.5)
    gate.set()
    got = await asyncio.gather(*sending)
    assert got.count(200) == kept and got.count(refused) == sent - kept and there.hall.keep.sent_bytes("vikram") <= quota
    assert len([p for p in there.hall.keep.uploads.rglob("*")]) == 2 * kept and not there.hall.incoming["vikram"]     # files, each in its folder


async def test_nothing_of_a_file_is_left_when_its_conversation_goes(there):
    visitor, made = await there.sign_in("owner", PASSWORD), there.hall.keep.made
    answer = await ask(visitor, "How are sales?")
    assert (await visitor.post(f"/api/answers/{answer['id']}/make", json={"kind": "excel"})).status_code == 200
    assert len(list(made.iterdir())) == 1 and len(list(made.rglob("*.xlsx"))) == 1
    await visitor.delete(f"/api/threads/{answer['thread']}")
    assert not list(made.iterdir())


async def test_the_words_of_a_fault_go_to_the_log_and_not_to_the_page(there, caplog):
    visitor = await there.member("vikram", "sales")
    there.app.answer_with = Answer("Something went wrong on my side.", "error", notes=["UndefinedColumn: customers.phone at postgresql://q:hunter2@db"])
    got = await ask(visitor, "How are sales?")
    kept = (await visitor.get(f"/api/threads/{got['thread']}")).text
    assert got["status"] == "error" and "phone" not in json.dumps(got) + kept
    assert "customers.phone" in caplog.text and "hunter2" not in caplog.text


async def test_a_power_bi_file_carries_only_the_metrics_of_its_reader(there):
    a_head = "SELECT SUM(total) / (SELECT COUNT(*) FROM salaries) FROM orders"
    there.app.meaning.metrics.insert(0, Metric("Revenue a head", "Revenue for each of the staff", "shop", a_head, "₹", synonyms=["revenue"]))
    for visitor, manages in ((await there.sign_in("owner", PASSWORD), True), (await there.member("vikram", "sales"), False)):
        answer = await ask(visitor, "How are sales?")
        made = await visitor.post(f"/api/answers/{answer['id']}/make", json={"kind": "powerbi"})
        assert made.status_code == 200, made.text
        got = await visitor.get(f"/files/{made.json()['file']['id']}")
        with zipfile.ZipFile(io.BytesIO(got.content)) as project:
            written = "".join(project.read(n).decode("utf-8", "replace") for n in project.namelist())
        assert "measure" in written and ("salaries" in written or "a head" in written) is manages


async def test_sources_say_when_a_login_can_write(here):
    visitor = await here.owner()
    assert (await visitor.get("/api/sources")).json()["sources"][0]["tables"] == 2
    assert (await visitor.post("/api/sources/shop/check")).json()["can_write"] is True
    assert (await visitor.get("/api/sources")).json()["sources"][0]["check"]["can_write"] is True
    assert (await visitor.post("/api/sources/other/check")).status_code == 404


# Shapes that need no server

def test_big_and_odd_values_reach_the_page_as_they_are():
    import datetime as dt
    from decimal import Decimal
    made = shapes.table(Table(["a"], [[2**60], [Decimal("12.10")], [float("nan")], [dt.date(2026, 12, 1)], [b"\x00"], [None], [True]]))
    sent = json.loads(json.dumps(made, allow_nan=False))["rows"]
    assert sent[0] == [str(2**60)] or sent[0] == [2**60]
    assert sent[3] == ["2026-12-01"] and sent[5] == [None] and sent[2] == [None]


@pytest.mark.parametrize("kind", ["line", "column", "bar", "pie"])
def test_a_saved_chart_finds_its_columns_again(kind):
    table = Table(["month", "online", "store"], [["Jan", 1, 5], ["Feb", 2, 6]], id="t1")
    chart = Chart(kind, "x", ["Jan", "Feb"], [Series("Online", [1, 2]), Series("Store", [5, 6])], unit="₹", table="t1")
    how = tiles.binding(shapes.chart(chart), shapes.table(table))
    fresh = Table(["month", "online", "store"], [["Jan", 1, 5], ["Feb", 2, 6], ["Mar", 3, 7]])
    drawn = tiles.draw(shapes.chart(chart), how, fresh)
    assert list(drawn.x) == ["Jan", "Feb", "Mar"] and [s.values for s in drawn.series] == [[1, 2, 3], [5, 6, 7]]


def test_a_saved_chart_with_one_row_for_each_point_and_series():
    table = Table(["month", "channel", "total"], [["Jan", "Online", 1], ["Jan", "Store", 5], ["Feb", "Online", 2], ["Feb", "Store", 6]], id="t1")
    chart = Chart("line", "x", ["Jan", "Feb"], [Series("Online", [1, 2]), Series("Store", [5, 6])], table="t1")
    how = tiles.binding(shapes.chart(chart), shapes.table(table))
    table.rows += [["Mar", "Online", 3]]
    drawn = tiles.draw(shapes.chart(chart), how, table)
    assert [s.values for s in drawn.series] == [[1, 2, 3], [5, 6, None]]


def test_a_sum_loses_its_rounding_noise_and_nothing_else():
    assert [shapes.cell(v) for v in (509999.99999999994, 0.1 + 0.2, 12.5, -1e-9, float("nan"))] == [510000.0, 0.3, 12.5, -1e-9, None]
