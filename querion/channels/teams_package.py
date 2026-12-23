"""The file people upload to Teams once: the app's manifest with its two icons, in a zip.

`querion setup` writes it. An admin uploads it in the Teams admin center, or a
person under Apps > Manage your apps > Upload a custom app.
"""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from querion.channels.kit import ChannelError

SCHEMA = "https://developer.microsoft.com/en-us/json-schemas/teams/v1.30/MicrosoftTeams.schema.json"
_LEAVES = ("M3 14.2A13 13 0 0 1 10.33 2.5V25.9A13 13 0 0 1 3 14.2Z", "M12.33 1.73A13 13 0 0 1 19.67 1.73V26.67A13 13 0 0 1 12.33 26.67Z",
           "M21.67 2.5A13 13 0 0 1 29 14.2V30.6H21.67Z")


def manifest(client_id: str, address: str = "", *, files: bool = False) -> dict[str, Any]:
    """The manifest for one company's own app. `files` needs a certificate, see `Teams.settings_help`."""
    if not re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", client_id):
        raise ChannelError("The client id of a Teams app looks like 00000000-0000-0000-0000-000000000000.")
    everywhere = ["personal", "team", "groupChat"]
    out: dict[str, Any] = {
        "$schema": SCHEMA,
        "manifestVersion": "1.30",
        "version": "1.0.0",
        "id": client_id,
        "developer": {"name": "Velofy", "websiteUrl": "https://querion.velofy.co/", "privacyUrl": "https://querion.velofy.co/",
                      "termsOfUseUrl": "https://querion.velofy.co/"},
        "name": {"short": "Querion", "full": "Querion, your data analyst"},
        "description": {
            "short": "Ask your company's data in plain words",
            "full": "Querion answers questions about your company's data. It writes the queries, checks the numbers, and replies with "
                    "charts, tables and files. It runs on your own computer or server.",
        },
        "icons": {"color": "color.png", "outline": "outline.png"},
        "accentColor": "#0d0c0a",
        "bots": [{
            "botId": client_id, "scopes": everywhere, "supportsFiles": files, "isNotificationOnly": False,
            "commandLists": [{"scopes": everywhere, "commands": [
                {"title": "How was last week?", "description": "A first question to try"},
                {"title": "metrics", "description": "The numbers I know"},
                {"title": "status", "description": "What I'm doing and what is left today"},
                {"title": "new", "description": "Start a fresh conversation"},
                {"title": "help", "description": "What you can ask"},
            ]}],
        }],
        "validDomains": [host] if (host := urlsplit(address).netloc) else [],
    }
    return out


def icons() -> dict[str, bytes]:
    """The mark on black at 192 pixels, and its white outline at 32."""
    from resvg_py import svg_to_bytes

    light, middle, gold = _LEAVES
    color = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" fill="#0d0c0a"/>'
             f'<g transform="translate(7.04 7.1) scale(0.56)"><path fill="#f7f0e2" d="{light}{middle}"/>'
             f'<path fill="#dcb670" d="{gold}"/></g></svg>')
    outline = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><path fill="#ffffff" d="{light}{middle}{gold}"/></svg>'
    return {"color.png": bytes(svg_to_bytes(svg_string=color, width=192, height=192)),
            "outline.png": bytes(svg_to_bytes(svg_string=outline, width=32, height=32))}


def write_package(path: Path, client_id: str, address: str = "", *, files: bool = False) -> Path:
    """Write the zip that Teams takes."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("manifest.json", json.dumps(manifest(client_id, address, files=files), indent=2))
        for name, data in icons().items():
            package.writestr(name, data)
    return path
