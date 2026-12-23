# Set up Querion: a guide for coding agents

You are a coding agent, such as Claude Code, Codex, Cursor or Gemini CLI, and a person has asked you to set up Querion for them. Querion is an open source data analyst that a company runs itself. People ask it questions in the terminal, a web page, Slack, Telegram, WhatsApp, Microsoft Teams, Discord, iMessage or on a FaceTime call. It only reads data.

Follow the steps in order. Every command here can run without a terminal of its own, except those marked **the person runs this**.

## Rules

1. **Never ask for a key, password or token in the chat, and never print one.** Write its name in the settings, such as `${SLACK_BOT_TOKEN}`. The person types the value in step 4. Don't open `.env`.
2. Don't change anything in the person's databases. If a login can write, tell them, and show them how to make one that can't.
3. Ask before you open a port, buy or rent something, make an account or send a message to other people.
4. Don't guess what a person can tell you in a word. Ask one question at a time.
5. Say what worked and what didn't. Step 5 decides whether it is done, not your impression.

## Step 1: ask

- **Where shall it run?** This computer, or a server such as Amazon EC2. Chat apps stop when the computer sleeps, so a team needs a server or a Mac that stays awake.
- **The company:** its name, currency (for example INR) and time zone (for example Asia/Kolkata).
- **The data:** which database, business app or files. [All kinds and their settings](https://querion.velofy.co/docs/sources/)
- **Where they want to ask:** the terminal and a web page are always there. Slack, Telegram and Discord need no public address, so they are the quickest. WhatsApp and Teams need one with HTTPS.
- **What thinks:** a Claude API key, or Claude through Amazon Bedrock, Google Vertex AI or Microsoft Foundry. A Claude plan (Free, Pro, Max, Team) can't run Querion. If the person has only a plan, or wants to pay nothing more, go to "Without a key" below.

## Step 2: install

macOS or Linux. On Windows, inside WSL. It needs no `sudo`.

```sh
curl -fsSL https://querion.velofy.co/install.sh | QUERION_NO_SETUP=1 sh
export PATH="$HOME/.local/bin:$PATH"
querion version
```

To see it work before anything is connected, on a made-up company: `querion demo "How did last week go?"`. This needs the Claude key of step 4.

## Step 3: write the answers

Make a file `answers.yaml`. Take out what isn't used. Keys stand there as names only.

```yaml
company: Example Textiles
about: Sells bed linen online and in six stores.
currency: INR
timezone: Asia/Kolkata
sources:
  - name: shop
    kind: postgres
    url: ${SHOP_DATABASE_URL}          # a login that can only read
channels:
  slack:
    bot_token: ${SLACK_BOT_TOKEN}
    app_token: ${SLACK_APP_TOKEN}
    everyone: member                   # everybody in this workspace may ask
people:
  members:
    - {name: Asha, role: owner}
```

Then:

```sh
querion setup --answers answers.yaml
```

It writes `~/.querion/querion.yaml` and tests every part. It ends with 1 as long as something is missing. That is expected here, because the keys come next.

What each app needs under `channels`, and where the person finds it:

| App | Settings | Steps for the person |
|---|---|---|
| Slack | `bot_token: ${SLACK_BOT_TOKEN}`, `app_token: ${SLACK_APP_TOKEN}` | [Slack](https://querion.velofy.co/docs/slack/) |
| Telegram | `bot_token: ${TELEGRAM_BOT_TOKEN}` | [Telegram](https://querion.velofy.co/docs/telegram/) |
| Discord | `bot_token: ${DISCORD_BOT_TOKEN}` | [Discord](https://querion.velofy.co/docs/discord/) |
| WhatsApp | `phone_number_id`, `token: ${WHATSAPP_TOKEN}`, `app_secret: ${WHATSAPP_APP_SECRET}`, `verify_token: ${WHATSAPP_VERIFY_TOKEN}`, and `web.address` | [WhatsApp](https://querion.velofy.co/docs/whatsapp/). Meta doesn't allow AI assistants as the main product in India and the United States. Tell the person before they start |
| Teams | `client_id`, `client_secret: ${TEAMS_CLIENT_SECRET}`, `tenant_id`, and `web.address` | [Teams](https://querion.velofy.co/docs/teams/) |
| iMessage | `project_id`, `api_key: ${CHERT_API_KEY}` | [iMessage](https://querion.velofy.co/docs/imessage/). It needs a paid line from Chert |
FaceTime calls are a part of their own, called `call`: [FaceTime](https://querion.velofy.co/docs/facetime/). They need a paid line and an account at LiveKit.
Every setting: [Settings](https://querion.velofy.co/docs/settings/).

## Step 4: the keys

**The person runs this** in a terminal of their own, not through you:

```sh
querion setup --keys
```

It asks for each key that the settings name and that has no value yet. Nothing they type is shown. It goes into `~/.querion/.env`, which only they can read. On a server, they sign in to the server first and run it there.

A Claude API key comes from https://platform.claude.com/settings/keys. With Amazon Bedrock on EC2, no key is needed: see below.

## Step 5: check until nothing is broken

```sh
querion doctor --json
```

A list of parts. Each has `state` (`ok`, `warn`, `bad`, or `off` for what isn't used), `words` and `fix`. The command ends with 0 when nothing is `bad`. Do what `fix` says and run it again. When a login can write, `fix` names the command that shows how to make one that can't.

Then let it read the tables once, and ask something that the person can check:

```sh
querion learn
querion ask "How many orders did we have last week?"
```

`learn` drafts what the company's numbers mean, in `~/.querion/meaning.yaml`. Show the person the drafts and ask whether they are right, above all what counts as revenue. Each question costs a few cents of Claude.

## Step 6: keep it running

For chat apps, schedules, calls or a web page for others:

```sh
querion service on
querion service
```

It uses systemd on Linux and launchd on a Mac, starts again after an error, and needs no `sudo`. On some servers it says that one `sudo loginctl enable-linger` is needed, so that it goes on after sign-out. After each change of the settings: `querion service restart`. Its last words: `querion service log`. With Docker, leave this out: [On a server](https://querion.velofy.co/docs/server/#with-docker).

Last, the person writes to Querion in the app. The first person who isn't listed gets a code. Let them in with `querion approve CODE --role owner`, after the person has said that the code is theirs.

## On Amazon EC2

- Amazon Linux 2023 or Ubuntu, Intel or ARM, with at least 2 GB of memory. Put it in the same network as the database.
- Slack, Telegram, Discord and iMessage need **no open port**: leave the security group without inbound rules, except the person's own SSH, or use Session Manager.
- WhatsApp, Teams and a web page for others need a name that leads to the server, port 443 and HTTPS. [How](https://querion.velofy.co/docs/server/#do-you-need-a-public-address)
- Claude without a key: give the machine a role that may use `bedrock:InvokeModel` and `bedrock:InvokeModelWithResponseStream`, and write this in the answers. Then step 4 asks for no Claude key.

```yaml
brain:
  provider: bedrock
  settings:
    aws_region: us-east-1
```

Then steps 2 to 6 on the server, as a normal user, not as root.

## Without a key: only for this person, inside you

Querion's reading tools can also serve you directly. You do the thinking, Querion gives you safe, read-only access to the data. This needs steps 2, 3 and 5, without `channels`, and no Claude key. The doctor then reports `What thinks` as `off`, which is right. Register the tools:

```sh
claude mcp add --scope user querion -- querion mcp --tools     # Claude Code
codex mcp add querion -- querion mcp --tools                   # Codex
```

Other agents take the same command, `querion mcp --tools`, as a local MCP server in their settings. This works for one person on one computer. It can't run chat apps, calls or schedules.

## If something goes wrong

- `querion doctor` names the part and the way to fix it. `querion -v ask "..."` shows more.
- All pages for people: https://querion.velofy.co/llms.txt
- Report a mistake, without keys or company data: https://github.com/anishfyi/querion/issues
