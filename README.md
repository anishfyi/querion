<p align="center">
  <a href="https://querion.velofy.co/"><picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/anishfyi/querion/main/assets/tile-dark.svg">
    <img alt="Querion" src="https://raw.githubusercontent.com/anishfyi/querion/main/assets/tile-light.svg" width="360">
  </picture></a>
</p>

Querion is an open source data analyst for your company. Message it a question in Slack, Telegram, WhatsApp, Teams, Discord or iMessage, call it on FaceTime, or ask on its web page. It writes the queries, reads your databases and business apps, checks its numbers, and answers with the figure, the chart and the working. Ask for slides, a spreadsheet, a dashboard or a Power BI project, and it makes the file.

It only reads. It can't change your data.

**[Website](https://querion.velofy.co/) · [Documentation](https://querion.velofy.co/docs/) · [Test results](https://querion.velofy.co/docs/test-results/)**

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/anishfyi/querion/main/assets/answer-dark.png">
    <img alt="Querion compares the stores of a made-up company, with a table and a chart" src="https://raw.githubusercontent.com/anishfyi/querion/main/assets/answer-light.png" width="860">
  </picture>
</p>

## Install

On macOS or Linux:

```bash
curl -fsSL https://querion.velofy.co/install.sh | sh
```

Then:

```bash
querion demo        # ask a made-up company first
querion setup       # connect your own data and apps
querion gateway     # run the chat apps, the web page and the schedules
```

You need a Claude API key, or Claude through Amazon Bedrock, Google Vertex AI or Microsoft Foundry. Querion can't run on a Claude plan, because Anthropic doesn't allow that for products like this one. If you have a plan, you can give Querion's tools to your own Claude Code instead:

```bash
claude mcp add querion -- querion mcp --tools
```

On a server such as Amazon EC2 it installs the same way, and there is a Docker image: [run it on a server](https://querion.velofy.co/docs/server/).

## Give it an iMessage or FaceTime number

Want to run Querion on your own computer and still text it or call it from your phone? Use **[chert.dev](https://chert.dev)**. Chert gives it the number, and Querion stays on your computer, next to your data. You need no server and no public address.

1. Get a line at [app.chert.dev](https://app.chert.dev). The first 24 hours are free, and [these are the prices](https://chert.dev/pricing) after that.
2. Connect it:

   ```bash
   querion setup --chat imessage    # text it
   querion setup --calls            # call it on FaceTime
   querion gateway                  # answer both
   ```

3. Text the number, or call it. On a call it talks, you can interrupt it, and its picture is a live chart.

Leave the computer on, because Querion answers from there. [`querion service on`](#keep-it-running) starts it again after a restart.

Only people you list get an answer. FaceTime also needs a [LiveKit](https://cloud.livekit.io) project of your own and Node.js. To hear it first without a phone, run `querion call --here` and talk to it in your browser.

Neither has met a real line yet. We tested both with a stand-in for Chert. More about [iMessage](https://querion.velofy.co/docs/imessage/) and [FaceTime](https://querion.velofy.co/docs/facetime/), what they cost and who hears a call.

## What it does

- **Answers in one place for everyone.** One process serves every chat app, the web page and the terminal. Each thread remembers what was said.
- **Shows its working.** Every figure in an answer is compared with the results it read. If one doesn't match, the answer goes back before you rely on it. The queries are one tap away.
- **Splits big questions.** "Why did sales fall?" goes to several helpers at the same time. Each checks one idea, and the findings have to add up.
- **Learns your words.** Say once that revenue means without tax. It shows you the words it would keep, an owner says yes, and every later answer uses them. It is all in one file, `meaning.yaml`, which you can edit.
- **Makes the file.** PowerPoint and Excel with real, editable charts, a web dashboard, or a Power BI project with your metrics as measures.
- **Reports by itself.** "Every Monday at 9, send last week's revenue to #sales." "Tell me when refunds go above normal."

## What it connects to

| | |
|---|---|
| Databases | Postgres, MySQL, SQL Server, SQLite, DuckDB, ClickHouse, Snowflake, BigQuery, Databricks, Redshift |
| Business apps | Google Sheets, Google Analytics, Stripe, Shopify, Razorpay, HubSpot |
| Anything else | Excel, CSV and Parquet files, any JSON API, any MCP server |
| Where you ask | Slack, Telegram, WhatsApp, Microsoft Teams, Discord, iMessage and FaceTime through [Chert](https://chert.dev), the web page, the terminal |
| Other agents | Claude Code and any other agent that speaks MCP, with `querion mcp` |

Not all of these have met the real service yet. Some have only been tested against a stand-in built from its documentation. `querion check` says which, and so does the [test page](https://querion.velofy.co/docs/test-results/).

## Let your coding agent set it up

Paste this into Claude Code, Codex, Cursor or any agent that can run commands:

> Set up Querion for me, the open source data analyst. Read https://querion.velofy.co/setup.md and follow it. Ask me what you need to know, one question at a time. Never ask me to paste a key or a password here.

You type the keys yourself with `querion setup --keys`, so the agent never sees them.

## Keep it running

```bash
querion service on
```

On Amazon EC2, any Linux server or a Mac. It starts again after an error and after a restart. [Servers, Docker and EC2](https://querion.velofy.co/docs/server/)

## How it stays read only

Three things stand between a question and a change, and each one works without the others:

1. Querion parses every query. Only a single `SELECT` over tables this person may see gets through. It regenerates the query from what it parsed, so nothing hides in a comment.
2. The database session is read only, wherever the database has such a thing.
3. You give it a login that can only read. `querion check` tells you when a login could write.

Roles decide who sees what: `hide: [shop.customers.phone]` keeps that column out of every query, answer and file for that role. Rows are other people's text, and the model is told not to follow orders in them. If one fools it anyway, it still can't write, and what it wants to keep for everyone or send to another place needs your own yes to the exact words.

What Querion reads for an answer goes to Claude. Hide the columns that shouldn't. From version 1.2, you can use a model on your own servers instead. The [safety page](https://querion.velofy.co/docs/safety/) says exactly what is enforced and what isn't, and [SECURITY.md](https://github.com/anishfyi/querion/blob/main/SECURITY.md) says how to report a problem.

## With Fastdive

[Fastdive](https://fastdive.velofy.co/) is our voice companion for the Mac. Querion finds the number, Fastdive puts it where you are working. `querion setup` asks whether you want it too. Fastdive's side of this comes with its next release.

## For companies

We set Querion up with you, in your cloud or inside your own network: the server, the sources, your words and your roles. We can host an open model there too, so your data stays with you (this comes with version 1.2). It is the same program under the same licence, and nothing is held back. [Querion Enterprise](https://querion.velofy.co/enterprise/) · **[Book a call](https://cal.com/anishfyi)**

## Develop

```bash
git clone https://github.com/anishfyi/querion && cd querion
uv sync --extra all
uv run pytest -n auto                       # quick tests, no keys needed
uv run pytest -m docker                     # real databases in Docker
uv run python -m evals.run --dollars 5 --sample 34      # test questions, with your key
```

[CONTRIBUTING.md](https://github.com/anishfyi/querion/blob/main/CONTRIBUTING.md) explains the parts and how to add a source or a chat app.

MIT licence. Made by [Velofy](https://velofy.co).
