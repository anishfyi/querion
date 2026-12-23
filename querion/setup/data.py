"""Data sources: a short form for each kind, a test, and the SQL for a login that can only read."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import secrets
import string
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from querion.config import Config
from querion.setup import packages
from querion.setup.book import Book, _write, tidy
from querion.setup.talk import Option, Talk


@dataclass(frozen=True)
class Field:
    key: str
    question: str
    secret: bool = False
    optional: bool = False
    default: str = ""
    path: bool = False
    many: bool = False
    login: bool = False  # after this one, show how to make an account that can only read, with the names given so far


@dataclass(frozen=True)
class Form:
    title: str
    hint: str = ""
    port: int = 0  # databases with an address also take it as one link
    scheme: str = ""
    fields: list[Field] = field(default_factory=list)
    before: str = ""


_USER = "querion"
_KEY_FILE = Field("credentials", "Path of the service account's key file (JSON)", path=True)

FORMS: dict[str, Form] = {
    "postgres": Form("Postgres", "also Supabase, Neon, Amazon RDS and Cloud SQL", 5432, "postgresql"),
    "mysql": Form("MySQL", "also Aurora and PlanetScale", 3306, "mysql"),
    "mariadb": Form("MariaDB", "", 3306, "mariadb"),
    "sqlserver": Form("SQL Server", "also Azure SQL", 1433, "mssql"),
    "bigquery": Form(
        "BigQuery",
        fields=[
            Field("datasets", "Datasets to read, with commas between them", optional=True, many=True),
            Field("project", "Google Cloud project", login=True),
            _KEY_FILE,
        ],
    ),
    "snowflake": Form(
        "Snowflake",
        fields=[
            Field("account", "Account, for example myorg-account123"),
            Field("warehouse", "Warehouse"),
            Field("database", "Database", login=True),
            Field("user", "User", default=_USER),
            Field("role", "Role", default=_USER),
            Field("private_key_file", "Path of the user's private key file (.p8)", path=True),
        ],
    ),
    "redshift": Form("Amazon Redshift", "", 5439, "redshift"),
    "databricks": Form(
        "Databricks",
        fields=[
            Field("host", "Workspace address, for example dbc-123.cloud.databricks.com"),
            Field("warehouse", "ID of the SQL warehouse"),
            Field("catalog", "Catalog", login=True),
            Field("client_id", "Client id of the service principal"),
            Field("client_secret", "Its OAuth secret", secret=True),
        ],
    ),
    "clickhouse": Form("ClickHouse", "", 8443, "https"),
    "duckdb": Form("DuckDB file", fields=[Field("path", "Path of the file", path=True)]),
    "sqlite": Form("SQLite file", fields=[Field("path", "Path of the file", path=True)]),
    "files": Form("CSV, Excel and Parquet files", "a folder on this computer", fields=[Field("path", "Path of the folder", path=True)]),
    "sheets": Form(
        "Google Sheets",
        fields=[Field("sheet", "Link of the sheet"), replace(_KEY_FILE, optional=True)],
        before="A sheet that anyone with the link may see needs nothing more. For a private one, make a service account at Google Cloud, "
        "download its key as JSON, and share the sheet with the account's address as a viewer.",
    ),
    "stripe": Form("Stripe", fields=[Field("key", "Restricted key (starts with rk_)", secret=True)]),
    "shopify": Form(
        "Shopify",
        fields=[
            Field("shop", "Shop, the part before .myshopify.com"),
            Field("client_id", "Client ID of the app"),
            Field("client_secret", "Its client secret", secret=True),
        ],
        before="At https://dev.shopify.com, make an app for your shop, install it, and open its settings.",
    ),
    "razorpay": Form("Razorpay", fields=[Field("key_id", "Key id (starts with rzp_)"), Field("key_secret", "Key secret", secret=True)]),
    "hubspot": Form("HubSpot", fields=[Field("token", "Service key", secret=True)]),
    "ga4": Form("Google Analytics", fields=[Field("property", "Property id, only digits"), _KEY_FILE]),
    "http": Form(
        "Another web API",
        "only GET, and only the paths you name",
        fields=[
            Field("base_url", "Its address, for example https://api.example.com"),
            Field("header", "The header that signs in, such as Authorization: Bearer abc", secret=True, optional=True),
            Field("allow", "Paths Querion may read, with commas between them. * is one step, ** is all below: /v1/orders, /v1/orders/*", many=True),
        ],
    ),
    "mcp": Form(
        "Tools of an MCP server",
        "only the tools you name",
        fields=[
            Field("url", "Its address, for example https://mcp.example.com/mcp"),
            Field("header", "The header that signs in, such as Authorization: Bearer abc", secret=True, optional=True),
            Field("tools", "Tools Querion may use, with commas between them. Name only tools that read", many=True),
        ],
    ),
}

SCHEMES = {
    "postgres": "postgres",
    "postgresql": "postgres",
    "redshift": "redshift",
    "mysql": "mysql",
    "mariadb": "mariadb",
    "mssql": "sqlserver",
    "sqlserver": "sqlserver",
    "clickhouse": "clickhouse",
}


@dataclass
class Tried:
    works: bool
    words: str
    can_write: bool = False
    needs: str = ""  # a package that has to be added first


async def try_source(name: str, kind: str, settings: dict[str, Any], folder: Path) -> Tried:
    """Open a source, look at its tables, and see whether its login could write."""
    from querion.sources import make
    from querion.sources.base import SourceError

    source = None
    try:
        source = make(name, kind, {"about": "", **settings, "base_dir": str(folder)})
        async with asyncio.timeout(60):
            await source.open()
            found, tables = await source.check(), await source.tables()
        words = found.detail or "Connected."
        if tables and "table" not in words:
            words = f"{words.rstrip('.')}. {len(tables):,} {'table' if len(tables) == 1 else 'tables'}."
        return Tried(found.ok, words, bool(found.can_write))
    except TimeoutError:
        return Tried(False, "It didn't answer within a minute. Check the address, and whether this computer may reach it.")
    except SourceError as exc:
        needs = re.search(r"querion\[[\w,]+\]", str(exc))
        return Tried(False, str(exc), needs=needs.group(0) if needs else "")
    except Exception as exc:  # a driver's own words may hold the address
        return Tried(False, f"It didn't open ({type(exc).__name__}).")
    finally:
        if source is not None:
            with contextlib.suppress(Exception):  # closing what never opened is no news
                await source.close()


# The login that can only read ------------------------------------------------------------------------


def new_password() -> str:
    """Letters and digits only, so that it needs no quoting anywhere, with one of each kind for strict servers."""
    letters = string.ascii_letters + string.digits
    while True:
        made = "".join(secrets.choice(letters) for _ in range(24))
        if any(c.islower() for c in made) and any(c.isupper() for c in made) and any(c.isdigit() for c in made):
            return made


def read_only_login(kind: str, settings: dict[str, Any], password: str) -> str:
    """What makes a login that can only read this very database, from the source's own template."""
    from querion.sources import KINDS

    module, _, name = KINDS[kind].partition(":")
    try:
        import importlib

        text = str(getattr(getattr(importlib.import_module(module), name), "read_only_login", "") or "")
    except ImportError:
        return ""
    database = database_of(settings)
    text = text.replace("choose-one", password)
    if database:
        text = re.sub(r"\bshop\b", _name_for(kind, database).replace("\\", r"\\"), text)
    if warehouse := settings.get("warehouse"):
        text = re.sub(r"\bcompute\b", str(warehouse), text)
    if project := settings.get("project"):
        text = text.replace("PROJECT", str(project))
    schemas = [s for s in settings.get("schemas") or [] if s != "public"]
    if schemas and "SCHEMA public" in text:
        role, *grants = text.splitlines()
        text = "\n".join([role, *(line.replace("SCHEMA public", f'SCHEMA "{schema}"') for schema in schemas for line in grants)])
    return text


def _name_for(kind: str, name: str) -> str:
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return name
    quoted = name.replace("`", "``") if kind in ("mysql", "mariadb", "databricks", "clickhouse") else name.replace('"', '""')
    return f"`{quoted}`" if kind in ("mysql", "mariadb", "databricks", "clickhouse") else f'"{quoted}"'


def database_of(settings: dict[str, Any]) -> str:
    if settings.get("database") or settings.get("catalog"):
        return str(settings.get("database") or settings.get("catalog"))
    return unquote(urlsplit(str(settings.get("url") or "")).path.strip("/"))


def as_login(settings: dict[str, Any], user: str, password: str) -> dict[str, Any]:
    """The same database with another login."""
    if not settings.get("url"):
        return {**settings, "user": user, "password": password}
    at = urlsplit(str(settings["url"]))
    host = at.netloc.rpartition("@")[2]
    return {**settings, "url": urlunsplit(at._replace(netloc=f"{quote(user, safe='')}:{quote(password, safe='')}@{host}"))}


# In the wizard ---------------------------------------------------------------------------------------


def kinds_on_offer() -> list[Option]:
    """The kinds that this version can open. One whose module isn't there yet isn't shown."""
    from querion.sources import KINDS

    return [Option(kind, form.title, form.hint) for kind, form in FORMS.items() if kind in KINDS and packages.has(KINDS[kind].partition(":")[0])]


def add_source(talk: Talk, book: Book) -> str:
    """Ask for one source, test it, and keep it. Returns its name, or nothing when it was left out."""
    kind = talk.choose("Where is your data?", kinds_on_offer())
    form = FORMS[kind]
    talk.title(form.title)
    if form.before:
        talk.say(form.before)
        talk.say()
    words = read_only_login(kind, {}, "")
    if words and "\n" not in words:
        talk.say(words)
        talk.say()
    if form.port:
        talk.note("Best is a login that can only read. If you don't have one, use the one you have, and I'll show you how to make it.")
        talk.say()
    settings = _fill_form(talk, kind, book)
    folder = book.path.parent
    while True:
        found = talk.working(f"Opening {form.title}", try_source("source", kind, settings, folder))
        if found.works:
            talk.good(found.words)
            if not found.can_write:
                break
            changed = _with_less_power(talk, kind, settings)
            if changed is None:
                break
            settings = changed
            continue
        talk.bad(found.words)
        if found.needs and packages.offer(talk, found.needs, form.title):
            continue
        after = talk.choose(
            "What now?",
            [
                Option("again", "Enter it again"),
                Option("retry", "Try the same once more"),
                Option("keep", "Keep it, and fix it later"),
                Option("leave", "Leave it out"),
            ],
            "again",
        )
        if after == "leave":
            return ""
        if after == "keep":
            break
        if after == "again":
            settings = _fill_form(talk, kind, book)
    taken = {str(s.get("name")) for s in book.data.get("sources") or []}
    name = talk.ask("A short name for it", _suggest(kind, settings, taken), check=_named(taken))
    about = talk.ask("In one sentence, what is in it?", optional=True)
    keep_source(book, name, kind, settings, about)
    return name


def _fill_form(talk: Talk, kind: str, book: Book) -> dict[str, Any]:
    form = FORMS[kind]
    if form.port:
        example = f"{form.scheme}://user:password@host:{form.port}/database"
        given = talk.ask(
            f"Paste its address, such as {example}. Press Enter to give the parts one by one.", hidden=True, optional=True, check=_address(form)
        )
        if given:
            at = urlsplit(given)
            talk.note(f"  User {unquote(at.username or '') or 'not given'}, server {at.hostname}, database {at.path.strip('/') or 'not given'}.")
            talk.say()
            return {"url": given}
        fields = [
            Field("host", "Server"),
            Field("port", "Port", default=str(form.port)),
            Field("database", "Database"),
            Field("user", "User"),
            Field("password", "Password", secret=True),
        ]
    else:
        fields = form.fields
    out: dict[str, Any] = {}
    for f in fields:
        check = _path if f.path else _port if f.key == "port" else _header if f.key == "header" else None
        default = str(out.pop("made_key", "")) if f.path else f.default
        given = talk.ask(f.question, default, hidden=f.secret, optional=f.optional, check=check)
        if f.key == "header" and given:
            name, _, value = given.partition(":")
            out["headers"] = {name.strip(): value.strip()}
        elif given:
            out[f.key] = int(given) if f.key == "port" else [p.strip() for p in given.split(",") if p.strip()] if f.many else given
        if f.login:
            out |= _account(talk, kind, out, book)
    return out


def _account(talk: Talk, kind: str, settings: dict[str, Any], book: Book) -> dict[str, Any]:
    """Show how to make the account that Querion signs in with, for services where people seldom have one ready."""
    text, extra = read_only_login(kind, settings, ""), {}
    if kind == "bigquery":
        mail = f"{_USER}@{settings['project']}.iam.gserviceaccount.com"
        text += f"\ngcloud iam service-accounts keys create querion-key.json --iam-account={mail}"
    if kind == "snowflake" and packages.has("cryptography"):
        place = book.path.parent / "snowflake_key.p8"
        text = text.replace("RSA_PUBLIC_KEY = '...'", f"RSA_PUBLIC_KEY = '{key_pair(place)}'")
        extra = {"made_key": str(place)}
        talk.say(f"I made a private key for Snowflake in {tidy(place)}. Its public half is in the commands below.")
    talk.say("If Querion has no account there yet, run this as an administrator. It makes one that can only read:")
    talk.code(text)
    return extra


def key_pair(place: Path) -> str:
    """A private key in a file that only this user can read, and the public half as Snowflake wants it. An existing key is used again."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    if place.exists():
        key = serialization.load_pem_private_key(place.read_bytes(), None)
    else:
        key = rsa.generate_private_key(65537, 2048)
        place.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        plain = serialization.NoEncryption()
        _write(place, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, plain).decode(), 0o600)
    public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return "".join(line for line in public.splitlines() if not line.startswith("-"))


def _header(given: str) -> str:
    if not re.fullmatch(r"[A-Za-z][\w-]*:\s*\S.*", given):
        raise ValueError("Write the name, a colon and the value, for example Authorization: Bearer abc")
    return given


def _address(form: Form) -> Callable[[str], str]:
    known = (
        {s for s, kind in SCHEMES.items() if FORMS[kind].title == form.title}
        | {form.scheme}
        | ({"http", "https"} if form.scheme == "https" else set())
    )

    def check(given: str) -> str:
        given = given.strip("'\"")
        at = urlsplit(given)
        if at.scheme.split("+")[0] not in known or not at.hostname:
            raise ValueError(f"It looks like {form.scheme}://user:password@host:{form.port}/database.")
        return given

    return check


def _path(given: str) -> str:
    """A whole path, since the settings file may be somewhere else."""
    path = Path(given.strip("'\"")).expanduser()
    path = path if path.is_absolute() else Path.cwd() / path
    if not any(c in given for c in "*?") and not path.exists():
        raise ValueError(f"There is nothing at {path}.")
    return str(path)


def _port(given: str) -> str:
    if not given.isdigit() or not 0 < int(given) < 65536:
        raise ValueError("A port is a number up to 65535.")
    return given


def _with_less_power(talk: Talk, kind: str, settings: dict[str, Any]) -> dict[str, Any] | None:
    """The login could change data. Show how to make one that can't. None to keep it."""
    password = new_password()
    text = read_only_login(kind, settings, password)
    talk.warn("This login can change data. Querion only reads, and it refuses everything else, but a login that can't write is the stronger lock.")
    if not text:
        return None
    talk.say()
    if ";" not in text:  # words, not commands
        talk.say(text)
        return None
    where = f"in the database {database_of(settings)}, " if database_of(settings) else ""
    talk.say(f"Run this {where}as an administrator. It makes the login {_USER}, which can only read:")
    talk.code(text)
    if "DEFAULT PRIVILEGES" in text:
        talk.note("Tables that another user of the database makes later need the line with GRANT SELECT once more.")
        talk.say()
    has_password = password in text
    picked = talk.choose(
        "How do you want to go on?",
        [
            *([Option("made", f"I ran it. Use the login {_USER} from now on")] if has_password else []),
            Option("other", "I'll enter another login"),
            Option("keep", "Keep this login for now"),
        ],
        "made" if has_password else "keep",
    )
    if picked == "made":
        return as_login(settings, _USER, password)
    if picked == "other":
        return as_login(settings, talk.ask("User"), talk.ask("Password", hidden=True))
    return None


def _suggest(kind: str, settings: dict[str, Any], taken: set[str]) -> str:
    wanted = database_of(settings) if kind not in ("snowflake", "databricks") or settings.get("database") else kind
    if settings.get("path"):
        wanted = Path(settings["path"]).stem
    base = re.sub(r"\W+", "_", wanted.lower()).strip("_") or kind
    base = base if base[0].isalpha() and base not in ("postgres", "defaultdb", "main") else kind
    name, n = base, 2
    while name in taken:
        name, n = f"{base}{n}", n + 1
    return name


def _named(taken: set[str]) -> Callable[[str], str]:
    def check(given: str) -> str:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", given):
            raise ValueError("Use one word of letters, digits and underscores, for example shop.")
        if given in taken:
            raise ValueError(f"There is already a source called {given}.")
        return given

    return check


def keep_source(book: Book, name: str, kind: str, settings: dict[str, Any], about: str = "", old: dict[str, Any] | None = None) -> None:
    """Write a source down, with its secrets in .env. When it replaces an old one, the secrets keep their names."""
    kept: dict[str, Any] = {"name": name, "kind": kind}
    for key, value in settings.items():
        if is_secret(kind, key, value):
            held = re.fullmatch(r"\$\{(\w+)\}", str((old or {}).get(key) or ""))
            value = book.secret(held.group(1) if held else book.free_name(f"{name}_{key}"), str(value))
        if isinstance(value, dict) and key in ("headers", "params", "env"):
            value = {
                k: book.secret(book.free_name(f"{name}_{k}"), v) if isinstance(v, str) and v and not re.search(r"\$\{\w+\}", v) else v
                for k, v in value.items()
            }
        kept[key] = value
    if about:
        kept["about"] = about
    book.add("sources", kept)
    book.save()


_SECRET = re.compile(r"password|passphrase|secret|token|private_key$|^key$|api_key|^headers?$")


def is_secret(kind: str, key: str, value: Any) -> bool:
    """Whether a setting belongs in .env. An address counts when it holds a password."""
    if not isinstance(value, str) or not value or re.fullmatch(r"\$\{\w+\}", value):
        return False
    return bool(_SECRET.search(key)) or (key in ("url", "dsn") and bool(urlsplit(value).password))


def from_words(given: str) -> tuple[str, str, dict[str, Any]]:
    """`shop=postgresql://...` or `exports=./files` as name, kind and settings, for `--source`."""
    name, _, where = given.partition("=")
    if not where:
        raise ValueError("Write it as name=address, for example shop='${SHOP_URL}' or exports=./files")
    held = re.fullmatch(r"\$\{(\w+)\}", where)
    real = os.environ.get(held.group(1), "") if held else where
    if held and not real:
        raise ValueError(f"{held.group(1)} isn't set in the environment.")
    if real.startswith("https://docs.google.com/spreadsheets"):
        return name, "sheets", {"sheet": real}
    scheme = real.partition("://")[0].split("+")[0] if "://" in real else ""
    if scheme in SCHEMES:
        return name, SCHEMES[scheme], {"url": where}
    if scheme:
        raise ValueError(f"I don't know addresses that start with {scheme}://. Use an answers file for this source.")
    path = _path(real)
    end = Path(path).suffix.lower()
    kind = "duckdb" if end in (".duckdb", ".ddb") else "sqlite" if end in (".db", ".sqlite", ".sqlite3") else "files"
    return name, kind, {"path": path}


# Learning what the tables mean -------------------------------------------------------------------------


async def learn(config: Config, name: str, tell: Callable[[str], None], *, thinks: bool) -> str:
    """Draft `meaning.yaml` for one source. Without a model the draft comes from the tables alone."""
    from querion import brain as brains
    from querion.library import Library
    from querion.mind.learn import learn as read
    from querion.mind.meaning import Meaning
    from querion.types import Event

    async def on_event(event: Event) -> None:
        if event.text:
            tell(event.text)

    config = replace(config, sources=[s for s in config.sources if s.name == name])
    library, brain = Library(config), None
    try:
        await library.open()
        if fault := library.shelves[name].fault:
            return f"I couldn't read {name}: {fault}"
        brain = brains.make(config.brain) if thinks else None
        app = SimpleNamespace(config=config, library=library, meaning=Meaning.from_config(config))
        return (await read(app, name, on_event, think=brain.think if brain else None)).text
    finally:
        await library.close()
        if brain:
            await brain.close()


def teach(talk: Talk, book: Book, name: str, *, thinks: bool) -> None:
    if not packages.has("querion.mind.learn"):
        return
    talk.say(
        f"I can now read the tables of {name} and draft what they mean: which are the main numbers, how the tables belong together, "
        "and which columns hold personal data. You check the draft afterwards."
    )
    if not talk.yes("Do it now?"):
        talk.note(f"Later: querion learn {name}")
        return
    try:
        text = talk.watching(f"Reading {name}", lambda tell: learn(book.config(), name, tell, thinks=thinks))
    except Exception as exc:  # the source is set up either way
        talk.bad(f"That stopped halfway ({type(exc).__name__}). Try again with: querion learn {name}")
        return
    talk.say(text)
    talk.say()
    talk.note("Correct the draft in the web page under Metrics, or in meaning.yaml beside the settings.")
