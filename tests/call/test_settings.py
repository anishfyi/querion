from __future__ import annotations

from pathlib import Path

import pytest

from querion.call.settings import lacking, reachable, read
from querion.config import ConfigError
from tests.call.brain import CODE, settings


@pytest.fixture(autouse=True)
def bare(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("QUERION_CALL_CODE", "LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "DEEPGRAM_API_KEY", "CARTESIA_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def refused(tmp_path: Path, call: dict, **more: object) -> str:
    with pytest.raises(ConfigError) as caught:
        read(settings(tmp_path, call, **more))
    return str(caught.value)


def test_what_setup_writes(tmp_path: Path) -> None:
    call = read(settings(tmp_path, {"on": "true", "code": CODE, "only": "asha", "project_id": "my-project", "api_key": "ftk_x"}))
    assert (call.on, call.code, call.open, call.only and call.only.name, call.project_id, call.api_key) == (True, CODE, False, "Asha", "my-project", "ftk_x")
    assert call.size == (1280, 720) and call.minutes == 5 and call.way == "laptop"


def test_the_code_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUERION_CALL_CODE", "0481")
    assert read(settings(tmp_path, {})).code == "0481"
    assert read(settings(tmp_path, {"code": "75309"})).code == "75309"


@pytest.mark.parametrize("code", [None, "", "  "])
def test_no_code_means_no_figures(tmp_path: Path, code: object) -> None:
    call = read(settings(tmp_path, {"only": "Asha", "code": code}))
    assert call.needs_code and not call.open


@pytest.mark.parametrize("code", [481, 4812, 4812.0, True, "123", "1234567", "48 12", "abcd", "٤٨١٢", "1111", "1234", "98765"])
def test_codes_that_are_refused_and_not_repeated(tmp_path: Path, code: object) -> None:
    said = refused(tmp_path, {"only": "Asha", "code": code})
    assert "code" in said.lower() and (isinstance(code, bool) or f" {code}" not in said.replace("such as 0481", ""))


def test_a_number_as_a_code_says_what_to_do(tmp_path: Path) -> None:
    assert "Write the code in quotes or put it in .env" in refused(tmp_path, {"code": 321})


@pytest.mark.parametrize("off", [False, "false", "off", "no"])
def test_no_code_only_for_a_line_of_one_person(tmp_path: Path, off: object) -> None:
    assert read(settings(tmp_path, {"code": off, "only": "Asha"})).open
    assert "call.only" in refused(tmp_path, {"code": off})


def test_names_that_dont_exist(tmp_path: Path) -> None:
    assert "Did you mean `only`" in refused(tmp_path, {"onyl": "Asha"})
    assert "It takes:" in refused(tmp_path, {"zzz": 1})
    assert "isn't listed" in refused(tmp_path, {"only": "Meera"})
    assert "call.connector.comand" in refused(tmp_path, {"connector": {"comand": "x"}})


def test_two_people_with_one_name(tmp_path: Path) -> None:
    people = {"members": [{"name": "Asha", "role": "owner"}, {"name": "asha", "role": "owner"}]}
    assert "2 people" in refused(tmp_path, {"only": "Asha"}, people=people)


@pytest.mark.parametrize(("call", "word"), [({"minutes": 0}, "minutes"), ({"minutes": "long"}, "minutes"), ({"minutes": 500}, "minutes"),
    ({"picture": "round"}, "picture"), ({"way": "sea"}, "way"), ({"hear": "deepgram"}, "company and a model"), ({"api_key": "k"}, "project_id"),
    ({"hear": "sarvam/saaras:v4"}, "call.keys: own"), ({"keys": "own", "hear": "acme/x"}, "acme"), ({"agent": "a b"}, "agent"),
    ({"port": "high"}, "port"), ({"on": "maybe"}, "call.on"), ({"turns": "magic"}, "turns")])
def test_values_that_are_refused(tmp_path: Path, call: dict, word: str) -> None:
    assert word in refused(tmp_path, call)


def test_the_project_of_the_message_line_is_used(tmp_path: Path) -> None:
    call = read(settings(tmp_path, {"code": CODE}, channels={"imessage": {"project_id": "p1", "api_key": "ftk_y"}}))
    assert (call.project_id, call.api_key) == ("p1", "ftk_y")


def test_secrets_stay_out_of_what_is_printed(tmp_path: Path) -> None:
    shown = repr(read(settings(tmp_path, {"code": CODE, "project_id": "p", "api_key": "ftk_secret", "webhook_secret": "whs"})))
    assert CODE not in shown and "ftk_secret" not in shown and "whs" not in shown


def test_what_is_lacking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = settings(tmp_path, {"way": "server"}, people={"members": [{"name": "Asha", "role": "owner"}]})
    said = " ".join(lacking(config, read(config)))
    for word in ("LIVEKIT_URL", "QUERION_CALL_CODE", "call.only", "under `call`", "webhook_secret", "call.api_key"):
        assert word in said
    for name in ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"):
        monkeypatch.setenv(name, "x")
    config = settings(tmp_path)
    assert lacking(config, read(config)) == []
    config = settings(tmp_path, {"only": "Asha", "code": CODE, "keys": "own"})
    assert [m.split()[0] for m in lacking(config, read(config))] == ["DEEPGRAM_API_KEY", "CARTESIA_API_KEY"]


@pytest.mark.parametrize(("url", "good"), [("wss://x.livekit.cloud", True), ("wss://x.example:443", True), ("ws://x.example", False),
                                           ("wss://x.example:7880", False), ("wss://u:p@x.example", False), ("https://x", False)])
def test_addresses_that_chert_takes(url: str, good: bool) -> None:
    assert reachable(url) is good
