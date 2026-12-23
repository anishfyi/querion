"""What is missing before calls can start, and starts that can't work."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from querion.call import run as calls
from querion.config import ConfigError
from tests.call.brain import CODE, Brain, settings

CLOUD = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")


@pytest.fixture(autouse=True)
def bare(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*CLOUD, "QUERION_CALL_CODE"):
        monkeypatch.delenv(name, raising=False)


def test_what_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = settings(tmp_path, {"on": False})
    assert calls.check(config) == []
    config.call = {}
    assert calls.check(config) == [], "nobody has asked for calls"
    assert "Did you mean" in calls.check(settings(tmp_path, {"onyl": "Asha"}))[0]
    monkeypatch.setattr(calls, "_installed", lambda: False)
    monkeypatch.setattr(calls.shutil, "which", lambda name: None)
    said = calls.check(settings(tmp_path, {"only": "Asha"}))
    assert "querion[call]" in said[0] and any("LIVEKIT_URL" in s for s in said) and any("4 to 6 digits" in s for s in said)
    assert any("Node.js" in s for s in said)
    for name in CLOUD:
        monkeypatch.setenv(name, "ws://x" if name.endswith("URL") else "x")
    monkeypatch.setattr(calls, "_installed", lambda: True)
    monkeypatch.setattr(calls.shutil, "which", lambda name: "/usr/bin/npx")
    assert calls.check(settings(tmp_path)) == []
    server = {"code": CODE, "way": "server", "project_id": "p", "api_key": "k", "webhook_secret": "s"}
    assert calls.check(settings(tmp_path, server)) == ["Chert takes only a LIVEKIT_URL that starts with wss:// and has no port of its own."]


async def test_a_start_that_cant_work_says_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fails(call: dict[str, Any]) -> str:
        config = settings(tmp_path, call)
        with pytest.raises(ConfigError) as caught:
            await calls.run(Brain(config), config)
        return str(caught.value)

    config = settings(tmp_path, {"on": "off"})
    assert await calls.run(Brain(config), config) == 0
    monkeypatch.setattr(calls, "_installed", lambda: True)
    assert "LIVEKIT_URL" in await fails({"only": "Asha", "code": CODE})
    monkeypatch.setattr(calls, "_installed", lambda: False)
    assert "querion[call]" in await fails({"only": "Asha", "code": CODE})
    assert "Write the code in quotes" in await fails({"code": 4812})


async def test_without_a_server_or_keys_the_page_says_what_to_do(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("livekit.plugins.silero", reason="the packages for calls aren't installed")
    from querion.call import local
    config = settings(tmp_path, {})
    with pytest.raises(ConfigError, match="LIVEKIT_API_KEY"):
        await calls.here(Brain(config), config)
    monkeypatch.setattr(local, "there", lambda: False)
    config = settings(tmp_path, {"keys": "own"})
    with pytest.raises(ConfigError, match="brew install livekit"):
        await calls.here(Brain(config), config)
