"""Teams with Microsoft's own SDK against a local connector and signing keys."""

from __future__ import annotations

import dataclasses
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from microsoft_teams.api.auth.cloud_environment import PUBLIC
from microsoft_teams.apps import FileUrlExpiredError

from querion.channels.gateway import Gateway
from querion.channels.kit import ChannelError
from querion.channels.teams import Teams, TeamsReply, native
from querion.channels.teams_package import write_package
from querion.testing import FakeQuerion, sample_answer
from querion.types import Answer, Chart, File, Series
from tests.channels.fake_teams import BOT_TOKEN, CLIENT, TENANT, FakeTeams, Keys, card
from tests.channels.helpers import MemoryStore, running, settings, until


@pytest.fixture(scope="module")
def keys():
    keys = Keys()
    yield keys
    keys.server.shutdown()


@pytest.fixture
async def fake(keys: Keys):
    async with FakeTeams(keys) as fake:
        yield fake


def make(fake: FakeTeams, tmp_path: Path, store: MemoryStore, **more: Any) -> Gateway:
    config = settings(tmp_path, {"teams": {"client_id": CLIENT, "tenant_id": TENANT, "client_secret": "secret-for-the-stand-in", **more}})
    gateway = Gateway(FakeQuerion(delay=0.02), config, store)
    cloud = dataclasses.replace(PUBLIC, openid_metadata_url=fake.keys.url)
    gateway.channels["teams"].options = {"client_secret": None, "token": lambda scope, tenant=None: BOT_TOKEN, "cloud": cloud,
                                         "service_url": fake.url}
    return gateway


@pytest.fixture
def gateway(fake: FakeTeams, tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> Gateway:
    monkeypatch.setattr(TeamsReply, "pause", 0.02)
    return make(fake, tmp_path, store)


async def test_a_personal_chat_streams_into_one_message(fake: FakeTeams, gateway: Gateway) -> None:
    async with running(gateway):
        await fake.say(gateway, "How was last week?")
        message, = await until(fake.done)
    body, shown = message["body"], card(message)
    assert gateway.app.asked[0].person.name == "Priya" and gateway.app.asked[0].person.role == "sales"
    assert body["textFormat"] == "extendedmarkdown" and body["text"] == sample_answer().text
    assert "Working on it" in fake.said and fake.chunks >= 1
    kinds = [b["type"] for b in shown["body"]]
    assert kinds[0].startswith("Chart.") and "Table" in kinds
    assert [a["title"] for a in shown["actions"]][-1] == "Show the SQL"
    assert shown["actions"][1]["data"]["msteams"] == {
        "type": "messageBack", "displayText": "Split it by product", "text": "Split it by product", "value": {"querion": True}}
    assert any("AIGeneratedContent" in json.dumps(e) for e in body["entities"]) and not fake.other


async def test_only_microsoft_may_call(fake: FakeTeams, gateway: Gateway) -> None:
    body = fake.activity("hi")
    async with running(gateway):
        stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        bad = {
            "no token": "", "not a token": "abc", "wrong key": fake.token(key=stranger), "other bot": fake.token(aud="someone-else"),
            "other issuer": fake.token(iss="https://evil.test"), "old": fake.token(exp=1, iat=0, nbf=0),
            "other service": fake.token(serviceurl="https://evil.test"),
        }
        for why, token in bad.items():
            assert (await fake.post(gateway, body, token)).status_code == 401, why
        assert (await fake.post(gateway, body)).status_code == 200
        await until(fake.done)
    assert len(gateway.app.asked) == 1
    assert (await fake.post(gateway, body)).status_code == 503                                  # closed again


async def test_channels_and_buttons(fake: FakeTeams, gateway: Gateway) -> None:
    talk = {"kind": "channel", "talk": "19:sales@thread.tacv2;messageid=17"}
    mention = {"type": "mention", "text": "<at>Querion</at>", "mentioned": {"id": f"28:{CLIENT}", "name": "Querion"}}
    async with running(gateway):
        await fake.say(gateway, "just talking", **talk)
        await fake.say(gateway, "<at>Querion</at>&nbsp;how was last week?", entities=[mention], **talk)
        await until(fake.done)
        await fake.say(gateway, "Split it by product", value={"querion": True}, **talk)
        await until(lambda: fake.done(2))
    assert [q.text for q in gateway.app.asked] == ["how was last week?", "Split it by product"]
    assert gateway.app.asked[0].thread == "teams:19:sales@thread.tacv2;messageid=17"
    assert fake.messages["m1"]["talk"].startswith("19:sales@thread.tacv2")


async def test_guests_other_tenants_and_mail_addresses(fake: FakeTeams, tmp_path: Path, store: MemoryStore) -> None:
    gateway = make(fake, tmp_path, store, everyone="analyst")
    gateway.config.members[0].ids["teams"] = "Boss@Example.com"
    fake.members |= {
        "29:new": {"id": "29:new", "name": "New", "userPrincipalName": "new@example.com", "tenantId": TENANT},
        "29:guest": {"id": "29:guest", "name": "Gus", "userPrincipalName": "gus_x#EXT#@example.com", "tenantId": TENANT},
        "29:boss": {"id": "29:boss", "name": "Boss", "email": "boss@example.com", "tenantId": TENANT}}
    async with running(gateway):
        await fake.say(gateway, "one", who="29:new", talk="a:1")
        await until(lambda: len(gateway.app.asked) == 1)
        await fake.say(gateway, "two", who="29:boss", talk="a:2")
        await until(lambda: len(gateway.app.asked) == 2)
        await until(lambda: fake.done(2))
        await fake.say(gateway, "three", who="29:guest", talk="a:3")
        await until(lambda: len(fake.order) == 4)                                                 # a code, and a note for the boss
        other = fake.activity("four", who="29:new", talk="a:4")
        other["conversation"]["tenantId"] = "another"
        await fake.post(gateway, other)
        await until(lambda: len(fake.order) == 6)
    assert [q.person.role for q in gateway.app.asked] == ["analyst", "owner"]
    codes = [m for m in fake.messages.values() if "Your code is" in m["body"]["text"]]
    assert [m["talk"] for m in codes] == ["a:3", "a:4"]
    told = next(m for m in fake.messages.values() if "wants to use" in m["body"]["text"])
    assert "Approve as analyst" in [a["title"] for a in card(told)["actions"]]


async def test_a_place_without_streams(fake: FakeTeams, gateway: Gateway) -> None:
    fake.no_streams = True
    async with running(gateway):
        await fake.say(gateway, "How was last week?")
        message, = await until(fake.done, 10)
    assert message["body"]["text"] == sample_answer().text and card(message)["body"]


async def test_a_very_long_answer_and_a_file(fake: FakeTeams, gateway: Gateway, tmp_path: Path) -> None:
    path = tmp_path / "week.xlsx"
    path.write_bytes(b"x")
    gateway.app.answer = Answer("Costs $5 to $9.\n\n" + "\n\n".join(f"Paragraph {i} " + "word " * 80 for i in range(70)), next=["More?"],
                                files=[File("week.xlsx", path)])
    gateway.app.delay = 0
    async with running(gateway):
        await fake.say(gateway, "all")
        messages = await until(lambda: fake.done(3), 10)
    text = "\n".join(m["body"]["text"] for m in messages)
    assert "Costs \\$5 to \\$9." in text and all(f"Paragraph {i} " in text for i in range(70))
    assert "[week.xlsx](https://data.example.com/files/" in text
    assert [bool(m["body"].get("attachments")) for m in messages] == [False] * (len(messages) - 1) + [True]


async def test_files_need_more_than_a_secret(fake: FakeTeams, gateway: Gateway, monkeypatch: pytest.MonkeyPatch) -> None:
    async def stream(self: Any) -> Any:
        if self.name == "locked.csv":
            raise FileUrlExpiredError("gone")
        yield b"a,b\n1,2"

    monkeypatch.setattr("microsoft_teams.apps.files.incoming_file.IncomingFile.stream", stream)

    def attached(name: str) -> dict[str, Any]:
        return {"contentType": "application/vnd.microsoft.teams.file.download.info", "name": name,
                "content": {"downloadUrl": "https://example.sharepoint.com/x", "uniqueId": "u", "fileType": "csv"}}

    async with running(gateway):
        await fake.say(gateway, "what is this?", attachments=[attached("orders.csv")])
        question = await until(lambda: gateway.app.asked and gateway.app.asked[0])
        await until(fake.done)
        await fake.say(gateway, "and this?", attachments=[attached("locked.csv")])
        await until(lambda: fake.done(2))
    assert question.files[0].name == "orders.csv" and question.files[0].path.read_bytes() == b"a,b\n1,2"
    assert "needs a certificate" in fake.messages["m2"]["body"]["text"] and len(gateway.app.asked) == 1


async def test_limits_and_stopping(fake: FakeTeams, gateway: Gateway) -> None:
    gateway.app.delay = 0.2
    async with running(gateway):
        await fake.say(gateway, "a long one")
        await until(lambda: fake.chunks >= 1)
        await fake.say(gateway, "stop")
        message = (await until(fake.done, 10))[0]
        assert message["body"]["text"].endswith("Stopped.") and message["body"]["text"].startswith("Delivered")
        fake.fail = [(429, {"Retry-After": "0"}, "slow"), (502, {"Retry-After": "0"}, "bad gateway")]
        await gateway.send("teams", "aad-priya", Answer("Good morning"))
    assert fake.messages[fake.order[-1]]["body"]["text"] == "Good morning" and fake.messages[fake.order[-1]]["talk"] == "a:priya-chat"


async def test_writing_first_to_somebody_new(fake: FakeTeams, gateway: Gateway, tmp_path: Path) -> None:
    async with running(gateway):
        await gateway.send("teams", "aad-anish", sample_answer())
        await gateway.send("teams", "aad-anish", Answer("Again"))
    assert len(fake.created) == 1 and fake.created[0]["tenantId"] == TENANT
    assert [fake.messages[i]["talk"] for i in fake.order] == ["a:aad-anish"] * 2


async def test_settings_and_sign_in(fake: FakeTeams, gateway: Gateway) -> None:
    with pytest.raises(ChannelError, match="Teams needs tenant_id"):
        Teams(None, {"client_id": CLIENT})
    with pytest.raises(ChannelError, match="Teams needs client_secret"):
        Teams(None, {"client_id": CLIENT, "tenant_id": TENANT})

    def refuse(scope: str, tenant: str | None = None) -> str:
        raise ValueError("AADSTS7000215: Invalid client secret provided: secret-for-the-stand-in")

    gateway.channels["teams"].options["token"] = refuse
    with pytest.raises(ChannelError, match=r"refused the app's sign-in \(AADSTS7000215\)") as caught:
        await gateway.channels["teams"].run()
    assert "secret-for" not in str(caught.value)


@pytest.mark.parametrize(("kind", "series", "expected"), [
    ("bar", 1, "Chart.HorizontalBar"), ("column", 1, "Chart.VerticalBar"), ("column", 2, "Chart.VerticalBar.Grouped"),
    ("stacked", 2, "Chart.VerticalBar.Grouped"), ("line", 2, "Chart.Line"), ("pie", 1, "Chart.Pie"), ("scatter", 1, None),
    ("waterfall", 1, None),
])
def test_native_charts(kind: Any, series: int, expected: str | None) -> None:
    chart = Chart(kind, "Sales", ["a", "b", "c"], [Series(f"s{i}", [1, None, 3]) for i in range(series)], unit="₹")
    shape = native(chart)
    assert (shape or {}).get("type") == expected


async def test_a_kind_that_teams_lacks_goes_as_a_picture(fake: FakeTeams, gateway: Gateway) -> None:
    answer = Answer("Look", charts=[Chart("heatmap", "Hours", ["a"], [Series("s", [1])])])
    shown = await gateway.channels["teams"].card(answer, TeamsReply(gateway.channels["teams"], None))
    assert shown.model_dump(by_alias=True, exclude_none=True)["body"][0]["url"].startswith("data:image/png;base64,")


def test_the_app_package(tmp_path: Path) -> None:
    path = write_package(tmp_path / "out" / "querion-teams.zip", CLIENT, "https://data.example.com")
    with zipfile.ZipFile(path) as package:
        assert sorted(package.namelist()) == ["color.png", "manifest.json", "outline.png"]
        manifest = json.loads(package.read("manifest.json"))
        sizes = {n: tuple(int.from_bytes(package.read(n)[i:i + 4], "big") for i in (16, 20)) for n in ("color.png", "outline.png")}
    assert sizes == {"color.png": (192, 192), "outline.png": (32, 32)}
    assert manifest["validDomains"] == ["data.example.com"] and manifest["bots"][0]["botId"] == CLIENT
    assert len(manifest["description"]["short"]) <= 80 and len(manifest["name"]["short"]) <= 30
    with pytest.raises(ChannelError, match="looks like"):
        write_package(tmp_path / "x.zip", "abc")
