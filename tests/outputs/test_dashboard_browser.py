"""The page in a real browser. Run with: uv run --with playwright pytest tests/outputs/test_dashboard_browser.py"""

import datetime as dt
import http.server
import json
import threading

import pytest

from querion.outputs import dashboard
from querion.types import Chart, Report, Section, Series, Table
from tests.outputs import hostile
from tests.outputs.charts import WEEKS

sync_api = pytest.importorskip("playwright.sync_api")


def report(first: float, title: str = "The shop") -> Report:
    table = Table(
        ["city", "sales"], [["Delhi", 5], ["Agra", 90], ["Pune", 12], ["Kochi", None]] + [[f"Town {i}", i] for i in range(100, 120)]
    )
    chart = Chart("line", "Revenue", WEEKS, [Series("Revenue", [first, 2, 3, 4, 5, 6, 7, 8])], unit="₹")
    return Report(title, [Section("Revenue", "", chart), Section("Cities", "", None, table)], as_of=dt.datetime(2026, 12, 23, 9))


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        made = playwright.chromium.launch()
        yield made
        made.close()


@pytest.fixture
def server():
    state = {"status": 200, "page": "", "json": ""}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            wants = self.path.endswith(".json")
            body = state["json" if wants else "page"].encode()
            self.send_response(state["status"] if wants else 200)
            self.send_header("Content-Type", "application/json" if wants else "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args): ...

    made = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=made.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{made.server_port}/"
    yield state
    made.shutdown()


@pytest.mark.parametrize("width, scheme", [(390, "light"), (1280, "dark")])
def test_reading_the_page(browser, tmp_path, width, scheme):
    file = dashboard.build(report(1), tmp_path)
    page = browser.new_page(viewport={"width": width, "height": 800}, color_scheme=scheme)
    asked, faults = [], []
    page.on("request", lambda r: asked.append(r.url))
    page.on("console", lambda m: faults.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: faults.append(str(e)))
    page.goto(file.path.as_uri())
    assert page.evaluate("document.documentElement.scrollWidth") == width
    assert [u for u in asked if not u.startswith("data:")] == [file.path.as_uri()] and not faults
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == (
        "rgb(250, 249, 245)" if scheme == "light" else "rgb(13, 12, 10)"
    )
    assert page.evaluate("document.fonts.check('20px \"Schibsted Grotesk\"')")

    plot = page.locator(".plot").first
    page.keyboard.press("Tab")
    plot.focus()
    page.keyboard.press("End")
    page.keyboard.press("ArrowLeft")
    assert page.locator("#said").inner_text() == "7 Dec 2026. Revenue: ₹7" and page.locator("#tip").is_visible()
    page.keyboard.press("Escape")
    assert page.locator("#tip").is_hidden()
    box = plot.bounding_box()
    page.mouse.move(box["x"] + box["width"] - 4, box["y"] + 60)
    assert "14 Dec 2026" in page.locator("#tip").inner_text() and "₹8" in page.locator("#tip").inner_text()

    first = lambda: page.locator(".table tbody tr:visible td:first-child").all_inner_texts()  # noqa: E731
    assert first()[0] == "Delhi" and len(first()) == 12
    page.get_by_role("button", name="Sales").click()
    assert first()[0] == "Town 119" and page.locator("article").nth(1).locator("th").nth(1).get_attribute("aria-sort") == "descending"
    page.get_by_role("button", name="Sales").click()
    assert first()[:3] == ["Delhi", "Pune", "Agra"]
    page.get_by_role("button", name="Show all 24 rows").click()
    assert len(first()) == 24 and first()[-1] == "Kochi"  # an empty cell always goes last
    page.locator("#theme").click()
    assert page.evaluate("document.documentElement.dataset.theme") == ("dark" if scheme == "light" else "light")
    page.close()


def test_fresh_numbers(browser, server):
    server["page"] = dashboard.page(report(1), refresh_url="/now.json")
    server["json"] = json.dumps(dashboard.fresh(report(1, "A new title")).copy())
    page = browser.new_page()
    page.goto(server["url"])
    page.locator("#refresh").click()
    sync_api.expect(page.locator("#title")).to_have_text("A new title")
    server["status"] = 500
    page.locator("#refresh").click()
    words = "The numbers could not be refreshed. These are still the ones from 23 December 2026, 09:00."
    sync_api.expect(page.locator("#state")).to_have_text(words)
    assert page.locator(".plot").count() == 1
    page.close()


def test_hostile_text_does_nothing_in_a_browser(browser, server):
    """Every hostile text on one page, with links, scripts, pictures and styles that would show up as a request."""
    sections = [s for evil in hostile.ALL for s in hostile.report(evil, "₹").sections[-3:]]
    what = Report(hostile.MARKUP[0], sections, hostile.MARKUP[1], hostile.MARKUP[2])
    server["page"] = dashboard.page(what, refresh_url="/fresh.json")
    server["json"] = json.dumps(dashboard.fresh(what))
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    asked, said = [], []
    page.on("request", lambda r: asked.append(r.url))
    page.on("console", lambda m: said.append(m.text))
    page.on("dialog", lambda d: said.append(d.message) or d.dismiss())
    page.goto(server["url"])
    for turn in range(2):  # as it opens, and after a refresh has put new words in
        assert page.evaluate("[...document.links].map(a => a.getAttribute('href'))") == ["#main"]
        assert page.evaluate("document.querySelectorAll('img,iframe,object,embed,form,base,link,image,use,foreignObject').length") == 0
        assert page.evaluate("document.scripts.length") == 2 and page.evaluate("document.styleSheets.length") == 1
        assert page.locator("article").count() == len(sections)
        for plot in page.locator(".plot").all()[:12]:
            plot.focus()
            page.keyboard.press("ArrowRight")
        if not turn:
            with page.expect_response("**/fresh.json"):
                page.click("#refresh")
            page.wait_for_function("!document.querySelector('#refresh').disabled")
    assert not page.locator("#state").inner_text()
    assert [u for u in asked if not u.startswith(server["url"])] == [] and said == []
    page.close()


def test_the_policy_stops_what_gets_in_anyway(browser, server):
    """If a tag did get in one day, the page's own policy keeps it from loading, running or sending anything."""
    came, ran = [], []

    class Other(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            came.append(self.path)
            self.send_response(200)
            self.end_headers()

        do_POST = do_GET

        def log_message(self, *args): ...

    other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    server["page"] = dashboard.page(report(1))
    page = browser.new_page()
    page.on("dialog", lambda d: ran.append(d.message) or d.dismiss())
    page.goto(server["url"])
    page.evaluate(
        """async there => {
            document.querySelector('#main').insertAdjacentHTML('beforeend', `<img src="${there}a.png" onerror="alert(1)"><iframe src="${there}b"></iframe>
                <style>body{background:url(${there}c.png)}</style><p style="background:url(${there}d.png)">x</p><svg><image href="${there}e.png"/></svg>
                <form action="${there}f"><button id="go">go</button></form>`);
            document.querySelector('#go').click();
            await fetch(`${there}g`).catch(() => 0);
            await new Promise(r => setTimeout(r, 300));
        }""",
        f"http://127.0.0.1:{other.server_port}/",
    )
    other.shutdown()
    assert came == [] and ran == [] and page.url == server["url"]
    page.close()
