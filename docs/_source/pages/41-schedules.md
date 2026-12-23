title = "Schedules and alerts"
about = "A report every Monday at 9, or a message when a number leaves its normal range."
group = "What it makes"
art = { file = "schedules", focus = ".4 .2", by = "Jan van den Hoecke, The Sibyl Agrippina, 1630" }
---
## Ask for one in a chat

> Every Monday at 9, send me last week's revenue by store.

Querion repeats what it understood, so you see a wrong reading before the first report goes out. The report comes to the chat you asked in.

To send it somewhere else, name the place: "Post it in #sales every Monday at 9." An owner can do that. Querion shows the question, the time and the place, and starts after your **Yes, start it**. Say `schedule` to see what is set up.

It understands days, weeks, months, quarters and hours, also in Hindi: "Har Monday subah 9 baje." It can't do every second week, and it doesn't send reports more often than every 15 minutes.

## Alerts

> Tell me when refunds go above normal.

Querion learns what is normal from the past: the same weekday, the recent level, the usual ups and downs. A day that is still running is compared with the same part of earlier days. It writes when a value falls outside that, and then stays quiet about it for 20 hours.

You can also give a fixed limit: "Tell me when orders drop below 50 a day."

An alert needs a [metric](/docs/words/#a-metric) that Querion knows. The model isn't asked, so an alert costs one query.

## Or write them in the settings

```yaml
schedules:
  - name: Monday revenue
    ask: How did last week go, by store? Add one line on what to watch.
    when: every Monday at 9:00
    to: "slack:#sales"

  - name: Month end
    ask: Last month against the month before, as slides
    cron: "0 8 1 * *"
    to: telegram:123456789

  - alert: refunds go above normal
    to: "slack:#payments"
```

| Field | What it does |
|---|---|
| `ask` | The question, as you would write it |
| `alert` | What to watch, in place of `ask` |
| `when` or `cron` | The time, in words or as a cron line. In your company's time zone. An alert can do without |
| `to` | The app, a colon, and the channel or person |
| `role` | See the data as this role |
| `on` | `false` pauses it |

The answer is made fresh each time, with the same checks as any other. A report shows only what the person who asked for it, and everybody in the chat it goes to, may see at that moment. If that person may no longer use Querion, the report stops, and the list says why.

## It has to be running

Schedules run while `querion gateway` runs. If the computer was off or asleep, a daily or weekly report still goes out up to six hours late, and says that it is late. It never goes out twice. For reports that must arrive on time, use [a server](/docs/server/).

> **WhatsApp is different.** It lets a business write first only with an approved template. [How to set one up](/docs/whatsapp/#good-to-know)
