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
<!--end-->
<!--if calls=on-->
You call a number on FaceTime and ask. Querion answers, and its picture is a live chart: the number, the bars, and the one it is talking about. You can interrupt it. When you hang up, the chart can be in your messages.

> **Nobody has called it on a real line yet.** We tested it with a real LiveKit server on our own computer, with recorded speech, and with a stand-in for Chert. [What we tested](#what-we-tested) has the details. Try it in a browser first: `querion call --here`.

## What you need

| Part | What it does | What it costs |
|---|---|---|
| A line from [Chert](https://chert.dev) | The phone number, and the way from FaceTime to Querion | $0 for 24 hours, then $25 or $250 a month |
| A [LiveKit](https://cloud.livekit.io) project | Carries the sound and the picture, and turns speech into text and back | The free plan holds $2.50 of speech, about 50 minutes. After that, from $50 a month |
| Claude | Does the thinking | As in chat, by use |
| Node.js 22.12 or later, 24 or 26 | Runs Chert's connector beside Querion | Free |

All accounts are yours. Querion itself runs on your own computer or server, close to your data. [Chert's prices](https://chert.dev/pricing) and [LiveKit's prices](https://livekit.com/pricing) were read on 24 December 2026.

| Chert's plan | Who can call | How long |
|---|---|---|
| Trial, $0 for 24 hours | Up to 100 phones that you list | 50 minutes in all, 5 minutes a call |
| Shared, $25 a month | Up to 100 phones that you list | 50 minutes a day, 5 minutes a call |
| Dedicated, $250 a month | Anybody who has the number | No daily limit named |

One line takes one call at a time.

## Set it up

```sh
querion setup --calls
```

It asks for the LiveKit keys, the number you call from and a code. Then it shows three commands of Chert's own program, which signs you in and ties your line to Querion. You run those yourself, because they open your Chert account.

Then start it, and call your number with FaceTime video:

```sh
querion call
```

`querion gateway` answers calls too, together with the chat apps, and `querion service on` keeps that running. The computer has to stay on. If your sign-in at Chert has ended when Querion starts, sign in again and restart Querion.

The Docker image doesn't take calls. Install Querion without Docker for them.

## Try it without a phone

```sh
querion call --here
```

This opens a page on your own computer. You talk to it through the microphone and see the picture that a caller sees. It needs no line.

## Who can call

A phone number can be faked, so knowing it isn't enough.

1. Querion looks up who is calling and finds their [role](/docs/people/). Someone it doesn't know learns nothing, not even the name of your company.
2. It asks for a code of 4 to 6 digits before it says any figure. You can say it in English or Hindi. After three wrong tries the call ends.
3. The code stays out of the captions, the log and everything that Claude reads.

```yaml
call:
  on: true
  code: ${QUERION_CALL_CODE}
  project_id: your-project
  api_key: ${CHERT_API_KEY}
people:
  members:
    - {name: Asha, role: owner, call: "+919800000001"}
```

When only one person uses the line, write `only: Asha` in place of `project_id` and `api_key`. That person can also switch the code off with `code: false`. Whoever reaches the number then hears your figures.

A caller can only ask. Nobody on a call can change data or operate your Mac.

## Who hears the call

| Company | What reaches it |
|---|---|
| Apple and Chert | The call itself, sound and picture |
| LiveKit | The sound and the picture |
| Deepgram | Your voice, to turn it into text |
| Cartesia | The text of the answer, to say it aloud |
| Anthropic, or your cloud provider | Your question as text and what was read to answer it |

Deepgram hears everything you say, so it also hears the code. All settings, also for other speech companies, are under [`call`](/docs/settings/#call).

## What we tested

We ran 252 tests on 24 December 2026. The most important ones hold whole calls on a real LiveKit server, on our own computer, with recorded voices. Chert, the speech companies and Claude were stand-ins.

| What we measured | Result |
|---|---|
| Greeting after the call is connected | 0.2 seconds |
| Your last word to Querion's first sound | 0.7 to 0.8 seconds. Real speech companies and a real question take longer |
| Silent after you interrupt | 0.6 to 0.7 seconds |
| Picture | 15 frames a second, at 1280 by 720 |
| Work for the computer | About a quarter of one processor core, and 371 MB of memory |

A test also says the code and then searches the log, the stored files and everything that Claude would read. The code is in none of them.

**Not tested yet:** a real phone, a real line from Chert, and the real speech companies. So we can't tell you how good Hindi sounds, or how the picture sits on a phone's screen. If you try it, [tell us how it went]({{github}}/issues).
<!--end-->
