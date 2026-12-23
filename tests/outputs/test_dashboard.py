import base64
import datetime as dt
import hashlib
import json
import re
from decimal import Decimal
from html.parser import HTMLParser

import pytest

from querion.outputs import dashboard, prose
from querion.testing import sample_report
from querion.types import Chart, Query, Report, Section, Series, Table
from tests.outputs.charts import all_charts, hard_charts

EVIL = '</script><script>alert(1)</script><img src=x onerror="alert(2)">'


class Tags(HTMLParser):
    def __init__(self, page: str) -> None:
        super().__init__()
        self.found: list[tuple[str, dict]] = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.found.append((tag, dict(attrs)))


def test_it_is_one_file_that_asks_nobody(tmp_path):
    file = dashboard.build(sample_report(), tmp_path)
    assert file.path.exists() and file.media_type == "text/html" and file.name == "weekly-revenue.html"
    page = file.path.read_text()
    for tag, attrs in Tags(page).found:
        assert tag not in ("link", "iframe", "img", "object", "embed")
        assert not attrs.get("src") and "onerror" not in attrs and "onclick" not in attrs
    assert not re.search(r"url\((?!data:)", page) and "@import" not in page
    assert "connect-src 'none'" in page


def test_only_our_own_script_may_run():
    page = dashboard.page(sample_report())
    script = re.search(r"<script>(.*?)</script>", page, re.S).group(1)
    assert base64.b64encode(hashlib.sha256(script.encode()).digest()).decode() in page


def test_what_comes_from_data_stays_text():
    table = Table([EVIL, "n"], [[EVIL, 1], ["\x07bell", 2]], query=f"SELECT '{EVIL}'", id="t1", source=EVIL, title=EVIL)
    report = Report(
        EVIL,
        [
            Section(
                EVIL,
                f"**{EVIL}** [x](javascript:alert(1))",
                Chart("column", EVIL, [EVIL], [Series(EVIL, [1, 2])], unit="<b>", note=EVIL),
                table,
            )
        ],
        subtitle=EVIL,
        company=EVIL,
        as_of=dt.datetime(2026, 1, 1),
        queries=[Query(EVIL, EVIL)],
    )
    page = dashboard.page(report)
    tags = Tags(page).found
    assert [t for t, _ in tags].count("script") == 2 and not any(t == "img" for t, _ in tags)
    assert not any((a.get("href") or "").startswith("javascript") for _, a in tags)
    assert "\x07" not in page


def test_every_number_shows_its_query():
    page = dashboard.page(sample_report())
    card = page[page.index("<article") : page.index("</article>")]
    assert "Where this comes from" in card and "SELECT week, SUM(total)" in card and "8 rows in 0.04 s" in card
    assert "All numbers here come from one query" in page and "23 December 2026, 09:00" in page


def test_a_table_knows_its_query_even_when_the_report_does_not():
    table = Table(["a"], [[1]], query="SELECT 1 AS a", source="shop", id="t9")
    assert "SELECT 1 AS a" in dashboard.page(Report("t", [Section("h", "", None, table)]))


def test_cells_are_read_by_people_and_sorted_by_machines():
    table = Table(["order_id", "total", "paid_on", "ok", "city"], [[100234, Decimal("48210.5"), dt.date(2026, 12, 1), True, None]])
    page = dashboard.page(Report("t", [Section("h", "", None, table)]))
    assert ">100234<" in page and ">48,210.50<" in page.replace("48,210.5<", "48,210.50<") and 'data-v="48210.5"' in page
    assert ">1 Dec 2026<" in page and 'data-v="2026-12-01"' in page and ">Yes<" in page and "Order ID" in page


def test_every_chart_kind_can_be_on_the_page():
    charts = {**all_charts(), **hard_charts()}
    report = Report("All", [Section(name, "", chart) for name, chart in charts.items()])
    page = dashboard.page(report)
    data = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S).group(1))
    shown = [c for c in charts.values() if c.kind != "number"]
    assert len(data["charts"]) == len(shown) and all(len(c["sizes"]) == 2 for c in data["charts"])
    assert page.count("<svg") == 2 * len(shown)
    column = data["charts"][0]["sizes"][0]["hits"]
    assert len(column) == 8 and column[0]["l"] == "26 Oct 2026" and column[0]["r"][0][2].startswith("₹")


def test_long_tables_are_cut_and_say_so():
    table = Table(["n"], [[i] for i in range(3000)])
    page = dashboard.page(Report("t", [Section("h", "", None, table)]))
    assert "The first 1,000 of 3,000 rows." in page and page.count("<tr") == 1001 and "Show all 1,000 rows" in page


def test_refresh_address():
    page = dashboard.page(sample_report(), refresh_url="/dashboards/7.json", refresh_seconds=60)
    assert 'id="refresh"' in page and "connect-src 'self'" in page and '"refresh":"/dashboards/7.json"' in page
    assert "connect-src 'self' https://q.example.com;" in dashboard.page(sample_report(), refresh_url="https://q.example.com/a?b=1")
    with pytest.raises(ValueError):
        dashboard.page(sample_report(), refresh_url="javascript:alert(1)")
    now = dashboard.fresh(sample_report())
    json.dumps(now)
    assert set(now) == {"title", "as_of", "main", "charts"}


def test_prose():
    assert prose.html("Up **4%** in _May_.\n\n- one\n- two `x`\n\n1. first") == (
        "<p>Up <strong>4%</strong> in <em>May</em>.</p><ul><li>one</li><li>two <code>x</code></li></ul><ol><li>first</li></ol>"
    )
    assert prose.html("a_b_c 2 * 3 * 4") == "<p>a_b_c 2 * 3 * 4</p>"
    assert prose.plain("**Bold** and [a link](https://example.com)\n- item") == "Bold and a link\n\u2022 item"
    assert prose.html("[x](https://e.com/?a=1&b=2)") == "<p>x</p>"
    assert prose.html("2026. A good year\n\n\u2022 one") == "<p>2026. A good year</p><ul><li>one</li></ul>"
