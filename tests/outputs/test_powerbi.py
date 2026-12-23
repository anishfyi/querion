"""Power BI projects. No part of this opens Power BI: the files are checked against Microsoft's
published schemas (in `schemas/`, MIT licence), and the model is read back by a small reader here."""

import base64
import datetime as dt
import json
import re
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft7Validator
from referencing import Registry, Resource

from querion.config import SourceSettings
from querion.outputs import powerbi, shape
from querion.testing import sample_report
from querion.types import Chart, Report, Section, Series, Table
from tests.outputs.charts import all_charts, hard_charts
from tests.outputs.reports import REVENUE, awkward, report, results

HOME = Path(__file__).parent / "schemas"
SCHEMAS = {  # by address, because the embedded ones call themselves something else than the files that ask for them
    f"https://developer.microsoft.com/json-schemas/{file.relative_to(HOME).as_posix()}": json.loads(file.read_text(encoding="utf-8"))
    for file in HOME.rglob("*.json")
}
REGISTRY = Registry().with_resources([(address, Resource.from_contents(content)) for address, content in SCHEMAS.items()])

SECRET = "s3cr3t"
SOURCES = [
    SourceSettings("shop", "postgres", {"url": f"postgresql://querion:{SECRET}@db.example.com:6543/shop"}),
    SourceSettings(
        "warehouse",
        "snowflake",
        {"account": "ab12345.eu-west-1", "warehouse": "WH", "database": "sales", "role": "READER", "user": "u", "password": SECRET},
    ),
    SourceSettings("events", "bigquery", {"project": "acme-1", "credentials": SECRET}),
    SourceSettings(
        "lake", "databricks", {"host": "https://adb-1.azuredatabricks.net", "warehouse": "abc", "catalog": "main", "token": SECRET}
    ),
    SourceSettings("old", "redshift", {"url": f"redshift://u:{SECRET}@r.example.com/dev"}),
    SourceSettings("site", "mysql", {"host": "m.example.com", "database": "site", "user": "u", "password": SECRET}),
    SourceSettings("erp", "sqlserver", {"host": "sql.example.com", "port": 1444, "database": "erp", "user": "sa", "password": SECRET}),
    SourceSettings("local", "sqlite", {"path": "shop.db"}),
]


def metric(name, **more):
    empty = {"about": "", "source": "", "sql": "", "unit": "", "time_column": "", "dimensions": [], "synonyms": [], "good": ""}
    return SimpleNamespace(name=name, confirmed=True, **{**empty, **more})


def made(what, folder, **options):
    """The project as Power BI would find it: the content of each file by its path."""
    return {path: content.decode() for path, content in powerbi.read(powerbi.build(what, folder, name="shop", **options)).items()}


def parsed(files):
    return {path: json.loads(text) for path, text in files.items() if text.startswith("{")}


def wrong(content):
    """What Microsoft's schema says is wrong with this file."""
    return [
        f"{list(e.path)}: {e.message[:200]}" for e in Draft7Validator(SCHEMAS[content["$schema"]], registry=REGISTRY).iter_errors(content)
    ]


def objects(text):
    """Each object of a TMDL file as (depth, kind, name). Anything that is not TMDL fails."""
    found, inside = [], None
    for row in text.split("\n"):
        depth = len(row) - len(row.lstrip("\t"))
        words = row.strip("\t")
        if inside is not None and (not words or depth > inside):
            continue
        inside = None
        if not words or words.startswith("///"):
            continue
        name = r"('(?:[^']|'')*'|[\w-]+)"
        if hit := re.match(
            rf"(ref table|table|column|measure|partition|expression|relationship|model|annotation|hierarchy|level) {name}", words
        ):
            found.append((depth, hit[1], hit[2].strip("'").replace("''", "'")))
            rest = words[hit.end() :]
            assert hit[1] in ("measure", "partition", "expression", "annotation") or not rest, row
            if hit[1] == "measure":
                inside = depth + 1 if rest.strip() == "=" else None
        elif re.match(r"(source|formatStringDefinition) =", words):
            inside = depth
        else:
            assert re.match(r"[A-Za-z]\w*(:|$)", words), row
    return found


def tables(files):
    """Each table of the model with its columns, its measures and the rows that the file holds."""
    out = {}
    for path, text in files.items():
        if "/tables/" not in path:
            continue
        found = objects(text)
        name = found[0][2]
        out[name] = {
            "columns": [n for _, kind, n in found if kind == "column"],
            "measures": dict(re.findall(r"^\tmeasure ('(?:[^']|'')*'|\w+) = (.*)$", text, re.M)),
            "types": re.findall(r"dataType: (\w+)", text),
            "text": text,
        }
        out[name]["measures"] = {k.strip("'").replace("''", "'"): v for k, v in out[name]["measures"].items()}
        if packed := re.search(r'Binary\.FromText\("([^"]*)"', text):
            rows = json.loads(zlib.decompress(base64.b64decode(packed[1]), -15))
            heads = re.search(r"in type table \[(.*?)\]\)", text)[1].count(" = _t")
            out[name]["rows"] = [dict(zip(out[name]["columns"][:heads], row)) for row in rows]
    return out


def shown(visual, model):
    """The numbers that a chart shows, worked out from the model the way its measures say."""
    state = visual["visual"]["query"]["queryState"]
    column = state["Category"]["projections"][0]["field"]["Column"]
    split = state.get("Series", {}).get("projections", [{}])[0].get("field", {}).get("Column")
    rows = model[column["Expression"]["SourceRef"]["Entity"]]["rows"]
    out = {}
    for y in state["Y"]["projections"]:
        dax = model["Key figures"]["measures"][y["field"]["Measure"]["Property"]]
        measure = re.search(r"\[([^\]]+)\]", dax)[1]
        for row in rows:
            if row[measure] is None:
                continue
            at = (row[column["Property"]], row[split["Property"]] if split else y["field"]["Measure"]["Property"])
            out.setdefault(at, []).append(float(row[measure]))
    assert all(len(v) == 1 for v in out.values())  # one row for each point, so SUM and MAX say the same
    return {at: v[0] for at, v in out.items()}


def visuals(files, kind=""):
    found = [c for path, c in parsed(files).items() if path.endswith("/visual.json")]
    return [v for v in found if not kind or v["visual"]["visualType"] == kind]


EVERY = {
    "sample": lambda: (sample_report(), {}),
    "every kind": lambda: (report(), {}),
    "hard cases": lambda: (report(hard=True), {"theme": "dark"}),
    "awkward": lambda: (awkward(), {"tables": results().values()}),
    "connected": lambda: (awkward(), {"tables": results().values(), "connect": powerbi.connections(SOURCES), "numbers": "indian"}),
    "empty": lambda: (Report("Nothing yet", []), {}),
}


@pytest.fixture(scope="module", params=EVERY)
def project(request, tmp_path_factory):
    what, options = EVERY[request.param]()
    return made(what, tmp_path_factory.mktemp("pbi"), **options)


def test_every_json_file_follows_microsofts_schema(project):
    files = parsed(project)
    assert len(files) > 8
    themes = [path for path, content in files.items() if "$schema" not in content]
    assert all("/StaticResources/" in path for path in themes)
    found = {path: wrong(content) for path, content in files.items() if path not in themes}
    assert {path: errors for path, errors in found.items() if errors} == {}


def test_the_schemas_do_catch_a_mistake(tmp_path):
    files = parsed(made(sample_report(), tmp_path))
    page = next(c for path, c in files.items() if path.endswith("/page.json"))
    assert not wrong(page) and wrong({**page, "colour": "gold"}) and wrong({**page, "width": "wide"})
    visual = next(c for path, c in files.items() if path.endswith("/visual.json"))
    assert wrong({**visual, "visual": {**visual["visual"], "visualType": 5}}) and wrong(
        {k: v for k, v in visual.items() if k != "position"}
    )


def test_the_files_find_each_other(project):
    files, home = parsed(project), "shop.Report/definition/pages/"
    assert files["shop.pbip"]["artifacts"][0]["report"]["path"] == "shop.Report"
    assert files["shop.Report/definition.pbir"]["datasetReference"]["byPath"]["path"] == "../shop.SemanticModel"
    order = files[f"{home}pages.json"]["pageOrder"]
    assert sorted(order) == sorted(p.split("/")[3] for p in files if p.endswith("/page.json")) and len(set(order)) == len(order)
    packages = files["shop.Report/definition/report.json"]["resourcePackages"]
    for package in packages:
        for item in package["items"]:
            held = files[f"shop.Report/StaticResources/{package['name']}/{item['path']}"]
            assert item["type"] != "CustomTheme" or held["name"] == item["name"]
    for path, content in files.items():
        if path.endswith(("/page.json", "/visual.json")):
            assert content["name"] == path.split("/")[-2] and re.fullmatch(r"\w{1,50}", content["name"])


def test_visuals_stay_on_the_page_and_ask_for_what_the_model_holds(project):
    model, files = tables(project), parsed(project)
    for path, content in files.items():
        if not path.endswith("/visual.json"):
            continue
        page, at = files[path.split("/visuals/")[0] + "/page.json"], content["position"]
        assert at["x"] >= 0 and at["y"] >= 0 and at["x"] + at["width"] <= page["width"] and at["y"] + at["height"] <= page["height"]
        for role in content["visual"].get("query", {}).get("queryState", {}).values():
            for one in role["projections"]:
                field = one["field"].get("Aggregation", {}).get("Expression") or one["field"]
                ((kind, where),) = field.items()
                held = model[where["Expression"]["SourceRef"]["Entity"]]
                assert where["Property"] in held["columns" if kind == "Column" else "measures"], (path, field)


def test_no_visual_lies_on_another(project):
    files = parsed(project)
    pages = {}
    for path, content in files.items():
        if path.endswith("/visual.json") and content["visual"]["visualType"] != "shape":
            pages.setdefault(path.split("/visuals/")[0], []).append(content["position"])
    for boxes in pages.values():
        for i, a in enumerate(boxes):
            for b in boxes[i + 1 :]:
                across = min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"])
                down = min(a["y"] + a["height"], b["y"] + b["height"]) - max(a["y"], b["y"])
                assert min(across, down) <= 0


def test_the_model_reads_as_tmdl(project):
    model = "shop.SemanticModel/definition/"
    assert objects(project[f"{model}model.tmdl"])[0] == (0, "model", "Model")
    named = [n for _, kind, n in objects(project[f"{model}model.tmdl"]) if kind == "ref table"]
    assert sorted(named) == sorted(tables(project))
    for name, table in tables(project).items():
        kinds = [(d, k) for d, k, _ in objects(table["text"])]
        assert kinds.count((0, "table")) == 1 and kinds.count((1, "partition")) == 1
        assert len({c.casefold() for c in table["columns"]}) == len(table["columns"])
        assert name == "Key figures" or not table["measures"]


# ---- the numbers


@pytest.mark.parametrize("name, chart", [*all_charts().items(), *(("hard " + k, v) for k, v in hard_charts().items())])
def test_a_chart_shows_the_numbers_it_was_given(name, chart, tmp_path):
    files = made(Report("R", [Section("Finding", "", chart, None)]), tmp_path)
    charts = [
        v
        for v in visuals(files)
        if "Category" in v["visual"].get("query", {}).get("queryState", {}) and "Y" in v["visual"]["query"]["queryState"]
    ]
    want = shape.tidy(chart)
    given = sorted(float(v) for s in want.series for x, v in zip(want.x, s.values) if v is not None and x is not None)
    if chart.kind in ("scatter", "heatmap", "number", "waterfall") or not charts:
        return  # these have their own tests
    got = sorted(shown(charts[0], tables(files)).values())
    said = json.dumps(visuals(files), ensure_ascii=False)
    if "largest of" in said:  # lines can't be added up, so the smallest are left out and the note says so
        assert set(got) < set(given)
    elif len(got) < len(given):  # small parts were put together
        assert sum(got) == pytest.approx(sum(given)) and ("together" in said or "Other" in str(shown(charts[0], tables(files))))
    else:
        assert got == pytest.approx(given)


def test_waterfall_leaves_the_total_to_power_bi(tmp_path):
    chart = Chart("waterfall", "Why", ["Before", "New", "Lost", "After"], [Series("Revenue", [100, 40, -15, 125])], unit="₹")
    files = made(Report("R", [Section("Why", "", chart)]), tmp_path)
    assert sorted(shown(visuals(files, "waterfallChart")[0], tables(files)).values()) == [-15, 40, 100]


def test_scatter_keeps_every_point(tmp_path):
    chart = all_charts()["scatter"]
    files = made(Report("R", [Section("Packing", "", chart)]), tmp_path)
    state = visuals(files, "scatterChart")[0]["visual"]["query"]["queryState"]
    assert list(state) == ["Category", "X", "Y"] and state["Category"]["projections"][0]["nativeQueryRef"] == "Point"
    held = next(t["rows"] for name, t in tables(files).items() if "Point" in t["columns"])
    assert [(float(r["Items in the order"]), float(r["Minutes to pack"])) for r in held] == list(zip(chart.x, chart.series[0].values))


def test_a_heat_map_is_a_matrix_with_every_cell(tmp_path):
    chart = all_charts()["heatmap"]
    files = made(Report("R", [Section("When orders come", "", chart)]), tmp_path)
    state = visuals(files, "pivotTable")[0]["visual"]["query"]["queryState"]
    assert {role: state[role]["projections"][0]["nativeQueryRef"] for role in state} == {
        "Rows": "Series",
        "Columns": "Name",
        "Values": "Orders",
    }
    held = next(t["rows"] for t in tables(files).values() if "Series" in t["columns"])
    want = {(s.name, str(x)): v for s in chart.series for x, v in zip(chart.x, s.values) if v is not None}
    assert {(r["Series"], r["Name"]): float(r["Orders"]) for r in held} == want


def test_a_figure_shows_the_value_of_now_and_says_how_it_changed(tmp_path):
    files = made(awkward(), tmp_path)
    measure = tables(files)["Key figures"]["measures"]["Revenue this quarter"]
    assert measure == "CALCULATE(MAX('Revenue this quarter'[Value]), 'Revenue this quarter'[Order] = 1)"
    assert tables(files)["Revenue this quarter"]["rows"][0] == {"Period": "This quarter", "Order": "1", "Value": "17205730.0"}
    assert "Up 13.9% from ₹15,100,000, last quarter" in json.dumps(visuals(files, "cardVisual"), ensure_ascii=False)


def test_the_file_holds_the_rows_that_were_read(tmp_path):
    held = results()["orders"]
    rows = tables(made(awkward(), tmp_path))["Orders"]["rows"]
    assert len(rows) == 200
    for given, row in zip(held.rows, rows):
        number, customer, placed, _, revenue, _, paid = given
        assert (int(row["Order ID"]), int(row["Customer ID"]), row["Placed on"]) == (number, customer, placed.isoformat())
        assert float(row["Revenue"]) == revenue and row["Paid"] == ("true" if paid else "false")


def test_a_chart_made_from_a_result_is_put_on_that_result(tmp_path):
    files = made(awkward(), tmp_path, tables=results().values())
    model = tables(files)
    assert "Revenue rose" not in model and "Revenue rose every week" not in model
    line = shown(visuals(files, "lineChart")[0], model)
    assert list(line.values()) == REVENUE
    column = visuals(files, "columnChart")[0]["visual"]["query"]["queryState"]
    assert column["Series"]["projections"][0]["field"]["Column"]["Expression"]["SourceRef"]["Entity"] == "By region"


def test_a_chart_that_says_something_else_than_its_result_keeps_its_own_numbers(tmp_path):
    what = awkward()
    what.sections[2].chart.series[0].values[3] = 1.0
    files = made(what, tmp_path, tables=results().values())
    assert "Weekly" not in tables(files)
    assert 1.0 in shown(visuals(files, "lineChart")[0], tables(files)).values()


@pytest.mark.parametrize(
    "days, values, sort",
    [
        (["Sat", "Sun", "Mon"], [5.0, 9.0, 7.0], None),  # in the order of the week, which no sort gives
        (["Tue", "Wed", "Mon"], [9.0, 7.0, 5.0], ("Orders", "Descending")),
        (["Mon", "Tue", "Wed"], [5.0, 7.0, 9.0], ("Day", "Ascending")),
    ],
)
def test_points_stay_in_the_order_of_the_chart(days, values, sort, tmp_path):
    rows = Table(["day", "orders"], [list(row) for row in zip(days, values)], source="shop", id="d", title="Days")
    chart = Chart("column", "Orders by day", days, [Series("Orders", values)], table="d")
    files = made(Report("R", [Section("Days", "", chart)]), tmp_path, tables=[rows])
    assert ("Days" in tables(files)) == (sort is not None)
    how = visuals(files, "clusteredColumnChart")[0]["visual"]["query"]["sortDefinition"]["sort"][0]
    field = next(iter(how["field"].values()))["Property"]
    assert (field, how["direction"]) == (sort or ("Name", "Ascending"))
    if not sort:  # its own table says the order in a column of its own
        assert "sortByColumn: Order" in tables(files)["Orders by day"]["text"]


def test_rates_are_never_added_up(tmp_path):
    chart = Chart("line", "Margin", ["Jan", "Feb"], [Series("Margin", [31.0, 32.5])], unit="%")
    measures = tables(made(Report("R", [Section("Margin", "", chart)]), tmp_path))["Key figures"]["measures"]
    assert list(measures.values()) == ["IF(COUNTROWS('Margin') = 1, MAX('Margin'[Margin]))"]


def test_equal_rows_are_kept_apart(tmp_path):
    twice = next(t for name, t in tables(made(awkward(), tmp_path)).items() if name == "CON")
    assert twice["columns"] == ["N", "Row"] and len(twice["rows"]) == 3 and "Table.AddIndexColumn" in twice["text"]


def test_no_loose_ends_for_values_that_are_missing_or_not_numbers(tmp_path):
    table = Table(["a", "b"], [["x", None], ["y", float("nan")], ["z", 2.5]])
    rows = tables(made(Report("R", [Section("T", "", None, table)]), tmp_path))["T"]["rows"]
    assert [r["B"] for r in rows] == [None, None, "2.5"]


# ---- joins, dates and metrics


def relations(files):
    text = files.get("shop.SemanticModel/definition/relationships.tmdl", "")
    out = {}
    for block in text.split("\n\n"):
        ends = re.findall(r"(?:from|to)Column: (.*)", block)
        out[" > ".join(e.replace("'", "") for e in ends)] = block
    return out


def test_tables_are_joined_on_the_columns_they_share(tmp_path):
    found = relations(made(awkward(), tmp_path))
    assert "Orders.Customer ID > Customers.Customer ID" in found
    assert "isActive: false" not in found["Orders.Placed on > Date.Date"]
    assert "isActive: false" in found["Orders.Shipped on > Date.Date"]  # Power BI allows one active path


def test_the_date_table_covers_every_day_and_starts_the_year_where_asked(tmp_path):
    text = tables(made(awkward(), tmp_path, year_starts=4, week_starts="sunday"))["Date"]["text"]
    assert "#date(2026, 1, 1)" in text and "#date(2026, 12, 31)" in text and "Day.Sunday" in text and "Financial year" in text
    assert "dataCategory: Time" in text and "isKey" in text


def test_a_far_away_date_makes_no_endless_calendar(tmp_path):
    table = Table(["ends_on"], [[dt.date(2026, 1, 1)], [dt.date(9999, 12, 31)]])
    assert "Date" not in tables(made(Report("R", [Section("T", "", None, table)]), tmp_path))


def test_metrics_become_measures_under_the_companys_name(tmp_path):
    metrics = [
        metric("Net revenue", about="Money from delivered orders.", sql="SELECT SUM(total) AS revenue FROM orders", unit="₹", good="up"),
        metric("Discount rate", sql="SELECT AVG(discount) FROM orders", unit="%"),
        metric("Churn", sql="not sql (((", synonyms=["lost customers"]),
    ]
    files = made(awkward(), tmp_path, metrics=metrics)
    held = tables(files)["Key figures"]
    assert held["measures"]["Net revenue"] == "SUM('Orders'[Revenue])"
    assert held["measures"]["Discount rate"] == "IF(COUNTROWS('Orders') = 1, MAX('Orders'[Discount rate]))"
    assert "Churn" not in held["measures"]  # no result holds it, and a made-up number is worse than none
    before = held["text"].split("measure 'Net revenue'")[0]
    assert "/// Money from delivered orders." in before and "/// SELECT SUM(total) AS revenue FROM orders" in before
    assert "Higher is better." in before


def test_lakh_and_crore_need_a_format_that_is_worked_out(tmp_path):
    text = tables(made(awkward(), tmp_path, numbers="indian"))["Key figures"]["text"]
    assert text.count("formatStringDefinition =") == 2  # the two that pass one lakh
    assert '" crore"' in text and '" lakh"' in text
    assert "formatStringDefinition" not in tables(made(awkward(), tmp_path))["Key figures"]["text"]


# ---- names from data


def test_a_name_from_data_cannot_add_an_object(tmp_path):
    for connect in ({}, powerbi.connections(SOURCES)):
        files = made(
            awkward(), tmp_path, connect=connect, metrics=[metric("Bad\n\tcolumn Evil", synonyms=["revenue"], about="x\nref table Evil")]
        )
        every = [o for path, text in files.items() if path.endswith(".tmdl") for o in objects(text)]
        assert not [o for o in every if o[2] == "Evil"]
        hostile = next(t for name, t in tables(files).items() if "Evil" in name)
        assert len(hostile["columns"]) == 6 and not hostile["measures"]


def test_text_that_looks_like_m_stays_text(tmp_path):
    text = tables(made(awkward(), tmp_path, connect=powerbi.connections(SOURCES)))["Orders"]["text"]
    assert '[Query = "SELECT *#(lf)#(tab)FROM ""orders"" -- ""#(#)(lf)"" `x`"]' in text


def test_files_have_names_that_windows_takes(project):
    for path in project:
        for part in path.split("/"):
            assert not re.search(r'[<>:"\\|?*\x00-\x1f]', part) and part == part.rstrip(". ")
            assert part.split(".")[0].upper() not in ("CON", "PRN", "AUX", "NUL", "COM1", "LPT1")


# ---- connected


def test_a_connection_holds_the_address_and_never_a_sign_in():
    found = powerbi.connections(SOURCES)
    assert sorted(found) == ["erp", "events", "lake", "old", "shop", "site", "warehouse"]  # Power BI has no way to query SQLite
    assert found["shop"].server == "db.example.com:6543" and found["erp"].server == "sql.example.com,1444"
    assert found["old"].server == "r.example.com" and found["site"].database == "site"
    assert found["warehouse"].server == "ab12345.eu-west-1.snowflakecomputing.com" and found["warehouse"].database == "SALES"
    assert found["lake"].warehouse == "/sql/1.0/warehouses/abc"
    assert SECRET not in repr(found)


@pytest.mark.parametrize("password", ["a/b", "a?b", "a#b", "a@b/c", "12/34"])
def test_a_password_that_cuts_the_address_in_two_leaves_no_part_behind(password):
    url = f"postgresql://querion:{password}@db.example.com/shop"
    assert powerbi.connection("postgres", {"url": url}) is None
    assert powerbi.connection("postgres", {"url": url.removesuffix("/shop")}) is None
    assert powerbi.connection("postgres", {"url": f"{url.removesuffix('/shop')}", "database": "shop"}) is None


def test_no_password_reaches_any_file(tmp_path):
    held = results()["regions"]
    sections = [Section(s.name, "", None, Table(held.columns, held.rows, source=s.name, query=held.query, id=s.name)) for s in SOURCES]
    file = powerbi.build(Report("R", sections), tmp_path, connect=powerbi.connections(SOURCES), name="shop")
    files = {path: content.decode() for path, content in powerbi.read(file).items()}
    whole = "\n".join(files.values())
    assert SECRET not in whole and "Password" not in whole
    for reads in (
        "PostgreSQL.Database(",
        "Snowflake.Databases(",
        "GoogleBigQuery.Database(",
        "Databricks.Catalogs(",
        "AmazonRedshift.Database(",
    ):
        assert reads in whole
    assert "Sql.Database(" in whole and "MySQL.Database(" in whole
    assert "rows" in tables(files)["local"] and "rows" not in tables(files)["shop"]
    told = files["How to open this report.txt"]
    assert "erp, events, lake, old, shop, site, warehouse" in told and "local" not in told


def test_a_connected_table_finds_its_columns_in_any_case_and_keeps_later_decimals(tmp_path):
    table = Table(["order_id", "total"], [[1, 100], [2, 200]], source="warehouse", query="select order_id, total from orders;")
    files = made(Report("R", [Section("Orders", "", None, table)]), tmp_path, connect=powerbi.connections(SOURCES))
    held = tables(files)["Orders"]
    assert 'List.Zip({Table.ColumnNames(Source), {"Order ID", "Total"}})' in held["text"]  # Snowflake says ORDER_ID
    assert held["types"][:2] == ["int64", "double"]  # 100 today may be 100.50 tomorrow
    assert 'from orders", null' in held["text"]  # no semicolon, which would end the outer query


def test_an_unknown_kind_is_refused_with_the_ones_that_work():
    with pytest.raises(ValueError, match="postgres"):
        powerbi.Connection("sqlite", "x")


# ---- the files as a whole


def test_the_zip_and_the_folder_are_the_same_and_a_new_one_replaces_the_old(tmp_path):
    first = powerbi.build(report(), tmp_path, name="shop")
    assert first.media_type == "application/zip" and first.name == "shop-power-bi.zip"
    file = powerbi.build(sample_report(), tmp_path, name="shop")
    assert powerbi.read(file) == powerbi.read(tmp_path / "shop-power-bi")
    again = powerbi.read(powerbi.build(sample_report(), tmp_path, name="shop"))
    assert again == powerbi.read(file)  # the same ids, so Git shows only what changed


def test_a_title_with_slashes_makes_no_folder(tmp_path):
    file = powerbi.build(Report("../../up / and: away", [Section("A", "b")]), tmp_path)
    assert file.path.parent == tmp_path and len(list(tmp_path.iterdir())) == 2


def test_people_are_told_to_refresh_and_how_old_the_numbers_are(tmp_path):
    told = made(awkward(), tmp_path)["How to open this report.txt"]
    assert "Choose Refresh" in told and "23 December 2026, 09:00" in told and "sign-in" not in told
