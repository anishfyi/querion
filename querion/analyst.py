"""Answers one question: opens the talk, streams the words, and checks the figures before it is done."""

from __future__ import annotations

import re
import time

from querion.brain.base import Bounds, Spent, Talk
from querion.desk import Desk
from querion.guard.numbers import Trace
from querion.types import Answer, Event

_SENTENCE = re.compile(r"(?<=[.?\u0964])\s+(?=[^\s\d])|\n+")


class Speaker:
    """Passes the words on as they come. On a call it holds back any sentence with a figure
    that wasn't read, since spoken words can't be taken back."""

    def __init__(self, desk: Desk, *, spoken: bool) -> None:
        self.desk, self.spoken = desk, spoken
        self.said = ""
        self.first = 0.0
        self.held = False
        self._began = time.perf_counter()
        self._waiting = ""

    async def hear(self, text: str) -> None:
        if not self.spoken:
            await self._pass(text)
            return
        self._waiting += text
        while not self.held and (found := _SENTENCE.search(self._waiting)):
            sentence, self._waiting = self._waiting[:found.end()], self._waiting[found.end():]
            await self._speak(sentence)

    async def note(self, text: str) -> None:
        """What it says on the way to the answer: shown as what it is doing now."""
        await self.desk.tell(Event("status", text[:200]))

    async def finish(self) -> None:
        if self.spoken and not self.held and self._waiting.strip():
            await self._speak(self._waiting)
        self._waiting = ""

    async def _speak(self, sentence: str) -> None:
        if self.desk.known.trace(sentence).ok:
            await self._pass(sentence)
        else:
            self.held = True

    async def _pass(self, text: str) -> None:
        if not text:
            return
        if not self.first and text.strip():
            self.first = time.perf_counter() - self._began
        self.said += text
        await self.desk.tell(Event("text", text))


def headline(text: str) -> str:
    plain = re.sub(r"[*_`#]|\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", text).strip()
    return re.split(r"(?<=[.?!\u0964])\s|\n", plain, maxsplit=1)[0][:300]


async def answer(talk: Talk, desk: Desk, message: str, *, spoken: bool, bounds: Bounds, spent: Spent) -> Answer:
    speaker = Speaker(desk, spoken=spoken)
    turn = await talk.say(message, speaker.hear, bounds, None if spoken else speaker.note)
    await speaker.finish()
    spent.add(turn.spent)
    text, asks = turn.text, turn.asks
    trace = desk.known.trace(text)
    notes: list[str] = []
    if trace.missing and turn.end == "done":
        text, asks, trace = await _again(talk, desk, trace, speaker, asks, bounds, spent)
        notes.append("One figure was checked again before this answer was given.")
    status = "done"
    if trace.missing:
        status = "unsure"
        notes.append(f"These figures couldn't be traced to a result: {', '.join(trace.missing)}.")
    if turn.end != "done":
        status = "unsure"
        notes.append({
            "steps": "The limit of rounds for one question was reached.", "dollars": "The cost limit for one question was reached.",
        }.get(turn.end, "The answer was cut off."))
    if not text:
        text, status = "I couldn't find an answer to that. Try asking for one figure and a period.", "unsure"
    return Answer(text, status, headline(text), list(desk.shown), list(desk.charts), list(desk.files), list(desk.queries), asks, notes,
                  first_words=speaker.first, dollars=spent.dollars, rounds=spent.steps)


async def _again(
    talk: Talk, desk: Desk, trace: Trace, speaker: Speaker, asks: list[str], bounds: Bounds, spent: Spent,
) -> tuple[str, list[str], Trace]:
    """Send the answer back once, with the figures that came from nowhere."""
    loose = ", ".join(trace.missing)
    if speaker.spoken:
        said = speaker.said.strip()
        so_far = f'The caller has heard: "{said}". Go on from there.' if said else "The caller has heard nothing yet."
        note = f"Check: {loose} isn't in any result. Read it, work it out with combine, or leave it out. {so_far} Don't mention this check."
        second = Speaker(desk, spoken=True)
        turn = await talk.say(note, second.hear, bounds)
        await second.finish()
        spent.add(turn.spent)
        speaker.first = speaker.first or second.first
        text = " ".join(p for p in (said, second.said.strip()) if p)
        return text, [], desk.known.trace(text)

    async def quiet(_: str) -> None:
        return None

    await desk.tell(Event("status", "Checking the figures"))
    turn = await talk.say(
        f"Check: these figures aren't in any result: {loose}. Read them, work them out with combine, or leave them out. "
        "Then give the whole answer again in its final form, without mentioning this check.", quiet, bounds)
    spent.add(turn.spent)
    await desk.tell(Event("correction", turn.text))
    return turn.text, turn.asks or asks, desk.known.trace(turn.text)
