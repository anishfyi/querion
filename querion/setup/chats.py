"""Chat apps: the steps in each app's own words, the keys it needs, and one friendly request to see that they work."""

from __future__ import annotations

import re
import secrets
import webbrowser
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from querion.setup import packages, page
from querion.setup.book import Book, tidy
from querion.setup.talk import Option, Talk


@dataclass(frozen=True)
class Field:
    key: str
    question: str
    env: str = ""  # the name of the secret; a field without one is written in the settings
    looks: str = ""  # what a right value matches
    wrong: str = ""  # what to say when it doesn't


@dataclass(frozen=True)
class Chat:
    title: str
    hint: str
    module: str  # its library, when it needs one
    steps: Callable[[str], list[str]]
    fields: list[Field]
    hello: Callable[[dict[str, Any]], Awaitable[str]]
    address: bool = False  # the app calls Querion, so it needs a public address
    all_in: str = ""  # who `everyone` is


class No(Exception):
    """The app said no. The words hold no key and no address with one."""


# One request each -----------------------------------------------------------------------------------


async def _call(method: str, url: str, *, hosts: set[str], what: str, **more: Any) -> dict[str, Any]:
    """Send a key to the host it belongs to, never further, and never show it."""
    at = urlsplit(url)
    if not (at.scheme == "https" and at.hostname in hosts) and at.hostname != "127.0.0.1":
        raise No(f"The address for {what} isn't one of its own, so no key was sent.")
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as web:
            reply = await web.request(method, url, **more)
        body = reply.json()
    except httpx.HTTPError as exc:
        raise No(f"{what} can't be reached ({type(exc).__name__}). Check the internet connection.") from None
    except ValueError:
        raise No(f"{what} sent something that isn't an answer.") from None
    return body if isinstance(body, dict) else {}


async def _slack(s: dict[str, Any]) -> str:
    base = str(s.get("api") or "https://slack.com/api/").rstrip("/")
    said = {
        "invalid_auth": "Slack doesn't know this token.",
        "not_authed": "Slack doesn't know this token.",
        "token_revoked": "This token was revoked.",
        "account_inactive": "The app was removed from the workspace.",
        "missing_scope": "The token lacks a scope. It needs connections:write.",
    }
    for key, name in (("bot_token", "auth.test"), ("app_token", "apps.connections.open")):
        body = await _call("POST", f"{base}/{name}", hosts={"slack.com"}, what="Slack", headers={"Authorization": f"Bearer {s.get(key, '')}"})
        if not body.get("ok"):
            error = str(body.get("error") or "")
            raise No(f"{key}: " + said.get(error, f"Slack said {re.sub(r'[^a-z_]', '', error) or 'no'}."))
        if key == "bot_token":
            who = f"@{body.get('user') or 'querion'} in {body.get('team') or 'your workspace'}"
    return f"Slack knows Querion as {who}."


async def _telegram(s: dict[str, Any]) -> str:
    base = str(s.get("api") or "https://api.telegram.org").rstrip("/")
    body = await _call("GET", f"{base}/bot{s.get('bot_token', '')}/getMe", hosts={"api.telegram.org"}, what="Telegram")
    if not body.get("ok"):
        raise No("Telegram doesn't know this token. Copy it again from @BotFather.")
    who = (body.get("result") or {}).get("username", "")
    return f"Telegram knows Querion as @{who}. Find it at https://t.me/{who}"


async def _whatsapp(s: dict[str, Any]) -> str:
    base = str(s.get("api") or "https://graph.facebook.com/v27.0").rstrip("/")
    body = await _call(
        "GET",
        f"{base}/{s.get('phone_number_id', '')}",
        hosts={"graph.facebook.com"},
        what="Meta",
        params={"fields": "display_phone_number,verified_name"},
        headers={"Authorization": f"Bearer {s.get('token', '')}"},
    )
    if error := body.get("error"):
        code = error.get("code") if isinstance(error, dict) else ""
        raise No(
            "Meta doesn't accept this token." if code == 190 else f"Meta said no (code {code}). Check the phone number id and the token's rights."
        )
    return f"WhatsApp knows this number as {body.get('verified_name') or 'yours'}, {body.get('display_phone_number') or ''}."


async def _teams(s: dict[str, Any]) -> str:
    if not s.get("client_secret"):
        return "Teams will sign in with your certificate."
    base = str(s.get("api") or "https://login.microsoftonline.com").rstrip("/")
    form = {
        "grant_type": "client_credentials",
        "client_id": s.get("client_id", ""),
        "client_secret": s["client_secret"],
        "scope": "https://api.botframework.com/.default",
    }
    body = await _call(
        "POST",
        f"{base}/{quote(str(s.get('tenant_id', '')), safe='')}/oauth2/v2.0/token",
        hosts={"login.microsoftonline.com"},
        what="Microsoft",
        data=form,
    )
    if not body.get("access_token"):
        code = next(iter(re.findall(r"AADSTS\d+", str(body.get("error_description") or ""))), "")
        why = {
            "AADSTS7000215": "The client secret is wrong. Copy its value, not its id.",
            "AADSTS700016": "There is no app with this client id in your company.",
            "AADSTS90002": "Microsoft doesn't know this tenant id.",
            "AADSTS7000222": "The client secret has expired. Make a new one.",
        }
        raise No(why.get(code, f"Microsoft didn't accept the app{f' ({code})' if code else ''}."))
    return "Microsoft accepts the app."


async def _imessage(s: dict[str, Any]) -> str:
    base = str(s.get("api") or "https://app.chert.dev/api/v1").rstrip("/")
    body = await _call(
        "GET",
        f"{base}/lines",
        hosts={"app.chert.dev", "app.trychert.com"},
        what="Chert",
        headers={"Authorization": f"Bearer {s.get('api_key', '')}", "X-Chert-Project-Id": str(s.get("project_id", ""))},
    )
    found = body.get("items") or body.get("lines") or body.get("data")
    if not isinstance(found, list):
        raise No("Chert doesn't accept this key for this project.")
    if not found:
        raise No("Your Chert project has no line yet. Get one at https://app.chert.dev.")
    return f"Chert knows your project. It has {len(found)} {'line' if len(found) == 1 else 'lines'}."


async def _discord(s: dict[str, Any]) -> str:
    base = str(s.get("api") or "https://discord.com/api/v10").rstrip("/")
    body = await _call("GET", f"{base}/users/@me", hosts={"discord.com"}, what="Discord", headers={"Authorization": f"Bot {s.get('bot_token', '')}"})
    if not body.get("id"):
        raise No("Discord doesn't know this token. Reset it under Bot and copy the new one.")
    return f"Discord knows Querion as {body.get('username', '')}."


# The apps -------------------------------------------------------------------------------------------

CHATS: dict[str, Chat] = {
    "slack": Chat(
        "Slack",
        "ten minutes; works behind a firewall",
        "slack_bolt",
        lambda _: [
            "The link below opens Slack with everything filled in. Pick your workspace, choose Next, then Create.",
            "Open Install App on the left and choose Install to Workspace. Copy the Bot User OAuth Token.",
            "Open Basic Information, go to App-Level Tokens and choose Generate Token and Scopes. "
            "Add the scope connections:write, generate it, and copy it.",
        ],
        [
            Field("bot_token", "Bot User OAuth Token (starts with xoxb-)", "SLACK_BOT_TOKEN", r"xoxb-\S+", "It starts with xoxb-."),
            Field("app_token", "App-level token (starts with xapp-)", "SLACK_APP_TOKEN", r"xapp-\S+", "It starts with xapp-."),
        ],
        _slack,
        all_in="everybody in your Slack workspace",
    ),
    "telegram": Chat(
        "Telegram",
        "two minutes; works behind a firewall",
        "aiogram",
        lambda _: [
            "In Telegram, write /newbot to @BotFather.",
            "Give it a name, for example Querion, and a username that ends in bot.",
            "Copy the token from its reply.",
        ],
        [Field("bot_token", "Bot token", "TELEGRAM_BOT_TOKEN", r"\d+:[\w-]{20,}", "It looks like 123456789:AAE and more letters.")],
        _telegram,
    ),
    "whatsapp": Chat(
        "WhatsApp",
        "half an hour; needs a Meta business account and a public address",
        "",
        lambda address: [
            "At https://developers.facebook.com/apps make an app with the use case WhatsApp, or open the one you have.",
            "Under WhatsApp, API setup, add a phone number for Querion and copy its Phone number ID.",
            "In Meta Business settings, under System users, generate a token that doesn't expire, with whatsapp_business_messaging. Copy it.",
            "In your app, under App settings, Basic, copy the App secret.",
        ],
        [
            Field("phone_number_id", "Phone number ID", "", r"\d{5,}", "It has only digits, and it isn't the phone number."),
            Field("token", "Token of the system user", "WHATSAPP_TOKEN", r"\S{20,}", "It is one long word."),
            Field("app_secret", "App secret", "WHATSAPP_APP_SECRET", r"[0-9a-f]{32}", "It has 32 characters, 0 to 9 and a to f."),
        ],
        _whatsapp,
        address=True,
    ),
    "teams": Chat(
        "Microsoft Teams",
        "half an hour; needs an Azure account and a public address",
        "microsoft_teams",
        lambda address: [
            "In the Azure portal, open App registrations and choose New registration. Take accounts in this organisation only.",
            "Copy the Application (client) ID and the Directory (tenant) ID.",
            "Under Certificates & secrets, make a new client secret and copy its value.",
            "Make an Azure Bot with this app: type Single Tenant, and use the existing app registration.",
            f"In the bot, under Configuration, set the messaging endpoint to {address or 'your address'}/api/messages. "
            "Under Channels, add Microsoft Teams.",
        ],
        [
            Field("client_id", "Application (client) ID", "", r"[0-9a-fA-F-]{36}", "It looks like 00000000-0000-0000-0000-000000000000."),
            Field("tenant_id", "Directory (tenant) ID", "", r"[0-9a-fA-F-]{36}", "It looks like 00000000-0000-0000-0000-000000000000."),
            Field("client_secret", "Value of the client secret", "TEAMS_CLIENT_SECRET", r"\S{20,}", "Copy the value, not the id."),
        ],
        _teams,
        address=True,
        all_in="everybody in your company",
    ),
    "discord": Chat(
        "Discord",
        "five minutes; works behind a firewall",
        "discord",
        lambda _: [
            "At https://discord.com/developers/applications make a new application.",
            "Under Bot, choose Reset Token and copy it. Leave the intents off, because Querion doesn't read messages that aren't meant for it.",
            "Under OAuth2, URL Generator, tick bot and applications.commands, then Send Messages, Attach Files and Read Message History. "
            "Open the link it makes and pick your server.",
        ],
        [Field("bot_token", "Bot token", "DISCORD_BOT_TOKEN", r"\S{50,}", "It is one long word with two dots.")],
        _discord,
    ),
    "imessage": Chat(
        "iMessage",
        "needs a Chert line, from $25 a month",
        "",
        lambda _: [
            "Sign in at https://app.chert.dev and get a line. You pay Chert for it, not Querion.",
            "Open https://app.chert.dev/developer and make a project API key. Only the owner of the project can.",
            "Copy the project's id from the same page.",
        ],
        [
            Field("project_id", "Project id", "", r"[\w-]{6,}", "It is one word."),
            Field("api_key", "Project API key (starts with ftk_)", "CHERT_API_KEY", r"ftk_\S+", "It starts with ftk_."),
        ],
        _imessage,
    ),
}


def on_offer() -> list[Option]:
    """The apps that this version can run."""
    from querion.channels import CHANNELS

    return [
        Option(name, chat.title, chat.hint) for name, chat in CHATS.items() if name in CHANNELS and packages.has(CHANNELS[name].partition(":")[0])
    ]


def slack_link() -> str:
    """Slack's own page for a new app, with Querion's settings filled in."""
    text = files("querion.channels").joinpath("slack_manifest.yaml").read_text(encoding="utf-8")
    text = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
    return f"https://api.slack.com/apps?new_app=1&manifest_yaml={quote(text, safe='')}"


async def hello(name: str, settings: dict[str, Any]) -> tuple[bool, str]:
    try:
        return True, await CHATS[name].hello(settings)
    except No as exc:
        return False, str(exc)


# In the wizard ---------------------------------------------------------------------------------------


def add_chat(talk: Talk, book: Book, name: str) -> bool:
    chat = CHATS[name]
    talk.title(chat.title)
    if chat.module and not packages.has(chat.module) and not packages.offer(talk, f"querion[{name}]", chat.title):
        return False
    address = str((book.data.get("web") or {}).get("address") or "")
    if chat.address and not address:
        talk.say(f"{chat.title} sends every message to Querion over the internet, so Querion needs a public https address.")
        address = page.ask_address(talk, book, needed=False)
        if not address:
            talk.warn(f"{chat.title} can't work without an address. Come back with: querion setup --chat {name}")
            return False
    if name == "slack":
        _open(talk, slack_link())
    talk.steps(chat.steps(address))
    talk.say()
    while True:
        given = {f.key: talk.ask(f.question, hidden=bool(f.env), check=_like(f)) for f in chat.fields}
        works, words = talk.working(f"Asking {chat.title}", hello(name, given))
        if works:
            talk.good(words)
            break
        talk.bad(words)
        after = talk.choose(
            "What now?",
            [Option("again", "Enter them again"), Option("keep", "Keep them, and fix it later"), Option("leave", f"Leave {chat.title} out")],
            "again",
        )
        if after == "leave":
            return False
        if after == "keep":
            break
    settings: dict[str, Any] = {f.key: book.secret(f.env, given[f.key]) if f.env else given[f.key] for f in chat.fields}
    if name == "whatsapp":
        settings["verify_token"] = book.secret("WHATSAPP_VERIFY_TOKEN", secrets.token_urlsafe(24))
    if (
        chat.all_in
        and talk.choose(
            f"Who may ask Querion in {chat.title}?",
            [
                Option("all", f"Anybody in the company, that is {chat.all_in}", "guests still need your yes"),
                Option("each", "Only people I let in, one by one"),
            ],
            "each",
        )
        == "all"
    ):
        settings["everyone"] = "team"
        page.team_role(book)
    if name == "imessage":
        _owners_phone(talk, book)
    book.add("channels", settings, name)
    book.save()
    _after(talk, book, name, settings, address)
    return True


def _open(talk: Talk, link: str) -> None:
    if talk.yes("Open Slack in the browser?"):
        try:
            if webbrowser.open(link):
                return
        except webbrowser.Error:
            pass
        talk.say("I couldn't open a browser here.")
    talk.say("Open this link:")
    talk.code(link)


def _like(field: Field) -> Callable[[str], str]:
    def check(given: str) -> str:
        given = given.strip().strip("'\"")
        if field.looks and not re.fullmatch(field.looks, given):
            raise ValueError(field.wrong)
        return given

    return check


def phone(given: str) -> str:
    tidy_one = re.sub(r"[\s().-]", "", given)
    if not re.fullmatch(r"\+[1-9]\d{7,14}", tidy_one):
        raise ValueError("Write it with + and the country, for example +91 98765 43210.")
    return tidy_one


def _owners_phone(talk: Talk, book: Book) -> None:
    number = talk.ask("The number you text from, so that Querion knows you", check=phone)
    page.owner_id(book, "imessage", number)


def _after(talk: Talk, book: Book, name: str, settings: dict[str, Any], address: str) -> None:
    """What is left to do in the app itself."""
    if name == "whatsapp":
        import os

        talk.say("Last step, in your app at Meta, under WhatsApp, Configuration, Webhook. Start Querion first with: querion gateway")
        talk.steps(
            [
                f"Callback URL: {address}/whatsapp",
                f"Verify token: {os.environ['WHATSAPP_VERIFY_TOKEN']}",
                "Choose Verify and save, then subscribe to messages.",
            ]
        )
        talk.say()
    if name == "teams":
        from querion.channels.teams_package import write_package

        zipped = write_package(book.path.parent / "querion-teams.zip", settings["client_id"], address)
        talk.say(
            f"The app for Teams is in {tidy(Path(zipped))}. In Teams, open Apps, Manage your apps, Upload a custom app, and pick that file. "
            "To give it to everybody, an admin uploads it in the Teams admin center."
        )
        talk.say()
    if name != "imessage":
        talk.say(
            f"When Querion runs, write to it in {chat_title(name)}. It gives you a code. Let yourself in with: querion approve CODE --role owner"
        )


def chat_title(name: str) -> str:
    return CHATS[name].title if name in CHATS else name
