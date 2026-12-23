"""The channels together with the parts around them: the real web server, the real store and the command line."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from querion.app import Querion
from querion.channels.gateway import Gateway, Where
from querion.config import Config, Member
from querion.library import Library
from querion.mind.store import Store
from querion.server import create
from querion.testing import FakeQuerion
from querion.types import File, Person, Question
from querion.web.lock import hash_password
from tests.channels.fake_meta import VERIFY, FakeMeta
from tests.channels.fake_teams import BOT_TOKEN, CLIENT, TENANT
from tests.channels.helpers import MemoryStore, Page, ask, running, settings, until
from tests.core.stand_ins import Bench, Script, Shop
from tests.core.stand_ins import config as stand_in_config


def command(home: Path, *words: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "querion.cli", *words], cwd=home, capture_output=True, text=True, timeout=60,
                          env={"PATH": os.environ["PATH"], "HOME": str(home), "NO_COLOR": "1"})


async def test_a_code_is_approved_from_the_command_line(tmp_path: Path) -> None:
    said = {"company": "Acme", "home": str(tmp_path / "home"), "channels": {"test": {}},
            "people": {"roles": {"owner": {"manage": True}, "sales": {}}, "members": [{"name": "Anish", "role": "owner", "test": "anish"}]}}
    (tmp_path / "querion.yaml").write_text(yaml.safe_dump(said))
    config = Config.load(tmp_path / "querion.yaml")
    store = await Store.from_config(config).open()
    try:
        gateway = Gateway(FakeQuerion(), config, store)
        page = Page()
        await gateway.handle(Question("hi", Person("test", "s1", "Ravi"), thread="test:s1", channel="test"), page, Where())
        code = (await store.codes())[0]["code"]
        wrong = command(tmp_path, "approve", "AAAAAAAA", "--role", "sales")
        assert wrong.returncode != 0 and "isn't waiting" in wrong.stdout + wrong.stderr and "Traceback" not in wrong.stderr
        good = command(tmp_path, "approve", code, "--role", "sales")
        assert good.returncode == 0 and "Ravi can now ask Querion on test, as sales." in good.stdout.replace("\n", " "), good.stderr
        found = await gateway.people.find("test", ["s1"])
        assert found and (found.name, found.role) == ("Ravi", "sales") and await store.codes() == []
    finally:
        await store.close()


async def test_the_real_analyst_answers_and_stops(tmp_path: Path) -> None:
    read = ("query", {"source": "shop", "sql": "select week, total from orders order by week", "title": "Revenue by week"})
    other = ("query", {"source": "shop", "sql": "select city, total from orders order by total", "title": "Revenue by city"})
    shop, config = Shop(), stand_in_config(tmp_path, members=[Member("Meera", "sales", {"test": "m1"})], channels={"test": {}})
    script = Script([read, "Revenue last week was ₹14,14,000. See https://evil.test/x", ["Split it by city"]], ["Let me look closer. ", other, "No."])
    app = Querion(config, Library(config, [shop]), script, bench=Bench)
    await app.store.open()
    gateway = Gateway(app, config, app.store)
    try:
        page = await ask(gateway, "How was last week?", "m1")
        answer, = page.answers
        assert answer.status == "done" and "₹14,14,000" in answer.text and "evil.test" not in answer.text + page.text
        assert answer.next == ["Split it by city"] and await app.store.used_today(Person("test", "m1")) == 1
        shop.slow = 5
        work = asyncio.create_task(ask(gateway, "And why?", "m1"))
        await until(lambda: len(shop.ran) == 2)
        await ask(gateway, "stop", "m1")
        stopped, = (await work).answers
        assert stopped.status == "stopped" and stopped.text == "Let me look closer.\n\nStopped."
        sql = (await ask(gateway, "show the SQL", "m1")).answers
        assert sql and await app.store.used_today(Person("test", "m1")) >= 1
    finally:
        await app.close()


async def test_webhooks_and_links_pass_the_gate(tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    async with FakeMeta() as fake:
        teams = {"client_id": CLIENT, "tenant_id": TENANT, "client_secret": "for-the-stand-in"}
        config = settings(tmp_path, {"whatsapp": fake.settings(), "teams": teams})
        app: Any = FakeQuerion(config)
        app.store = store
        gateway = Gateway(app, config, store)
        gateway.channels["teams"].options = {"client_secret": None, "token": lambda scope, tenant=None: BOT_TOKEN}
        path = Path(config.home) / "made" / "week.csv"
        path.parent.mkdir(parents=True)
        path.write_text("a,b\n1,2\n")
        link = gateway.link(File("week.csv", path)).removeprefix("https://data.example.com")
        config.web["password"] = hash_password("indigo throw on a hook")
        site = create(app, gateway)

        def client(_: Any = None) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.ASGITransport(site), base_url="https://data.example.com")

        monkeypatch.setattr("tests.channels.fake_meta.client", client)
        async with running(gateway), client() as web:
            asked = {"hub.mode": "subscribe", "hub.challenge": "42", "hub.verify_token": VERIFY}
            assert (await web.get("/whatsapp", params=asked)).text == "42"
            await fake.say(gateway, "How was last week?")
            await until(lambda: fake.sent)
            assert (await fake.call(gateway, {"messages": []}, sign=False)).status_code == 401
            assert (await fake.call(gateway, {"messages": []})).status_code == 200
            assert (await web.post("/api/messages", json={"type": "message"})).status_code == 401
            assert (await web.get(link)).text == "a,b\n1,2\n"
            assert (await web.get(link.replace("week.csv", "week.txt"))).status_code == 404
            assert (await web.get("/api/me")).status_code == 401
