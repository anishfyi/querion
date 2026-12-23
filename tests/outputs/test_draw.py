import io
import re
import statistics
import time
import xml.etree.ElementTree as ET

import pytest
from PIL import Image

from querion.outputs import draw, lettering, look, shape
from querion.types import Chart, Series
from tests.outputs.charts import WEEKS, all_charts, hard_charts
from tests.pace import SLOWER

NS = "{http://www.w3.org/2000/svg}"
SIZES = [(1280, 720), (720, 1280), (800, 450), (400, 250), (360, 300)]
EVERY = {**all_charts(), **hard_charts()}


def boxes(picture: str) -> list[tuple[float, float, float, float, str]]:
    """Where each piece of text sits, by our own measure of its letters."""
    out = []
    for item in ET.fromstring(picture).iter(NS + "text"):
        size, weight = float(item.get("font-size")), int(item.get("font-weight"))
        parts = [(float(item.get("x")), item.get("font-family"), item.text)] if item.text else []
        parts += [(float(t.get("x")), t.get("font-family"), t.text) for t in item.iter(NS + "tspan")]
        for x, family, words in parts:
            wide = size * lettering.run_width(words, family, weight)
            x -= {"middle": wide / 2, "end": wide}.get(item.get("text-anchor", ""), 0)
            y = float(item.get("y"))
            out.append((x, y - size * 0.7, x + wide, y + size * 0.02, words))
    return out


@pytest.mark.parametrize("name", EVERY)
@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_words_stay_inside_and_apart(name, size):
    found = boxes(draw.svg(EVERY[name], *size))
    for x1, y1, x2, y2, words in found:
        assert x1 >= -1 and y1 >= -1 and x2 <= size[0] + 1 and y2 <= size[1] + 1, f"{words!r} leaves the picture"
    for i, a in enumerate(found):
        for b in found[i + 1 :]:
            over = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
            assert over[0] <= 1.5 or over[1] <= 1.5, f"{a[4]!r} and {b[4]!r} touch"


@pytest.mark.parametrize("name", EVERY)
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_every_chart_draws_at_every_moment(name, theme):
    for progress in (0, 0.01, 0.3, 0.77, 1, 1.5):
        picture = draw.svg(EVERY[name], 640, 360, theme=theme, progress=progress)
        ET.fromstring(picture)
        assert "nan" not in picture.lower().replace("finance", "")
    data = draw.png(picture)
    with Image.open(io.BytesIO(data)) as image:
        assert image.size == (640, 360)
        assert len(image.convert("RGB").getcolors(1 << 20)) > 8


def test_the_last_frame_is_the_chart():
    chart = EVERY["column"]
    assert draw.svg(chart, 800, 450, progress=1) == draw.svg(chart, 800, 450)
    assert draw.svg(chart, 800, 450, progress=0.5) != draw.svg(chart, 800, 450)


def test_numbers_count_up():
    seen = []
    for progress in (0.1, 0.3, 0.6, 1):
        words = [b[4] for b in boxes(draw.svg(EVERY["number"], 800, 450, progress=progress))]
        seen.append(int(re.sub(r"\D", "", max(words, key=lambda w: len(re.sub(r"\D", "", w)) if "," in w else 0))))
    assert seen == sorted(seen) and seen[-1] == 1205730 and seen[0] < 600000


def test_bars_have_the_right_length():
    drawing = draw.plan(Chart("column", "", ["a", "b"], [Series("s", [50, 100])]), 400, 300)
    tops = [float(re.search(r"M[\d.]+ ([\d.]+)V", mark(1.0)).group(1)) for mark in drawing.marks if "Q" in mark(1.0)]
    heads = [float(re.search(r"Q[\d.]+ ([\d.]+)", mark(1.0)).group(1)) for mark in drawing.marks if "Q" in mark(1.0)]
    assert (tops[0] - heads[0]) / (tops[1] - heads[1]) == pytest.approx(0.5, abs=0.01)


def test_the_rest_of_the_series_become_other():
    series = [Series(f"s{i}", [10.0 - i, None if i == 9 else 1.0]) for i in range(10)]
    kept, left = shape.fold(series, 7)
    assert [s.name for s in kept] == [f"s{i}" for i in range(7)]
    assert shape.total(left).values == [6.0, 2.0]
    whole = Chart("stacked", "", ["a", "b"], series)
    words = [b[4] for b in boxes(draw.svg(whole, 900, 500))]
    assert "Other" in words and "s9" not in words


def test_shares_are_never_added_up():
    """A rate of rates would be a wrong number, so the rest is left out and the picture says so."""
    words = [b[4] for b in boxes(draw.svg(EVERY["rates"], 800, 450))]
    assert not any(w.startswith("Other") for w in words)
    assert any("largest of 50 are shown" in w for w in words)


def test_waterfall_adds_a_total_only_when_there_is_none():
    given = shape.steps(EVERY["waterfall"])
    assert [s[3] for s in given] == ["total", "up", "down", "up", "down", "total"] and given[-1][0] == "Q4"
    added = shape.steps(EVERY["wide steps"])
    assert added[-1] == ("Total", 0.0, 610000.0, "total", 610000.0)


def test_highlight_finds_a_date_that_became_text():
    chart = Chart.from_dict(Chart("column", "t", WEEKS, [Series("Orders", [5, 6, 2, 7, 8, 9, 9, 9])], highlight=[WEEKS[2]]).as_dict())
    picture = draw.svg(chart, 800, 450)
    assert look.LIGHT.rest in picture and picture.count(f'fill="{look.LIGHT.one}"') == 1


def test_our_fonts_hold_what_people_write():
    assert lettering.ours("₹ € £ ¥ $ 12,34,567 \u2212 é ß Ж Ω इस महीने की बिक्री ₹12 लाख")
    assert not lettering.ours("売上")
    blank = draw.png(draw.svg(Chart("number", "", [""], [Series("", [1.0])], unit="₹"), 300, 200))
    other = draw.png(draw.svg(Chart("number", "", [""], [Series("", [1.0])], unit="€"), 300, 200))
    assert blank != other


def test_a_picture_is_the_same_with_and_without_the_fonts_of_the_machine():
    import resvg_py

    picture = draw.svg(EVERY["hindi"], 640, 360)
    assert bytes(resvg_py.svg_to_bytes(svg_string=picture, font_files=lettering.FILES, skip_system_fonts=False)) == draw.png(picture)


def test_rgba_has_the_asked_size():
    picture = draw.svg(EVERY["line"], 480, 854, theme="dark")
    assert len(draw.rgba(picture, 720, 1280)) == 720 * 1280 * 4
    frame = draw.rgba(picture, 640, 640)
    assert len(frame) == 640 * 640 * 4 and frame[:3] == bytes(look.rgb(look.BLACK))


def test_fast_enough_for_live_video():
    """15 frames a second leaves 66 ms for one."""
    spent = []
    for name in ("column", "line", "stacked", "pie", "number"):
        draw.svg(EVERY[name], 1280, 720, theme="dark")
        for i in range(6):
            start = time.perf_counter()
            draw.rgba(draw.svg(EVERY[name], 1280, 720, theme="dark", progress=(i + 0.5) / 6), 1280, 720)
            spent.append(time.perf_counter() - start)
    assert statistics.median(spent) < 0.066 * SLOWER


def test_alt_text_says_what_the_chart_shows():
    words = draw.alt(EVERY["column"])
    assert words.startswith("Column chart. Delivered revenue by week. 8 points from 26 Oct 2026 to 14 Dec 2026. Revenue: highest ₹")
