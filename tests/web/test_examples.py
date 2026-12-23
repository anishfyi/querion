"""What people copy or run stays true to the code. That the example loads as it stands is tested in tests/core."""

from __future__ import annotations

import re
from dataclasses import fields
from pathlib import Path

import yaml

from querion.config import Config
from querion.web import lock

ROOT = Path(__file__).parents[2]


def test_every_part_of_the_settings_is_in_the_example(tmp_path, monkeypatch):
    usual, rest = (ROOT / "querion.example.yaml").read_text().split("# The rest has usual values.")
    on = usual + re.sub(r"^# ?", "", rest.split("\n", 1)[1], flags=re.MULTILINE)
    monkeypatch.setenv("QUERION_WEB_PASSWORD", "correct horse battery")
    path = tmp_path / "querion.yaml"
    path.write_text(on)
    config, raw = Config.load(path), yaml.safe_load(on)
    assert set(raw) == {f.name for f in fields(Config)} - {"path", "missing", "roles", "members", "call"} | {"people"}
    assert lock.Door.of(config).address == "https://querion.example.com" and config.memory["keep_days"] == 180
    assert "QUERION_WEB_PASSWORD" in (ROOT / ".env.example").read_text()


def test_nothing_that_people_read_has_a_long_dash():
    for name in ("querion.example.yaml", ".env.example", "install.sh", "compose.yaml", "Dockerfile", "deploy/querion.service", "notes/fastdive.md"):
        assert not re.search("[\u2013\u2014]", (ROOT / name).read_text()), name
