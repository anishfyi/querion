import io
import zipfile

import openpyxl
import pytest
from pptx import Presentation
from pptx.util import Inches, Pt

from querion.outputs import office, slides
from querion.outputs.slides_words import _roomy
from querion.testing import sample_report
from querion.types import Chart, Query, Report, Section, Series
from tests.outputs.reports import LONG, WHEN, report


def made(report, folder, **options):
    file = slides.build(report, folder, **options)
    return Presentation(str(file.path))


def charts(deck):
    return [shape for slide in deck.slides for shape in slide.shapes if shape.has_chart]


def words(slide):
    return "\n".join(s.text_frame.text for s in slide.shapes if s.has_text_frame)


@pytest.fixture(scope="module", params=[False, True], ids=["every kind", "hard cases"])
def deck(request, tmp_path_factory):
    return made(report(request.param), tmp_path_factory.mktemp("deck"))


def test_the_sample_makes_a_wide_deck(tmp_path):
    file = slides.build(sample_report(), tmp_path)
    assert file.name == "weekly-revenue.pptx" and "presentation" in file.media_type
    deck = Presentation(str(file.path))
    assert (deck.slide_width, deck.slide_height) == (Inches(13.333), Inches(7.5))


def test_every_slide_has_a_title_and_nothing_hangs_over_the_edge(deck):
    for slide in deck.slides:
        assert slide.shapes.title is not None and slide.shapes.title.text_frame.text.strip()
        for shape in slide.shapes:
            assert shape.left >= 0 and shape.top >= 0
            assert shape.left + shape.width <= deck.slide_width + 10 and shape.top + shape.height <= deck.slide_height + 10


def test_words_fit_in_their_boxes(deck):
    for slide in deck.slides:
        for shape in slide.shapes:
            if not shape.has_text_frame or not shape.text_frame.text:
                continue
            tall = 0.0
            for paragraph in shape.text_frame.paragraphs:
                sizes = [r.font.size.pt for r in paragraph.runs if r.font.size]
                if not sizes:
                    continue
                wide = sum(_roomy(r.text, r.font.size.pt, bool(r.font.bold)) for r in paragraph.runs)
                tall += -(-wide * 1.03 // (shape.width / 12700)) * max(sizes) * 1.12
            assert tall <= shape.height / 12700 * 1.12, (shape.text_frame.text[:60], tall, shape.height / 12700)


def test_charts_are_native_and_described(deck):
    found = charts(deck)
    assert len(found) >= 8
    for shape in found:
        assert len(shape._element.nvGraphicFramePr.cNvPr.get("descr")) > 10
        book = openpyxl.load_workbook(io.BytesIO(shape.chart.part.chart_workbook.xlsx_part.blob))
        assert book.active.max_row > 1, "the numbers behind the chart can be opened"


def test_the_numbers_are_the_ones_from_the_report(tmp_path):
    chart = Chart("column", "Revenue", ["Pune", "Delhi"], [Series("Revenue", [1250000, 480000.5])], unit="₹")
    deck = made(Report("R", [Section("Pune sold most", "", chart)]), tmp_path)
    plot = charts(deck)[0].chart.plots[0]
    assert list(plot.categories) == ["Pune", "Delhi"] and list(plot.series[0].values) == [1250000, 480000.5]


def test_lakh_and_crore_say_so(tmp_path):
    chart = Chart("column", "Revenue", ["Pune", "Delhi"], [Series("Revenue", [12500000, 48000000])], unit="₹")
    one = charts(made(Report("R", [Section("Pune", "", chart)]), tmp_path, numbers="indian"))[0].chart.plots[0].series[0]
    assert one.name == "Revenue (₹crore)" and list(one.values) == [1.25, 4.8]


def test_waterfall_can_be_edited(tmp_path):
    chart = Chart("waterfall", "Why", ["Before", "Price", "Orders", "After"], [Series("", [100, 40, -60, 80])])
    plot = charts(made(Report("R", [Section("Why", "", chart)]), tmp_path))[0].chart.plots[0]
    rows = {s.name: list(s.values) for s in plot.series}
    assert rows == {
        "Start": [None, 100, 80, None],
        "Total": [100, None, None, 80],
        "Up": [None, 40, None, None],
        "Down": [None, None, 60, None],
    }


def test_a_waterfall_through_zero_keeps_its_sum():
    way = office.bridge(Chart("waterfall", "", ["a", "b", "c"], [Series("", [50, -80, 100])]))
    assert way.rows["Down"][1] == 50 and way.rows["Down below"][1] == -30
    assert way.rows["Up"][2] == 70 and way.rows["Up below"][2] == -30


def test_many_series_fold_and_the_sum_stays(tmp_path):
    rows = [Series(f"Shop {i}", [10.0 + i, 20.0 + i]) for i in range(14)]
    chart = Chart("stacked", "Shops", ["Jan", "Feb"], rows, unit="orders")
    plot = charts(made(Report("R", [Section("Shops", "", chart)]), tmp_path))[0].chart.plots[0]
    assert len(plot.series) == 8 and plot.series[-1].name == "Other"
    assert sum(s.values[0] for s in plot.series) == sum(s.values[0] for s in rows)


def test_queries_come_last_and_whole_in_the_notes(tmp_path):
    text = "SELECT " + ", ".join(f"column_{i}" for i in range(400)) + "\nFROM orders"
    deck = made(Report("R", [Section("One", "Text")], queries=[Query("shop", text, 3), Query("ads", "SELECT 1", 1)]), tmp_path)
    last = [s for s in deck.slides if "quer" in s.shapes.title.text_frame.text.lower()]
    assert deck.slides[len(deck.slides) - 1] == last[-1]
    assert "SELECT 1" in words(last[-1]) and text in last[0].notes_slide.notes_text_frame.text


def test_source_and_period_stand_in_small_print(deck):
    small = words(deck.slides[2])
    assert "Source: shop" in small and "Read on 23 December 2026, 09:00" in small


def test_a_formula_or_a_tag_is_only_text(tmp_path):
    evil = '=cmd|" /C calc"!A0 <a:t>\x00\x0b & "'
    bars = Chart("bar", evil, [evil, "b"], [Series(evil, [1, 2])], unit=evil)
    dots = Chart("scatter", evil, [1, 2], [Series(evil, [1, 2])], unit=evil, x_title=evil)
    deck = made(Report(evil, [Section(evil, evil, c) for c in (bars, dots)], company=evil, queries=[Query(evil, evil)]), tmp_path)
    assert "=cmd" in deck.slides[0].shapes.title.text_frame.text
    for shape in charts(deck):
        book = openpyxl.load_workbook(io.BytesIO(shape.chart.part.chart_workbook.xlsx_part.blob))
        found = [cell for row in book.active for cell in row if isinstance(cell.value, str)]
        assert any(cell.value.startswith("=cmd") for cell in found) and all(cell.data_type == "s" for cell in found)


def test_empty_and_odd_reports_still_open(tmp_path):
    assert len(made(Report("", []), tmp_path, name="a").slides) == 1
    deck = made(Report("x" * 900, [Section(""), Section(LONG), Section("", "", Chart("line", "", [], []))]), tmp_path, name="b")
    assert len(deck.slides) >= 2


def test_a_company_can_bring_its_fonts(tmp_path):
    file = slides.build(sample_report(), tmp_path, heading_font="Georgia", body_font="Verdana")
    theme = zipfile.ZipFile(file.path).read("ppt/theme/theme1.xml").decode()
    assert 'typeface="Georgia"' in theme and 'typeface="Verdana"' in theme and "8A5A" not in theme


def test_date_axis_for_long_lines(tmp_path):
    days = [f"2026-10-{d:02d}" for d in range(1, 31)]
    chart = Chart("line", "Orders", days, [Series("Orders", [float(i) for i in range(30)])])
    axis = charts(made(Report("R", [Section("Orders", "", chart)], as_of=WHEN), tmp_path))[0].chart.category_axis
    assert axis._element.tag.endswith("dateAx") and axis.tick_labels.number_format == "d mmm"


@pytest.mark.parametrize(
    ("unit", "values", "numbers", "form"),
    [
        ("₹", [1205730], "western", '"₹"#,##0.00,,"M";"−₹"#,##0.00,,"M";"₹"0'),
        ("orders", [640, 12], "western", '#,##0;"−"#,##0;0'),
        ("%", [4.25, 1], "western", '#,##0.0"%";"−"#,##0.0"%";0"%"'),
        ("", [0.0009], "western", '#,##0.0000;"−"#,##0.0000;0'),
        ("₹", [2500000], "indian", '"₹"#,##0"L";"−₹"#,##0"L";"₹"0'),
    ],
)
def test_number_formats(unit, values, numbers, form):
    assert office.label_format(unit, values, numbers)[1] == form


def test_font_sizes_are_readable(deck):
    least = min(
        r.font.size
        for s in deck.slides
        for sh in s.shapes
        if sh.has_text_frame
        for p in sh.text_frame.paragraphs
        for r in p.runs
        if r.font.size
    )
    assert least >= Pt(10)
