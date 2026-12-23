"""Figures as a voice should say them, and the sentences that Querion says by itself."""

from __future__ import annotations

import asyncio
import re

import pytest

from querion.call.ear import in_hindi, sentences, spoken, unmarked
from querion.call.phrases import ENGLISH, HINDI, doing, say


@pytest.mark.parametrize(("written", "said"), [
    ("Sales were ₹12.4 lakh last week, up 14%.", "Sales were 12.4 lakh rupees last week, up 14 percent."),
    ("Revenue was **₹1,205,730**, about ₹1,50,716 a week.", None),
    ("बिक्री ₹12.4 लाख रही, 14% ज़्यादा।", "बिक्री 12.4 लाख रुपये रही, 14 प्रतिशत ज़्यादा।"),
    ("$1.2M in Q3", None), ("10-12% growth", None), ("up +3.5%, down -2%", None), ("₹0.75", None), ("from 2026-12-24", None),
])
def test_figures_for_the_ear(written: str, said: str | None) -> None:
    found = spoken(written)
    if said:
        assert found == said
    assert not re.search(r"[₹$%*|#`]", found), found


def test_large_numbers_stay_exact_in_the_words_of_their_country() -> None:
    assert spoken("Revenue was ₹12,43,567.") == "Revenue was 12 lakh 43 thousand 567 rupees."
    assert spoken("Revenue was $1,245,300.") == "Revenue was 1 million 245 thousand 300 dollars."


def test_names_of_tables_are_words() -> None:
    assert "_" not in spoken("Reading shop.order_items for last week")


def test_marks_for_the_eye_are_left_out() -> None:
    said = unmarked("**Up 4%**\n\n- first\n- second\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n[the page](https://example.com)")
    assert "**" not in said and "|" not in said and "https" not in said


async def test_sentences_come_as_soon_as_they_are_whole() -> None:
    came: list[str] = []
    more = asyncio.Event()

    async def written():
        yield "Revenue was 12.4 lakh. It "
        await more.wait()
        yield "rose by 3.5% on 1 Oct."

    async def read() -> None:
        async for sentence in sentences(written()):
            came.append(sentence.strip())

    reading = asyncio.create_task(read())
    await asyncio.sleep(0.05)
    assert came == ["Revenue was 12.4 lakh."], "the first sentence must not wait for the second"
    more.set()
    await reading
    assert came == ["Revenue was 12.4 lakh.", "It rose by 3.5% on 1 Oct."]


def test_hindi_with_english_in_it_is_hindi() -> None:
    assert in_hindi("पिछले हफ़्ते revenue कितना था?") and not in_hindi("How was revenue?")


def test_every_phrase_is_there_in_both_languages_and_plain() -> None:
    assert set(ENGLISH) == set(HINDI)
    for words in (*ENGLISH.values(), *HINDI.values()):
        assert not re.search("[!\u2013\u2014]", words)
    for name in ("ask code", "wrong", "wrong last", "shut", "stranger"):
        assert "{" not in ENGLISH[name] and "Querion" not in ENGLISH[name] + HINDI[name], "a stranger learns nothing at the door"


def test_hindi_phrases_have_no_gender() -> None:
    """The voice can be a woman's or a man's."""
    said = " ".join((*HINDI.values(), doing("Reading orders", True), doing("Making the chart", True), doing("Checking the figures", True)))
    assert not re.search(r"(?<!\S)(सकता|सकती|रहा|रही) (हूँ|हूं)|नहीं (सकता|सकती)", said)


def test_a_name_that_is_missing_leaves_no_gap() -> None:
    assert say("hello") == "Hello. What would you like to know?" and say("in", "hi", name="आशा").startswith("धन्यवाद आशा।")


def test_what_it_is_doing() -> None:
    assert doing("Reading orders by week", False) == "Reading orders by week."
    assert doing("Reading orders", True) == "orders देखा जा रहा है।" and doing("Something new", True) == "" and doing("", False) == ""
