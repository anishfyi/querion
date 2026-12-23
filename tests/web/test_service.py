"""`querion service` and `querion setup --keys`: what a server and a coding agent need."""
import os
import plistlib
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from querion import cli, service
from querion.config import ConfigError
from querion.setup import keys, main
from querion.setup.book import Book
from tests.web.test_setup import Script, home  # noqa: F401


def config(folder: Path):
    return SimpleNamespace(path=folder / "querion.yaml", home=folder / ".querion", web={})


@pytest.fixture
def systemd(tmp_path, monkeypatch):
    """A computer whose systemctl and loginctl are small programs that write down what they were asked."""
    bin, asked = tmp_path / "bin", tmp_path / "asked"
    bin.mkdir()
    for name, answer in (("systemctl", 'case "$*" in *show*) cat "$HOME/state" 2>/dev/null;; esac'), ("loginctl", 'cat "$HOME/linger" 2>/dev/null')):
        (bin / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{asked}"\n{answer}\nexit 0\n')
        (bin / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin}:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    return SimpleNamespace(home=tmp_path, asked=lambda: asked.read_text().splitlines() if asked.exists() else [])


def test_the_service_file_keeps_odd_paths_whole(tmp_path):
    folder = tmp_path / 'a b' / '$x 100%' / 'say "hi"'
    folder.mkdir(parents=True)
    text = service.Systemd(config(folder), root=False).text()
    start = next(line for line in text.splitlines() if line.startswith("ExecStart="))
    assert '$$x 100%% / '.replace(" / ", "") in start and 'say \\"hi\\"/querion.yaml"' in start and start.endswith('"gateway"')
    assert "Restart=always" in text and "UMask=0077" in text and "WantedBy=default.target" in text
    assert "WantedBy=multi-user.target" in service.Systemd(config(folder), root=True).text()


def test_a_path_can_not_add_lines_to_the_service_file(tmp_path):
    with pytest.raises(ConfigError, match="line break"):
        service.Systemd(config(tmp_path / "x\nExecStartPre=evil"), root=False).text()


def test_on_and_off_for_a_normal_user(systemd):
    kept = service.Systemd(config(systemd.home), root=False)
    assert not kept.state().known
    (systemd.home / "state").write_text("ActiveState=active\nSubState=running\n")
    said = kept.on()
    assert "It stops when you sign out" in said and "sudo loginctl enable-linger" in said
    assert "sudo loginctl enable-linger" in kept.state().words
    (systemd.home / "linger").write_text("Linger=yes\n")
    assert "after an error or a restart of the computer" in kept.on() and kept.state().words == "The service runs."
    asked = systemd.asked()
    assert "systemctl --user enable querion" in asked and "systemctl --user restart querion" in asked
    assert not any(line.startswith("sudo") for line in asked)
    assert stat.S_IMODE(kept.file.stat().st_mode) == 0o644 and kept.file.is_relative_to(systemd.home)
    kept.off()
    assert not kept.file.exists() and "systemctl --user disable --now querion" in systemd.asked()
    kept.off()                                                      # twice does no harm


@pytest.mark.parametrize(("state", "words"), [
    ("ActiveState=activating\nSubState=auto-restart\n", "tries again every few seconds"), ("ActiveState=failed\nSubState=failed\n", "doesn't run")])
def test_a_service_that_fails_says_where_to_look(systemd, state, words):
    kept = service.Systemd(config(systemd.home), root=False)
    kept.on()
    (systemd.home / "state").write_text(state)
    found = kept.state()
    assert found.known and not found.runs and words in found.words and "querion service log" in found.words


def test_the_file_for_a_mac(tmp_path):
    made = plistlib.loads(service.Launchd(config(tmp_path)).text().encode())
    assert made["ProgramArguments"][-3:] == ["--config", str(tmp_path / "querion.yaml"), "gateway"]
    assert made["KeepAlive"] and made["RunAtLoad"] and made["Umask"] == 0o077 and made["Label"] == "co.velofy.querion"


def test_the_service_keeps_no_folder_that_goes_away_with_the_terminal(tmp_path, monkeypatch):
    real, passing = tmp_path / "versions" / "v24" / "bin", tmp_path / "multishells" / "123"
    real.mkdir(parents=True)
    passing.mkdir(parents=True)
    (real / "node").write_text("#!/bin/sh\n")
    (real / "node").chmod(0o755)
    (passing / "bin").symlink_to(real)
    monkeypatch.setenv("PATH", f"{passing / 'bin'}:/usr/bin")
    found = service.path(config(tmp_path)).split(":")
    assert str(real.resolve()) in found and not any("multishells" in place for place in found)


def test_in_a_container_docker_does_this(monkeypatch, tmp_path):
    monkeypatch.setenv("QUERION_IMAGE", "1")
    with pytest.raises(ConfigError, match="docker compose up -d"):
        service.service(config(tmp_path))


def test_the_command_says_that_there_is_no_service(tmp_path, monkeypatch, capsys):
    (tmp_path / "querion.yaml").write_text("company: Acme\n")
    monkeypatch.setattr(service, "service", lambda c: SimpleNamespace(state=lambda: service.State(False)))
    assert cli.main(["--config", str(tmp_path / "querion.yaml"), "service"]) == 3
    assert "querion service on" in " ".join(capsys.readouterr().out.split())


def test_a_second_querion_is_not_started_beside_the_first(tmp_path, monkeypatch, capsys):
    (tmp_path / "querion.yaml").write_text("company: Acme\n")
    monkeypatch.setattr(service, "service", lambda c: SimpleNamespace(state=lambda: service.State(False), on=lambda: pytest.fail("started")))
    for who, words in (("this", "already runs in a terminal"), ("other", "Another program uses port 8686")):
        monkeypatch.setattr(cli, "on_port", lambda port, secret, who=who: who)
        assert cli.main(["--config", str(tmp_path / "querion.yaml"), "service", "on"]) == 2
        assert words in " ".join(capsys.readouterr().err.split())


SETTINGS = """company: Acme
sources: [{name: shop, kind: postgres, url: "${SHOP_URL}"}]
channels: {slack: {bot_token: "${SLACK_BOT_TOKEN}", app_token: "${SLACK_APP_TOKEN}"}}
"""


@pytest.fixture
def no_keys(monkeypatch):
    for name in ("SHOP_URL", "SLACK_BOT_TOKEN", "SLACK_APP_TOKEN", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, "")                                # the test may set it, and this puts it back
        monkeypatch.delenv(name)
    monkeypatch.setattr(keys, "_has_profile", lambda: False)


def test_a_person_types_the_keys_and_nobody_sees_them(home, no_keys):  # noqa: F811
    path = home / "querion.yaml"
    path.write_text(SETTINGS)
    (home / ".env").write_text("SLACK_APP_TOKEN=\n")                # a name without a value, as in the example file
    claude, bot, url = "sk-ant-" + "a" * 40, "xoxb-" + "1-2-stand-in", "postgresql://reader:hush@db/shop"
    talk = Script(claude, url, "wrong", bot, "")
    assert main(["--config", str(path), "--keys"], talk=talk) == 1  # one was left out
    kept = (home / ".env").read_text()
    assert claude in kept and bot in kept and url in kept and stat.S_IMODE((home / ".env").stat().st_mode) == 0o600
    assert path.read_text() == SETTINGS
    assert not any(secret in talk.flat for secret in (claude, bot, "hush")) and "It starts with xoxb-." in talk.flat
    assert "Slack: Bot User OAuth Token" in talk.flat and "Still without a value: SLACK_APP_TOKEN" in talk.flat
    again = Script("xapp-" + "1-stand-in")
    assert main(["--config", str(path), "--keys"], talk=again) == 0 and not again.replies
    done = Script()
    assert main(["--config", str(path), "--keys"], talk=done) == 0 and "Every key" in done.flat


def test_an_agent_without_a_terminal_is_told_who_types_them(home, no_keys, capsys):  # noqa: F811
    path = home / "querion.yaml"
    path.write_text(SETTINGS)
    done = subprocess.run([cli.sys.executable, "-m", "querion.cli", "--config", str(path), "setup", "--keys"], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60, env={**os.environ, "HOME": str(home), "ANTHROPIC_CONFIG_DIR": str(home / "none")})
    said = " ".join((done.stdout + done.stderr).split())
    assert done.returncode == 2 and "ANTHROPIC_API_KEY, SHOP_URL, SLACK_BOT_TOKEN, SLACK_APP_TOKEN" in said and "in a terminal of their own" in said


def test_calls_need_their_keys_too(home, no_keys, monkeypatch):  # noqa: F811
    for name in ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "QUERION_CALL_CODE"):
        monkeypatch.setenv(name, "")
    path = home / "querion.yaml"
    path.write_text('company: Acme\ncall: {code: "${QUERION_CALL_CODE}"}\n')
    assert keys.missing(Book(path)) == ["ANTHROPIC_API_KEY", "LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "QUERION_CALL_CODE"]


def test_a_refused_key_is_typed_again_by_its_name(home, no_keys, monkeypatch):  # noqa: F811
    path = home / "querion.yaml"
    path.write_text(SETTINGS)
    old, new = "xoxb-" + "old-stand-in", "xoxb-" + "new-stand-in"
    monkeypatch.setenv("SLACK_BOT_TOKEN", old)
    (home / ".env").write_text(f"SLACK_BOT_TOKEN={old}\n")
    kept = Script("")
    assert main(["--config", str(path), "--keys", "SLACK_BOT_TOKEN"], talk=kept) == 0 and old in (home / ".env").read_text()
    assert "press Enter to keep the old one" in kept.flat and "missing" not in kept.flat
    assert main(["--config", str(path), "--keys", "SLACK_BOT_TOKEN"], talk=Script(new)) == 0
    assert new in (home / ".env").read_text() and old not in (home / ".env").read_text()
    odd = Script()
    assert main(["--config", str(path), "--keys", "PATH"], talk=odd) == 2 and "The settings don't use PATH" in odd.flat


def _alone(home, *words, timeout=60):  # noqa: F811
    done = subprocess.run([cli.sys.executable, "-m", "querion.cli", "--config", str(home / "querion.yaml"), *words], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=timeout,
                          env={"PATH": os.environ["PATH"], "HOME": str(home), "ANTHROPIC_CONFIG_DIR": str(home / "none"), "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
                               "ANTHROPIC_API_KEY": "sk-ant-" + "x" * 40})
    return done.returncode, " ".join((done.stdout + done.stderr).split())


def test_without_a_person_nothing_is_tried_for_ever_and_no_password_is_shown(home):  # noqa: F811
    (home / "querion.yaml").write_text('company: Acme\nsources: [{name: shop, kind: postgres, url: "postgresql://a:b@127.0.0.1:9/shop"}]\n')
    code, said = _alone(home, "setup", "--brain")
    assert code == 2 and said.count("Asking Claude") == 1 and "Nobody is here to correct this" in said
    code, said = _alone(home, "setup", "--read-only", "shop")
    assert code == 2 and "a person runs it in a terminal of their own" in said and "PASSWORD" not in said


def test_the_doctor_says_what_waits_for_a_key_and_who_can_mend_it(home):  # noqa: F811
    import json

    (home / "querion.yaml").write_text(SETTINGS)
    done = subprocess.run([cli.sys.executable, "-m", "querion.cli", "--config", str(home / "querion.yaml"), "doctor", "--json"], capture_output=True,
                          text=True, timeout=60, env={"PATH": os.environ["PATH"], "HOME": str(home), "ANTHROPIC_CONFIG_DIR": str(home / "none")})
    found = {f["part"]: f for f in json.loads(done.stdout)}
    assert found["shop"]["words"] == "It waits for SHOP_URL." and found["Slack"]["words"] == "It waits for SLACK_BOT_TOKEN, SLACK_APP_TOKEN."
    for part in ("Settings", "shop", "Slack", "What thinks"):
        assert found[part]["fix"] == "querion setup --keys" and found[part]["person"], part
    assert not found["Meaning"]["person"]


def test_the_doctor_finds_a_role_that_nobody_described(home, no_keys, capsys):  # noqa: F811
    import json

    from querion.setup import doctor

    (home / "querion.yaml").write_text('company: Acme\nchannels: {slack: {everyone: salse}}\n')
    assert doctor(str(home / "querion.yaml"), as_json=True) == 1
    found = next(f for f in json.loads(capsys.readouterr().out) if f["part"] == "Settings")
    assert found["state"] == "bad" and "'salse', which isn't described" in found["words"]


def test_the_log_of_a_service_holds_no_way_in(monkeypatch, capsys):
    from querion import server

    monkeypatch.setattr(server, "make_link", lambda *a, **k: "http://127.0.0.1:1/open?key=secret")
    hall = SimpleNamespace(door=SimpleNamespace(here_only=True), config=None)
    server._greet(hall, 8686, False)
    assert "open?key=" in capsys.readouterr().out
    monkeypatch.setenv("QUERION_SERVICE", "1")
    server._greet(hall, 8686, False)
    said = capsys.readouterr().out
    assert "key=" not in said and "querion web" in said and "QUERION_SERVICE=1" in service.Systemd(config(Path("/tmp")), root=False).text()
