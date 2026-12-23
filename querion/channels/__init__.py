"""Chat apps by name. Each is loaded only when it is switched on."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from querion.channels.base import Channel

CHANNELS: dict[str, str] = {
    "slack": "querion.channels.slack:Slack",
    "telegram": "querion.channels.telegram:Telegram",
    "whatsapp": "querion.channels.whatsapp:WhatsApp",
    "teams": "querion.channels.teams:Teams",
    "imessage": "querion.channels.imessage:IMessage",
    "discord": "querion.channels.discord:Discord",
}

TITLES: dict[str, str] = {
    "slack": "Slack", "telegram": "Telegram", "whatsapp": "WhatsApp", "teams": "Microsoft Teams",
    "imessage": "iMessage", "discord": "Discord", "web": "the web page", "call": "a call", "cli": "the command line",
}

_EXTRAS = {"slack", "telegram", "teams", "discord"}


def load(name: str) -> type[Channel]:
    """The class for one app. Its library is imported here and not before."""
    from querion.channels.kit import ChannelError

    if name not in CHANNELS:
        raise ChannelError(f"There is no channel called '{name}'. Querion knows {', '.join(sorted(CHANNELS))}.")
    module, _, cls = CHANNELS[name].partition(":")
    try:
        return getattr(importlib.import_module(module), cls)
    except ModuleNotFoundError as exc:
        if name in _EXTRAS and not (exc.name or "").startswith("querion"):
            raise ChannelError(f"{TITLES[name]} needs one more package. Run: pip install 'querion[{name}]'") from None
        raise
