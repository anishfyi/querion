"""Setup, driven the way people use it: in a terminal, from a file, and against stand-ins for the services it asks."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml
from rich.console import Console

from querion.config import Config, read_env
from querion.setup import calls, chats, company, data, doctor, fastdive, health, main, packages, page, thinking
from querion.setup.book import Book
from querion.setup.talk import Talk
from querion.web import lock
from tests.web.terminal import Terminal

pytestmark = pytest.mark.filterwarnings("ignore:.*forkpty.*:DeprecationWarning")

GOOD, WRONG = "sk-ant-good-0123456789abcdef", "sk-ant-wrong-0123456789abcdef"
SETUP = [sys.executable, "-c", "import sys; from querion.setup import main; sys.exit(main(sys.argv[1:]))"]


class StandIn:
    """A small web server that answers as a service's documentation says. `replies` maps a path to a function of the request."""

    def __init__(self, replies) -> None:
        self.seen: list[tuple[str, str, dict[str, str], bytes]] = []

        class Handler(BaseHTTPRequestHandler):
            def do(self) -> None:
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                headers = {k.lower(): v for k, v in self.headers.items()}
                stand.seen.append((self.command, self.path, headers, body))
                status, reply, *more = replies(self.path.partition("?")[0], headers, body)
                raw = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
                self.send_response(status)
                for name, value in {"content-type": "application/json", **(more[0] if more else {})}.items():
                    self.send_header(name, value)
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do

            def log_message(self, *args) -> None: ...

        stand = self
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def claude(path, headers, body):
    """The Models API: a model's name for a right key, 401 for a wrong one."""
    if headers.get("authorization") == f"Bearer {GOOD}" or headers.get("x-api-key") == GOOD:
        return 200, {"id": path.rpartition("/")[2], "type": "model", "display_name": "Claude", "created_at": "2026-12-01T00:00:00Z"}
    return 401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}


@pytest.fixture
def standin():
    made = []

    def start(replies) -> StandIn:
        made.append(StandIn(replies))
        return made[-1]

    yield start
    for one in made:
        one.close()


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A person's empty home folder, with a small shop in it. What setup puts in the environment is gone afterwards."""
    was = dict(os.environ)
    for name in list(os.environ):
        if name.startswith(("ANTHROPIC", "QUERION", "SLACK", "TELEGRAM", "AWS")):
            del os.environ[name]
    os.environ["HOME"] = str(tmp_path)
    os.environ["TZ"] = "Asia/Kolkata"
    monkeypatch.chdir(tmp_path)
    db = sqlite3.connect(tmp_path / "shop.db")
    db.executescript("CREATE TABLE orders (id INTEGER PRIMARY KEY, amount REAL, created_at TEXT); INSERT INTO orders VALUES (1, 10.5, '2026-12-01');")
    db.close()
    yield tmp_path
    os.environ.clear()
    os.environ.update(was)


class Script(Talk):
    """A person whose replies are known beforehand."""

    def __init__(self, *replies: str) -> None:
        self.out = io.StringIO()
        super().__init__(Console(file=self.out, width=88, highlight=False))
        self.replies = list(replies)

    def _read(self, hidden: bool = False) -> str:
        assert self.replies, f"Nobody expected this question:\n{self.text[-400:]}"
        return self.replies.pop(0)

    @property
    def text(self) -> str:
        return self.out.getvalue()

    @property
    def flat(self) -> str:
        return " ".join(self.text.split())


# In a real terminal -----------------------------------------------------------------------------------

def terminal(home: Path, address: str, *words: str) -> Terminal:
    return Terminal([*SETUP, *words], {**os.environ, "ANTHROPIC_BASE_URL": address}, str(home))


def company_answers(t: Terminal, zone: str = "") -> None:
    t.answer("called?", "Meridian Home")
    t.answer("What does it do?", "We sell furniture online in India.")
    t.answer("Time zone", zone)
    for question in ("Currency", "A week starts", "financial year", "lakh and crore"):
        t.answer(question, "")


def test_the_wizard_from_start_to_end(home, standin):
    """A wrong key first, then the right one, a file as the source, and the settings that come out."""
    t = terminal(home, standin(claude).url)
    company_answers(t)
    t.answer("What should do the thinking", "1")
    t.answer("Claude API key", WRONG)
    assert "didn't accept the key" in t.answer("What now?", "1")
    t.answer("Claude API key", GOOD)
    t.answer("Where is your data?", "SQLite file")
    t.answer("Path of the file", "nowhere.db")
    assert "There is nothing at" in t.answer("Path of the file", "shop.db")
    t.answer("A short name", "")
    t.answer("In one sentence", "Orders of the web shop")
    if packages.has("querion.mind.learn"):
        t.answer("Do it now?", "n")
    t.answer("Add another source?", "n")
    t.answer("Which chat apps", "")
    t.answer("Who opens", "1")
    if calls.ready():
        t.answer("FaceTime?", "n")
    if fastdive.fits():
        t.answer("Do you want Fastdive too?", "n")
    assert t.end() == 0
    assert GOOD not in t.raw and WRONG not in t.raw, "a key was shown"

    config = Config.load(home / ".querion" / "querion.yaml")
    assert (config.company, config.currency, config.timezone, config.year_starts) == ("Meridian Home", "INR", "Asia/Kolkata", 4)
    assert config.outputs == {"numbers": "indian"} and config.home == home / ".querion"
    assert [(s.name, s.kind, s.settings["path"]) for s in config.sources] == [("shop", "sqlite", str(home / "shop.db"))]
    env = home / ".querion" / ".env"
    assert env.read_text() == f"ANTHROPIC_API_KEY={GOOD}\n"
    assert stat.S_IMODE(env.stat().st_mode) == 0o600 and stat.S_IMODE((home / ".querion" / "querion.yaml").stat().st_mode) == 0o600
    assert GOOD not in (home / ".querion" / "querion.yaml").read_text()


def test_the_currency_and_year_follow_the_time_zone_that_was_given(home, standin):
    os.environ["TZ"] = "Etc/UTC"
    t = terminal(home, standin(claude).url)
    company_answers(t, "Asia/Kolkata")
    t.wait("What should do the thinking")
    assert t.stop() == 130
    config = Config.load(home / ".querion" / "querion.yaml")
    assert (config.currency, config.year_starts, config.outputs) == ("INR", 4, {"numbers": "indian"})


def test_stopping_halfway_keeps_what_is_done(home, standin):
    t = terminal(home, standin(claude).url)
    company_answers(t)
    t.wait("What should do the thinking")
    t.wait("> ")
    assert t.stop() == 130
    assert "is kept" in t.text and "Traceback" not in t.text
    assert Config.load(home / ".querion" / "querion.yaml").company == "Meridian Home"

    again = terminal(home, standin(claude).url)
    asked = again.answer("What should do the thinking", "1")
    assert "about Meridian Home is kept" in " ".join(asked.split()) and "called?" not in asked
    again.answer("Claude API key", GOOD)
    again.wait("Where is your data?")
    again.wait("> ")
    assert again.stop() == 130

    third = terminal(home, standin(claude).url)
    assert "thinks" not in third.answer("Where is your data?", "SQLite file").split("3 of 4")[1]
    third.wait("Path of the file")
    third.wait("> ")
    assert third.stop() == 130


@pytest.mark.docker
def test_a_login_that_can_write_is_replaced_by_one_that_only_reads(home, standin):
    """Against a real Postgres: the SQL on the screen is run as it stands, and the new login is the one that is kept."""
    name = "querion-web-setup-pg"
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD=admin-pw", "-e", "POSTGRES_DB=my-shop",
                    "postgres:17-alpine"], check=True, capture_output=True)
    try:
        def psql(text: str) -> str:
            return subprocess.run(["docker", "exec", "-i", name, "psql", "-U", "postgres", "-h", "127.0.0.1", "-d", "my-shop", "-v", "ON_ERROR_STOP=1", "-At"],
                                  input=text, text=True, capture_output=True, check=True).stdout
        for _ in range(60):
            if subprocess.run(["docker", "exec", name, "pg_isready", "-U", "postgres", "-h", "127.0.0.1"], capture_output=True).returncode == 0:
                break
            threading.Event().wait(0.5)
        psql("CREATE TABLE orders (id int PRIMARY KEY, amount numeric); INSERT INTO orders VALUES (1, 10);")
        port = subprocess.run(["docker", "port", name, "5432"], capture_output=True, text=True, check=True).stdout.strip().rpartition(":")[2]
        main(["--no-input", "--company", "Acme", "--no-learn"], talk=Script())
        t = terminal(home, standin(claude).url, "--source", "--no-learn")
        t.answer("Where is your data?", "1")
        t.answer("Paste its address", f"postgresql://postgres:admin-pw@127.0.0.1:{port}/my-shop")
        shown = t.wait("This login can change data", 60) + t.wait("How do you want to go on?")
        sql = "\n".join(line for line in shown.splitlines() if line.strip().endswith(";"))
        assert "CREATE ROLE querion" in sql and "choose-one" not in sql
        psql(sql)
        t.answer("Type its number", "1")
        t.answer("A short name", "shop")
        t.answer("In one sentence", "")
        assert t.end() == 0
        assert "admin-pw" not in (home / ".querion" / ".env").read_text()
        source = Config.load(home / ".querion" / "querion.yaml").sources[0]
        assert source.settings["url"].startswith("postgresql://querion:")
        findings = health.asyncio.run(health.examine(home / ".querion" / "querion.yaml"))
        assert next(f for f in findings if f.part.startswith("shop")).state == "ok"
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


# Without questions --------------------------------------------------------------------------------------

ANSWERS = """
company: Acme
currency: EUR
timezone: Europe/Berlin
brain: {api_key: %s}
sources:
  - {name: shop, kind: sqlite, path: shop.db, about: The web shop}
  - {name: old, kind: sqlite, path: shop.db, password: hunter2}
channels:
  telegram: {bot_token: "123456789:AAEabcdefghijklmnopqrstuvwxyz", api: "%s"}
web: {host: 0.0.0.0, address: "https://querion.example.com", password: correct horse battery}
learn: false
"""


def test_an_answers_file_sets_up_a_server(home, standin):
    bots = standin(lambda path, *_: (200, {"ok": True, "result": {"username": "acme_bot"}}))
    os.environ["ANTHROPIC_BASE_URL"] = standin(claude).url
    (home / "answers.yaml").write_text(ANSWERS % (GOOD, bots.url))
    os.environ["QUERION_CONFIG"] = str(home / "etc" / "querion.yaml")
    (home / "etc").mkdir()
    (home / "etc" / "shop.db").write_bytes((home / "shop.db").read_bytes())
    talk = Script()
    assert main(["--answers", str(home / "answers.yaml")], talk=talk) == 0, talk.text
    assert "@acme_bot" in talk.flat and "claude-opus-5-6" in talk.flat

    text = (home / "etc" / "querion.yaml").read_text()
    for secret in (GOOD, "AAEabc", "correct horse", "scrypt:", "hunter2"):
        assert secret not in text and secret not in talk.text
    config = Config.load(home / "etc" / "querion.yaml")
    assert lock.check_password("correct horse battery", config.web["password"])
    assert "correct horse" not in (home / "etc" / ".env").read_text(), "a password is kept as a hash only"
    assert "team" in config.roles and not config.roles["team"].manage
    assert config.channels["telegram"]["bot_token"].startswith("123456789:")

    lines = len((home / "etc" / ".env").read_text().splitlines())
    assert main(["--answers", str(home / "answers.yaml")], talk=Script()) == 0
    again = Config.load(home / "etc" / "querion.yaml")
    assert [s.settings for s in again.sources] == [s.settings for s in config.sources], "running it again changes nothing"
    assert len((home / "etc" / ".env").read_text().splitlines()) == lines


def test_options_are_enough_for_a_small_server(home):
    os.environ["SHOP_FILE"] = str(home / "shop.db")
    talk = Script()
    assert main(["--no-input", "--no-learn", "--company", "Acme", "--currency", "inr", "--year-starts", "April", "--source", "shop=./shop.db"], talk=talk) == 0
    config = Config.load(home / ".querion" / "querion.yaml")
    assert (config.currency, config.year_starts, config.sources[0].kind) == ("INR", 4, "sqlite")
    assert "only inside your own Claude Code" in talk.flat


def test_a_password_in_an_address_never_stays_in_the_settings(home):
    os.environ["SHOP_URL"] = "postgresql://ann:se%2Fcret@db.invalid:5432/shop"
    talk = Script()
    assert main(["--no-input", "--no-learn", "--company", "Acme", "--source", "shop=${SHOP_URL}", "--source",
                 "other=mysql://ann:hunter2@db.invalid/other"], talk=talk) == 1
    text = (home / ".querion" / "querion.yaml").read_text()
    assert "url: ${SHOP_URL}" in text and "url: ${OTHER_URL}" in text
    assert "hunter2" not in text + talk.text and "cret" not in text + talk.text.replace("secret", "")
    assert "hunter2" in (home / ".querion" / ".env").read_text()
    assert "SHOP_URL" not in (home / ".querion" / ".env").read_text(), "it stays where the server keeps it"


@pytest.mark.parametrize("words, said", [
    (["--no-input"], "the name of the company"),
    (["--answers", "missing.yaml"], "There is no file"),
    (["--no-input", "--company", "A", "--currency", "rupees"], "three letters"),
    (["--no-input", "--company", "A", "--timezone", "Mumbai"], "an area and a city"),
    (["--no-input", "--company", "A", "--address", "http://querion.example.com"], "starts with https"),
    (["--no-input", "--company", "A", "--source", "shop=ftp://x/y"], "don't know addresses"),
    (["--chat", "myspace"], "It can be: slack"),
])
def test_what_is_wrong_is_said_plainly(home, words, said):
    talk = Script()
    assert main(words, talk=talk) == 2
    assert said in talk.flat and "Traceback" not in talk.text


def test_without_a_terminal_it_says_what_to_do(home):
    done = subprocess.run(SETUP, capture_output=True, text=True, env=dict(os.environ), cwd=home, stdin=subprocess.DEVNULL)
    assert done.returncode == 2 and "querion setup --answers" in done.stdout and "Traceback" not in done.stderr


def test_the_password_can_come_from_a_pipe(home):
    main(["--no-input", "--no-learn", "--company", "Acme"], talk=Script())
    done = subprocess.run([*SETUP, "--password"], input="correct horse battery\n", capture_output=True, text=True, env=dict(os.environ), cwd=home)
    assert done.returncode == 0, done.stdout + done.stderr
    assert lock.check_password("correct horse battery", Config.load(home / ".querion" / "querion.yaml").web["password"])
    short = subprocess.run([*SETUP, "--password"], input="short\n", capture_output=True, text=True, env=dict(os.environ), cwd=home)
    assert short.returncode == 2


# The files ------------------------------------------------------------------------------------------------

HANDMADE = """# our settings, mind the order
company: Acme      # the short name

sources:
    # the shop comes first
    - name: shop
      kind: postgres
      url: ${SHOP_URL}   # read-only login

    - {name: exports, kind: files, path: data}

# only the finance team
people:
  roles:
    finance: {tables: ["shop.*"]}
"""


def test_changes_leave_the_rest_of_a_file_as_people_wrote_it(tmp_path):
    path = tmp_path / "querion.yaml"
    path.write_text(HANDMADE)
    book = Book(path)
    book.add("sources", {"name": "ads", "kind": "sqlite", "path": "/x.db"})
    book.add("channels", {"bot_token": "${T}"}, "telegram")
    book.add("channels", {"bot_token": "${S}"}, "slack")
    book.put("currency", "INR")
    book.save()
    text = path.read_text()
    for kept in HANDMADE.splitlines():
        assert kept in text.splitlines(), kept
    found = yaml.safe_load(text)
    assert [s["name"] for s in found["sources"]] == ["shop", "exports", "ads"]
    assert list(found["channels"]) == ["telegram", "slack"] and found["currency"] == "INR"
    assert text.index("ads") < text.index("# only the finance team") < text.index("people:")
    assert not (tmp_path / "querion.yaml.bak").exists()


def test_a_shape_that_cannot_be_changed_in_place_is_written_afresh_with_a_copy(tmp_path):
    path = tmp_path / "querion.yaml"
    path.write_text("{company: Acme, sources: [{name: a, kind: sqlite, path: a.db}]}\n")
    book = Book(path)
    book.add("sources", {"name": "b", "kind": "sqlite", "path": "b.db"})
    book.save()
    assert [s["name"] for s in yaml.safe_load(path.read_text())["sources"]] == ["a", "b"]
    assert (tmp_path / "querion.yaml.bak").read_text().startswith("{company")


@pytest.mark.parametrize("value", ["plain", "with space", "a#b", " # x", "it's", 'say "hi"', "$HOME ${X}", "a=b", "x'y\"z", "'q'", "p%2Fq@h:1/d?s=1&t=2"])
def test_a_secret_comes_back_as_it_was(home, value):
    book = Book(home / "conf" / "querion.yaml")
    book.put("company", "Acme")
    book.secret("QUERION_T", value)
    book.save()
    del os.environ["QUERION_T"]
    read_env(home / "conf" / ".env")
    assert os.environ["QUERION_T"] == value


def test_a_secret_is_changed_in_place(home):
    (home / ".env").write_text("# keys\nexport A=1\nB=2 # two\n")
    book = Book(home / "querion.yaml")
    back = book.mark()
    book.secret("A", "new")
    back()
    assert book.lines[1] == "export A=1" and "A" not in os.environ
    book.secret("B", "3")
    book.save()
    assert (home / ".env").read_text() == "# keys\nexport A=1\nB=3\n"


# Chat apps, against stand-ins that follow their documentation --------------------------------------------

SLACK = {"bot_token": "xoxb-good", "app_token": "xapp-good"}


def slack(path, headers, body):
    if headers["authorization"] == "Bearer xoxb-good" and path == "/auth.test":
        return 200, {"ok": True, "user": "querion", "team": "Acme"}
    if headers["authorization"] == "Bearer xapp-good" and path == "/apps.connections.open":
        return 200, {"ok": True, "url": "wss://wss-primary.slack.com/link"}
    return 200, {"ok": False, "error": "invalid_auth"}


async def test_slack_checks_both_tokens(standin):
    base = standin(slack).url
    assert await chats.hello("slack", {**SLACK, "api": base}) == (True, "Slack knows Querion as @querion in Acme.")
    for key in SLACK:
        works, words = await chats.hello("slack", {**SLACK, key: "secret-value", "api": base})
        assert not works and words == f"{key}: Slack doesn't know this token."


async def test_other_apps_say_yes_and_no(standin):
    async def both(name, right, wrong, replies):
        base = standin(replies).url
        works, words = await chats.hello(name, {**right, "api": base})
        assert works, words
        fails, why = await chats.hello(name, {**right, **wrong, "api": base})
        assert not fails and not any(v in why for v in wrong.values()), why

    token = "123456789:AAEabcdefghijklmnopqrstuvwxyz"
    await both("telegram", {"bot_token": token}, {"bot_token": "1:wrong"},
               lambda path, *_: (200, {"ok": True, "result": {"username": "b"}}) if token in path else (401, {"ok": False, "error_code": 401}))
    await both("whatsapp", {"phone_number_id": "12345", "token": "good"}, {"token": "nope"},
               lambda path, headers, _: (200, {"verified_name": "Acme", "display_phone_number": "+91 1"}) if headers["authorization"] == "Bearer good"
               else (401, {"error": {"code": 190, "message": "Error validating access token nope"}}))
    ids = {"client_id": "0" * 8, "tenant_id": "acme"}
    await both("teams", {**ids, "client_secret": "good"}, {"client_secret": "nope"},
               lambda path, headers, body: (200, {"access_token": "t"}) if b"client_secret=good" in body and path == "/acme/oauth2/v2.0/token"
               else (401, {"error": "invalid_client", "error_description": "AADSTS7000215: Invalid client secret provided."}))
    await both("discord", {"bot_token": "good"}, {"bot_token": "nope"},
               lambda path, headers, _: (200, {"id": "1", "username": "Querion"}) if headers["authorization"] == "Bot good" else (401, {"message": "401"}))
    await both("imessage", {"api_key": "ftk_good", "project_id": "p1"}, {"api_key": "ftk_nope"},
               lambda path, headers, _: (200, {"items": [{"id": "l1"}]})
               if (headers["authorization"], headers["x-chert-project-id"]) == ("Bearer ftk_good", "p1") else (401, {"error": "no"}))


async def test_a_key_goes_to_its_own_host_only(standin):
    works, words = await chats.hello("slack", {**SLACK, "api": "https://slack.example.com/api"})
    assert not works and "no key was sent" in words
    other = standin(slack)
    first = standin(lambda *_: (302, {}, {"location": f"{other.url}/auth.test"}))
    assert not (await chats.hello("slack", {**SLACK, "api": first.url}))[0]
    assert not other.seen, "the key followed a redirect"


def test_adding_slack_writes_tokens_to_the_env_file(home, monkeypatch):
    main(["--no-input", "--no-learn", "--company", "Acme"], talk=Script())

    async def hello(name, settings):
        return settings["bot_token"] == "xoxb-good", "Slack knows Querion."
    monkeypatch.setattr(chats, "hello", hello)
    opened = []
    monkeypatch.setattr(chats.webbrowser, "open", lambda link: opened.append(link) or True)
    talk = Script("y", "xoxp-wrong-kind", "xoxb-good", "xapp-good", "1")
    assert main(["--chat", "slack"], talk=talk) == 0, talk.text
    assert opened[0].startswith("https://api.slack.com/apps?new_app=1&manifest_yaml=") and "socket_mode_enabled" in opened[0]
    assert "It starts with xoxb-." in talk.flat and "querion approve CODE" in talk.flat
    config = Config.load(home / ".querion" / "querion.yaml")
    assert config.channels["slack"] == {"bot_token": "xoxb-good", "app_token": "xapp-good", "everyone": "team"} and "team" in config.roles
    assert "xoxb" not in (home / ".querion" / "querion.yaml").read_text()


# Your own Claude Code ------------------------------------------------------------------------------------

def test_querion_in_your_own_claude_code(home, standin):
    """No key is asked for, and the person's Claude Code gets exactly one new server after a yes."""
    (home / "bin").mkdir()
    (home / "bin" / "claude").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/claude-args"\n')
    (home / "bin" / "claude").chmod(0o755)
    os.environ["PATH"] = f"{home / 'bin'}:{os.environ['PATH']}"
    main(["--no-input", "--no-learn", "--company", "Acme"], talk=Script())
    talk = Script("6", "y", "y")
    assert main(["--brain"], talk=talk) == 0, talk.text
    assert "Chat apps, schedules and the web page need one of the other ways" in talk.flat
    given = (home / "claude-args").read_text().splitlines()
    assert given[:6] == ["mcp", "add", "--scope", "user", "querion", "--"]
    assert given[-4:] == ["--config", str(home / ".querion" / "querion.yaml"), "mcp", "--tools"]
    assert Path(given[6]).is_absolute()


async def test_what_claude_says_about_a_key(home, standin):
    from querion.config import BrainSettings
    assert (await thinking.try_brain(BrainSettings())).words == thinking.NOBODY
    os.environ["ANTHROPIC_BASE_URL"] = standin(claude).url
    os.environ["ANTHROPIC_API_KEY"] = WRONG
    assert not (await thinking.try_brain(BrainSettings())).works
    os.environ["ANTHROPIC_API_KEY"] = GOOD
    assert (await thinking.try_brain(BrainSettings())).works
    other = standin(claude)
    os.environ["ANTHROPIC_BASE_URL"] = standin(lambda *_: (302, {}, {"location": other.url})).url
    assert not (await thinking.try_brain(BrainSettings())).works and not other.seen


def test_a_key_of_another_kind_is_refused_before_it_is_sent():
    for given, said in (("sk-ant-admin01-0123456789abcdef", "Admin key"), ("sk-proj-0123456789abcdef", "starts with sk-ant-")):
        with pytest.raises(ValueError, match=said):
            thinking._key(given)


# Small rules ----------------------------------------------------------------------------------------------

def test_the_read_only_login_names_this_database():
    url = "postgresql://ann:pw@db:5432/my-shop"
    text = data.read_only_login("postgres", {"url": url}, "Pass1")
    assert "PASSWORD 'Pass1'" in text and "choose-one" not in text
    text = data.read_only_login("mysql", {"url": "mysql://ann:pw@db/my-shop"}, "Pass1")
    assert "`my-shop`.*" in text
    text = data.read_only_login("postgres", {"url": url, "schemas": ["sales", "ops"]}, "Pass1")
    assert text.count("CREATE ROLE") == 1 and 'SCHEMA "sales"' in text and 'SCHEMA "ops"' in text
    assert data.as_login({"url": url}, "querion", "a/b")["url"] == "postgresql://querion:a%2Fb@db:5432/my-shop"


@pytest.mark.parametrize("receipt, package, words", [
    ('requirements = [{ name = "querion", extras = ["chat"] }]', "querion[mysql]", ["uv", "tool", "install", "querion[chat,mysql]"]),
    ('requirements = [{ name = "querion" }, { name = "boto3" }]', "anthropic[vertex]",
     ["uv", "tool", "install", "--with", "boto3", "--with", "anthropic[vertex]", "querion"]),
    ('requirements = [{ name = "querion", path = "/w/querion-1.0.0-py3-none-any.whl" }]', "querion[call]",
     ["uv", "tool", "install", "querion[call] @ file:///w/querion-1.0.0-py3-none-any.whl"]),
])
def test_a_new_package_keeps_the_ones_that_are_there(tmp_path, receipt, package, words):
    (tmp_path / "uv-receipt.toml").write_text(f"[tool]\n{receipt}\n")
    assert packages.command(package, str(tmp_path)) == words


def test_addresses_months_and_phones():
    assert page.address("querion.example.com/") == "https://querion.example.com" and page.address("http://192.168.1.5:8686") == "http://192.168.1.5:8686"
    assert company.month("4") == company.month("apr") == "April"
    assert chats.phone("+91 98765-43210") == "+919876543210"
    for wrong in ("98765 43210", "+91"):
        with pytest.raises(ValueError):
            chats.phone(wrong)


# The doctor -----------------------------------------------------------------------------------------------

def examine(home: Path, text: str) -> dict[str, health.Finding]:
    (home / "querion.yaml").write_text(text)
    return {f.part: f for f in health.asyncio.run(health.examine(home / "querion.yaml"))}


def test_the_doctor_names_each_fault_and_its_fix(home):
    (home / ".env").write_text("A=1\n")
    (home / ".env").chmod(0o644)
    taken = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    try:
        found = examine(home, f"""
company: Acme
sources: [{{name: shop, kind: sqlite, path: shop.db}}, {{name: gone, kind: sqlite, path: gone.db}}]
channels: {{telegram: {{bot_token: "${{NO_SUCH_TOKEN}}"}}, whatsapp: {{token: x}}}}
web: {{port: {taken.server_port}}}
""")
    finally:
        taken.server_close()
    assert "NO_SUCH_TOKEN" in found["Settings"].words
    assert found["Keys"].fix.startswith("chmod 600")
    assert found["shop"].state == "ok" and found["gone"].state == "bad"
    assert found["Telegram"].words == "It waits for NO_SUCH_TOKEN." and found["Telegram"].fix == "querion setup --keys" and "public address" in found["WhatsApp"].words
    assert found["What thinks"].state == "bad", "chat apps can't work without a key"
    assert "Another program" in found["Web page"].words
    assert all(f.fix for f in found.values() if f.state in ("bad", "warn"))


def test_the_doctor_as_json_and_as_an_exit_code(home, capsys):
    (home / "querion.yaml").write_text("company: Acme\nsources: [{name: shop, kind: sqlite, path: shop.db}]\n")
    assert doctor(home / "querion.yaml", as_json=True) == 0
    assert {f["part"] for f in json.loads(capsys.readouterr().out)} >= {"Settings", "Web page", "Memory"}
    assert doctor(home / "nothing.yaml", as_json=True) == 1
    capsys.readouterr()


def test_the_page_without_a_password_is_a_fault_when_others_can_reach_it(home):
    found = examine(home, "company: Acme\nweb: {host: 0.0.0.0}\n")
    assert found["Web page"].state == "bad" and found["Web page"].fix == "querion setup --password"


def test_new_tables_are_read_and_described(home):
    """Without a key the draft comes from the tables alone."""
    main(["--no-input", "--no-learn", "--company", "Acme"], talk=Script())
    talk = Script("SQLite file", "shop.db", "", "Orders of the web shop", "y")
    assert main(["--source"], talk=talk) == 0, talk.text
    assert "I read 1 table in shop" in talk.flat, talk.text
    assert "orders" in (home / ".querion" / "meaning.yaml").read_text()


def test_snowflake_gets_a_key_of_its_own(home):
    """The commands hold the public half, the private half is a file for this user only, and the same key is used again."""
    pytest.importorskip("cryptography")
    book = Book(home / "conf" / "querion.yaml")
    talk = Script("myorg-acme1", "WH", "SALES", "", "", "")
    settings = data._fill_form(talk, "snowflake", book)
    place = home / "conf" / "snowflake_key.p8"
    assert settings["private_key_file"] == str(place) and settings["user"] == "querion" and "made_key" not in settings
    assert stat.S_IMODE(place.stat().st_mode) == 0o600 and "PRIVATE" not in talk.text
    assert f"RSA_PUBLIC_KEY = '{data.key_pair(place)}'" in talk.text and "DATABASE SALES" in talk.text


def test_a_web_api_keeps_its_header_out_of_the_settings(home):
    book = Book(home / "querion.yaml")
    settings = data._fill_form(Script("https://api.example.com", "nonsense", "Authorization: Bearer abc123", "/v1/orders, /v1/orders/*"), "http", book)
    data.keep_source(book, "api", "http", settings)
    assert "abc123" not in book.text and "allow:" in book.text
    assert Config.load(home / "querion.yaml").sources[0].settings["headers"] == {"Authorization": "Bearer abc123"}


def test_in_a_container_the_page_listens_to_the_published_port_and_wants_a_password(home):
    os.environ["QUERION_IMAGE"] = "1"
    talk = Script()
    assert main(["--no-input", "--no-learn", "--company", "Acme", "--source", "shop=./shop.db"], talk=talk) == 1
    assert "needs a password" in talk.flat and "docker compose run --rm querion" in talk.flat
    with pytest.raises(lock.LockError, match="needs a password"):
        lock.Door.of(Config())
    assert main(["--page"], talk=Script("correct horse battery", "correct horse battery", "n")) == 0
    book, talk = Book(home / "other.yaml"), Script("1")
    with pytest.raises(AssertionError, match="Claude API key"):
        thinking.ask_brain(talk, book)
    assert "your own Claude Code" not in talk.flat
    config = Config.load(home / ".querion" / "querion.yaml")
    assert config.web["host"] == "0.0.0.0" and not lock.Door.of(config).here_only


def test_calls_are_not_mentioned_until_this_version_has_them(home, monkeypatch, capsys):
    monkeypatch.setattr(calls, "ready", lambda: False)
    talk = Script()
    assert main(["--calls"], talk=talk) == 2 and talk.flat.strip().endswith("Calls aren't in this version yet.")
    assert not list(home.rglob("querion.yaml")) and not list(home.rglob(".env"))
    with pytest.raises(SystemExit):
        main(["--help"])
    assert "call" not in capsys.readouterr().out.replace("called", "").lower()
    path = home / "querion.yaml"
    path.write_text("company: Acme\nsources: [{name: shop, kind: sqlite, path: shop.db}]\n")
    menu = Script("done")
    assert main(["--config", str(path)], talk=menu) == 0 and "facetime" not in menu.flat.lower() and "calls" not in menu.flat.lower()
    assert "Calls" not in examine(home, "company: Acme\n")
    told = examine(home, "company: Acme\ncall: {on: true}\n")["Calls"]
    assert told.state == "bad" and told.words == "Calls aren't in this version yet."


def test_calls_when_this_version_has_them(home, monkeypatch):
    monkeypatch.setattr(calls, "ready", lambda: True)
    monkeypatch.setattr(packages, "has", lambda module, has=packages.has: module == "livekit.agents" or has(module))
    tried = iter([(False, "LiveKit didn't accept these."), (True, "LiveKit accepts the key.")])

    async def livekit():
        assert os.environ["LIVEKIT_URL"] == "wss://acme.livekit.cloud"
        return next(tried)
    monkeypatch.setattr(calls, "try_livekit", livekit)
    path, secret = home / "querion.yaml", "s" * 40
    path.write_text("company: Acme\n")
    keys = ["wss://acme.livekit.cloud", "APIkey1234", secret]
    talk = Script(*keys, "again", *keys, "+919800000000", "me", "yes", "12", "4444", "1234", "4815")
    assert main(["--config", str(path), "--calls"], talk=talk) == 0
    kept = yaml.safe_load(path.read_text())
    owner = kept["people"]["members"][0]
    assert kept["call"] == {"only": owner["name"], "code": "${QUERION_CALL_CODE}", "on": True} and owner["call"] == "+919800000000"
    assert "4815" in (home / ".env").read_text() and "4815" not in path.read_text() and "4815" not in talk.flat
    assert talk.flat.count("easy to guess") == 2 and "Use 4 to 6 digits." in talk.flat
    assert secret in (home / ".env").read_text() and secret not in path.read_text() and secret not in talk.flat
    assert "querion call" in talk.flat and "@trychert/facetime" in talk.flat


@pytest.mark.parametrize(("replies", "want"), [
    (["me", "no"], {"only": "Owner", "code": False}),
    (["many", "acme-line", "ftk_" + "k" * 20, "4815"], {"project_id": "acme-line", "api_key": "${CHERT_API_KEY}", "code": "${QUERION_CALL_CODE}"}),
])
def test_who_may_call(home, monkeypatch, replies, want):
    monkeypatch.setattr(calls, "ready", lambda: True)
    monkeypatch.setattr(packages, "has", lambda module, has=packages.has: module == "livekit.agents" or has(module))

    async def livekit():
        return True, "LiveKit accepts the key."
    monkeypatch.setattr(calls, "try_livekit", livekit)
    path = home / "querion.yaml"
    path.write_text("company: Acme\ncall: {on: true, only: Somebody, picture: upright}\n")
    talk = Script("wss://acme.livekit.cloud", "APIkey1234", "s" * 40, "+919800000000", *replies)
    assert main(["--config", str(path), "--calls"], talk=talk) == 0
    assert yaml.safe_load(path.read_text())["call"] == {"picture": "upright", **want, "on": True} and not talk.replies
