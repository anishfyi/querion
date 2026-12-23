from __future__ import annotations

import sys
import types

import pytest

from querion import channels
from tests.channels.helpers import ListChannel, MemoryStore, tiny_png


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture(autouse=True)
def drawing(monkeypatch: pytest.MonkeyPatch) -> None:
    """The channels only pass pictures on, so a small one will do here."""
    draw = types.ModuleType("querion.outputs.draw")
    draw.svg = lambda chart, width, height, **_: f"<svg>{chart.title}</svg>"      # type: ignore[attr-defined]
    draw.png = lambda svg, scale=1.0: tiny_png()                                   # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "querion.outputs.draw", draw)


@pytest.fixture(autouse=True)
def list_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(channels.CHANNELS, "test", "tests.channels.helpers:ListChannel")
    monkeypatch.setitem(channels.TITLES, "test", "Test")
    assert ListChannel.name == "test"
