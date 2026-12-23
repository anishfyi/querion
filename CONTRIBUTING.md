# Working on Querion

```sh
git clone https://github.com/anishfyi/querion && cd querion
uv sync --all-extras --group dev
uv run pytest                 # about a minute
uv run pytest -m docker       # real databases in Docker
uv run ruff check querion tests evals
```

## Where things are

| Folder | What it does |
| --- | --- |
| `querion/app.py`, `analyst.py`, `swarm.py`, `tools.py` | One question from start to finish |
| `querion/guard/` | What may run, who may see what, and whether every figure was read |
| `querion/sources/` | One file for each database or app |
| `querion/mind/`, `querion/analysis/` | Meanings, memory, schedules, and the calculations |
| `querion/outputs/` | Charts, slides, spreadsheets, dashboards, Power BI |
| `querion/channels/` | One file for each chat app |
| `querion/server.py`, `querion/web/` | The web app |
| `evals/` | The test questions with known answers |

## Add a data source

Subclass `Source` in `querion/sources/base.py`, list it in `KINDS` in `querion/sources/__init__.py`, and test it against the real thing or a stand-in that follows its documentation. Set `proof` to one honest line that says which. A source must open a read-only session of its own, even though the guard has already checked the query.

## Add a chat app

Subclass `Channel` and `Reply` in `querion/channels/base.py`. Everything that is the same for all apps (who may ask, commands, one question at a time) is already in the gateway.

## Before you open a pull request

- A change to the prompt, the tools or the model needs a run of `evals/run.py`. Put the before and after in the pull request.
- Words that people read are short, plain and correct.
- New dependencies need a permissive licence.
