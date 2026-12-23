title = "Documentation"
short = "Overview"
about = "Install Querion, connect your data, and put it where your people already talk. Each page is short and can be read on its own."
group = "Start"
art = { file = "index", focus = ".55 .2", by = "Guercino, The Persian Sibyl, 1647 to 1648" }
---
Querion is a data analyst that your company runs itself. Someone asks a question in plain words. Querion writes the queries, reads your data, checks its numbers and answers with the working beside it. It only reads.

## The shortest way in

```sh
curl -fsSL https://querion.velofy.co/install.sh | sh
querion demo        # try it on a made-up company
querion setup       # connect your own data
querion gateway     # run your chat apps, web app and schedules
```

You need a Claude API key, or Claude through a cloud provider. [Installation](/docs/installation/) explains both, and the one case where you need no key.

## All pages

{{contents}}

## When something doesn't work

Run `querion doctor`. It checks the whole installation and says what to do about each problem. If that doesn't help, [open an issue]({{github}}/issues) and paste what it printed. It leaves out keys and passwords.
