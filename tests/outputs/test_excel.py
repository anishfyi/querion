import datetime as dt
import decimal
import math

import openpyxl
import pytest

from querion.outputs import excel, office
from querion.outputs import figures as fig
from querion.testing import sample_report
from querion.types import Chart, Query, Report, Section, Series, Table
from tests.outputs.charts import all_charts
from tests.outputs.reports import report

EVIL = ["=1+1", "+1+1", "-1+1", "@SUM(A1)", '=HYPERLINK("https://example.com","x")', "\t=1+1", "=cmd|' /C calc'!A0", "=1\n+1"]


def made(report, folder, values=False, **options):
    return openpyxl.load_workbook(excel.build(report, folder, **options).path, data_only=values)


def one(chart=None, table=None, **more):
    return Report("R", [Section("Finding", "", chart, table)], **more)


def cells(sheet):
    return [cell for row in sheet.iter_rows() for cell in row if cell.value is not None]


@pytest.fixture(scope="module", params=[False, True], ids=["every kind", "hard cases"])
def book(request, tmp_path_factory):
    return made(report(request.param), tmp_path_factory.mktemp("book"))


def test_the_sample(tmp_path):
    file = excel.build(sample_report(), tmp_path)
    assert file.name == "weekly-revenue.xlsx" and "spreadsheet" in file.media_type
    names = openpyxl.load_workbook(file.path).sheetnames
    assert names[0] == "Summary" and names[-1] == "Queries"


def test_every_sheet_keeps_its_headings_in_view(book):
    assert book.active.title == "Summary"
    for sheet in book:
        assert sheet.freeze_panes and len(sheet.title) <= 31


def test_charts_are_native_and_point_at_cells(book):
    charts = [(sheet, chart) for sheet in book for chart in sheet._charts]
    assert len(charts) >= 8
    for sheet, chart in charts:
        for series in chart.series:
            values = series.val or series.yVal
            assert values.numRef.f.replace("''", "'").startswith(f"'{sheet.title}'!") or values.numRef.f.startswith(f"{sheet.title}!")


def test_text_from_data_is_never_a_formula(tmp_path):
    table = Table(["=1+1", "note"], [[e, e] for e in EVIL])
    chart = Chart("bar", "=1+1", list(EVIL), [Series("=1+1", [1.0] * len(EVIL)), Series("@x", [2.0] * len(EVIL))], unit="=x", x_title="=y")
    queries = [Query("=shop", "=1+1", 1), Query("@shop", "+1", 1)]
    book = made(Report("=1+1", [Section("=2+2", "=3+3", chart, table)], "=4+4", "=5+5", None, queries), tmp_path)
    ours = ("SUM(", "SUBTOTAL(")
    for sheet in book:
        for cell in cells(sheet):
            if cell.data_type == "f":
                assert cell.value.lstrip("=").startswith(ours), (sheet.title, cell.value)
            elif isinstance(cell.value, str) and cell.value[:1] and cell.value[0] in "=+-@\t\n":
                assert cell.data_type == "s" and cell.quotePrefix, "it stays text when somebody edits it"
    assert sum(cell.value in EVIL for sheet in book for cell in cells(sheet)) >= len(EVIL) * 3


def test_numbers_dates_and_ids_are_what_they_are(tmp_path):
    zone = dt.timezone(dt.timedelta(hours=5, minutes=30))
    row = [
        90210,
        12345678901234567890,
        decimal.Decimal("1250.50"),
        dt.date(2026, 12, 23),
        dt.datetime(2026, 12, 23, 9, 30, tzinfo=zone),
        True,
        None,
        math.nan,
        {"a": 1},
        dt.date(1850, 1, 1),
    ]
    names = ["order_id", "phone", "revenue", "day", "at", "paid", "gone", "bad", "more", "born"]
    sheet = made(one(table=Table(names, [row])), tmp_path)["Finding"]
    found = [sheet.cell(5, c + 1) for c in range(len(row))]
    assert [c.value for c in found[:5]] == [
        90210,
        "12345678901234567890",
        1250.5,
        dt.datetime(2026, 12, 23),
        dt.datetime(2026, 12, 23, 9, 30),
    ]
    assert found[0].number_format == "0" and "0.00" in found[2].number_format and found[3].number_format == "d mmm yyyy"
    assert [c.value for c in found[5:]] == [True, None, None, '{"a": 1}', "1850-01-01"]


def test_totals_are_formulas_that_follow_the_filter(tmp_path):
    table = Table(["order_id", "city", "revenue", "avg_order", "year"], [[i, "Pune", 10.25 * i, 5.0, 2026] for i in range(1, 41)])
    formulas, values = made(one(table=table), tmp_path)["Finding"], made(one(table=table), tmp_path, values=True)["Finding"]
    last = [c.value for c in formulas[45]]
    assert last == ["Total", None, "=SUBTOTAL(109,C5:C44)", None, None]
    assert values["C45"].value == pytest.approx(10.25 * 820)
    assert formulas.auto_filter.ref == "A4:E44"


def test_a_cut_table_says_so(tmp_path):
    table = Table(["city", "orders"], [["Pune", 1], ["Delhi", 2]], truncated=True)
    words = [c.value for c in cells(made(one(table=table), tmp_path)["Finding"])]
    assert "Total of these rows" in words and any("not all of them" in str(w) for w in words)


def test_waterfall_bars_follow_the_steps(tmp_path):
    chart = Chart("waterfall", "Why", ["Before", "Price", "Orders", "After"], [Series("", [50, -80, 100, 70])], unit="₹")
    sheet, shown = made(one(chart), tmp_path)["Finding"], made(one(chart), tmp_path, values=True)["Finding"]
    assert [sheet.cell(r, 3).value for r in range(5, 9)] == ["=B5", "=C5+B6", "=C6+B7", "=B8"] and sheet["B8"].value == "=C7"
    assert [shown.cell(r, 3).value for r in range(5, 9)] == [50, -30, 70, 70]
    top = next(c.row for c in cells(shown) if c.value == "Down below")
    head = {shown.cell(top, c).value: c for c in range(1, 9)}
    assert [shown.cell(top + 2, head[k]).value for k in ("Down", "Down below")] == [50, -30]
    assert [shown.cell(top + 3, head[k]).value for k in ("Up", "Up below")] == [70, -30]


def test_change_is_a_formula(tmp_path):
    chart = Chart("number", "Revenue", ["This week", "Last week"], [Series("", [110.0, 100.0])], unit="₹")
    sheet = made(one(chart), tmp_path)["Summary"]
    row = next(c.row for c in cells(sheet) if c.value == "Finding")
    assert sheet.cell(row, 2).value == 110 and sheet.cell(row, 6).value == f'=IF(E{row}=0,"",(B{row}-E{row})/ABS(E{row}))'
    assert made(one(chart), tmp_path, values=True)["Summary"].cell(row, 6).value == pytest.approx(0.1)


def test_sheet_names_never_clash(tmp_path):
    heading = "A finding / with [signs]: and a long * tail that repeats"
    chart = all_charts()["column"] if "column" in all_charts() else next(iter(all_charts().values()))
    names = made(Report("R", [Section(heading, "", chart) for _ in range(12)] + [Section("History", "", chart)]), tmp_path).sheetnames
    assert (
        len({n.lower() for n in names}) == len(names) == 14 and all(len(n) <= 31 for n in names) and "history" not in map(str.lower, names)
    )


def test_indian_grouping(tmp_path):
    table = Table(["city", "revenue"], [["Pune", 12345678], ["Delhi", 98765]])
    sheet = made(one(table=table), tmp_path, numbers="indian")["Finding"]
    assert sheet["B5"].number_format == r"[>=10000000]##\,##\,##\,##0;[>=100000]##\,##\,##0;##,##0"


@pytest.mark.parametrize(
    ("column", "adds"),
    [
        ("revenue", True),
        ("units", True),
        ("avg_order", False),
        ("order_id", False),
        ("unitPrice", False),
        ("conversion_rate", False),
        ("year", False),
    ],
)
def test_which_columns_get_a_total(column, adds):
    assert fig.sums(column) is adds


def test_places():
    assert office.places([1, 2]) == 0 and office.places([1.5, 2.255]) == 2 and office.places([0.0009, 0.0021]) == 4


def test_empty_reports_open(tmp_path):
    assert made(Report("", []), tmp_path).sheetnames == ["Summary"]
    assert made(Report("R", [Section("", "", Chart("line", "", [], []), Table([], []))]), tmp_path, name="b").sheetnames == ["Summary"]
