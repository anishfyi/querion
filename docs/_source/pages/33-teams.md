title = "Microsoft Teams"
short = "Teams"
about = "Querion as an app in your Microsoft 365 tenant, for chats and channels."
group = "Where you ask"
art = { file = "teams", focus = ".5 .3", by = "Giovanni Antonio Lorenzini after Jacopo Palma, perhaps Augustus and the Tiburtine Sibyl, 1675 to 1740" }
---
## What you need

- A Microsoft 365 tenant that allows custom apps, and an admin who can add one.
- A public address with HTTPS, because Teams calls Querion for each message. [On a server](/docs/server/)

## Set it up

`querion setup --chat teams` goes through these steps with you and tests the result.

1. In the Azure portal, open **App registrations** and make a **New registration** for accounts in this organisation only. Copy its **Application (client) ID** and **Directory (tenant) ID**. Under **Certificates & secrets**, make a client secret and copy its value.
2. Make an **Azure Bot** with this app: type **Single Tenant**, with the existing app registration. Under **Configuration**, set the messaging endpoint to `https://querion.example.com/api/messages`. Under **Channels**, add **Microsoft Teams**.
3. Write the settings:

```yaml
channels:
  teams:
    client_id: ${TEAMS_CLIENT_ID}
    client_secret: ${TEAMS_CLIENT_SECRET}
    tenant_id: ${TEAMS_TENANT_ID}
    everyone: member
web:
  address: https://querion.example.com
```

4. Setup makes the app for Teams, `querion-teams.zip`, beside your settings. In Teams, open **Apps**, **Manage your apps**, **Upload a custom app**, and pick it. To give it to everybody, an admin uploads it in the Teams admin center.

## How it looks

- Write to Querion in a chat, or mention it in a channel.
- Answers come as cards with the number, the text, the chart and buttons.
- Files come as a link to Querion's own address. The link works for three days.

## Two more settings

| Setting | What it does |
|---|---|
| `certificate` | The path of a PEM or PFX file, in place of the secret or beside it. Teams passes on files that people send only to an app with a certificate |
| `socket_mode` | `true` lets a new bot work without a public address. Microsoft calls this a preview for development |

With `everyone: member`, everybody in your tenant can ask with that role. Guests need a [code](/docs/people/).

{{proof teams}}
