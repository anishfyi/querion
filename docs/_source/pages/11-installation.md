title = "Installation"
about = "One line on a Mac or a Linux computer. Try it on a made-up company first, then connect your own."
group = "Start"
art = { file = "installation", focus = ".6 .2", by = "Dosso Dossi, Sibyl, about 1524" }
---
## Install it

Open a terminal and paste this:

```sh
curl -fsSL https://querion.velofy.co/install.sh | sh
```

It works on macOS and Linux, on Intel and ARM. On Windows, use [WSL](https://learn.microsoft.com/windows/wsl/install) and paste the same line there.

What the line does:

1. It installs [uv](https://docs.astral.sh/uv/), a tool that manages Python, when you don't have it.
2. It installs `querion` in a place of its own, with its own Python. Your other Python programs aren't touched.

It doesn't need `sudo` and changes nothing in your system folders. The script is short, so you can [read it first](/install.sh).

If you already use uv, this does the same:

```sh
uv tool install 'querion[all]'
```

## Let your coding agent do it

Paste this into Claude Code, Codex, Cursor, Gemini CLI or any other agent that can run commands:

```text
{{agent_prompt}}
```

It asks for your company, your data and where you want to ask. Then it installs Querion, writes the settings and checks every part. [The guide it follows](/setup.md) is short, so you can read it first.

The agent never sees a key. It writes only their names, and you type the values in a terminal of your own:

```sh
querion setup --keys
```

## Try it before you connect anything

```sh
querion demo
```

This makes a shop called Example Textiles on your computer, with orders, payments, stock and a few problems for you to find. Its data always ends today. Ask it "How did last week go?" or "Why were online sales low in the middle of November?"

## Choose how Querion reaches Claude

Claude, by Anthropic, does the thinking. Querion needs its own access to it. If nothing may leave your network, there is also [a model on your own servers](#a-model-on-your-own-servers).

### A Claude API key

This is the usual way. Make a key at [platform.claude.com](https://platform.claude.com/) and give it to `querion setup`. It is kept in the file `.env` beside your settings:

```sh
ANTHROPIC_API_KEY=your-key
```

Anthropic bills your company for what Querion uses. Each answer shows what it cost, and you set [the most one answer may cost](/docs/settings/#limits).

### A cloud provider

If your company already buys Claude through Amazon Bedrock, Google Vertex AI or Microsoft Foundry, name it in the settings. Querion uses the sign-in that is already on the computer.

```yaml
brain:
  provider: bedrock                  # or vertex, or foundry
  settings:
    aws_region: us-east-1
```

> **One thing to know about the model.** Claude Opus 5.6, the standard, works only with an account that lets Anthropic keep data for 30 days ([their page](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention)). If yours doesn't, set `model: claude-opus-5-5` and `fast_model: claude-sonnet-5-5` under `brain`.

### A model on your own servers

> **This comes with version 1.2**, which isn't released yet. To try it now, install Querion from the source code.

Querion can think with an open model that runs inside your network. The server has to speak the Messages API, as vLLM, Ollama, llama.cpp and LM Studio do. Name it in the settings:

```yaml
brain:
  provider: own
  model: the-name-on-your-server
  settings:
    base_url: http://10.0.0.5:8000
    api_key: ${QUERION_MODEL_KEY}    # only if your server wants one
```

Three things decide whether it works well:

- **The model calls tools.** Querion reads your data by calling them. vLLM needs `--enable-auto-tool-choice` and the `--tool-call-parser` for your model.
- **Its window is large enough.** Plan for 64,000 tokens or more.
- **It is good enough for you.** [Our results](/docs/test-results/) are for Claude, and an open model can score lower. Ask it things you already know before you rely on it.

`querion setup` asks for the address and tests whether the model calls tools. Querion follows no redirect from your server and never sends it a Claude key. We can also [host the model with you](/enterprise/#model).

### In your own Claude Code

For one person who uses a coding agent. This adds Querion's reading tools to your own Claude Code or Codex, and needs no key:

```sh
claude mcp add querion -- querion mcp --tools     # Claude Code
codex mcp add querion -- querion mcp --tools      # Codex
```

Your agent then does the thinking, and Querion gives it safe access to your data. It works only for you, inside that agent. Any other agent that speaks MCP takes the same command, `querion mcp --tools`.

> **A Claude plan can't run Querion itself.** Anthropic doesn't let products send other people's questions through a Free, Pro, Max or Team plan. So chat apps, calls, schedules and the web app need a key or a cloud provider. [Anthropic's rules](https://code.claude.com/docs/en/legal-and-compliance)

## Connect your own data

```sh
querion setup
```

It takes about ten minutes, asks four things and tests each answer:

1. **Your company**: its name, currency, time zone, and when your financial year begins.
2. **What thinks**: a Claude API key, a cloud provider, or your own Claude Code. From version 1.2, also a model on your own servers.
3. **Your data**: a source and its login. If the login could write, setup shows you how to make one that can't.
4. **Where you ask**: chat apps, and who may open the web page.

On a Mac that can run it, setup asks once whether you want [Fastdive too](/docs/fastdive/).

What is done is kept after every step, so you can stop with Control-C and go on later. Setup writes two files to the folder `~/.querion`:

| File | What it holds |
|---|---|
| `querion.yaml` | Your settings. No secrets, so you can keep it in git. |
| `.env` | Keys and logins, readable only by you. Never put this one in git. |

To change one part later, run `querion setup` again, or name the part:

```sh
querion setup --source           # add a data source
querion setup --chat slack       # add a chat app
querion setup --read-only shop   # swap a login for one that can only read
querion setup --page             # who opens the web page, and where
querion setup --keys             # type the keys that are still missing
```

Then check the work:

```sh
querion doctor      # every part, and how to fix what is wrong
querion check       # every source, and how each was tested
querion learn       # reads the tables again and drafts what they mean
```

## Update or remove it

```sh
uv tool upgrade querion
uv tool uninstall querion
```

Your settings and Querion's memory stay in their folders until you delete them.
