"""The page in a real browser. Needs Playwright and its Chromium; skipped without them."""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest

from querion.web.lock import make_link

from .conftest import PASSWORD, Site

playwright = pytest.importorskip("playwright.async_api")
DESKTOP, PHONE = {"width": 1280, "height": 800}, {"width": 390, "height": 844}
Open = Callable[..., Awaitable[Any]]


@pytest.fixture
async def browse() -> AsyncIterator[Open]:
    async with playwright.async_playwright() as p:
        try:
            browser = await p.chromium.launch()
        except playwright.Error:
            pytest.skip("Chromium for Playwright isn't installed")
        pages: list[Any] = []

        async def go(site: Site, *, size: dict[str, int] = DESKTOP, **more: Any) -> Any:
            page = await (await browser.new_context(viewport=size, **more)).new_page()
            page.bad, page.outside = [], []
            page.on("pageerror", lambda e: page.bad.append(str(e)))
            page.on("console", lambda m: page.bad.append(m.text) if m.type == "error" else None)
            page.on("request", lambda r: page.outside.append(r.url) if not r.url.startswith((site.at, "data:", "blob:")) else None)
            await page.goto(make_link(site.app.config, port=site.port))
            await page.wait_for_selector("#ask")
            pages.append(page)
            return page
        yield go
        for page in pages:
            assert not page.bad and not page.outside, (page.bad, page.outside)
        await browser.close()


async def ask(page: Any, words: str, turn: int = 1) -> None:
    await page.fill("#ask", words)
    await page.keyboard.press("Enter")
    await page.wait_for_selector(f".turn:nth-child({turn}) .foot", timeout=15000)


async def test_a_question_with_the_keyboard_alone(here, browse):
    page = await browse(here)
    await page.keyboard.press("/")
    assert await page.evaluate("document.activeElement.id") == "ask"
    await page.keyboard.type("Which products sold most?")
    await page.keyboard.press("Enter")
    await page.wait_for_selector(".turn .foot")
    assert "/c/" in page.url
    assert "Indigo throw" in await page.inner_text(".turn .prose")
    # The chart answers to the arrow keys and says each value to a screen reader.
    await page.wait_for_selector(".chart .plot svg")
    await page.focus(".chart .plot")
    await page.keyboard.press("ArrowRight")
    for _ in range(50):
        said = await page.inner_text("#says", timeout=2000)
        if "Indigo" in said:
            break
        await page.wait_for_timeout(20)
    assert "Indigo throw" in said and "373,776.30" in said
    await page.keyboard.press("ControlOrMeta+k")
    await page.wait_for_selector("[role=combobox]")
    await page.keyboard.type("metrics")
    await page.keyboard.press("Enter")
    await page.wait_for_url("**/metrics")
    await page.wait_for_selector("text=Best week")


async def test_every_number_shows_where_it_came_from(here, browse):
    page = await browse(here)
    await ask(page, "Which products sold most?")
    await page.locator(".figure", has_text="373,776.30").click()
    sheet = page.locator(".sheet")
    assert "SUM(total)" in await sheet.inner_text()
    assert await sheet.locator("td", has_text="373,776.30").count() == 1
    await page.keyboard.press("Escape")
    await page.wait_for_selector(".sheet", state="hidden")
    assert "373,776" in await page.evaluate("document.activeElement.textContent")      # back to where the reader was


async def test_data_never_becomes_part_of_the_page(here, browse):
    page = await browse(here)
    await ask(page, "something odd <img src=x onerror=\"document.body.dataset.owned='yes'\">")
    await page.wait_for_timeout(200)
    assert await page.title() != "owned" and not await page.evaluate("document.body.dataset.owned")
    main = page.locator("main")
    assert await main.locator("img, script, iframe, object").count() == 0
    assert await main.locator("a[href^='javascript'], a[href*='evil']").count() == 0
    assert "<img src=x" in await main.inner_text()
    await page.locator(".figure").first.click()
    assert await page.locator(".sheet img, .sheet script").count() == 0
    await page.keyboard.press("Escape")
    await page.goto(here.at + "/")
    await page.wait_for_selector("#ask")
    await page.keyboard.press("ControlOrMeta+k")
    await page.wait_for_selector("[role=option]")
    assert await page.title() != "owned" and not await page.evaluate("document.body.dataset.owned")


async def test_a_key_before_the_page_is_ready_breaks_nothing(here, browse):
    page = await browse(here)

    async def later(route):
        await asyncio.sleep(0.5)
        await route.continue_()
    await page.route("**/api/me", later)
    await page.goto(here.at + "/")
    for key in ("ControlOrMeta+k", "?", "n", "Escape"):
        await page.keyboard.press(key)
    await page.wait_for_selector("#ask")                    # and `browse` checks that the page reported no error
    await page.keyboard.press("ControlOrMeta+k")
    await page.wait_for_selector("[role=option]")


async def test_an_answer_goes_on_after_the_page_is_loaded_again(start, browse):
    site = await start(delay=0.08)
    page = await browse(site)
    await page.fill("#ask", "How is the business doing?")
    await page.keyboard.press("Enter")
    await page.wait_for_selector(".team li")
    await page.reload()
    await page.wait_for_selector(".team li")                # the helpers are shown again
    await page.wait_for_selector(".foot", timeout=15000)
    assert await page.locator(".turn").count() == 1 and await page.locator(".chart").count() == 3
    assert len(site.app.asked) == 1


async def test_stop_and_ask_again(here, browse):
    page = await browse(here)
    await page.fill("#ask", "wait for this")
    await page.keyboard.press("Enter")
    await page.locator("button", has_text="Stop").click()
    await page.wait_for_selector(".foot, .turn :text('Stopped')")
    await ask(page, "Revenue by week", turn=2)


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", [PHONE, DESKTOP, {"width": 320, "height": 640}], ids=["phone", "desktop", "small"])
async def test_nothing_is_wider_than_the_screen(here, browse, size, theme):
    page = await browse(here, size=size, color_scheme=theme, reduced_motion="reduce")
    await ask(page, "How is the business doing?")
    for path in ("", "/dashboards", "/metrics", "/sources", "/people", "/settings", "/schedules"):
        if path:
            await page.goto(here.at + path)
            await page.wait_for_selector(".page")
        wide = await page.evaluate("""() => { const m = document.getElementById('main'); return [document.documentElement.scrollWidth, m.scrollWidth - m.clientWidth] }""")
        assert wide[0] <= size["width"] and wide[1] <= 0, (path, wide)


async def test_a_draft_is_read_in_full_and_confirmed(there, browse):
    """In a real browser, since the page has to send back the mark of what it showed."""
    known = there.app.meaning
    known.propose("metric", {"name": "Revenue", "sql": "SELECT SUM(amount) AS value FROM orders WHERE paid"}, by="Vikram", said="Only paid orders <b>count</b>")
    shots = os.environ.get("QUERION_SHOTS")
    async with playwright.async_playwright() as p:
        browser = await p.chromium.launch()
        for name, size, theme in (("phone", PHONE, "dark"), ("desktop", DESKTOP, "light")):
            page = await (await browser.new_context(viewport=size, color_scheme=theme)).new_page()
            await page.goto(there.at + "/login?next=/metrics")
            await page.fill("#password", PASSWORD)
            await page.click("button")
            row = page.locator(".draft", has_text="suggested by Vikram")
            await row.locator("summary").click()
            words = await row.inner_text()
            assert "WHERE paid" in words and "Only paid orders <b>count</b>" in words and "in use now" in words
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if shots:
                await page.wait_for_timeout(300)
                await page.screenshot(path=f"{shots}/web-metrics-{name}-{theme}.png", full_page=True)
        await row.locator("button", has_text="Confirm").click()
        await page.wait_for_selector("text=Confirmed")
        await row.wait_for(state="detached")
        await browser.close()
    assert not known.proposed and "WHERE paid" in next(m for m in known.metrics if m.name == "Revenue").sql


async def test_somebody_invited_sees_their_own_page(there, browse):
    await there.member("vikram", "sales")
    async with playwright.async_playwright() as p:
        browser = await p.chromium.launch()
        page = await (await browser.new_context(viewport=PHONE)).new_page()
        await page.goto(there.at + "/metrics")
        await page.fill("#name", "vikram")
        await page.fill("#password", "wrong password")
        await page.click("button")
        assert "belong together" in await page.inner_text("[role=alert]")
        await page.fill("#password", "vikram chose this one")
        await page.click("button")
        await page.wait_for_selector("text=Best week")
        assert await page.locator("button", has_text="Confirm").count() == 0
        assert await page.locator("a[href='/people']").count() == 0
        with contextlib.suppress(Exception):
            await browser.close()
    assert PASSWORD
