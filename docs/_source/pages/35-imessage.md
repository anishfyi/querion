title = "iMessage"
about = "Text Querion like a colleague. The number comes from Chert, which connects software to iMessage."
group = "Where you ask"
art = { file = "imessage", focus = ".35 .2", by = "Orazio Gentileschi, Portrait of a Young Woman as a Sibyl, 1620 to 1626" }
---
## What you need

A line from [Chert](https://chert.dev). Apple has no public way for software to answer iMessages, so Chert runs the line and Querion talks to Chert. {{chert_prices}}

## Set it up

`querion setup --chat imessage` goes through these steps with you and tests the result.

1. Make a project at [app.chert.dev](https://app.chert.dev) and choose a line.
2. At [app.chert.dev/developer](https://app.chert.dev/developer), make a project API key. It starts with `ftk_`.
3. List the full numbers of the phones that may ask.

```yaml
channels:
  imessage:
    api_key: ${CHERT_API_KEY}
    project_id: ${CHERT_PROJECT_ID}
people:
  members:
    - {name: Asha, role: owner, imessage: "+919800000001"}
```

4. Start Querion with `querion gateway`. Each person first joins the line in the way Chert shows you, then texts it a question.

It needs no public address. Querion asks Chert for new texts every two seconds.

## Why it asks for a code

Chert shows Querion only the last four digits of the phone that a text came from, and another phone can end in the same four. So Querion sends a six-digit code to the number in your settings:

> You asked: "How was last week?". Reply 482913 to get the answer.

Each answer ends with the code for your next question, so after the first one you type it at the start of your message, as in "482913 and this week?". Nobody else can ask in your name, or make Querion send your figures anywhere.

If that is too much for you, switch it off:

```yaml
channels:
  imessage:
    codes: false
```

Answers still go only to the numbers in your settings. But somebody whose number ends in the same four digits, and who has joined your line, could then ask in your name and say yes to something that Querion asked you.

## Good to know

- iMessage shows no tables, so an answer is plain sentences. A chart is a picture, where the line allows pictures.
- Follow-ups are numbered. Answer `2` to ask the second one.
- On a shared line, Querion can answer only people who have joined, and can't write first to strangers.

{{proof imessage}}
