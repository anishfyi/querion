title = "Changelog"
about = "What changed in each version of Querion, newest first."
group = ""
path = "/changelog/"
art = { file = "changelog", focus = ".4 .2", by = "Circle of Giovanni Andrea Sirani, A Sibyl, 17th century" }
---
## 1.0.0

{{date}}

Querion was a command and a web page for Postgres. Now it is an analyst for the whole company.

**Ask anywhere**

- Slack, Telegram, WhatsApp, Microsoft Teams, Discord and iMessage, with threads that remember.
- A new web app with sign-in, saved dashboards and an API.
<!--if calls=on-->- Calls on FaceTime, with a live chart as the picture.
<!--end-->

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
