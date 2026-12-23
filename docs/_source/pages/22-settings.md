title = "Settings"
about = "One file, querion.yaml. Every setting has a sensible value, so most companies write about twenty lines."
group = "Your data"
art = { file = "settings", focus = ".3 .3", by = "Orazio Gentileschi, A Sibyl, 17th century" }
---
## Where the file is

Querion looks for its settings in this order:

1. the file you name with `--config`
2. the file in the variable `QUERION_CONFIG`
3. `querion.yaml` in the folder you are in
4. `~/.querion/querion.yaml`

A file called `.env` beside it is read first. Write `${NAME}` anywhere in the settings, and Querion puts in the value from `.env` or from the computer's own variables. Keys and passwords belong there, never in `querion.yaml`.

## A complete example

```yaml
company: Example Textiles
about: |
  We sell sarees, kurtas and quilts online and in eight stores.
  The busy weeks are the ones before Diwali.
currency: "₹"
timezone: Asia/Kolkata
year_starts: 4                       # the financial year begins in April

sources:
  - name: shop
    kind: postgres
    url: ${SHOP_DATABASE_URL}

channels:
  slack:
    bot_token: ${SLACK_BOT_TOKEN}
    app_token: ${SLACK_APP_TOKEN}
    everyone: member

web:
  address: https://querion.example.com
  password: ${QUERION_WEB_PASSWORD}  # querion setup --password

people:
  roles:
    member:
      hide: [shop.customers.phone, shop.customers.email]
  members:
    - {name: Asha, role: owner, slack: U0123456789}
```

## The company

| Setting | What it does | If you leave it out |
|---|---|---|
| `company` | The name used in answers and files | `your company` |
| `about` | A few lines about the business. Querion reads them before every answer | empty |
| `currency` | Your currency, as a code or a sign: `INR` or `"₹"` | empty |
| `timezone` | Decides when a day begins, for example `Asia/Kolkata` | `UTC` |
| `week_starts` | The first day of the week | `monday` |
| `year_starts` | The month your financial year begins, 1 to 12 | `1` |
| `language` | A language to always answer in | the language of the question |

## brain

How Querion reaches Claude. [Installation](/docs/installation/#choose-how-querion-reaches-claude) explains the choice.

| Setting | What it does | If you leave it out |
|---|---|---|
| `provider` | `anthropic`, `bedrock`, `vertex` or `foundry`. From version 1.2 also `own`, for [a model on your own servers](/docs/installation/#a-model-on-your-own-servers) | `anthropic` |
| `model` | Does the analysis | `claude-opus-5-6` |
| `fast_model` | Helpers, short lookups and calls | `claude-sonnet-5-6` |
| `effort` | How long it thinks: `low`, `medium` or `high`. In our tests `low` was as right as `medium` | `low` |
| `settings` | Options for the provider: `aws_region` for Bedrock, `project_id` and `region` for Vertex, `resource` for Foundry, `base_url`, `api_key` and `max_tokens` for a model of your own | empty |

## sources

A list. Each has a `name`, a `kind`, what that kind needs, and an optional `about`. [Data sources](/docs/sources/) has every kind.

## channels

One block for each chat app. Leave an app out, or write `on: false`, and it stays off. The pages for [Slack](/docs/slack/), [Telegram](/docs/telegram/), [WhatsApp](/docs/whatsapp/), [Teams](/docs/teams/), [Discord](/docs/discord/) and [iMessage](/docs/imessage/) list what each one needs. Two settings are the same in all of them:

| Setting | What it does |
|---|---|
| `groups` | A role for each group or channel, for example `C0123456789: sales` |
| `everyone` | A role for all your colleagues in that app, so that nobody needs a code. Only in apps that outsiders can't reach, such as Slack and Teams |

<!--if calls=on-->## call

Calls on FaceTime. [The page on FaceTime](/docs/facetime/) explains them, and `querion setup --calls` writes this part for you.

| Setting | What it does | If you leave it out |
|---|---|---|
| `code` | The 4 to 6 digits that a caller says before any figure. Keep them in `.env` and write `${QUERION_CALL_CODE}` here. `false` switches the code off, only together with `only` | callers hear no figures |
| `only` | The name of one person. Everybody who calls is taken for them | Querion looks up who calls |
| `project_id`, `api_key` | Your Chert project and its key, to look up who calls | those of `channels.imessage` |
| `picture` | The shape of the picture: `wide`, `upright` or `square` | `wide` |
| `minutes` | How long one call may last, 1 to 120. Querion warns before the end | `5` |
| `text` | Whether it sends a summary and the charts by iMessage after the call, when iMessage is set up | `true` |
| `hear`, `speak`, `voice` | The company and model that turns speech into text, the one that says the answer, and its voice | Deepgram Flux and Cartesia Sonic |
| `keys` | `livekit`: LiveKit bills the speech. `own`: your own accounts at Deepgram, Cartesia, Sarvam or ElevenLabs, with their keys in `.env` | `livekit` |
| `turns` | `model` lets LiveKit's own model decide when somebody has finished speaking. It comes with a licence of its own | the speech company decides |
| `way` | `laptop`: Chert's connector runs beside Querion and needs no public address. `server`: Chert announces each call at your web address | `laptop` |
| `webhook_secret` | For `way: server`. The secret that proves an announcement is from Chert | none, and no call is taken |
| `host`, `port` | For `way: server`. Where Querion listens for announcements | `127.0.0.1`, `8791` |
| `connector` | `project`: the id of your Chert project, when you have more than one. `command`: how Chert's connector is started | found by itself, with `npx` |

<!--end-->## web

| Setting | What it does | If you leave it out |
|---|---|---|
| `host` | Where it listens | `127.0.0.1`, only this computer |
| `port` | The port | `8686` |
| `address` | The public address, when it has one | none |
| `password` | The owner's password, as a hash. `querion setup --password` writes it. Needed as soon as other computers can reach the page | none |
| `proxies` | Addresses of a proxy in front of it | `127.0.0.1` |
| `starters` | Up to six example questions on the first page | none |

## people

`roles` says what each group may see, and `members` says who has which role. [People and roles](/docs/people/) has examples.

| Setting of a role | What it does | If you leave it out |
|---|---|---|
| `sources` | The sources it may use | all |
| `tables` | The tables it may see, for example `shop.orders` or `shop.*` | all |
| `hide` | Tables and columns it may never see | none |
| `manage` | May let people in, confirm metrics and change schedules | `false` |

## limits

| Setting | What it does | If you leave it out |
|---|---|---|
| `per_day` | Questions one person can ask in a day. 0 means no limit | `200` |
| `dollars_per_answer` | The most one answer may cost | `2.0` |
| `answer_seconds` | The longest one answer may take | `240` |
| `query_seconds` | The longest one query may take | `30` |
| `rows` | The most rows one read may bring back | `5000` |
| `steps` | Rounds with the model for one question | `24` |
| `helpers` | Helpers at work at the same time | `6` |

## memory

| Setting | What it does | If you leave it out |
|---|---|---|
| `keep_days` | How long conversations are kept. 0 keeps them for good | `180` |
| `keep_log_days` | How long the log of who asked what is kept | `400` |

## outputs and schedules

`outputs` holds the look of files and the sign-in for Power BI: [Charts, slides and files](/docs/outputs/). `schedules` is a list of reports: [Schedules and alerts](/docs/schedules/).

## home

Querion keeps its memory, its log and the files it makes in a folder called `.querion` beside the settings. Set `home`, or the variable `QUERION_HOME`, to put it somewhere else.
