"""Every app in the list can be loaded and explains itself to `querion setup`."""

from __future__ import annotations

import re
import sys

import pytest

from querion import channels
from querion.channels.base import Channel
from querion.channels.kit import ChannelError


@pytest.mark.parametrize("name", sorted(channels.CHANNELS))
def test_every_channel_explains_itself(name: str) -> None:
    cls = channels.load(name)
    assert issubclass(cls, Channel) and cls.name == name and name in channels.TITLES
    assert "stand-in" in cls.proof and "not yet" in cls.proof                 # nothing here has met the real service
    assert cls.settings_help and all(len(words) > 20 for words in cls.settings_help.values())
    shown = " ".join([cls.proof, *cls.settings_help.values(), getattr(cls, "warning", "")])
    assert not re.search("[\u2013\u2014!]", shown)


def test_a_missing_library_names_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "querion.channels.discord", raising=False)
    monkeypatch.setitem(sys.modules, "discord", None)
    with pytest.raises(ChannelError, match=r"pip install 'querion\[discord\]'"):
        channels.load("discord")
    with pytest.raises(ChannelError, match="There is no channel called 'fax'"):
        channels.load("fax")
