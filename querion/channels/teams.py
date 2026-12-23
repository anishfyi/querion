"""Microsoft Teams: personal chats, group chats and channels, with streamed answers and cards.

Microsoft calls Querion at /api/messages, and its SDK checks the signature on each
call. The text streams into one message. When it is whole, a card with charts, a
table and the follow-ups is added to it. The SDK expects a quick reply, so the
work goes on after the call has been answered.
"""

from __future__ import annotations

import asyncio
import base64
import html
import json
import logging
import os
import re
import warnings
from collections import OrderedDict
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

with warnings.catch_warnings():
    warnings.simplefilter("ignore")                       # the SDK warns about previews that aren't used here
    from httpx2 import HTTPError, HTTPStatusError
    from microsoft_teams.api import Account, MessageActivity, MessageActivityInput
    from microsoft_teams.api.clients.conversation import CreateConversationParams
    from microsoft_teams.apps import ActivityContext, App
    from microsoft_teams.apps.files.errors import FileError
    from microsoft_teams.cards import AdaptiveCard

from querion.channels import format as fmt
from querion.channels.base import Channel
from querion.channels.gateway import BIGGEST_FILE, Where
from querion.channels.kit import ChannelError, LiveReply, Refused, Slow, describe, patiently, picture
from querion.types import Answer, Chart, File, Person, Question, Table

log = logging.getLogger("querion.channels.teams")

LONGEST = 12_000                    # a message may hold about 100 KB, card included
BIGGEST_CALL = 2 * 1024 * 1024
_NATIVE = {"bar", "column", "line", "area", "stacked", "pie"}


class Door:
    """What the SDK needs of a web server. Querion's own server answers, so this only keeps the handler."""

    def __init__(self) -> None:
        self.handler: Any = None

    def register_route(self, method: str, path: str, handler: Any) -> None:
        self.handler = handler

    def serve_static(self, path: str, directory: str) -> None: ...

    async def start(self, port: int) -> None: ...

    async def stop(self) -> None: ...


class TeamsReply(LiveReply):
    pause = 0.6

    def __init__(self, teams: Teams, context: ActivityContext[Any]) -> None:
        super().__init__(teams.gateway)
        self.teams = teams
        self.context = context
        self.stream: Any = None
        self.sent = ""
        self.said = ""

    async def open(self) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.stream = self.context.stream.create(placement="match_level")
        self.stream.update("Working on it")

    async def show(self) -> None:
        if self.stream is None:
            return
        new = "" if self.replaced else self.text[len(self.sent):]
        if new:
            self.sent += new
            self.stream.emit(rich(new))
        elif not self.sent and self.steps and self.steps[-1].title != self.said:
            self.said = self.steps[-1].title
            self.stream.update(fmt.cut(self.said, 900))

    async def close(self, answer: Answer) -> None:
        text = self.words(answer)
        for file in answer.files:
            link = self.gateway.link(file)
            missing = f"{fmt.literal(file.name)} is ready, but Teams needs Querion's public address to open it."
            text += f"\n\n{fmt.linked(file.name, link) if link else missing}"
        first, *more = fmt.parts(text, LONGEST, fmt.teams) or ["Done."]
        card = await self.teams.card(answer, self)
        begin = message(first, card if not more else None, answer)
        if not await self._end_stream(begin):
            await self.teams.call(lambda: self.context.send(begin))
        for part in more:
            last = message(part, card if part is more[-1] else None, answer)
            await self.teams.call(lambda: self.context.send(last))  # noqa: B023

    async def _end_stream(self, final: MessageActivityInput) -> bool:
        """Put the whole answer in place of what was streamed. False when there is no stream to end."""
        if self.stream is None:
            return False
        stream, self.stream = self.stream, None
        try:
            stream.clear_text()
            stream.emit(final)
            return await stream.close() is not None
        except Exception as exc:                          # Teams may refuse streams for a person or a chat
            log.info("The stream was not finished: %s", self.gateway.safe(exc))
            return False


class Teams(Channel):
    name = "teams"
    proof = "Tested with Microsoft's SDK against a local stand-in for its connector, not yet in a real tenant."
    settings_help = {
        "client_id": "In the Azure portal: App registrations > your app > Application (client) id. Then make an Azure Bot with it, "
                     "and set its messaging endpoint to your address and /api/messages.",
        "client_secret": "In the same app: Certificates & secrets > New client secret. Copy its value, not its id.",
        "tenant_id": "In the same app: Directory (tenant) id.",
        "certificate": "Optional, instead of the secret or beside it: the path of a PEM or PFX file. "
                       "Teams gives files that people send only to an app with a certificate.",
        "socket_mode": "Optional. true lets a new bot work without a public address. Microsoft calls this a preview for development.",
        "everyone": "Optional. A role for all full members of your company, so that nobody needs a code. Guests still do.",
        "groups": "Optional. A role for each channel or group chat, by its conversation id.",
    }

    def __init__(self, gateway: Any, settings: dict[str, Any]) -> None:
        super().__init__(gateway, settings)
        for key in ("client_id", "tenant_id"):
            if not str(settings.get(key) or "").strip():
                raise ChannelError(f"Teams needs {key}. {self.settings_help[key]}")
        if not settings.get("client_secret") and not settings.get("certificate"):
            raise ChannelError(f"Teams needs client_secret. {self.settings_help['client_secret']}")
        self.options: dict[str, Any] = {}                 # for a stand-in or another Microsoft cloud
        self.door = Door()
        self.app: App | None = None
        self._people: OrderedDict[str, tuple[float, str, str, bool]] = OrderedDict()
        self._rosters: OrderedDict[str, Any] = OrderedDict()          # conversation id -> the SDK's client for its region
        self._book = Path(gateway.config.home) / "teams.json" if gateway else Path("teams.json")

    # Running

    def _build(self) -> App:
        s = self.settings
        options: dict[str, Any] = {"client_id": s["client_id"], "tenant_id": s["tenant_id"],
                                   "dangerously_allow_unauthenticated_requests": False}
        if s.get("client_secret"):
            options["client_secret"] = s["client_secret"]
        if s.get("certificate"):
            options["client_certificate_path"] = str(s["certificate"])
            if s.get("certificate_password"):
                options["client_certificate_password"] = str(s["certificate_password"])
        options |= {"socket_mode": True} if s.get("socket_mode") else {"http_server_adapter": self.door}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            app = App(**(options | self.options))
        app.on_message(self._on_message)
        return app

    async def run(self) -> None:
        os.environ.pop("DANGEROUSLY_ALLOW_UNAUTHENTICATED_REQUESTS", None)      # a leftover from someone's tests mustn't open the door
        self.app = self._build()
        await self._check()
        if self.settings.get("socket_mode"):
            self.gateway.up(self.name)
            await self.app.start()
            return
        if not self.gateway.config.web.get("address"):
            log.warning("Teams needs a public address. Set `web: address`, or socket_mode while you try it.")
        await self.app.initialize()
        self.gateway.up(self.name)
        await asyncio.Event().wait()

    async def _check(self) -> None:
        """Find out now, and not at the first question, that the secret is wrong."""
        tokens = getattr(self.app, "_token_manager", None)
        if tokens is None:
            return
        try:
            await tokens.get_bot_token()
        except Exception as exc:
            code = re.search(r"AADSTS\d+", str(exc))
            raise ChannelError(f"Microsoft refused the app's sign-in ({code.group(0) if code else type(exc).__name__}). "
                               "Check client_id, client_secret and tenant_id.") from None

    async def close(self) -> None:
        app, self.app = self.app, None
        self.door.handler = None
        if app and self.settings.get("socket_mode"):
            await app.stop()

    async def call(self, work: Any) -> Any:
        """One send, repeated when Teams asks for patience."""
        async def once() -> Any:
            try:
                return await work()
            except HTTPStatusError as exc:
                status = exc.response.status_code
                if status in (412, 429, 502, 503, 504):
                    pause = exc.response.headers.get("retry-after", "")
                    raise Slow(float(pause) if re.fullmatch(r"\d{1,4}", pause) else 2.0, "Teams asked Querion to slow down.") from None
                raise Refused(f"Teams refused the message (error {status}).") from None
            except HTTPError as exc:
                raise ChannelError(f"Teams could not be reached ({type(exc).__name__}).") from None

        return await patiently(once)

    async def among(self, chat: str, ids: list[str]) -> set[str] | None:
        """Which of these people are in a team or a group chat, by Entra id or mail address."""
        api = self._rosters.get(chat)
        if api is None:
            return None
        here: set[str] = set()
        after: str | None = None
        for _ in range(40):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                page = await api.conversations.get_paged_members(chat, 500, after)
            for one in page.members:
                here |= {str(v).lower() for v in (one.aad_object_id, one.email, one.user_principal_name, one.id) if v}
            after = page.continuation_token
            if not after:
                return {id for id in ids if id.strip().lower() in here}
        return None

    # Coming in

    def routes(self) -> list[Any]:
        return [] if self.settings.get("socket_mode") else [Route("/api/messages", self._called, methods=["POST"])]

    async def _called(self, request: Request) -> Response:
        if self.door.handler is None:
            return JSONResponse({"error": "Starting"}, 503, {"Retry-After": "5"})
        body = b""
        async for piece in request.stream():
            body += piece
            if len(body) > BIGGEST_CALL:
                return JSONResponse({"error": "Too large"}, 413)
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return JSONResponse({"error": "Not JSON"}, 400)
        got = await self.door.handler({"body": data, "headers": dict(request.headers)})
        return Response(status_code=got["status"]) if got["body"] is None else JSONResponse(got["body"], got["status"])

    async def _on_message(self, context: ActivityContext[MessageActivity]) -> None:
        self.gateway.later(self._ask(context))

    async def _ask(self, context: ActivityContext[MessageActivity]) -> None:
        activity = context.activity
        talk = activity.conversation
        who = activity.from_.aad_object_id or activity.from_.id
        private = (talk.conversation_type or "personal") == "personal"
        pressed = isinstance(activity.value, dict) and activity.value.get("querion") is True
        name, mail, outsider = await self._who(context, who)
        if (talk.tenant_id or self.settings["tenant_id"]) != self.settings["tenant_id"]:
            outsider = True
        if outsider:                       # another company, or a guest, can carry any mail address, also one of a member here
            mail = ""
        if private:
            self._remember([who, mail], talk.id, activity.service_url or "")
        else:
            self._rosters[talk.id.split(";")[0]] = context.api
            while len(self._rosters) > 500:
                self._rosters.popitem(last=False)
            self._remember([talk.id.split(";")[0]], talk.id.split(";")[0], activity.service_url or "")
        person = Person(self.name, who, name or activity.from_.name or "")
        question = Question(self.read(activity), person, thread=f"teams:{talk.id}", channel=self.name)
        where = Where(private, talk.id.split(";")[0], private or pressed or activity.is_recipient_mentioned(), activity.id or "",
                      activity.timestamp.timestamp() if activity.timestamp else 0.0, outsider, (mail,) if mail else ())
        reply = TeamsReply(self, context)
        try:
            if where.named and await self.gateway.people.find(self.name, [who, mail], outsider=outsider):
                question.files = await self._files(context)
        except ChannelError as exc:
            await reply.note(str(exc))
            return
        await self.gateway.handle(question, reply, where)

    async def _who(self, context: ActivityContext[Any], who: str) -> tuple[str, str, bool]:
        """Name, mail address, and whether the person is a guest."""
        now = asyncio.get_running_loop().time()
        known = self._people.get(who)
        if known and now - known[0] < 600:
            return known[1:]
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                member = await context.api.conversations.get_member_by_id(context.activity.conversation.id, context.activity.from_.id)
        except Exception as exc:
            log.info("The person could not be looked up: %s", self.gateway.safe(exc))
            return "", "", True
        mail = (getattr(member, "email", None) or getattr(member, "user_principal_name", None) or "").lower()
        principal = str(getattr(member, "user_principal_name", None) or "")
        guest = str(getattr(member, "user_role", None) or "").lower() == "guest" or "#ext#" in principal.lower()
        tenant = getattr(member, "tenant_id", None)
        found = (now, getattr(member, "name", None) or "", mail, guest or bool(tenant and tenant != self.settings["tenant_id"]))
        self._people[who] = found
        while len(self._people) > 2000:
            self._people.popitem(last=False)
        return found[1:]

    def read(self, activity: MessageActivity) -> str:
        """The question without Querion's own name in front."""
        text = activity.text or ""
        mention = activity.get_account_mention(activity.recipient.id) if activity.recipient else None
        if mention and mention.text:
            text = text.replace(mention.text, " ")
        text = re.sub(r"</?at[^>]*>", "", text)
        text = re.sub(r"(?i)<br\s*/?>|</p>", "\n", text)
        text = re.sub(r"</?[a-zA-Z][^>]*>", "", text)
        return re.sub(r"[ \t\xa0]{2,}", " ", html.unescape(text).replace("\xa0", " ")).strip()

    async def _files(self, context: ActivityContext[Any]) -> list[File]:
        out = []
        for file in (await context.files.list())[:5]:
            shown = fmt.clean_value(file.name)
            try:
                data = b""
                async for piece in file.stream():
                    data += piece
                    if len(data) > BIGGEST_FILE:
                        raise ChannelError(f"{shown} is larger than {BIGGEST_FILE // 1024 // 1024} MB.")
            except FileError as exc:
                log.info("A file from Teams could not be read: %s", type(exc).__name__)
                raise ChannelError(f"Teams didn't let me open {shown}. The app needs a certificate for that, not only a secret. "
                                   "The owner can add one under channels.teams.certificate.") from None
            except HTTPError:
                raise ChannelError(f"I couldn't fetch {shown}. Send it again.") from None
            out.append(self.gateway.keep_file(self.name, file.name, data, file.content_type or ""))
        return out

    # Where to write first

    def _read_book(self) -> dict[str, Any]:
        try:
            return json.loads(self._book.read_text())
        except (OSError, ValueError):
            return {}

    def _remember(self, names: list[str], conversation: str, service: str) -> None:
        """Teams lets a bot write only into a conversation it knows."""
        book = self._read_book()
        entry = {"conversation": conversation, "service": service}
        new = {n.lower(): entry for n in names if n and book.get(n.lower()) != entry}
        if new:
            self._book.parent.mkdir(parents=True, exist_ok=True)
            part = self._book.with_suffix(".part")
            part.write_text(json.dumps(book | new))
            part.replace(self._book)

    async def send(self, to: str, answer: Answer) -> None:
        if self.app is None:
            self.app = self._build()
            await self.app.initialize()
        app = self.app
        known = self._read_book().get(to.lower())
        if known is None and not to.startswith(("19:", "a:")):
            params = CreateConversationParams(members=[Account(id=to)], tenant_id=str(self.settings["tenant_id"]))
            made = await self.call(lambda: app.api.conversations.create(params))
            known = {"conversation": made.id, "service": made.service_url or ""}
            self._remember([to], known["conversation"], known["service"])
        talk = known["conversation"] if known else to
        service = (known or {}).get("service") or None
        reply = LiveReply(self.gateway)
        text = reply.words(answer)
        for file in answer.files:
            link = self.gateway.link(file)
            text += f"\n\n{fmt.linked(file.name, link)}" if link else ""
        parts = fmt.parts(text, LONGEST, fmt.teams) or ["Done."]
        card = await self.card(answer, reply)
        for part in parts:
            body = message(part, card if part is parts[-1] else None, answer)
            await self.call(lambda: app.send(talk, body, service_url=service))  # noqa: B023

    # Cards

    async def card(self, answer: Answer, reply: LiveReply) -> AdaptiveCard | None:
        """Charts, the table and the follow-ups below the text."""
        body: list[dict[str, Any]] = []
        for chart in answer.charts[:4]:
            shape = native(chart)
            if shape is None:
                data = await picture(chart, 1024, 576)
                if data and len(data) < 700_000:
                    url = "data:image/png;base64," + base64.b64encode(data).decode()
                    shape = {"type": "Image", "url": url, "altText": describe(chart)}
            if shape:
                body.append(shape)
        for table, note in reply.small_tables(answer, drawn=False, columns=6, rows=15):
            body += grid(table, note)
        source = fmt.read_from(answer.queries)
        if source:
            body.append({"type": "TextBlock", "text": plain(fmt.clean_value(source)), "isSubtle": True, "size": "Small", "wrap": True})
        actions = [ask(text) for text in [*answer.next[:4], *(["Show the SQL"] if answer.queries else [])]]
        if not body and not actions:
            return None
        return AdaptiveCard.model_validate({"type": "AdaptiveCard", "version": "1.5", "body": body, "actions": actions,
                                            "msteams": {"width": "full"}})


def rich(text: str) -> MessageActivityInput:
    return MessageActivityInput(text=fmt.teams(text)).with_text_format("extendedmarkdown")


def message(text: str, card: AdaptiveCard | None, answer: Answer) -> MessageActivityInput:
    """`text` has been through fmt.teams already."""
    out = MessageActivityInput(text=text).with_text_format("extendedmarkdown")
    if card:
        out = out.add_card(card)
    return out.add_ai_generated() if answer.queries else out


def ask(text: str) -> dict[str, Any]:
    """A button that asks in the person's own name, so the thread shows the question."""
    back = {"type": "messageBack", "displayText": text, "text": text, "value": {"querion": True}}
    return {"type": "Action.Submit", "title": fmt.label(text, 60), "data": {"msteams": back}}


def plain(text: str) -> str:
    """A card reads some Markdown and entities, so both are escaped."""
    return re.sub(r"([\\*_\[\]`]|<(?=[A-Za-z/!]))", r"\\\1", re.sub(r"&(?=#?\w+;)", "&amp;", text))


def grid(table: Table, note: str) -> list[dict[str, Any]]:
    """A table as Teams' own table."""
    side = ["Right" if kind == "number" else "Left" for kind in table.kinds]

    def row(cells: list[str], weight: str = "Default") -> dict[str, Any]:
        texts = [{"type": "TextBlock", "text": plain(cell), "wrap": True, "weight": weight, "horizontalAlignment": s}
                 for cell, s in zip(cells, side)]
        return {"type": "TableRow", "cells": [{"type": "TableCell", "items": [t]} for t in texts]}

    rows = [row([fmt.heading(c) for c in table.columns], "Bolder"), *(row([fmt.cut(fmt.show(v), 80) for v in r]) for r in table.rows)]
    out: list[dict[str, Any]] = [{"type": "Table", "firstRowAsHeaders": True, "showGridLines": False,
                                  "columns": [{"width": 1} for _ in table.columns], "rows": rows}]
    if table.title:
        out.insert(0, {"type": "TextBlock", "text": plain(fmt.cut(table.title, 200)), "weight": "Bolder", "wrap": True})
    return [*out, {"type": "TextBlock", "text": note, "isSubtle": True, "size": "Small", "wrap": True}] if note else out


def native(chart: Chart) -> dict[str, Any] | None:
    """Teams' own chart where it has the kind. The others go as a picture."""
    names = [fmt.cut(fmt.show(x), 40) for x in chart.x]
    if chart.kind not in _NATIVE or not chart.series or not names or len(names) > 60:
        return None
    title = " ".join(p for p in (chart.title, f"({chart.unit})" if chart.unit else "") if p)
    base = {"title": fmt.cut(title, 200), "fallback": {"type": "TextBlock", "text": plain(describe(chart)), "wrap": True}}
    axes = {k: v for k, v in (("xAxisTitle", chart.x_title), ("yAxisTitle", chart.y_title)) if v}

    def points(values: list[Any]) -> list[dict[str, Any]]:
        return [{"x": n, "y": float(v)} for n, v in zip(names, values) if isinstance(v, (int, float)) and v == v]

    first = chart.series[0]
    if chart.kind == "pie":
        slices = [{"legend": n, "value": float(v)} for n, v in zip(names, first.values) if isinstance(v, (int, float)) and v > 0]
        return base | {"type": "Chart.Pie", "data": slices} if slices else None
    if chart.kind in ("line", "area"):
        return base | axes | {"type": "Chart.Line", "data": [{"legend": s.name, "values": points(s.values)} for s in chart.series[:8]]}
    if chart.kind == "bar" and len(chart.series) == 1:
        return base | axes | {"type": "Chart.HorizontalBar", "data": points(first.values)}
    if len(chart.series) == 1:
        return base | axes | {"type": "Chart.VerticalBar", "data": points(first.values), "showBarValues": len(names) <= 12}
    return base | axes | {"type": "Chart.VerticalBar.Grouped", "stacked": chart.kind == "stacked",
                          "data": [{"legend": s.name, "values": points(s.values)} for s in chart.series[:8]]}
