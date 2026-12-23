title = "People and roles"
about = "Who may ask, and what each person may see. The model never hears about the rest."
group = "Running it"
art = { file = "people", focus = ".45 .3", by = "Giovanni Francesco Romanelli, A Sibyl, 1640s" }
---
## You come first

Write to Querion in the app you set up. It doesn't know you yet either, so it answers with a code. Let yourself in as the owner:

```sh
querion approve K7QM2XPA --role owner --name "Asha"
```

## Letting somebody in

Querion answers nobody it doesn't know. There are three ways in.

### With a code

A stranger who writes to Querion gets a code of eight letters that works for one hour. Querion tells the owner, who approves it with one tap, or writes:

```text
approve K7QM2XPA as sales
```

On the computer itself:

```sh
querion approve K7QM2XPA --role sales --name "Ravi"
```

To turn somebody away, or to take back what a code gave:

```sh
querion refuse K7QM2XPA
querion remove "Ravi"
```

### In the settings

```yaml
people:
  members:
    - {name: Asha, role: owner, slack: U0123456789, telegram: "123456789"}
    - {name: Ravi, role: sales, telegram: "987654321"}
```

A person can use several apps with one role.

### All colleagues at once

In Slack and Teams, `everyone: member` gives every full member of your workspace that role. Guests still need a code. Apps where outsiders can write, such as Telegram and WhatsApp, don't have this setting.

## Roles

```yaml
people:
  roles:
    sales:
      sources: [shop]                          # only this source
      hide: [shop.customers.phone, shop.customers.email]
    store:
      tables: [shop.orders, shop.order_items, shop.products]
    finance:
      hide: [office.staff.*]
```

Empty means everything. `hide` always wins. Some things to know about it:

- Hide one field inside a record, and the whole record is hidden.
- A view is a table of its own. If a view shows a hidden column, hide it there too.
- `querion check` tells you when a rule matches nothing. That is most often a typing mistake, and until you correct it, the rule hides nothing.

 The role `owner` is there from the start: it sees everything and may let people in.

What a role can't see doesn't exist for it. The model isn't told the names of hidden tables and columns, and the check refuses a query that names one. Two people with different roles never share a conversation inside Querion.

## In groups and channels

Everybody in a group reads the answer. So there, Querion shows only what everyone in the group may see. Slack, Teams, Telegram and Discord can say who is there. When an app can't, everybody whom Querion knows on that app counts.

You can also give a group a role of its own. It narrows what Querion shows there, and never widens it:

```yaml
channels:
  slack:
    groups:
      C0123456789: sales
```

## The web app

On your own computer, the page opens with a link that works once. When other computers can reach it, people sign in. An owner invites them under **People**: they get a link that works for seven days and choose their own password.

## Taking access away

Remove a person under **People** in the web app, or delete their line in the settings and restart. It counts from their next message.

## Who asked what

Querion keeps a log of who asked, when, and which queries ran. It stays on your computer. It doesn't keep the results.
