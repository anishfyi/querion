"""What thinks for Querion: Claude, through a key or a cloud account, a model on the company's own servers, or a person's own Claude Code."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from querion.config import BrainSettings
from querion.setup import packages
from querion.setup.book import Book, tidy
from querion.setup.talk import Option, Talk

KEYS_PAGE = "https://platform.claude.com/keys/api-keys"

OPTIONS = [
    Option("anthropic", "A Claude API key", "the simplest way, and right for a team"),
    Option("bedrock", "Amazon Bedrock", "Claude in your AWS account"),
    Option("vertex", "Google Cloud", "Claude in your Google Cloud project"),
    Option("foundry", "Microsoft Foundry", "Claude in your Azure subscription"),
    Option("own", "A model on your own servers", "vLLM, Ollama, llama.cpp or LM Studio; no question leaves your network"),
    Option("claude-code", "Use Querion inside your own Claude Code", "no API key; for you alone"),
]

OWN_CODE = (
    "Your own Claude Code then does the thinking, and Querion gives it tools that only read your data. "
    "This works in your Claude Code on this computer and nowhere else. Chat apps, schedules and the web page need one of the other ways, "
    "and you can add it later."
)

NOBODY = "There is no Claude API key and no sign-in on this computer."

# Extra packages that a provider needs: the module to look for, and what brings it.
NEEDS = {"bedrock": ("botocore", "anthropic[bedrock]"), "vertex": ("google.auth", "anthropic[vertex]")}

MODELS = [
    Option("claude-opus-5-6", "Claude Opus 5.6", "the newest; your account has to allow 30 days of data retention"),
    Option("claude-opus-5-5", "Claude Opus 5.5", "works without that"),
]


@dataclass(frozen=True)
class Tried:
    works: bool
    words: str


async def try_brain(settings: BrainSettings) -> Tried:
    """Whether Claude answers with these settings. With a key this costs nothing: it only asks for the model's name."""
    import anthropic

    from querion.brain.claude_api import ClaudeApi, explain

    if missing := lacking(settings.provider):
        return Tried(False, f"This needs one more package. Run: {packages.shown(missing)}")
    if settings.provider == "anthropic" and not (settings.settings or _has_key() or _has_profile()):
        return Tried(False, NOBODY)
    wait = 120 if settings.provider == "own" else 30            # an own server may first have to load the model
    options = {**settings.settings, "max_retries": 1, "http_client": anthropic.DefaultAsyncHttpxClient(follow_redirects=False, timeout=wait)}
    brain = None
    try:
        brain = ClaudeApi(replace(settings, settings=options))
        if settings.provider == "anthropic":
            for model in dict.fromkeys((settings.model, settings.fast_model)):
                await brain.client.models.retrieve(model)
        elif settings.provider == "own":
            for model in dict.fromkeys((settings.model, settings.fast_model)):
                brain.settings = replace(settings, model=model)
                await asyncio.wait_for(brain.check(), 120)          # the first question may have to load the model
            return Tried(True, f"Your model answers and calls tools. Querion uses {settings.model}, and nothing goes to Claude.")
        else:  # clouds have no list of models, so this is one real, tiny request
            await brain.client.messages.create(model=settings.model, max_tokens=16, messages=[{"role": "user", "content": "Reply with: ok"}])
        return Tried(True, f"Claude answers. Querion uses {settings.model}, and {settings.fast_model} for helpers and short lookups.")
    except anthropic.CredentialsError:
        return Tried(False, NOBODY)
    except anthropic.NotFoundError:
        return Tried(False, f"The account works, but it doesn't have the model {settings.model}. Set another one under brain.model.")
    except TimeoutError:
        return Tried(False, "Your model server didn't answer within two minutes.")
    except anthropic.APIError as exc:
        return Tried(False, explain(exc))
    except Exception as exc:  # a cloud library's own errors: say the kind, since the text may hold an address or a name
        reason = (
            exc if type(exc).__name__ == "BrainError" else f"The sign-in for {_name(settings.provider)} doesn't work here ({type(exc).__name__})."
        )
        return Tried(False, str(reason))
    finally:
        if brain is not None:
            await brain.close()


def _name(provider: str) -> str:
    return next((o.label for o in OPTIONS if o.key == provider), provider)


def lacking(provider: str) -> str:
    """The package that this provider still needs, or nothing."""
    module, package = NEEDS.get(provider, ("", ""))
    return package if module and not packages.has(module) else ""


# In the wizard


def ask_brain(talk: Talk, book: Book) -> str:
    """Set up what thinks. Returns what was chosen."""
    now = book.data.get("brain") or {}
    signed_in = False
    if not os.environ.get("ANTHROPIC_API_KEY") and _has_profile():
        signed_in = talk.working("Looking for a Claude sign-in on this computer", try_brain(BrainSettings())).works
    options = [
        o for o in OPTIONS if o.key != "claude-code" or not os.environ.get("QUERION_IMAGE")
    ]  # nobody's own Claude Code reaches into a container
    if signed_in:
        options.insert(0, Option("profile", "The Claude sign-in that is on this computer", "from `ant auth login`"))
    default = "profile" if signed_in else str(now.get("provider") or "anthropic")
    while True:
        chosen = talk.choose("What should do the thinking? Querion is made for Claude and tested with it.", options, default)
        if chosen == "claude-code":
            talk.say(OWN_CODE)
            talk.say()
            if talk.yes("Set it up this way?"):
                return chosen
            continue
        if chosen == "profile":
            _put(book, {k: v for k, v in now.items() if k != "provider"})
            talk.good("Querion uses the sign-in that is on this computer. On a server, use a key instead.")
            return chosen
        if _ask_provider(talk, book, chosen, now):
            return chosen


def _has_key() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _has_profile() -> bool:
    home = Path(os.environ.get("ANTHROPIC_CONFIG_DIR") or Path.home() / ".config" / "anthropic")
    return any((home / "configs").glob("*.json"))


def _put(book: Book, brain: dict[str, Any]) -> None:
    if brain or "brain" in book.data:
        book.put("brain", brain or None)
    book.save()


def _ask_provider(talk: Talk, book: Book, provider: str, now: dict[str, Any]) -> bool:
    """Ask for what one provider needs, try it, and keep it. False to go back to the list."""
    if (missing := lacking(provider)) and not packages.offer(talk, missing, _name(provider)):
        return False
    while True:
        back = book.mark()
        same = provider == "anthropic" and now.get("provider", "anthropic") == provider  # each provider has its own names for the models
        brain = {k: v for k, v in now.items() if k not in ("provider", "settings", *(() if same else ("model", "fast_model")))}
        if provider == "anthropic":
            talk.say(f"Make a key at {KEYS_PAGE} and paste it here. It is kept in {tidy(book.env_path)}, which only you can read.")
            old = os.environ.get("ANTHROPIC_API_KEY", "")
            key = talk.ask(
                "Claude API key" + (". Press Enter to keep the one that is set" if old else ""), hidden=True, optional=bool(old), check=_key
            )
            if key:
                book.secret("ANTHROPIC_API_KEY", key)
        else:
            brain |= {"provider": provider, **_cloud(talk, book, provider)}
        settings = BrainSettings(**{**brain, "settings": book_values(brain.get("settings") or {})})
        found = talk.working("Asking your model" if provider == "own" else "Asking Claude", try_brain(settings))
        if found.works:
            talk.good(found.words)
            _put(book, brain)
            return True
        talk.bad(found.words)
        next_step = talk.choose(
            "What now?",
            [Option("again", "Try again"), Option("keep", "Keep it anyway, and fix it later"), Option("back", "Choose another way")],
            "again",
        )
        if next_step == "keep":
            _put(book, brain)
            return True
        back()
        if next_step == "back":
            return False


def _key(given: str) -> str:
    given = given.strip().strip("'\"").removeprefix("ANTHROPIC_API_KEY=")
    if given.startswith("sk-ant-admin"):
        raise ValueError(f"This is an Admin key. It manages an organisation and can't ask Claude. Make an API key at {KEYS_PAGE}")
    if not given.startswith("sk-ant-") or len(given) < 20 or " " in given:
        raise ValueError("A Claude API key starts with sk-ant- and is one long word.")
    return given


def _own(talk: Talk, book: Book) -> dict[str, Any]:
    talk.say("Querion needs a model that is good at calling tools, with a window of 64,000 tokens or more.")
    talk.say("Our test results are for Claude. An open model can score lower, so ask it things you know before you rely on it.")
    settings: dict[str, Any] = {"base_url": talk.ask("Address of your model server", "http://127.0.0.1:8000")}
    model = talk.ask("Name of the model on that server")
    old = os.environ.get("QUERION_MODEL_KEY", "")
    key = talk.ask("Its key" + (". Press Enter to keep the one that is set" if old else ", if it wants one"), hidden=True, optional=True)
    if key:
        book.secret("QUERION_MODEL_KEY", key)
    if key or old:
        settings["api_key"] = "${QUERION_MODEL_KEY}"
    return {"model": model, "settings": settings}


def _cloud(talk: Talk, book: Book, provider: str) -> dict[str, Any]:
    if provider == "own":
        return _own(talk, book)
    settings: dict[str, Any] = {}
    if provider == "bedrock":
        talk.say(
            "Querion uses the AWS sign-in of this computer: a profile, a role of the server, or keys in the environment. "
            "Your account needs access to the Claude models in Bedrock."
        )
        settings["aws_region"] = talk.ask("AWS region", os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1")
    elif provider == "vertex":
        talk.say("Querion uses the Google Cloud sign-in of this computer. If there is none yet, run: gcloud auth application-default login")
        settings["project_id"] = talk.ask("Google Cloud project", os.environ.get("ANTHROPIC_VERTEX_PROJECT_ID", ""))
        settings["region"] = talk.ask("Region: global, us or eu", os.environ.get("CLOUD_ML_REGION") or "global")
    else:
        talk.say("Open your Claude deployment in the Foundry portal at https://ai.azure.com and look under Details.")
        settings["resource"] = talk.ask("Name of the Foundry resource", os.environ.get("ANTHROPIC_FOUNDRY_RESOURCE", ""))
        old = os.environ.get("ANTHROPIC_FOUNDRY_API_KEY", "")
        key = talk.ask("Key" + (". Press Enter to keep the one that is set" if old else ""), hidden=True, optional=bool(old))
        if key:
            book.secret("ANTHROPIC_FOUNDRY_API_KEY", key)
    model = talk.choose("Which model?", MODELS, "claude-opus-5-6")
    fast = "claude-sonnet-5-6" if model == "claude-opus-5-6" else "claude-sonnet-5-5"
    if provider == "foundry":
        talk.say("Foundry calls a model by the name of its deployment.")
        model, fast = talk.ask("Deployment for answers", model), talk.ask("Deployment for helpers and short lookups", fast)
    talk.note("To test this, Querion sends one short message. It costs far less than a cent.")
    return {"model": cloud_model(provider, model), "fast_model": cloud_model(provider, fast), "settings": settings}


def cloud_model(provider: str, model: str) -> str:
    """Bedrock wants the name of an inference profile. The global ones run where there is room."""
    return f"global.anthropic.{model}" if provider == "bedrock" and model.startswith("claude-") else model


def book_values(settings: dict[str, Any]) -> dict[str, Any]:
    """Settings with ${NAMES} filled in, as Querion will see them."""
    from querion.config import _fill

    return dict(_fill(settings, []))


# A person's own Claude Code


def connect_code(talk: Talk, book: Book) -> bool:
    """Add Querion's reading tools to the person's Claude Code, when they agree."""
    words = [*command_line(book), "mcp", "--tools"]
    shown = " ".join(["claude", "mcp", "add", "--scope", "user", "querion", "--", *map(_shell, words)])
    claude = shutil.which("claude")
    if not claude:
        talk.say("Claude Code isn't on this computer. Install it from https://code.claude.com/docs, then run:")
        talk.code(shown)
        return False
    if not talk.yes("Add Querion to your Claude Code now?"):
        talk.say("You can do it later with:")
        talk.code(shown)
        return False
    done = subprocess.run([claude, "mcp", "add", "--scope", "user", "querion", "--", *words], capture_output=True, text=True, timeout=60, check=False)
    if done.returncode == 0:
        talk.good('Done. Open Claude Code and ask, for example: "How was last week? Use querion."')
        return True
    if "already exists" in done.stdout + done.stderr:
        talk.good("Your Claude Code already has Querion.")
        return True
    talk.bad("Claude Code didn't take it. Run this yourself to see why:")
    talk.code(shown)
    return False


def _shell(word: str) -> str:
    import shlex

    return shlex.quote(word)


def command_line(book: Book) -> list[str]:
    """How another program starts this Querion: with whole paths, because it may not know the shell's."""
    beside = Path(sys.executable).with_name("querion")
    found = str(beside) if beside.exists() else shutil.which("querion")
    return [*([found] if found else [sys.executable, "-m", "querion.cli"]), "--config", str(book.path)]
