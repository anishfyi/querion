title = "Command line and API"
short = "Command line and API"
about = "Every command, how to ask from a script, and how another agent can use Querion."
group = "Running it"
art = { file = "command-line", focus = ".45 .3", by = "Michelangelo, The Persian Sibyl, 1508 to 1512" }
---
## Commands

| Command | What it does |
|---|---|
| `querion setup` | Sets Querion up, or changes one part: `--source`, `--chat`, `--calls`, `--brain`, `--keys`, `--page`, `--password` |
| `querion demo` | A made-up company to try it on. `--web` opens the web app |
| `querion chat` | A conversation in the terminal |
| `querion ask "..."` | One question, one answer |
| `querion web` | The web app alone |
| `querion gateway` | Everything that is switched on |
| `querion service on` | Keeps the gateway running, also after a restart. `off`, `restart`, `log`, and alone it says whether it runs |
<!--if calls=on-->| `querion call` | Calls on FaceTime. `--here` talks to you in a browser, without a phone |
<!--end-->| `querion mcp` | Querion for another agent on this computer |
| `querion learn` | Reads your tables and drafts what they mean |
| `querion approve CODE` | Lets a person in |
| `querion refuse CODE` | Turns a person away who asked to come in |
| `querion remove NAME` | Takes back what a code gave a person |
| `querion check` | Tests every source, and says how each was proven |
| `querion doctor` | Checks the whole installation and says how to fix what is wrong. `--json` for programs |
| `querion forget THREAD` | Deletes what it remembers about a conversation |

`--config FILE` picks another settings file. `-v` shows more of what happens. `querion COMMAND --help` lists the options.

## From a script

```sh
querion ask "Revenue last week by store" --json
querion ask "Revenue last week by store" --save reports/
querion ask "Salaries by city" --as sales
```

`--json` prints the text, the tables, the charts and every query. `--save` writes the charts and files to a folder. `--as` answers with the rights of a role, which is also how you test one. The command ends with 0 when it has an answer.

## Over HTTP

While `querion web` or `querion gateway` runs, a program can ask too. Make a key in the web app under **Settings**. It belongs to you, has your role and is shown once.

```sh
curl https://querion.example.com/api/ask \
  -H "Authorization: Bearer $QUERION_KEY" \
  -H "Content-Type: application/json" \
  -d '{"question": "Revenue last week by store", "wait": true}'
```

| Address | What it does |
|---|---|
| `POST /api/ask` | Asks. `wait: true` waits for the answer. Without it you get an `id` at once. With `Accept: text/event-stream` the answer is streamed |
| `GET /api/answers/{id}` | One answer with its queries |
| `POST /api/answers/{id}/make` | Makes a file from it: `slides`, `excel`, `powerbi` or `dashboard` |
| `GET /api/answers/{id}/tables/{table}.csv` | One result as CSV |
| `GET /api/threads` | Your conversations |
| `GET /api/metrics` | The metrics it knows |

Send `thread` with a question to go on with a conversation. A key can't let people in or change metrics. That needs the page.

## For another agent

Querion speaks MCP, so an agent on the same computer can use it.

| Command | The other agent gets | Who thinks |
|---|---|---|
| `querion mcp` | Two tools: ask a question, and make a file | Querion, with your API key |
| `querion mcp --tools` | The reading tools themselves | The other agent |

```sh
claude mcp add querion -- querion mcp --tools
```

Both keep the same check, the same limits and the same hidden columns.
