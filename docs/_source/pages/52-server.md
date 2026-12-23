title = "On a server"
about = "Any computer that stays on: Amazon EC2, a small Linux server, or an office Mac. One process runs everything."
group = "Running it"
art = { file = "server", focus = ".5 .5", by = "Jean-Jacques de Boissieu, View of the Temple of the Tiburtine Sibyl, 1809" }
---
## What it needs

One process, `querion gateway`, runs the chat apps, the web app and the schedules. It is light, because the thinking happens at Claude and the heavy queries run in your database. Put it near your data.

## On Amazon EC2

Take Amazon Linux 2023 or Ubuntu, Intel or ARM, with 2 GB of memory or more, in the same network as your database. Sign in as the normal user and run:

```sh
curl -fsSL https://querion.velofy.co/install.sh | sh
querion setup
querion service on
```

The last line keeps Querion running. It starts again after an error and after a restart of the machine. Amazon Linux asks for one more line, and Querion shows it to you:

```sh
sudo loginctl enable-linger ec2-user
```

- **Open ports:** Slack, Telegram, Discord and iMessage need none. WhatsApp, Teams and a web page for others need [a public address](#do-you-need-a-public-address).
- **The web page from your own computer,** without opening a port: `ssh -L 8686:127.0.0.1:8686 ec2-user@your-server`, then open `http://127.0.0.1:8686`.
- **Claude without a key:** give the machine a role that may use `bedrock:InvokeModel` and `bedrock:InvokeModelWithResponseStream`, and choose Amazon Bedrock in setup.

You can also [let your coding agent do all this](/docs/installation/#let-your-coding-agent-do-it).

> We tested these steps on Amazon Linux 2023 and Ubuntu 24.04 with systemd, in containers on our own computer. We have not rented an EC2 machine for it yet.

## Keep it running

| Command | What it does |
|---|---|
| `querion service on` | Starts Querion now and with the computer |
| `querion service` | Says whether it runs |
| `querion service restart` | After you changed the settings |
| `querion service log` | Its last 80 lines |
| `querion service off` | Stops it, and it stays off |

It uses systemd on Linux and launchd on a Mac. It works for your own user and needs no `sudo`.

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

The image has no packages for [FaceTime calls](/docs/facetime/). For those, install Querion without Docker.

A database on the server itself is called `host.docker.internal` from inside the container.

## With a service file of your own

To give Querion a user of its own, install it for that user and write the service yourself:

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

Setup can take its answers from a file, which looks like `querion.yaml`. Keys in it are moved to `.env`. Better still, write only their names, such as `${SLACK_BOT_TOKEN}`, and type the values later:

```sh
querion setup --answers answers.yaml
querion setup --keys
querion setup --password < password.txt
```

It then checks every part, and ends with 0 when nothing is broken.

## An office Mac

Run `querion service on`, and set the Mac to stay awake under **System Settings**, **Energy**. Slack, Telegram, Discord and iMessage need nothing more.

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

Without Docker: `uv tool upgrade querion`, then `querion service restart`. Read the [changelog](/changelog/) first.
