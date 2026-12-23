"""Hostile text in every field of a report. In no format may it become a link, a formula, a tag,
a script, or an object of its own. The texts are in `hostile.py`."""

import dataclasses
import io
import json
import re
import zipfile
from html.parser import HTMLParser
from types import SimpleNamespace

import openpyxl
import pytest
from lxml import etree

from querion.outputs import dashboard, draw, excel, powerbi, prose, slides
from querion.outputs.pbi.source import Connection
from querion.types import Chart, Report, Section, Series, Table
from tests.outputs import hostile
from tests.outputs.test_powerbi import objects, parsed, wrong

PAIRS = [(evil, hostile.UNITS[(i * 5 + 3) % len(hostile.UNITS)]) for i, evil in enumerate(hostile.ALL)]
SAFE = etree.XMLParser(resolve_entities=False, no_network=True)
LIVE = {
    "hlinkClick",
    "hlinkHover",
    "hlinkMouseOver",
    "externalReference",
    "externalReferences",
    "ddeLink",
    "oleLink",
    "webPr",
    "connection",
}


@pytest.fixture(params=PAIRS, ids=[f"{i}" for i in range(len(PAIRS))])
def evil(request):
    return request.param


def office_parts(data, home=""):
    """Every part of an Office file, with the workbooks that its charts carry."""
    with zipfile.ZipFile(io.BytesIO(data)) as held:
        for name in held.namelist():
            content = held.read(name)
            yield home + name, content
            if name.endswith(".xlsx"):
                yield from office_parts(content, f"{home}{name}!")


def live_in(data):
    """What in this Office file could ask another place or run something."""
    found = []
    for name, content in office_parts(data):
        if "externalLink" in name or "vbaProject" in name or "connections" in name:
            found.append(name)
        if not name.endswith((".xml", ".rels")):
            continue
        for one in etree.fromstring(content, SAFE).iter(etree.Element):
            tag = etree.QName(one).localname
            if one.get("TargetMode") == "External":
                found.append((name, one.get("Target")))
            if tag in LIVE or (tag == "hyperlink" and any(k.endswith("}id") for k in one.attrib)):
                found.append((name, tag))
            if tag in ("f", "definedName"):
                words = re.sub(r"'(?:[^'\[\]\\/|:]|'')*'!|\b[^\W\d][\w.]*!", "", one.text or "")  # the names of our own sheets
                ours = r"[-+*/=<>(),:$.\s\d]|\"\"|\b(SUM|SUBTOTAL|MAX|MIN|AND|OR|IF|ABS|NA)\(|\b[A-Z]{1,3}(?=\$?\d|:)"
                if re.sub(ours, "", words):
                    found.append((name, one.text))
    return found


def test_a_deck_holds_nothing_live(evil, tmp_path):
    assert live_in(slides.build(hostile.report(*evil), tmp_path).path.read_bytes()) == []


def test_a_workbook_holds_nothing_live(evil, tmp_path):
    file = excel.build(hostile.report(*evil), tmp_path).path
    assert live_in(file.read_bytes()) == []
    risky = re.compile(r"\s*[=+\-@\uff1d\uff0b\uff0d\uff20]|[\t\r\n]|\w+://|www\.|\\\\|\S+@\S+$")
    for sheet in openpyxl.load_workbook(file):
        for cell in (c for row in sheet.iter_rows() for c in row if isinstance(c.value, str) and c.data_type == "s"):
            if risky.match(cell.value):  # neither a formula nor a link when somebody edits it
                assert cell.quotePrefix, (sheet.title, cell.coordinate, cell.value)


def strangers(code, known):
    """The words of a piece of M or DAX that are not ours, once its texts and quoted names are taken out."""
    code = re.sub(r'#?"(?:[^"]|"")*"', "''", code)
    code = re.sub(r"'(?:[^']|'')*'", "", code)
    code = re.sub(r"\[(?:[^\]]|\]\])*\]", "", code) if known is DAX else code
    return set(re.findall(r"[A-Za-z_#][\w.#]*", code)) - known


DAX = {"SUM", "MAX", "IF", "COUNTROWS", "CALCULATE", "VAR", "RETURN", "SWITCH", "TRUE", "ABS", "FORMAT", "SELECTEDMEASURE", "v"}
M = set(
    """let in each type table meta nullable text logical number date datetime null true false _t _ x #table #date #duration
    Source Named Typed Counted First Last Every Days Quarters Year Quarter Month Week Weekday Column1 Column2
    Table.FromRows Table.TransformColumnTypes Table.RenameColumns Table.ColumnNames Table.AddIndexColumn Table.AddColumn Table.FromList
    Json.Document Binary.Decompress Binary.FromText BinaryEncoding.Base64 Compression.Deflate Serialized.Text Int64.Type
    List.Zip List.Dates List.Transform Splitter.SplitByNothing Duration.Days Number.ToText Number.RoundUp Text.From
    Date.Year Date.Month Date.MonthName Date.QuarterOfYear Date.StartOfWeek Date.DayOfWeek Date.DayOfWeekName Date.ToText Date.AddMonths
    Day.Monday Day.Sunday Day.Saturday Value.NativeQuery EnableFolding Query Name Kind Data Role Implementation
    PostgreSQL.Database MySQL.Database Sql.Database ReturnSingleDatabase AmazonRedshift.Database Snowflake.Databases
    Format Culture List.Max DateTime.LocalNow DateTime.Date Date.EndOfYear GoogleBigQuery.Database BillingProject Databricks.Catalogs Catalog Database EnableAutomaticProxyDiscovery Order Date""".split()
)
KINDS = ["postgres", "snowflake", "bigquery", "databricks", "redshift", "mysql", "sqlserver"]


def test_a_power_bi_project_holds_only_our_objects(evil, tmp_path):
    words, unit = evil
    at = hostile.ALL.index(words)
    named = {"source": "", "time_column": "", "dimensions": [], "good": "", "confirmed": True}
    metric = SimpleNamespace(name=words, about=words, sql=words, unit=unit, synonyms=["revenue"], **named)
    live = {words: Connection(KINDS[at % 7], "db.example.com", "shop", "WH", words)} if at % 2 else {}
    more = {"metrics": [metric], "connect": live, "numbers": "indian" if at % 3 else "", "tables": [hostile.table(words)]}
    files = {p: c.decode() for p, c in powerbi.read(powerbi.build(hostile.report(words, unit), tmp_path, name="x", **more)).items()}
    for path, text in files.items():
        if not path.endswith(".tmdl"):
            continue
        found = objects(text)
        assert not [o for o in found if o[2] == "Evil"], path
        if "/tables/" in path:
            assert [o[1] for o in found].count("table") == 1 and [o[1] for o in found].count("partition") == 1
            assert set(re.findall(r"(?m)^\t*dataCategory: (.*)", text)) <= {"Time"}
            for dax in re.findall(r"(?m)^\t(?:measure (?:'(?:[^']|'')*'|\w+)|\tformatStringDefinition) = (.*)$", text):
                assert not strangers(dax, DAX), dax
            assert strangers(text.split("\t\tsource =\n")[1].split("\n\tannotation")[0], M) == set(), path
    for path, content in parsed(files).items():
        assert "$schema" not in content or not wrong(content), path
        assert not re.search(r'"(url|webURL|imageUrl|visualLink|urlIcon|linkIcon)":', files[path])


class Page(HTMLParser):
    """The tags and attributes of a page, and the two script blocks."""

    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.tags, self.scripts, self.inside = [], [], ""
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self.inside = tag

    def handle_endtag(self, tag):
        self.inside = ""

    def handle_data(self, words):
        if self.inside == "script":
            self.scripts.append(words)


TAGS = set(
    """html head meta title style body a header div button h1 p main section article h2 figure figcaption span b strong em code small
    svg g path rect circle text tspan details summary table caption thead tbody tr th td ol ul li dl dt dd pre footer script time""".split()
)


def test_a_dashboard_holds_only_our_tags_and_asks_nobody(evil):
    page = dashboard.page(hostile.report(*evil))
    read = Page(page)
    assert {t for t, _ in read.tags} <= TAGS
    assert [a.get("href") for t, a in read.tags if t == "a"] == ["#main"]
    for tag, attrs in read.tags:
        assert not [k for k in attrs if k.startswith("on") or k in ("src", "srcset", "style", "action", "formaction", "ping", "xlink:href")]
        assert tag != "meta" or attrs.get("http-equiv") in (None, "Content-Security-Policy")
    assert len(read.scripts) == 2 and "charts" in json.loads(read.scripts[0])  # the data is whole, and nothing left its block
    assert read.scripts[1].strip().startswith("(() => {")


def test_a_picture_holds_only_shapes_and_words(evil):
    for chart in hostile.charts(*evil):
        drawing = etree.fromstring(draw.svg(chart, 640, 360).encode(), SAFE)
        assert {etree.QName(e).localname for e in drawing.iter(etree.Element)} <= {"svg", "g", "path", "rect", "circle", "text", "tspan"}
        for one in drawing.iter(etree.Element):
            assert not [k for k in one.attrib if "href" in k or k.startswith("on") or k == "style"]
            assert "url(" not in "".join(v for k, v in one.attrib.items() if k != "aria-label")
    draw.png(draw.svg(hostile.charts(*evil)[0], 320, 180))


# ---- each fault by itself


@pytest.mark.parametrize("text", hostile.MARKDOWN)
def test_an_answer_keeps_its_words_and_loses_its_addresses(text):
    assert [f.name for f in dataclasses.fields(prose.Span)] == ["text", "style"]  # there is no place for an address
    assert "href" not in re.sub(r"&lt;.*?&gt;", "", prose.html(text)) and "<a" not in prose.html(text) and "<img" not in prose.html(text)
    if text.startswith(("[the full list](", "![", "[![", "[see][r]")):
        assert hostile.HOST not in prose.plain(text) and prose.plain(text).strip() in ("the full list", "picture", "see")


@pytest.mark.parametrize("title", [f"[http://{hostile.HOST}/b.xlsx]S!A1", "=cmd|' /C calc'!A0", f"='\\\\{hostile.HOST}\\[b.xlsx]S'!$A$1"])
def test_an_axis_title_is_not_a_place_to_read_from(title, tmp_path):
    chart = Chart("scatter", "Packing", [1.0, 2.0], [Series("Minutes", [3.0, 4.0])], x_title=title)
    data = excel.build(Report("R", [Section("Packing", "", chart)]), tmp_path).path.read_bytes()
    assert live_in(data) == []
    drawn = next(c for n, c in office_parts(data) if "charts/chart" in n).decode()
    assert "! " in "".join(etree.fromstring(drawn.encode(), SAFE).itertext())  # the words are still there


def test_a_unit_on_a_bar_is_not_a_place_to_read_from(tmp_path):
    chart = Chart(
        "waterfall", "Why", ["Before", "Lost", "After"], [Series("Profit", [100, -250, -150])], unit=f"₹ [http://{hostile.HOST}/b.xlsx]S!A1"
    )
    assert live_in(excel.build(Report("R", [Section("Why", "", chart)]), tmp_path).path.read_bytes()) == []


@pytest.mark.parametrize("unit", ["₹\n\tmeasure Evil = 1", "₹\r\tmeasure Evil = 1", "₹\u2028\tmeasure Evil = 1"])
def test_a_unit_cannot_add_a_measure(unit, tmp_path):
    chart = Chart("line", "Sales", ["Jan", "Feb"], [Series("Sales", [1.0, 2.0])], unit=unit)
    files = powerbi.read(powerbi.build(Report("R", [Section("Sales", "", chart)]), tmp_path))
    every = [o for p, c in files.items() if p.endswith(".tmdl") for o in objects(c.decode())]
    assert [o[2] for o in every if o[1] == "measure"] == ["Sales"]


def test_no_value_can_start_a_new_line_in_a_model_file():
    from querion.outputs.pbi.model import _join

    ends = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
    assert len(_join([f"\tformatString: a{ends}\tmeasure Evil = 1", "next"]).splitlines()) == 2


def test_each_part_of_a_model_file_is_one_line_by_itself():
    """The writer keeps rows apart as well, but no part should lean on that."""
    from querion.outputs.pbi import data, text

    assert "\n" not in data.form_of("₹\n\tmeasure Evil = 1", [1.0])["form"]
    assert not [n for n in Connection("postgres", "a\nb", "c").parameters("shop\n\nref table Evil") if "\n" in n]
    assert text.value("```") == '"```"' and text.value("```dax") == '"```dax"'  # or a block of several lines would start


def test_a_link_with_any_address_keeps_only_its_words():
    for address in ("javascript:alert(1)", "data:text/html,x", "vbscript:x", "file:///etc/passwd", "//evil.example", "tel:+911"):
        assert prose.plain(f"See [the list]({address}) now") == "See the list now"


def test_the_kind_of_a_column_is_one_of_ours(tmp_path):
    table = Table(["a"], [["x"]], ['text"><img src="https://evil.example/x">'])
    assert "<img" not in dashboard.page(Report("R", [Section("T", "", None, table)]))


def test_half_a_character_and_an_empty_title_stop_nothing(tmp_path):
    for words in ("half \ud800 of one", " "):
        what = hostile.report(words, words)
        for made in (slides, excel, powerbi, dashboard):
            assert made.build(what, tmp_path, name="x").path.stat().st_size > 1000


def test_a_sheet_name_is_never_refused(tmp_path):
    titles = [
        "What we sold in the weeks of 'x' and y",
        "Thirty letters and then a quot'",
        "'''",
        "=1+1",
        "a|b!c",
        "History",
        "x" * 60,
        "x" * 60,
    ]
    sections = [Section(t, "", None, hostile.table("a", f"{i}")) for i, t in enumerate(titles)]
    names = openpyxl.load_workbook(excel.build(Report("R", sections), tmp_path).path).sheetnames
    assert len({n.lower() for n in names}) == len(names) == len(titles) + 2
    assert not [n for n in names if len(n) > 31 or re.search(r"[\[\]:*?/\\|!=]|^'|'$", n) or n.lower() == "history"]


@pytest.mark.parametrize(
    "address",
    [
        "javascript:alert(1)",
        "https://a.example; script-src *",
        "https://a.example' 'unsafe-inline'/x",
        'https://a.example"><script>/x',
        "https://user:pass@a.example/x",
        "//evil.example/x",
        "https:/x",
        "data:text/html,x",
    ],
)
def test_a_refresh_address_cannot_change_the_policy(address):
    with pytest.raises(ValueError):
        dashboard.page(Report("R", []), refresh_url=address)


def test_the_policy_names_every_door():
    policy = re.search(r'Content-Security-Policy" content="([^"]*)"', dashboard.page(hostile.report("x"))).group(1)
    rules = dict(rule.strip().split(" ", 1) for rule in policy.split(";"))
    assert rules["default-src"] == "'none'" and rules["connect-src"] == "'none'" and rules["font-src"] == "data:"
    assert rules["base-uri"] == rules["form-action"] == "'none'" and "unsafe" not in policy and "http" not in policy
    assert re.fullmatch(r"'sha256-[\w+/=]+'", rules["style-src"]) and re.fullmatch(r"'sha256-[\w+/=]+'", rules["script-src"])
