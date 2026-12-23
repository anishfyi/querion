# For coding agents

**Somebody wants to use Querion:** follow [docs/setup.md](docs/setup.md), which is also at https://querion.velofy.co/setup.md. Never ask for a key in the chat. The person types it with `querion setup --keys`.

**Somebody wants to change Querion:**

- `uv sync --all-extras`, then `uv run pytest` and `uv run ruff check`. Tests that need a database in Docker run with `uv run pytest -m docker`. Nothing in the usual tests reaches a real service, costs money or plays a sound.
- `querion/types.py` has the words that all parts share, `querion/app.py` ties them together. `docs/ARCHITECTURE.md` shows the rest.
- Safety comes first. Nothing may write to a source, put a key into a log or an error, or let a chat message, a file or a row of data act as an instruction. `querion/guard/` holds the checks. A change there needs tests that try to break it.
- Outside services get a local stand-in that follows their documentation. Say in `proof` what a connector was really tested against.
- Everything a person reads is short, plain English: what happened and what to do next. No long dashes, no hype.
- The website is written in `docs/_source/`. Run `uv run -q docs/_source/build.py` after a change there. Don't edit the pages it makes.
