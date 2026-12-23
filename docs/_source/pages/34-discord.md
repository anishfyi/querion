title = "Discord"
about = "For teams and communities that live in Discord. No public address needed."
group = "Where you ask"
art = { file = "discord", focus = ".6 .3", by = "Jusepe de Ribera, Sibyl, fragment, about 1635" }
---
## Set it up

`querion setup --chat discord` goes through these steps with you and tests the result.

1. At [discord.com/developers](https://discord.com/developers/applications), make a **New Application**. Under **Bot**, choose **Reset Token** and copy the token.
2. Under **Installation**, add the scope `bot` with these permissions: Send Messages, Send Messages in Threads, Attach Files and Read Message History.
3. Open the install link on that page and pick your server.
4. Write the settings and start Querion.

```yaml
channels:
  discord:
    bot_token: ${DISCORD_BOT_TOKEN}
    groups:
      "112233445566778899": sales      # a channel and its role
```

## Good to know

- Write to Querion directly, or start a question with its name in a channel. It sees no other messages, because it doesn't ask Discord for them.
- To copy a channel's id, switch on Developer Mode in Discord's own settings.
- Anybody can write to a bot, so each new person needs a [code](/docs/people/).
- Discord allows 2,000 characters in a message, so long tables come as a picture or a file.

{{proof discord}}
