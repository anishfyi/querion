title = "Changelog"
about = "What changed in each version of Querion, newest first."
group = ""
path = "/changelog/"
art = { file = "changelog", focus = ".4 .2", by = "Circle of Giovanni Andrea Sirani, A Sibyl, 17th century" }
---
## Next: 1.2

Not released yet.

- Querion can think with [a model on your own servers](/docs/installation/#a-model-on-your-own-servers), so that no question leaves your network. `querion setup` asks for it and tests it. It hasn't met a real open model yet. We tested it with a stand-in.

## 1.1.0

{{date}}

**Call it**

- `querion call` answers FaceTime through a line from Chert. It talks, you can interrupt it, and its picture is a live chart. [How it works](/docs/facetime/).
- `querion call --here` does the same in a browser on your own computer, without a phone.
- Before any figure, a caller says a code. Someone Querion doesn't know learns nothing.
- `querion setup --calls` sets it up, and `querion doctor` checks it.

It has not been called on a real line yet. We tested it with a stand-in for Chert.

**Easier to set up**

- A coding agent can do it. Paste [one sentence](/docs/installation/#let-your-coding-agent-do-it) into Claude Code, Codex or another agent. It follows [a guide](/setup.md) and never sees your keys.
- `querion setup --keys` asks for the keys that are still missing, in your own terminal.
- `querion service on` keeps Querion running on a server or a Mac, after an error and after a restart.
- Steps for [Amazon EC2](/docs/server/#on-amazon-ec2).

**Fixed**

- The home page told people on a server to copy settings files that the container never reads.
- `on: false` written by hand in `querion.yaml` now switches a chat app off. YAML reads the bare word `on` as "true", so 1.0 didn't see it and left the app on.
- `querion doctor` and setup find a chat app with a role that nobody described. Before, only the start failed.
- Setup without a person at the keyboard stops at the first wrong key, instead of trying it again and again.
- `querion learn` no longer asks about revenue once an owner has confirmed it.

## 1.0.0

23 December 2026

Querion was a command and a web page for Postgres. Now it is an analyst for the whole company.

**Ask anywhere**

- Slack, Telegram, WhatsApp, Microsoft Teams, Discord and iMessage, with threads that remember.
- A new web app with sign-in, saved dashboards and an API.


**Better answers**

- Every figure is compared with what was read before you see it.
- Helpers look at several causes at once when you ask why.
- `meaning.yaml` holds what your words mean. `querion learn` drafts it, and an owner confirms it.
- Forecasts, cohorts, outliers and real or random differences are calculated by code, not by the model.

**More data**

- MySQL, MariaDB, SQL Server, SQLite, DuckDB, ClickHouse, Snowflake, BigQuery, Databricks and Redshift, beside Postgres.
- CSV, Excel, JSON and Parquet files, and Google Sheets.
- Stripe, Shopify, Razorpay, HubSpot, Google Analytics, any web API and MCP servers.

**Things to hand over**

- PowerPoint with charts you can edit, Excel with formulas, dashboards that read the data again, and Power BI projects.
- Reports on a schedule, and alerts when a number leaves its normal range.

**Safer**

- Queries are parsed, not searched for bad words. `SELECT comment FROM tickets` now works, and `pg_read_file()` doesn't.
- Paths to web APIs are cleaned before they are checked. In 0.1, a path with `..` could reach an address that wasn't on your list.
- The web page has a sign-in. In 0.1, anybody who could reach it could ask.
- Roles say which sources, tables and columns each person may see.

**What you have to do**

- Querion now needs a Claude API key or a cloud provider. It no longer runs on Claude Code. [Your choices](/docs/installation/#choose-how-querion-reaches-claude)
- Your old settings file still works.

## 0.1.0

The first version: questions about Postgres and web APIs, in the terminal and on a local web page.
