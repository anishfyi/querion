title = "Slack"
about = "Ask in a direct message or mention Querion in a channel. It needs no public address, so it can run on a computer in your office."
group = "Where you ask"
art = { file = "slack", focus = ".45 .5", by = "John Collier, Priestess of Delphi, 1891" }
---
## Set it up

You need the right to add apps to your Slack workspace. It takes about ten minutes.

Run this, and setup does most of it with you:

```sh
querion setup --chat slack
```

1. It opens Slack with everything filled in. Pick your workspace, choose **Next**, then **Create**.
2. Under **Install App**, choose **Install to Workspace**. Copy the token that starts with `xoxb-`.
3. Under **Basic Information**, find **App-Level Tokens**, generate one with the scope `connections:write`, and copy the token that starts with `xapp-`.
4. Paste both into setup. It asks Slack whether they work, and writes the settings.

By hand, use the [manifest in the source code]({{github}}/blob/main/querion/channels/slack_manifest.yaml) under **Create New App**, **From a manifest**, put the tokens in `.env` and write:

```yaml
channels:
  slack:
    bot_token: ${SLACK_BOT_TOKEN}
    app_token: ${SLACK_APP_TOKEN}
    everyone: member
```

Then start Querion:

```sh
querion gateway
```

Under **Basic Information** you can also give the app its picture. Use [this one](https://raw.githubusercontent.com/anishfyi/querion/main/assets/icon-512.png).

## Who can ask

With `everyone: member`, every full member of your workspace can ask with that role. Guests and people from other companies still need a code. Leave `everyone` out, and each person gets a code that an owner approves. [People and roles](/docs/people/)

## How it looks

- Write to Querion in a direct message, or write `@Querion` in a channel. Each thread is one conversation.
- The steps appear first, then the answer, written out as it comes.
- Charts are pictures in the thread. Slides, Excel and Power BI files arrive there too.
- Under the answer are buttons for the next questions.
- Drop a CSV or Excel file into the message to ask about it.

In a channel, everybody can read the answer. So Querion looks up who is there, and shows only what all of them may see. A role of its own narrows a channel further:

```yaml
    groups:
      C0123456789: sales
```

## If it doesn't answer

| What you see | What to do |
|---|---|
| Nothing at all | Run `querion doctor`. It tests both tokens. |
| Nothing in a channel | Invite it: `/invite @Querion`, then mention it by name. |
| "I don't know you yet" | An owner approves the code, or you set `everyone`. |

{{proof slack}}
