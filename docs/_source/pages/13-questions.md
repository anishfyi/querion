title = "Questions people ask"
about = "Short answers about cost, privacy, accuracy and what Querion can't do."
group = "Start"
faq = true
art = { file = "questions", focus = ".3 .4", by = "Elihu Vedder, The Cumaean Sibyl, 1876" }
---
## What does it cost?

Querion is free, with an MIT licence. You pay Anthropic, or your cloud provider, for what Claude uses. Each answer shows its cost, and you set the most that one answer may cost. The standard limit is $2.

## Can it change my data?

No. Three things stand in the way: a check that allows only a read, a read-only session, and the login you give it. The last one is the real lock, so give Querion a login that can only read. `querion check` tells you when a login could write. [The whole safety model](/docs/safety/)

## Where does my data go?

Querion runs on your own computer or server. The rows it needs for an answer are sent to Claude, through Anthropic or your cloud provider. Velofy runs no server in between and never sees your data. Columns you hide are never sent.

## Can it be wrong?

Yes. Code checks every figure against what was read, so a made-up number doesn't get through. But a query can still ask the wrong thing, for example when nobody told Querion that test orders don't count. Confirm your main metrics, and read the query before a big decision.

## Can I use my Claude plan?

Only for yourself, inside your own Claude Code, with `claude mcp add querion -- querion mcp --tools`. Chat apps, calls, the web app and schedules need an API key or a cloud provider. That is Anthropic's rule. [How each way works](/docs/installation/#choose-how-querion-reaches-claude)

## Does it work with other models?

Not at present. Querion is built and tested with Claude.

## Which languages does it understand?

It answers in the language of the question, also when Hindi and English are mixed in one sentence. You can set a language that it should always use.

## Does it replace my analyst?

It takes over the questions that come in all day, and it writes down how each number was made. Somebody still has to decide what "revenue" means in your company, and to notice when a number looks odd.

## Does it work without the internet?

Not with Claude, because Querion has to reach it for each answer. From version 1.2 you can use [a model on your own servers](/docs/installation/#a-model-on-your-own-servers) instead. Then Querion's own web page and the terminal need no internet, as long as your data is inside your network too. Slack and the other chat apps always need it.

## Can two companies share one Querion?

Run one for each company. It costs nothing extra, and nobody can ever see the other's data.

## How is it different from a dashboard?

A dashboard answers the questions somebody had when they built it. Querion answers the one you have now, and can turn it into a dashboard when you want to keep it.
