title = "On a server"
about = "Any computer that stays on: an office Mac, a small Linux server, or your own cloud. One process runs everything."
group = "Running it"
art = { file = "server", focus = ".5 .5", by = "Jean-Jacques de Boissieu, View of the Temple of the Tiburtine Sibyl, 1809" }
---
## What it needs

One process, `querion gateway`, runs the chat apps, the web app and the schedules. It is light, because the thinking happens at Claude and the heavy queries run in your database. Put it near your data.

## With Docker

```sh
git clone {{github}}.git
cd querion
docker compose run --rm querion setup     # answer the questions once
docker compose up -d                      # run it
docker compose run --rm querion doctor    # check every part
```

Settings, keys and memory live together in a volume called `data`. The web app answers on this server only, at `127.0.0.1:8686`. To open it from other computers with a certificate, put a name that leads to your server in `.env` beside `compose.yaml`:

```sh
echo "QUERION_DOMAIN=querion.example.com" >> .env
docker compose --profile https up -d
```

A database on the server itself is called `host.docker.internal` from inside the container.

## Without Docker, on Linux

Install Querion for a user of its own, then let systemd keep it running:

```ini title="/etc/systemd/system/querion.service"
[Unit]
Description=Querion
After=network-online.target
Wants=network-online.target

[Service]
User=querion
WorkingDirectory=/home/querion
ExecStart=/home/querion/.local/bin/querion gateway
Restart=always

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl enable --now querion
```

## Without anybody at the keyboard

Setup can take its answers from a file, which looks like `querion.yaml`. Keys in it are moved to `.env`:

```sh
querion setup --answers answers.yaml
querion setup --password < password.txt
```

It then checks every part, and ends with 0 when nothing is broken.

## An office Mac

Run `querion gateway` in a terminal that stays open, and set the Mac to stay awake under **System Settings**, **Energy**. Slack, Telegram, Discord and iMessage need nothing more.

## Do you need a public address?

| You use | Public address |
|---|---|
| Slack, Telegram, Discord, iMessage | No |
| WhatsApp, Teams | Yes, with HTTPS |
| The web app from outside your network | Yes, with HTTPS |

If you don't have an open port, a tunnel such as Cloudflare Tunnel or Tailscale Funnel gives you an address too. With a domain and [Caddy](https://caddyserver.com), HTTPS takes two lines:

```text title="Caddyfile"
querion.example.com
reverse_proxy 127.0.0.1:8686
```

Then tell Querion its address, and give it a password. `querion setup --page` does both, or do it by hand:

```yaml
web:
  address: https://querion.example.com
```

```sh
querion setup --password
```

As soon as other computers can reach it, Querion refuses to start without a password. Behind your company's VPN is better still.

## Keep it healthy

- `querion doctor` checks everything and says what to do.
- `https://querion.example.com/healthz` answers `ok` while it runs. It says nothing else.
- A chat app that fails is started again by itself. The others go on.

## Back it up

The folder `~/.querion` holds your settings, what your words mean and Querion's memory. If your `querion.yaml` is somewhere else, copy `meaning.yaml` and the folder `.querion` beside it too. With Docker, back up the volume `data`. All of them hold your keys, so keep the copy somewhere safe.

## Update

```sh
git pull
docker compose up -d --build
```

Without Docker: `uv tool upgrade querion`, then restart the service. Read the [changelog](/changelog/) first.
