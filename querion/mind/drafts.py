"""What a person asks to be saved for everyone, or sent somewhere else, waits here until they have seen it and said yes.

The analyst reads text that other people wrote, so it can be talked into things. It may write a draft,
and nothing more. A draft counts once the person who asked for it answers "Yes, save it", and only when
the exact words that would be saved stood in the last answer they got. Both are checked here, against
what is stored, and not by the model.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from typing import Any

from querion.mind.meaning import MeaningError
from querion.mind.periods import MONTHS, WEEKDAYS
from querion.mind.store import MOST_FACT, redact
from querion.mind.timing import APPS, TimingError
from querion.types import Answer, Person, Question

SAVE, START = "Yes, save it", "Yes, start it"
_ASK = {SAVE: "Shall I save this for everyone?", START: "Shall I start this?"}
_LAST = 86400.0                 # seconds a draft waits
_MOST = 3                       # drafts from one message


class DraftError(ValueError):
    """It can't become a draft. The message says why, for the analyst."""


# What a person says ---------------------------------------------------------------------------------

_YES = re.compile(r"(?:(?:yes|yep|yeah|ok|okay|sure|haan|han|ji|please|हाँ|हां|जी)\s+)*"
                  r"(?:save|start|keep|confirm)(?:\s+(?:it|this|that|them|both))?(?:\s+(?:for everyone|now|please|kar do|karo|kardo))*")
_BARE = re.compile(r"(?:yes|yep|yeah|ok|okay|sure|haan|han|ji|ji haan|haan ji|yes please|हाँ|हां|जी)")
_KEEP = re.compile(
    r"\b(?:remember|always|never|from now on|from today|by default|in future|note that|keep in mind|yaad|hamesha|kabhi)\b", re.IGNORECASE)
_POLITE = re.compile(
    r"^(?:(?:can|could|will|would) you|please)\s+(?:please\s+)?(?=(?:remember|note|keep in mind|always|never|save)\b)", re.IGNORECASE)
_ASKING = re.compile(
    r"^(?:(?:and|but|so|ok|okay|hi|hello|hey|please|querion)[\s,]+)*(?:what|who|whom|whose|which|when|where|why|how|is|are|was|were|do|does|did|can|could|"
    r"will|would|should|has|have|show|list|compare|give|tell|plot|draw|make|find|get|read|check|look|summari[sz]e|explain|kya|kitn[aei]|kaun|kab|kahan|"
    r"kaise|kyon|kyun|batao|dikhao)\b", re.IGNORECASE)
_NOT = re.compile(r"\b(?:not|no|never|without|except|nahi|nahin|mat|bina|\w+n['\u2019]t)\b", re.IGNORECASE)
_GLUE = frozenset("""
    a an the this that these those of for in on at to with and or as is are be am was were been has have had do does did will would i im me
    my we our us you your they them their he him his she her it its person user people who which wants want prefers prefer likes like should
    must when from by about called means mean says said asked asks querion s re ve ll
""".split())


def statements(text: str) -> str:
    """The sentences in which a person states something. A question or a request for figures teaches nothing."""
    kept = []
    for part in re.split(r"(?<=[.!?\u0964])\s+|\n+", text):
        said = part.strip()
        polite = _POLITE.match(said)
        if polite:
            said = said[polite.end():].rstrip("?").strip()
        if said and not said.endswith("?") and (_KEEP.search(said) or not _ASKING.match(said)) and not confirms(said):
            kept.append(said)
    return "\n".join(kept)


def foreign(text: str, wrote: str) -> list[str]:
    """The words, names and numbers in `text` that the person didn't write."""
    theirs = {_stem(w) for w in _words(wrote)}
    strange = [w for w in _words(text) if w not in _GLUE and _stem(w) not in theirs]
    if not strange and _NOT.search(wrote) and not _NOT.search(text):
        strange = ["not"]                               # "don't count returns" must not become "count returns"
    return list(dict.fromkeys(strange))


def _words(text: str) -> list[str]:
    text = re.sub(r"(?<=\d)[,_](?=\d)", "", unicodedata.normalize("NFKC", text).lower())
    return re.findall(r"\d+(?:\.\d+)?|(?:[^\W\d_]|[\u0900-\u0963\u0970-\u097F])+", text)


def _stem(word: str) -> str:
    for end in ("ing", "ies", "es", "ed", "s", "y", "e"):
        if word.endswith(end) and len(word) - len(end) >= 3:
            return word[:-len(end)]
    return word


def names_place(place: str, wrote: str) -> bool:
    """Whether the person wrote this place as somewhere to send to: "#sales", or "send it to Priya", and not only the word sales."""
    name = place.partition(":")[2] if place.partition(":")[0] in APPS else place
    name = name.strip()
    bare, text = re.escape(name.lstrip("#@").lower()), wrote.lower()
    if not bare:
        return False
    edge = r"(?![\w-])"
    if re.search(rf"(?<![\w#@-])[#@]{bare}{edge}", text) or re.search(rf"(?<![\w-]){bare}{edge}[\"'\u201d\u2019]?\s+(?:channel|group)\b", text):
        return True
    if re.search(rf"\b(?:channel|group)\s+(?:(?:called|named)\s+)?[\"'\u201c\u2018]?{bare}{edge}", text):
        return True
    return not name.startswith("#") and bool(
        re.search(rf"\b(?:send|post|share|forward|mail|message|give|report)\b[^.?!\n]*\bto\s+{bare}{edge}", text)
        or re.search(rf"\b(?:tell|alert|notify|inform|ping|message|remind)\s+{bare}{edge}", text))


def confirms(text: str) -> str:
    """"save" for a clear yes to a draft, "yes" for a bare one, and "" for anything else."""
    said = re.sub(r"\s+", " ", re.sub(r"[.,!;:'\"\u2019*_]+", " ", text.lower())).strip()
    return "save" if _YES.fullmatch(said) else "yes" if _BARE.fullmatch(said) else ""


def private(question: Question) -> bool:
    """Whether only this person reads the conversation. What isn't known to be private counts as shared."""
    app, _, rest = question.thread.partition(":")
    if by_itself(question):
        return False                                    # a report may go to a channel
    if app not in APPS:
        return True                                     # the web page, the terminal and a call belong to one person
    return rest.startswith("D") if app == "slack" else rest.split(":")[0] == question.person.id


def by_itself(question: Question) -> bool:
    """A report that runs on its own. Its question was stored, so nobody is saying anything there."""
    return question.thread.startswith("schedule:")


# The drafts -----------------------------------------------------------------------------------------

def plain(text: str) -> str:
    """One line of text in which nothing is hidden, as the store would keep it. Raises DraftError for links, markup and invisible signs."""
    if re.search(r"https?:|www\.|\]\s*\(|[<>`*]", text) or _invisible(text):
        raise DraftError("Leave links, code and markup out of it.")
    text = redact(re.sub(r"\s+", " ", text).strip())
    if not text or len(text) > MOST_FACT:
        raise DraftError(f"Say it in one to {MOST_FACT:,} characters.")
    return text


def _invisible(text: str) -> bool:
    return any(unicodedata.category(c) in ("Cf", "Co", "Cn") and c not in "\u200c\u200d" for c in text)


def fitting(item: dict[str, Any]) -> dict[str, Any]:
    """The fields of a metric or a term, each of them fit to be shown as it is."""
    out: dict[str, Any] = {}
    for key, value in item.items():
        if key == "sql":
            if "```" in str(value) or _invisible(str(value)):
                raise DraftError("The query has signs in it that can't be shown.")
            out[key] = str(value).strip()
        else:
            out[key] = [plain(str(v)) for v in value] if isinstance(value, list) else plain(str(value))
    return out


async def hold(app: Any, question: Question, draft: dict[str, Any]) -> str:
    """Keep a draft, and give back what the analyst is told to do with it."""
    name = _name(question)
    kept = await app.store.get(name) or {}
    drafts = kept.get("drafts", []) if kept.get("question") == question.id else []
    lines = _lines(app, draft)
    if draft not in drafts:
        drafts = [*drafts, draft][-_MOST:]
    await app.store.put(name, {"question": question.id, "at": app.store.clock(), "drafts": drafts})
    return (f'Not done yet: the person has to agree first. End your answer with exactly these lines, unchanged, and put "{_button(lines)}" first in '
            f"next. Until then it only counts for this person in this conversation.\n\n{lines}")


async def settle(app: Any, question: Question) -> Answer | None:
    """When this message is the person's yes to drafts they have seen, do it. None for every other message."""
    said = confirms(question.text)
    if not said or by_itself(question):
        return None
    kept = await app.store.get(_name(question)) or {}
    drafts = kept.get("drafts") or []
    if not drafts or app.store.clock() - kept.get("at", 0.0) > _LAST:
        return None
    last = await app.store.turns(_thread(question), 1, role=question.person.role)
    seen = last[-1].answer if last and last[-1].person == _key(question.person) else ""
    if said == "yes" and not seen.rstrip().endswith(tuple(_ASK.values())):
        return None                                     # a yes to something else
    done, waiting, faults = [], [], []
    for draft in drafts:
        try:
            _may(app, question.person, draft)
            if _shown(_lines(app, draft), seen, question.spoken):
                done.append(await _apply(app, question, draft))
            else:
                waiting.append(draft)
        except (DraftError, MeaningError, TimingError) as exc:
            faults.append(str(exc))
    await app.store.put(_name(question), {**kept, "drafts": waiting})
    if waiting and not done and not faults:
        if question.spoken:
            return Answer("I can't read that out word for word. Confirm it in a chat with me instead.", "refused")
        lines = "\n\n".join(_lines(app, d) for d in waiting)        # it was told in other words, so here is what it says
        return Answer(f"These are the exact words:\n\n{lines}", headline="These are the exact words", next=[_button(lines)])
    text = "\n\n".join([*done, *faults])
    return Answer(text, "done" if done else "refused", text.replace("**", "").partition("\n")[0])


async def finish(app: Any, question: Question, found: Answer) -> None:
    """The exact words and the button of the drafts made in this answer, also when the analyst told them in its own words."""
    kept = await app.store.get(_name(question)) or {}
    if kept.get("question") != question.id or found.status not in ("done", "unsure"):
        return
    buttons = []
    for draft in kept.get("drafts") or []:
        try:
            lines = _lines(app, draft)
        except DraftError:
            continue
        if not _shown(lines, found.text, question.spoken) and not (question.spoken and "```" in lines):
            found.text = f"{found.text.rstrip()}\n\n{lines}"
        buttons.append(_button(lines))
    if buttons:
        found.next = list(dict.fromkeys([*buttons, *found.next]))[:4]


def _button(lines: str) -> str:
    return START if lines.endswith(_ASK[START]) else SAVE


def _shown(lines: str, seen: str, spoken: bool) -> bool:
    """Whether the draft stood in the answer, word for word. On a call signs can't be heard, and a query can't be read out."""
    if spoken:
        return "```" not in lines and " ".join(_words(lines)) in " ".join(_words(seen))
    return re.sub(r"\s+", " ", lines) in re.sub(r"\s+", " ", seen)


def _lines(app: Any, draft: dict[str, Any]) -> str:
    """The draft as it is stored, for a person to read. Everything that would be saved is in it."""
    kind = draft["kind"]
    if kind == "schedule":
        return f"Draft: {draft['told']}. {_ASK[START]}"
    if kind == "fact":
        return f'Draft: "{draft["text"]}". {_ASK[SAVE]}'
    found = next((p for p in app.meaning.proposed if p.id == draft["proposal"]), None)
    if found is None:
        raise DraftError("That draft is no longer waiting.")
    item = dict(found.item)
    if found.kind == "term":
        return f'Draft: **{item["word"]}** means "{item["means"]}". {_ASK[SAVE]}'
    name, sql, about = item.pop("name", ""), str(item.pop("sql", "")).strip(), str(item.pop("about", "")).rstrip(".")
    said = {"source": "from", "unit": "in", "time_column": "by", "times": "with times in", "synonyms": "also called", "dimensions": "split by",
            "good": "better when it goes"}
    fields = ", ".join(f"{said.get(k, k)} {', '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in item.items() if v)
    old = app.meaning.metric(str(name))
    first = f"Draft: **{name}**{', ' if fields else ''}{fields}.{f' {about}.' if about else ''}"
    if old and old.confirmed and old.sql.strip() != sql:
        first += " It replaces the query that is in use now."
    return "\n\n".join([first, f"```sql\n{sql}\n```", _ASK[SAVE]])


def _may(app: Any, person: Person, draft: dict[str, Any]) -> None:
    role = app.config.roles.get(person.role)
    if draft["kind"] != "schedule" and not (role and role.manage):      # the scheduler has its own rule for who may send what where
        raise DraftError("Only an owner can save something for everyone.")


async def _apply(app: Any, question: Question, draft: dict[str, Any]) -> str:
    person, kind = question.person, draft["kind"]
    if kind == "schedule":
        asked = Question(draft["wrote"], person, question.thread, question.channel)
        item = await app.scheduler.add(asked, when=draft["when"], ask=draft["ask"], to=draft["to"])
        await app.store.log("scheduled", person=person, text=str(item))
        return started(item)
    if kind == "fact":
        await app.store.remember(draft["text"], by=person)
        await app.store.log("remembered", person=person, text=draft["text"])
        return f'Saved for everyone: "{draft["text"]}".'
    item = app.meaning.accept(draft["proposal"], by=person.name or person.id)
    app.meaning.save()
    if hasattr(item, "word"):
        await app.store.log("taught", person=person, text=f"{item.word}: {item.means}")
        return f'Saved. **{item.word}** now means "{item.means}" in every answer.'
    await app.store.log("taught", person=person, text=f"{item.name}: {item.sql}")
    return f"Saved. Every answer now counts **{item.name}** this way."


def started(item: Any) -> str:
    """"Started. The first one comes on Monday, 28 December at 9:00."""
    at: dt.datetime | None = getattr(item, "next", None)
    first = ""
    if at and not item.alert:
        first = f" The first one comes on {WEEKDAYS[at.weekday()]}, {at.day} {MONTHS[at.month - 1]} at {at.hour}:{at.minute:02d}."
    return f"Started: {item}.{first}{' ' + item.note if item.note else ''}"


def _thread(question: Question) -> str:
    return question.thread or _key(question.person)


def _key(person: Person) -> str:
    return f"{person.channel}:{person.id}"


def _name(question: Question) -> str:
    return f"draft:{_thread(question)}\n{_key(question.person)}"
