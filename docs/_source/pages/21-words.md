title = "Teach it your words"
about = "What does revenue mean here? Write it down once, and every answer uses it."
group = "Your data"
art = { file = "words", focus = ".45 .2", by = "Guercino, The Sibyl Hellespontica, 17th century" }
---
## Start with a draft

```sh
querion learn
```

This reads your tables, their keys, a few sample values and any dbt files it finds. Then it writes `meaning.yaml` beside your settings: what each table holds, how tables join, and a first version of your main metrics.

Personal data stays out of the draft. Columns that look like names, emails, phones or salaries are recognised on your own computer, and their values are never put in a prompt or a file.

A drafted metric isn't trusted yet. Read it, correct it, and set `confirmed: true`.

## A metric

```yaml
metrics:
  - name: Net sales
    about: What customers paid for goods after discounts, without tax and shipping.
    source: shop
    sql: |
      SELECT SUM(subtotal - discount) AS net_sales
      FROM orders
      WHERE status <> 'cancelled' AND NOT is_test
    unit: "₹"
    time_column: placed_at
    dimensions: [channel, store_id]
    synonyms: [sales, revenue, bikri]
    good: up
    confirmed: true
```

| Field | What it's for |
|---|---|
| `about` | What it means, in words. People see this when they ask for `metrics`. |
| `sql` | One query that gives one number. |
| `time_column` | Where Querion puts the period. Or write `{start}` and `{end}` in the query yourself. |
| `dimensions` | What it can be split by. This is where "why did it change?" looks. |
| `synonyms` | Other words people use for it, in any language. |
| `good` | `up` or `down`: which way is good news. |

A confirmed metric is also fast. "Revenue last week" is matched without asking the model at all, and only the query runs.

## Correct it in a chat

Tell it: "Revenue means without tax and shipping." Querion shows you the exact words that it would keep, with the query if there is one, and asks whether to save them for everyone. Answer **Yes, save it**.

Only an owner's own yes counts, and only to words that stood in the answer. Code checks that, not the model. When somebody else teaches it something, that waits until an owner asks "What is waiting?" or opens **Metrics** in the web app.

What you tell it about yourself is different. "Remember that I look after the Jaipur store" is kept at once, for you alone. Querion doesn't use it in a group.

## The other sections

```yaml
terms:
  - word: active customer
    means: Someone with a paid order in the last 90 days.

approved:                            # questions with a query somebody checked
  - question: How many orders are waiting to be packed?
    source: shop
    sql: SELECT count(*) FROM orders WHERE status = 'paid' AND packed_at IS NULL

joins:
  - join: order_items.order_id = orders.id
  - join: payments.order_id = orders.id
    avoid: true
    about: An order can have several payments, so this join counts orders twice.

tables:
  - name: orders
    about: One row for each order, from the website and all stores.
    columns:
      placed_at: In UTC.
```

You can edit the file at any time. Querion notices, and keeps your comments and your order when it adds something.

## Playbooks

A metric says what a number means. A playbook says how your company likes a job done. Querion brings five:

| Playbook | Used for |
|---|---|
| Weekly review | "How did we do last week?" |
| Why did it change | "Why did revenue fall?" |
| Launch readout | "Did the campaign work?" |
| Cohort check | "Do customers come back?" |
| Data quality check | "Is this number right?" |

To write your own, put a folder with a `SKILL.md` in `.querion/skills/`:

```text title=".querion/skills/monday-brief/SKILL.md"
---
name: monday-brief
description: Our Monday brief for the founders. Use when someone asks for the Monday brief.
---
Start with net sales against the same week last year.
Then stores and online on their own. Leave out Pune until February.
End with one decision we have to make this week.
```

Querion sees the names and descriptions, and reads the rest when a job fits. This is the open [Agent Skills](https://agentskills.io) format, so playbooks you already have may work as they are. Your own playbook takes the place of a built-in one with the same name.
