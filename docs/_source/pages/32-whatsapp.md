title = "WhatsApp"
about = "Querion answers on a WhatsApp Business number that your company owns. Read Meta's rule first."
group = "Where you ask"
art = { file = "whatsapp", focus = ".45 .1", by = "Guercino, The Samian Sibyl with a Putto, 1651" }
---
## Read this first

> **Meta may not allow it in your country.** Since 15 January 2026, Meta's terms allow AI assistants as the main product on WhatsApp Business only in some places: Italy, Brazil, a list of European countries, Türkiye and the United Kingdom. India and the United States are not on the list.

A company that answers its own staff about its own data may be fine. Meta's page doesn't say, and Meta decides. Ask them at `wabp_aiprovider@meta.com` before you rely on it. They can block a number that breaks the rule.

Sources: [Meta on AI providers](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing/ai-providers) and [the terms](https://www.facebook.com/legal/Meta-Terms-for-WhatsApp-Business-Platform).

If you can choose, [Telegram](/docs/telegram/) and [Slack](/docs/slack/) have no such rule and are quicker to set up.

## What you need

- A Meta Business account, and a phone number that isn't used in the WhatsApp app.
- A public address with HTTPS, because Meta calls Querion for each message. [On a server](/docs/server/)
- Meta charges for some messages. An answer is one message wherever it fits.

## Set it up

`querion setup --chat whatsapp` goes through these steps with you and tests the result.

1. At [developers.facebook.com](https://developers.facebook.com), make an app and add **WhatsApp** to it.
2. Under **WhatsApp**, **API setup**, copy the **Phone number ID**. It is not the phone number.
3. In Meta Business settings, under **System users**, generate a token with `whatsapp_business_messaging` that doesn't expire.
4. Under **App settings**, **Basic**, copy the **App secret**.
5. Write the settings. Setup makes the verify token for you. By hand, choose any long word:

```yaml
channels:
  whatsapp:
    phone_number_id: "123456789012345"
    token: ${WHATSAPP_TOKEN}
    app_secret: ${WHATSAPP_APP_SECRET}
    verify_token: ${WHATSAPP_VERIFY_TOKEN}
web:
  address: https://querion.example.com
```

6. Start Querion. Then, under **WhatsApp**, **Configuration**, **Webhook**, enter `https://querion.example.com/whatsapp` and your verify token, and subscribe to `messages`.

## Good to know

- Anybody can write to the number, so new people need a [code](/docs/people/).
- The chart is a picture, with the answer as its text. The next questions are buttons.
- After 24 hours without a message from a person, WhatsApp lets a business write only with an approved template. For scheduled reports, make a utility template with one variable and a quick reply button, and put its name under `template`.

{{proof whatsapp}}
