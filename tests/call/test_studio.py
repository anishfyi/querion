"""The live picture of a call."""

from __future__ import annotations

import time

import numpy as np
import pytest

from querion.call.studio import SIZES, STATES, Studio
from querion.types import Chart, Series
from tests.outputs.charts import all_charts, hard_charts
from tests.pace import SLOWER

WEEKS = Chart("column", "Sales by week", ["1 Dec", "8 Dec", "15 Dec"], [Series("Sales", [12, 15, 9])], unit="₹")


def play(studio: Studio, start: float, seconds: float) -> bytes:
    frame = b""
    for i in range(1, round(seconds * 15) + 1):
        frame = studio.frame(start + i / 15)
    return frame


def seen(studio: Studio, frame: bytes) -> np.ndarray:
    return np.frombuffer(frame, np.uint8).reshape(studio.height, studio.width, 4)


@pytest.mark.parametrize("shape", SIZES)
def test_every_state_fills_the_whole_picture(shape):
    studio = Studio(*SIZES[shape])
    now = 100.0
    for state in STATES:
        studio.state(state, "Reading sales")
        frame = play(studio, now, 0.6)
        now += 0.6
        assert len(frame) == studio.width * studio.height * 4
        assert (seen(studio, frame)[..., 3] == 255).all()       # video has no see-through places


@pytest.mark.parametrize("name", [*all_charts(), *hard_charts()])
def test_every_chart_can_be_shown(name):
    chart = {**all_charts(), **hard_charts()}[name]
    for shape in ("wide", "upright"):
        studio = Studio(*SIZES[shape], numbers="indian")
        studio.state("speaking")
        studio.show(chart)
        half, whole = play(studio, 0, 0.8), play(studio, 0.8, 1.2)
        assert len(half) == len(whole) == studio.width * studio.height * 4


def test_a_chart_grows_and_then_stands_still():
    studio = Studio()
    studio.state("speaking")
    studio.caption("You sold 9 lakh last week.")
    studio.show(WEEKS)
    frames = [studio.frame(i / 15) for i in range(45)]
    assert len({id(f) for f in frames[10:18]}) > 4              # it moves
    assert studio.frame(4.0) is studio.frame(4.1)               # and then costs nothing


def test_a_new_word_or_a_pointed_bar_changes_the_picture():
    studio = Studio()
    studio.state("speaking")
    studio.show(WEEKS)
    before = play(studio, 0, 3)
    studio.caption("The best week was the second.")
    words = play(studio, 3, 1)
    assert words != before
    studio.light("8 Dec")
    assert play(studio, 4, 1) != words
    still = studio.frame(6.0)
    studio.light("22 Dec")                                      # not in the chart
    assert studio.frame(6.1) is still


def test_the_code_said_at_the_door_is_never_drawn():
    said, silent = Studio(), Studio()
    for studio in (said, silent):
        studio.state("door", "Please say your code")
    said.heard("four eight one five")
    assert play(said, 0, 1) == play(silent, 0, 1)
    for studio in (said, silent):
        studio.state("listening")
    assert play(said, 1, 1) == play(silent, 1, 1)               # and not afterwards either


def test_the_last_chart_is_not_shown_at_the_door_or_at_the_end():
    for state in ("door", "goodbye"):
        with_chart, without = Studio(), Studio()
        with_chart.state("speaking")
        with_chart.show(WEEKS)
        play(with_chart, 0, 2)
        for studio in (with_chart, without):
            studio.state(state, "Goodbye")
        a, b = play(with_chart, 2, 3), play(without, 2, 3)
        top = slice(0, with_chart._foot)
        gold = [(seen(with_chart, f)[top][..., 0] > 60).mean() for f in (a, b)]
        assert gold[0] == pytest.approx(gold[1], abs=0.01)


def test_time_left_shows_only_in_the_last_minute():
    studio = Studio()
    studio.state("speaking")
    studio.show(WEEKS)
    before = play(studio, 0, 3)
    studio.left(120)
    assert studio.frame(3.1) == before
    studio.left(59.2)
    assert studio.frame(3.2) != before
    assert studio._clock_words() == "1:00 left"


def test_words_stay_on_their_line_while_more_are_said():
    studio = Studio(*SIZES["upright"])
    studio.state("speaking")
    text = "Last week you sold 598 orders in Pune, Delhi and Jaipur, which is seven percent less than the week before."
    rows: tuple[str, ...] = ()
    for word in text.split():
        studio.caption(word + " ")
        assert studio._rows[: max(0, len(rows) - 1)] == rows[:-1]
        rows = studio._rows
    assert " ".join(rows) == text


@pytest.mark.parametrize("words", ["", "   ", "ठीक है, बताओ", "a\x00b\x1f", "<tspan>&amp;</text>", "x" * 5000, "売上高 📈", "a\ud800b"])
def test_odd_words_do_no_harm(words):
    studio = Studio(320, 320)
    studio.state("thinking", words)
    play(studio, 0, 0.3)
    studio.caption(words)
    play(studio, 0.3, 0.3)
    studio.state("listening")
    studio.heard(words)
    assert len(play(studio, 0.6, 0.4)) == 320 * 320 * 4


def test_odd_loudness_and_a_clock_that_jumps():
    studio = Studio(320, 320)
    for i, (voice, ear) in enumerate([(float("nan"), 2), (-1, float("inf")), (0.5, 0.5)]):
        studio.level(voice, ear)
        assert len(studio.frame([5.0, 1.0, 9000.0][i])) == 320 * 320 * 4


def test_what_is_wrong_is_said():
    with pytest.raises(ValueError, match="no state called asleep"):
        Studio().state("asleep")
    with pytest.raises(ValueError, match="at least 160"):
        Studio(10, 10)


def test_an_empty_chart_leaves_what_is_there():
    studio = Studio()
    studio.show(WEEKS)
    studio.show(Chart("column", "Nothing", [], []))
    assert studio._chart is WEEKS


def test_it_keeps_up_with_fifteen_frames_a_second():
    studio = Studio()
    studio.state("speaking")
    studio.show(WEEKS)
    studio.level(0.8, 0)
    spent = []
    for i in range(30):
        start = time.perf_counter()
        studio.frame(i / 15)
        spent.append(time.perf_counter() - start)
    assert sorted(spent)[15] < SLOWER / 15
