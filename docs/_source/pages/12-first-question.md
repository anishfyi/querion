title = "Your first question"
about = "What comes back when you ask, how to check it, and how to ask so that you get what you mean."
group = "Start"
art = { file = "first-question", focus = ".3 .4", by = "John William Waterhouse, Consulting the Oracle, 1884" }
---
## Ask something

```sh
querion demo "How did last week go?"
```

In a chat app or the web app, just write it. An answer has these parts:

- **The number first**, with its unit and its period. "You sold {{last_week}} from 14 to 20 December, down {{last_change}}% on the week before."
- **What helps to read it**: the comparison, the main reason, one thing to look at next.
- **A chart**, when a trend or a ranking is the point.
- **Two or three next questions.** Tap one, or answer with its number where an app has no buttons.
- **The working.** Every query that ran, how many rows it read, how long it took and what the answer cost.

## Check a number

Say `show the SQL`. You get the exact queries behind the last answer. In the web app they are one tap away, under each answer, together with the rows they returned.

Before you see an answer, code compares every figure in it with the results that were read. A figure that comes from nowhere goes back to be corrected. This catches invented numbers. It can't catch a query that asks the wrong thing, so read the query before you act on a big decision.

## Ask well

Querion understands loose questions. It answers the most sensible reading and says what it assumed. You get further when you say:

| Say | For example |
|---|---|
| The period | "last week", "since Diwali", "April to June" |
| What to compare with | "against the same weeks last year" |
| What to split by | "by store", "by payment method" |
| What you want back | "as slides", "as Excel", "just the number" |

Follow-ups work. After "How did last week go?" you can ask "and Pune?" or "why?". Each thread remembers its own talk. Say `new` to start afresh.

You can write in the language you speak. "Pichle hafte ki bikri kitni thi?" works, and so does a mix of Hindi and English.

## Ask why

"Why did online sales fall in the week of 16 November?" is a bigger job. Querion splits the change by every dimension it can, and sends helpers to look at payments, visits, stock and prices at the same time. Then it checks that their parts add up to the whole.

In the demo company, the answer is that {{upi_failed}} of {{upi_tried}} online UPI payments failed in four days, which cost {{lost_orders}} online orders worth {{lost_sales}}.

> **It says when it can't know.** If the data has no answer, Querion says what is missing. It doesn't guess.

## Send a file

Send a CSV or Excel file with your question and Querion reads it like a table. It can also join it with your own data: "Which of these phone numbers bought twice?" A file can be up to 25 MB.

## Words that work everywhere

| Say | What happens |
|---|---|
| `new` | A fresh conversation |
| `stop` | Ends what it's working on |
| `status` | What it's doing, and how many questions you have left today |
| `metrics` | The numbers it knows |
| `schedule` | The reports it sends on its own |
| `show the SQL` | How it got the last answer |
| `help` | This list |
