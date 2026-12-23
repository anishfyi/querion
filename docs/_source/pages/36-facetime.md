title = "FaceTime"
about = "{{call_about}}"
group = "Where you ask"
when = { calls = "soon,on" }
art = { file = "facetime", whole = true, by = "Crispijn de Passe, The Libyan Sibyl, 1601" }
---
<!--if calls=soon-->
> **This isn't in the first release.** We are building it now. This page says how it will work, so that you can decide whether you want it. The [changelog](/changelog/) will say when it is here.

## What it will be

You call a number on FaceTime and ask. Querion answers in a second or two, and its picture is a live chart: the number, the bars, and the line it is talking about. You can interrupt it. When you hang up, the chart and the files are in your messages.

## What it will need
<!--end-->
<!--if calls=on-->
## What it is

You call a number on FaceTime and ask. Querion answers, and its picture is a live chart: the number, the bars, and the line it is talking about. You can interrupt it. When you hang up, the chart and the files are in your messages.

## What you need
<!--end-->

| Part | What it does | Who bills you |
|---|---|---|
| A line from [Chert](https://chert.dev) | Supplies the phone number and carries the call | Chert |
| A [LiveKit](https://livekit.io) project | Carries the sound and the picture | LiveKit |
| Speech services | Turn speech into text, and text into speech | Their makers |
| Claude | Does the thinking | Anthropic or your cloud provider |

Querion itself runs on your own computer or server, close to your data.

## What the line costs

| Plan | Price | Who can call | Limits |
|---|---|---|---|
| Trial | $0 for 24 hours | Phones you list | 50 minutes, 5 minutes a call |
| Shared | $25 a month | Up to 100 phones that have joined | 50 minutes a day, 5 minutes a call |
| Dedicated | $250 a month | Your own line | No shared limits |

These are [Chert's prices](https://chert.dev/pricing), read on 23 December 2026. They don't include LiveKit, speech or Claude.

## Who can call

The number alone opens nothing. Querion knows a caller by the phone they call from, and each has a [role](/docs/people/). It can also ask for a short spoken code before it says any number.
