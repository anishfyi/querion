title = "Querion and Fastdive"
about = "Querion finds the number. Fastdive, our voice companion for the Mac, opens the deck and puts it in."
group = "What it makes"
art = { file = "fastdive", whole = true, by = "Crispijn de Passe, The Samian Sibyl, 1601" }
---
<!--if fastdive=soon-->
> **Half of this is here.** Querion is ready to be asked by Fastdive. Fastdive learns to ask in its next release. This page describes the two together.
<!--end-->

## What each one does

| | Querion | Fastdive |
|---|---|---|
| Knows | Your company's data | What is on your screen |
| You | Write, or call | Speak |
| Does | Finds, checks and explains numbers | Works the Mac: opens apps, clicks, types |
| Runs on | A Mac or a server | A Mac with Apple silicon and macOS 26 or later |

Together: "Fastdive, put last month's revenue in this deck." Fastdive asks Querion, Querion answers with the number and a chart, and Fastdive puts them on the slide while you watch.

## Get both

`querion setup` asks once whether you want Fastdive too, on Macs that can run it. It downloads Fastdive from its own releases and compares the checksum. Say yes later with `querion setup --fastdive`. You can also get it from [fastdive.velofy.co](https://fastdive.velofy.co/). macOS asks you for each permission that Fastdive needs. Nothing gives them for you.

When you say yes, Querion writes a small file, `~/.querion/fastdive.json`, that tells Fastdive how to start it. No key is in it, and only your own user can read it. `querion setup --no-fastdive` removes it.

They talk on that Mac, not over the network.

## It works in one direction

Fastdive can ask Querion. Querion can't tell Fastdive to do anything. So nobody in a chat, on a call or with access to your data can operate your Mac.
