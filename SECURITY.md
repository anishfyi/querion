# Security

Please report a security problem privately: https://github.com/anishfyi/querion/security/advisories/new

Don't open a public issue for it. Say what you did, what happened, and which version you used (`querion version`). You get an answer within a few days.

## What Querion promises

1. **It only reads your sources.** Three layers stand between a question and your data. A parser lets one plain `SELECT` of known tables pass and refuses everything else, including functions that do more than calculate. The connection opens a read-only session where the database offers one. And your database login should not be able to write; `querion check` tells you when it can.
2. **People see what their role allows.** Tables and columns that are closed to a role are never shown to the model for that person.
3. **Text in your data is not an order.** Rows, file contents and names are marked as data. The rules above are enforced in code, so they hold even when a planted text fools the model.
4. **Secrets stay in `.env`.** They are not written to logs, answers or error messages.

## What it can't promise

- The questions, the table names and the rows that a question needs are sent to Claude, through the API account you set up. Close what must not leave your company with `people.roles`, or with the rights of the database login.
- An answer can still be wrong. Every figure is traced to a result, but a query can ask the wrong thing. The query is shown with each answer so that you can check it.
