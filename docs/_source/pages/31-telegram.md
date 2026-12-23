title = "Telegram"
about = "The quickest app to set up: one message to BotFather and one token. Charts and tables come inside the message."
group = "Where you ask"
art = { file = "telegram", focus = ".4 .4", by = "Michelangelo, The Delphic Sibyl, about 1509" }
---
## Set it up

1. In Telegram, write to [@BotFather](https://t.me/BotFather) and send `/newbot`. Choose a name and a user name. It answers with a token.
2. Put the token in `.env` and switch Telegram on.

```yaml
channels:
  telegram:
    bot_token: ${TELEGRAM_BOT_TOKEN}
```

3. Start Querion with `querion gateway`, and write to your new bot.

It needs no public address.

## Who can ask

Anybody in the world can find a bot, so Querion answers nobody it doesn't know. A new person gets a code that works for one hour. An owner approves it in their own chat with Querion, or here:

```sh
querion approve K7QM2XPA --role member
```

To let somebody in from the start, list them with their Telegram number. [People and roles](/docs/people/) shows how.

## How it looks

- In a direct chat you see the answer while it is written, with a button to stop it.
- Tables and charts are part of the message. Files follow it.
- Commands are in the menu: `/new`, `/stop`, `/status`, `/metrics`, `/schedule`, `/help`.
- Send a CSV or Excel file of up to 20 MB, which is Telegram's limit for bots.

## In a group

Add the bot to the group. There, reply to one of its messages or start with `/ask`, because Telegram shows bots nothing else. Everybody in the group reads the answers, so Querion shows only what all of them may see. It can look that up when the bot is an admin of the group. A role narrows the group further:

```yaml
    groups:
      "-1001234567890": sales
```

{{proof telegram}}
