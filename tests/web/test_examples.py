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


GUIDE = (ROOT / "docs/_source/setup.md").read_text()


def test_the_guide_for_coding_agents_gives_answers_that_setup_takes(tmp_path, monkeypatch):
    import subprocess
    import sys

    blocks = re.findall(r"```yaml\n(.*?)```", GUIDE, re.S)
    answers = next(b for b in blocks if b.startswith("company:"))
    (tmp_path / "answers.yaml").write_text(answers)
    done = subprocess.run([sys.executable, "-m", "querion.cli", "--config", str(tmp_path / "querion.yaml"), "setup", "--answers", str(tmp_path / "answers.yaml")],
                          capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "ANTHROPIC_CONFIG_DIR": str(tmp_path / "none")})
    said = " ".join(done.stdout.split())
    assert done.returncode == 1 and "SHOP_DATABASE_URL, SLACK_APP_TOKEN, SLACK_BOT_TOKEN" in said and "querion setup --keys" in said
    made = yaml.safe_load((tmp_path / "querion.yaml").read_text())
    assert made["channels"]["slack"]["bot_token"] == "${SLACK_BOT_TOKEN}" and made["company"] == "Example Textiles"


def test_the_guide_names_only_commands_and_keys_that_exist():
    from querion import cli
    from querion.setup.chats import CHATS

    said = set(re.findall(r"querion (?:-v )?([a-z]+)", " ".join(re.findall(r"`([^`]+)`", GUIDE) + re.findall(r"```sh\n(.*?)```", GUIDE, re.S))))
    assert said - {"querion"} <= set(cli.COMMANDS), said
    keys = {field.env for chat in CHATS.values() for field in chat.fields if field.env}
    named = set(re.findall(r"\$\{(\w+)\}", GUIDE)) - {"SHOP_DATABASE_URL", "WHATSAPP_VERIFY_TOKEN"}
    assert named <= keys, named - keys


def test_the_example_in_the_guide_starts(tmp_path):
    from querion.channels.people import check_roles

    config = Config.from_dict(yaml.safe_load(next(b for b in re.findall(r"```yaml\n(.*?)```", GUIDE, re.S) if b.startswith("company:"))), path=tmp_path / "q.yaml")
    check_roles(config)
    assert not config.roles["member"].manage and config.members[0].ids["slack"].startswith("U")


def test_the_guide_has_no_long_dash():
    assert not re.search("[\u2013\u2014]", GUIDE)
