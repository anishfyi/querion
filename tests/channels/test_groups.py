"""What a group may see: never more than everybody in it, by the settings, by a code, or by what the app says about who is there."""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path
from typing import Any

import pytest
from microsoft_teams.api.auth.cloud_environment import PUBLIC

from querion.app import Querion
from querion.channels.gateway import Gateway, Where
from querion.channels.people import NOTHING, People, both
from querion.config import Member, Role
from querion.library import Library
from querion.mind.meaning import Metric
from querion.mind.store import Store
from querion.testing import FakeQuerion
from querion.types import Answer, Person
from tests.channels.fake_discord import SALES, TOKEN, FakeDiscord
from tests.channels.fake_slack import FakeSlack
from tests.channels.fake_teams import BOT_TOKEN, CLIENT, TENANT, FakeTeams, Keys
from tests.channels.fake_telegram import FakeTelegram
from tests.channels.helpers import MemoryStore, ask, running, settings, until
from tests.core.stand_ins import Bench, Script, Shop
from tests.core.stand_ins import config as stand_in_config

GROUP = Where(private=False, chat="G1", named=True)


def make(tmp_path: Path, store: MemoryStore, **more: Any) -> Gateway:
    """Anish, the owner, is in the settings file. Ravi came in with a code and has the role sales."""
    config = settings(tmp_path, {"test": more})
    config.members = [m for m in config.members if m.name == "Anish"]
    store.save_person({"channel": "test", "id": "ravi", "name": "Ravi", "role": "sales"})
    return Gateway(FakeQuerion(), config, store)


async def role_there(gateway: Gateway, who: str = "anish", chat: str = "G1") -> Role:
    await ask(gateway, "revenue?", who, where=Where(private=False, chat=chat, named=True))
    return gateway.config.roles[gateway.app.asked[-1].person.role]


async def test_somebody_let_in_by_a_code_narrows_the_group(tmp_path: Path, store: MemoryStore) -> None:
    gateway = make(tmp_path, store)
    role = await role_there(gateway)
    assert (role.sources, role.tables, role.manage) == (["shop"], ["shop.orders", "shop.products"], False)
    store.save_person({"channel": "other", "id": "z", "name": "Z", "role": "finance"})                  # is on another app
    store.save_person({"channel": "test", "id": "old", "name": "Old", "role": "gone"})                  # has a role that no longer exists
    assert (await role_there(gateway)).name == "sales"
    assert await gateway.people.find("test", ["old"]) is None


async def test_the_role_of_a_group_narrows_and_never_widens(tmp_path: Path, store: MemoryStore) -> None:
    gateway = make(tmp_path, store, groups={"G1": "finance", "*": "analyst"})
    role = await role_there(gateway)
    assert sorted(role.tables) == ["shop.orders", "shop.products"] and role.hide == ["shop.users.phone"] and not role.manage
    gateway.channels["test"].there = {"anish"}
    assert (await role_there(gateway, chat="G2")).name == "analyst"


async def test_only_those_who_are_in_the_group_count(tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    gateway = make(tmp_path, store)
    test = gateway.channels["test"]
    test.there = {"anish"}
    assert (await role_there(gateway)).name == "owner"
    test.there = {"anish", "ravi"}
    assert (await role_there(gateway)).name == "owner"                       # asked once a minute
    gateway._there.clear()
    assert (await role_there(gateway)).name == "sales"

    async def broken(chat: str, ids: list[str]) -> set[str]:
        raise OSError("no network")

    monkeypatch.setattr(test, "among", broken)
    test.there = {"anish"}
    assert (await role_there(gateway, chat="G3")).name == "sales"            # in doubt everybody counts


async def test_a_mixed_role_is_made_again_each_time(tmp_path: Path, store: MemoryStore) -> None:
    gateway = make(tmp_path, store)
    assert await gateway.people.group_role("owner", "test", "G1") == "sales"
    gateway.config.roles["sales"] = Role("sales", tables=["shop.products"])
    gateway.config.roles["analyst"] = Role("analyst", tables=["shop.orders", "shop.products"], hide=["shop.users"])
    assert gateway.config.roles[await gateway.people.group_role("analyst", "test", "G1")].tables == ["shop.products"]
    gateway.config.roles["sales"] = Role("sales", tables=["shop.orders"])
    assert gateway.config.roles[await gateway.people.group_role("analyst", "test", "G1")].tables == ["shop.orders"]        # not the mix of before


async def test_a_role_that_was_given_by_code_counts_at_once(tmp_path: Path) -> None:
    config = settings(tmp_path, {"test": {}})
    config.members = config.members[:1]
    people, other = People(config, Store.from_config(config)), Store.from_config(config)
    assert await people.group_role("owner", "test", "G1") == "owner"
    await other.save_person({"channel": "test", "id": "ravi", "name": "Ravi", "role": "sales"})             # as `querion approve` does, in another process
    assert await people.group_role("owner", "test", "G1") == "sales"
    await other.close()
    await people.store.close()


async def test_a_group_with_nothing_in_common_is_told_so(tmp_path: Path, store: MemoryStore) -> None:
    gateway = make(tmp_path, store)
    gateway.config.roles["sales"] = Role("sales", sources=["crm"])
    gateway.config.roles["owner"] = Role("owner", sources=["shop"], manage=True)
    page = await ask(gateway, "revenue?", "anish", where=GROUP)
    assert "Ask me in a direct message" in page.text and not gateway.app.asked


@pytest.mark.parametrize(("one", "other", "result"), [
    (["shop.order?"], ["shop.order*"], ["shop.order?"]), (["shop.*"], ["shop.order[s1]"], [NOTHING]), (["shop.o*"], ["*.orders"], [NOTHING]),
    (["shop.*"], ["shop.o*", "crm.x"], ["shop.o*"]), (["Shop.Orders"], ["shop.*"], ["Shop.Orders"]), (["shop.[!o]*"], ["shop.[!o]*"], ["shop.[!o]*"]),
])
def test_two_patterns_never_make_a_wider_one(one: list[str], other: list[str], result: list[str]) -> None:
    assert both(Role("a", tables=one), Role("b", tables=other)).tables == result == both(Role("b", tables=other), Role("a", tables=one)).tables


async def test_commands_answer_for_the_group_too(tmp_path: Path, store: MemoryStore) -> None:
    gateway = make(tmp_path, store)
    assert "- Test:" in (await ask(gateway, "status", "anish")).text
    assert "- Test:" not in (await ask(gateway, "status", "anish", where=GROUP)).text
    waiting, _ = await gateway.people.ask("test", "s1", "S")
    assert "direct message" in (await ask(gateway, f"approve {waiting.code} as sales", "anish", where=GROUP)).text


async def test_metrics_over_hidden_tables_are_not_named(tmp_path: Path) -> None:
    members = [Member("Meera", "owner", {"test": "o1"}), Member("Ravi", "sales", {"test": "r1"})]
    config = stand_in_config(tmp_path, members=members, channels={"test": {}})
    app = Querion(config, Library(config, [Shop()]), Script(), bench=Bench)
    await app.store.open()
    try:
        await app.library.tables(_owner(config), "shop")
        app.meaning.metrics = [Metric("net_sales", "What was sold", "shop", "select sum(total) from orders"),
                               Metric("salary_cost", "What we pay, from salaries", "shop", "select sum(pay) from salaries"),
                               Metric("mail_count", "People with an address", "shop", "select count(email) from orders")]
        gateway = Gateway(app, config, app.store)
        whole, narrow = (await ask(gateway, "metrics", "o1")).text, (await ask(gateway, "metrics", "r1")).text
        assert "Net sales" in whole and "Salary cost" in whole and "Mail count" in whole
        assert "Net sales" in narrow and "alar" not in narrow and "ail" not in narrow
        assert (await ask(gateway, "metrics", "o1", where=GROUP)).text == narrow
        config.roles["sales"] = Role("sales", tables=["shop.days"])
        assert (await ask(gateway, "metrics", "r1")).text == "There are no metrics that I can show you here."
    finally:
        await app.close()


def _owner(config: Any) -> Any:
    from querion.guard.access import Access
    return Access.of(Person("test", "o1", "Meera", "owner"), config)


async def test_people_see_their_own_reports_and_only_in_private(tmp_path: Path, store: MemoryStore) -> None:
    gateway = make(tmp_path, store)
    gateway.config.schedules = [{"ask": "Payroll by person", "when": "every Friday", "to": "C0BOARD"}]
    assert "Payroll" in (await ask(gateway, "schedule", "anish")).text
    mine = await ask(gateway, "schedule", "ravi")
    assert "Payroll" not in mine.text and "Nothing is scheduled" in mine.text

    class Reports:
        async def listing(self, person: Person) -> list[str]:
            return [f"[{person.id}](https://evil.example/x), every week"] if person.id == "ravi" else []

    gateway.scheduler = Reports()
    assert (await ask(gateway, "schedule", "ravi")).text.endswith("- [ravi\\]((link removed)), every week")
    assert "Payroll" not in (await ask(gateway, "schedule", "anish")).text                 # the scheduler has the list, also of these
    assert "direct message" in (await ask(gateway, "schedule", "ravi", where=GROUP)).text


# Each app says who is in a group

async def test_slack_says_who_is_in_a_channel(tmp_path: Path, store: MemoryStore) -> None:
    async with FakeSlack() as fake:
        gateway = Gateway(FakeQuerion(), settings(tmp_path, {"slack": fake.settings()}), store)
        fake.members["C1"] = ["UANISH", "UOTHER", "UBOT"]
        slack = gateway.channels["slack"]
        assert await slack.among("C1", ["UANISH", "UPRIYA"]) == {"UANISH"}
        fake.members["C1"].append("UPRIYA")
        assert await slack.among("C1", ["UANISH", "UPRIYA"]) == {"UANISH", "UPRIYA"}
        fake.refuse["conversations.members"] = "missing_scope"
        assert await gateway.group_role("owner", "slack", "C1") == "sales"
        assert "channels:read" in gateway.health["slack"].note
        fake.refuse.clear()
        fake.members["C2"] = ["UANISH"]
        assert await gateway.group_role("owner", "slack", "C2") == "owner" and not gateway.health["slack"].note


async def test_telegram_says_who_is_in_a_group(tmp_path: Path, store: MemoryStore) -> None:
    async with FakeTelegram() as fake:
        gateway = Gateway(FakeQuerion(), settings(tmp_path, {"telegram": fake.settings()}), store)
        telegram = gateway.channels["telegram"]
        fake.members = {1001: "creator", 1002: "left", 1003: "kicked", 1004: "member"}
        assert await telegram.among("-100", ["1001", "1002", "1003", "1004", "1005"]) == {"1001", "1004", "1005"}        # 1005: no answer
        await telegram.close()


async def test_discord_says_who_is_on_a_server(tmp_path: Path, store: MemoryStore) -> None:
    async with FakeDiscord() as fake:
        gateway = Gateway(FakeQuerion(), settings(tmp_path, {"discord": {"bot_token": TOKEN}}), store)
        gateway.channels["discord"].options = {"guild_ready_timeout": 0.05}
        async with running(gateway):
            fake.members = {5001}
            assert await gateway.channels["discord"].among(str(SALES), ["5001", "5002"]) == {"5001"}
            assert await gateway.channels["discord"].among("77", ["5001"]) is None


@pytest.fixture(scope="module")
def keys():
    keys = Keys()
    yield keys
    keys.server.shutdown()


def teams(fake: FakeTeams, tmp_path: Path, store: MemoryStore) -> Gateway:
    config = settings(tmp_path, {"teams": {"client_id": CLIENT, "tenant_id": TENANT, "client_secret": "secret-for-the-stand-in"}})
    gateway = Gateway(FakeQuerion(), config, store)
    cloud = dataclasses.replace(PUBLIC, openid_metadata_url=fake.keys.url)
    gateway.channels["teams"].options = {"client_secret": None, "token": lambda scope, tenant=None: BOT_TOKEN, "cloud": cloud,
                                         "service_url": fake.url}
    return gateway


async def test_teams_says_who_is_in_a_channel(keys: Keys, tmp_path: Path, store: MemoryStore) -> None:
    async with FakeTeams(keys) as fake:
        gateway = teams(fake, tmp_path, store)
        gateway.config.members[1].ids["teams"] = "Priya@example.com"
        fake.members |= {"29:anish": {"id": "29:anish", "aadObjectId": "aad-anish", "name": "Anish", "email": "anish@example.com", "tenantId": TENANT}}
        talk = {"kind": "channel", "talk": "19:x@thread.tacv2;messageid=1", "who": "29:anish", "value": {"querion": True}}
        fake.rosters["19:x@thread.tacv2"] = ["29:anish"]
        async with running(gateway):
            await fake.say(gateway, "one", **talk)
            await until(lambda: len(gateway.app.asked) == 1)
            fake.rosters["19:x@thread.tacv2"].append("29:priya")
            gateway._there.clear()
            await fake.say(gateway, "two", **talk)
            await until(lambda: len(gateway.app.asked) == 2)
        assert [q.person.role for q in gateway.app.asked] == ["owner", "sales"]


async def test_a_guest_with_a_members_mail_address_is_nobody(keys: Keys, tmp_path: Path, store: MemoryStore) -> None:
    """Another company's directory can give anybody any address. Neither the role nor the reports of a member may go there."""
    async with FakeTeams(keys) as fake:
        gateway = teams(fake, tmp_path, store)
        gateway.config.members[0].ids["teams"] = "boss@example.com"
        fake.members |= {"29:evil": {"id": "29:evil", "aadObjectId": "aad-evil", "name": "Boss", "email": "boss@example.com", "tenantId": "elsewhere"}}
        async with running(gateway):
            await fake.say(gateway, "salaries?", who="29:evil", talk="a:evil")
            await until(lambda: any("Your code is" in m["body"]["text"] for m in fake.messages.values()))
            await gateway.send("teams", "boss@example.com", Answer("Board figures"))
            await asyncio.sleep(0)
        assert not gateway.app.asked
        assert [m["talk"] for m in fake.messages.values() if "Board figures" in m["body"]["text"]] == ["a:boss@example.com"]
