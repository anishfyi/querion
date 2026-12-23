#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["markdown-it-py>=4"]
# ///
"""Puts the same header, menu, footer and search index into every page of querion.velofy.co.

    uv run docs/_source/build.py

Text lives in `home.html` and `pages/*.md`. The pages it writes are committed, because
GitHub Pages serves `docs/` as it is. This folder starts with an underscore, so GitHub
Pages leaves it out.
"""

from __future__ import annotations

import ast
import html
import json
import os
import re
import sys
import tomllib
from pathlib import Path

from markdown_it import MarkdownIt

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
REPO = OUT.parent
SITE = tomllib.loads((HERE / "site.toml").read_text())
URL = "https://querion.velofy.co"
GITHUB = "https://github.com/anishfyi/querion"
CALL = "https://cal.com/anishfyi"                 # where companies book a call with us
WORD = (HERE / "word.svg").read_text().strip()
BIG_WORD = (HERE / "word-light.svg").read_text().strip()
MARK = (HERE / "mark.svg").read_text().strip()
FIGURES = json.loads((HERE / "figures.json").read_text())
ANSWERS = json.loads((HERE / "answers.json").read_text())         # recorded from the real thing; figures.py works out the bars again
NAMES = {**FIGURES, "best_lines": "\n".join(f"{i + 1}  {n:<30}₹{v:>9,}" for i, (n, v) in enumerate(FIGURES["best"])),
         "weeks_json": json.dumps(FIGURES["weeks"], ensure_ascii=False), "date": SITE["date"], "version": SITE["version"], "github": GITHUB, "url": URL, "call": CALL,
         "agent_prompt": "Set up Querion for me, the open source data analyst. Read https://querion.velofy.co/setup.md and follow it. Ask me what you need to know, one question at a time. Never ask me to paste a key or a password here."}
NAMES |= {"answers_json": json.dumps(ANSWERS, ensure_ascii=False).replace("</", "<\\/"), "first_title": ANSWERS[0]["title"], "first_say": ANSWERS[0]["say"], "first_how": ANSWERS[0]["how"],
          "first_bars": "".join(f'<li style="--x:{i / len(rows)};--w:{1 / len(rows)};--v:{v / max(r[1] for r in rows):.4f}"><i></i><i class="veil"></i><p><em><b>{said}</b><span>{name}</span></em></p></li>'
                                for rows in [ANSWERS[0]["rows"]] for i, (name, v, said) in enumerate(rows))}

# The band at the end of the home page and the enterprise page.
NAMES["callband"] = (f'<section class="ring" aria-labelledby="ring-h"><div class="wrap"><h2 id="ring-h"><a href="{CALL}">Book a call</a></h2>'
                     '<p>30 minutes, by video. Bring three things: where your data lives, who would ask, and what has to stay hidden.</p></div></section>')

FAMILY = [
    ("Fastdive", "https://fastdive.velofy.co/", "Talk to your Mac and watch it work"),
    ("Recuva", "https://recuva.velofy.co/", "Gets deleted files back"),
    ("Troy", "https://troy.velofy.co/", "A browser your AI agent can join"),
    ("Trove", "https://trove.velofy.co/", "Keeps what your team decides"),
    ("glep", "https://glep.velofy.co/", "Searches code quickly"),
    ("terbium", "https://terbium.velofy.co/", "Turns documents into rows"),
    ("curl_reap", "https://curlreap.velofy.co/", "Fetches pages as a browser does"),
]


# ---- text ----

def choose(text: str) -> str:
    """Keep or drop <!--if calls=soon,on--> ... <!--end--> blocks, by the switches in site.toml."""
    inner = re.compile(r"<!--if ([\w=,]+)-->\n?((?:(?!<!--if ).)*?)<!--end-->\n?", re.S)

    def one(m: re.Match[str]) -> str:
        name, _, wanted = m[1].partition("=")
        return m[2] if str(SITE[name]) in wanted.split(",") else ""
    while "<!--if " in text:
        text, found = inner.subn(one, text)
        if not found:
            raise SystemExit("An <!--if--> has no <!--end-->.")
    return text


def fill(text: str) -> str:
    def one(m: re.Match[str]) -> str:
        if m[1].startswith("proof "):
            said = next((PROOF[p][m[1][6:]] for p in PROOF if m[1][6:] in PROOF[p]), "")
            return f"> **How it was tested.** {said}." if said else ""
        if m[1] not in NAMES:
            raise SystemExit(f"Nothing is called {{{{{m[1]}}}}}. Look in figures.json and site.toml.")
        value = NAMES[m[1]]
        return f"{value:g}" if isinstance(value, float) else str(value)
    return re.sub(r"\{\{([\w ]+)\}\}", one, choose(text))


def proofs() -> dict[str, dict[str, str]]:
    """How each connector was tested, in its own words: the line `proof = "..."` in its class.

    The connectors in this repository are read first. `proof.json` keeps the last known lines, so the site can be built
    from a branch that doesn't have them yet. QUERION_CODE adds other folders to look in.
    """
    kept = HERE / "proof.json"
    known = json.loads(kept.read_text()) if kept.exists() else {"sources": {}, "channels": {}, "outputs": {}}
    for root in [REPO, *map(Path, filter(None, os.environ.get("QUERION_CODE", "").split(":")))]:
        for part, key in (("sources", "kind"), ("channels", "name"), ("outputs", "kind")):
            for file in sorted((root / "querion" / part).glob("[a-z]*.py")):
                for node in ast.walk(ast.parse(file.read_text())):
                    if isinstance(node, ast.ClassDef):
                        said = {t.id: n.value.value for n in node.body if isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, ast.Constant)
                                for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
                        if said.get("proof") and said.get(key):
                            known[part][said[key]] = str(said["proof"]).rstrip(".")
    draw = REPO / "querion/outputs/draw.py"
    if draw.exists():                       # charts are drawn by functions, so their line stands on its own
        said = re.search(r'^proof = "(.+)"$', draw.read_text(), re.M)
        if said:
            known["outputs"]["chart"] = said[1].rstrip(".")
    kept.write_text(json.dumps(known, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    return known


TITLES = {"postgres": "Postgres", "redshift": "Redshift", "mysql": "MySQL", "mariadb": "MariaDB", "sqlserver": "SQL Server", "sqlite": "SQLite", "duckdb": "DuckDB", "clickhouse": "ClickHouse",
          "snowflake": "Snowflake", "bigquery": "BigQuery", "databricks": "Databricks", "files": "Files", "sheets": "Google Sheets", "stripe": "Stripe", "shopify": "Shopify", "razorpay": "Razorpay",
          "hubspot": "HubSpot", "ga4": "Google Analytics 4", "http": "Any web API", "mcp": "MCP servers", "slack": "Slack", "telegram": "Telegram", "whatsapp": "WhatsApp", "teams": "Microsoft Teams",
          "discord": "Discord", "imessage": "iMessage", "chart": "Charts", "slides": "Slides", "excel": "Excel", "powerbi": "Power BI", "dashboard": "Dashboards"}


def tested(part: str, first: str) -> str:
    lines = PROOF[part]
    order = [k for k in TITLES if k in lines]
    if not order:
        return "Not written down yet."
    return f"| {first} | How it was tested |\n|---|---|\n" + "\n".join(f"| {TITLES[k]} | {lines[k]} |" for k in order)


def results() -> str:
    """Our own test results, from assets/data/results.json. Until real ones are in it, the page says that there are none."""
    data = json.loads((OUT / "assets/data/results.json").read_text())
    if data.get("ready") is not True:
        return "We haven't published results for this version yet. They will appear here, good or bad, after a full run."
    table = data.get("table") or {}
    lines = [data.get("about", ""), ""]
    if table.get("rows"):
        lines += ["| " + " | ".join(table["columns"]) + " |", "|" + "---|" * len(table["columns"]), *("| " + " | ".join(map(str, r)) + " |" for r in table["rows"]), ""]
    if data.get("figures"):
        lines += [f"- **{f['value']}** {f['label']}" for f in data["figures"]] + [""]
    return "\n".join([*lines, f"Measured on {data.get('date', '')} with version {data.get('version', '')}. In brackets: the range that holds the true share in 95 of 100 cases."])


def before() -> str:
    """The version before this one, on the questions that both were asked."""
    data = json.loads((OUT / "assets/data/results.json").read_text()).get("before")
    if not data:
        return "We haven't compared two versions yet."
    return "\n".join(["| " + " | ".join(data["columns"]) + " |", "|" + "---|" * len(data["columns"]), *("| " + " | ".join(r) + " |" for r in data["rows"])])


def drawn(text: str) -> str:
    """Small charts, written out as lists: <ol data-weeks></ol> and <ol data-rows="stock" data-unit=" left"></ol>."""
    lists = {**FIGURES, "festival": [["28 days to 8 November 2026", FIGURES["festival_now"]], ["28 days to 20 October 2025", FIGURES["festival_then"]]]}

    def number(value: float, unit: str) -> str:
        return f"₹{value:,.0f}" if unit == "₹" else f"{value:g}{unit}"

    def one(m: re.Match[str]) -> str:
        rows, unit = lists[m[2] or "weeks"], m[3] or "₹"
        top = max(v for _, v in rows)
        if m[2] is None:
            return f'<ol class="cols"{m[4]}>' + "".join(f'<li style="--v:{v / top:.3f}"><i>{name}</i><span class="vh">: {number(v, unit)}</span></li>' for name, v in rows) + "</ol>"
        return f'<ol class="rows"{m[4]}>' + "".join(f'<li style="--v:{v / top:.3f}"><span>{name}</span><b>{number(v, unit)}</b></li>' for name, v in rows) + "</ol>"
    return re.sub(r'<ol class="(cols|rows)" data-(?:weeks|rows="(\w+)" data-unit="([^"]*)")( aria-label="[^"]*")></ol>', one, text)


def tall_money(text: str) -> str:
    """<b data-tall>₹1,234</b>: the heading face has no rupee sign, so the sign gets a face of its own."""
    return re.sub(r"(<(b|p|h3)[^>]*data-tall[^>]*>)₹", r'\1<span class="cur">₹</span>', text)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", re.sub(r"<[^>]+>|`", "", html.unescape(text)).lower()).strip("-")


def plain(markup: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", markup))).strip()


def quiet_comments(code: str, language: str) -> str:
    """Comments step back a little. Nothing else is coloured."""
    code = html.escape(code, quote=False)
    if language in ("sh", "yaml", "toml", "python", "env"):
        return re.sub(r"(^|\s)(#(?!!).*)$", r'\1<span class="c">\2</span>', code, flags=re.M)
    if language == "sql":
        return re.sub(r"(--.*)$", r'<span class="c">\1</span>', code, flags=re.M)
    return code


md = MarkdownIt("commonmark", {"html": True, "typographer": True}).enable(["table", "smartquotes"])


def fence(self, tokens, i, options, env) -> str:
    token = tokens[i]
    language, _, title = token.info.strip().partition(" ")
    title = title.removeprefix("title=").strip('"')
    title = f"<figcaption>{html.escape(title)}</figcaption>" if title else ""
    body = quiet_comments(token.content.rstrip("\n"), language)
    copy = "" if language == "text" else '<button class="take" type="button"><span role="status">Copy</span></button>'
    return f'<figure class="block">{title}<pre tabindex="0"><code>{body}</code></pre>{copy}</figure>\n'


md.add_render_rule("fence", fence)


def article(source: str) -> tuple[str, list[tuple[int, str, str]]]:
    """Markdown to HTML, with an address on each heading and tables that scroll by themselves."""
    markup = md.render(source)
    heads: list[tuple[int, str, str]] = []
    seen: dict[str, int] = {}

    def head(m: re.Match[str]) -> str:
        key = slug(m[2])
        seen[key] = seen.get(key, 0) + 1
        key = key if seen[key] == 1 else f"{key}-{seen[key]}"
        heads.append((int(m[1]), key, m[2]))
        return f'<h{m[1]} id="{key}">{m[2]}<a class="at" href="#{key}" aria-label="Link to {html.escape(plain(m[2]))}">#</a></h{m[1]}>'

    markup = re.sub(r"<h([23])>(.*?)</h\1>", head, markup)
    markup = re.sub(r"<table>.*?</table>", lambda m: f'<div class="tbl" tabindex="0" role="region" aria-label="Table">{m[0]}</div>', markup, flags=re.S)
    markup = re.sub(r"<blockquote>\s*(.*?)\s*</blockquote>", r'<aside class="mind">\1</aside>', markup, flags=re.S)
    return markup, heads


# ---- the parts every page has ----

THEME = ('<button class="theme" type="button" aria-label="Change the theme"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
         'aria-hidden="true"><circle cx="12" cy="12" r="8.2"/><path d="M12 3.8a8.2 8.2 0 0 1 0 16.4z" fill="currentColor"/></svg></button>')


def header(pages: list[Page], here: str) -> str:
    def link(href: str, text: str, cls: str = "") -> str:
        now = ' aria-current="page"' if href == here else ""
        return f'<a href="{href}"{now}{f" class={cls}" if cls else ""}>{text}</a>'
    links = link("/docs/", "Documentation") + link("/enterprise/", "Enterprise") + link("/changelog/", "Changelog", "wide") + f'<a href="{GITHUB}" class=mid>GitHub</a>'
    return (f'<header class="wrap top"><a class="brand" href="/" aria-label="Querion, home">{MARK}{WORD}</a><nav aria-label="Main">{links}</nav><a class="meet" href="{CALL}">Book a call</a>{THEME}'
            f'<button class="open" type="button" aria-haspopup="dialog">Menu</button></header>\n'
            f'<dialog class="menu" aria-label="Menu"><div class="bar"><a class="brand" href="/" aria-label="Querion, home">{MARK}{WORD}</a>'
            f'<button class="shut" type="button">Close</button></div>{seek("menu")}<nav aria-label="All pages">'
            f'<ul class="first"><li>{link("/", "Home")}</li><li>{link("/docs/", "Documentation")}</li><li>{link("/enterprise/", "Enterprise")}</li><li>{link("/changelog/", "Changelog")}</li><li><a href="{GITHUB}">GitHub</a></li><li><a href="{CALL}">Book a call</a></li></ul>'
            f'{rail(pages, here)}</nav></dialog>\n')


def seek(where: str) -> str:
    return (f'<div class="seek"><label for="seek-{where}">Search the documentation</label><input id="seek-{where}" type="search" autocomplete="off" spellcheck="false" '
            f'role="combobox" aria-expanded="false" aria-controls="found-{where}" aria-autocomplete="list" placeholder="Search"><kbd aria-hidden="true">/</kbd>'
            f'<div class="found" id="found-{where}" role="listbox" aria-label="Results" hidden></div><p class="vh" role="status"></p></div>')


def rail(pages: list[Page], here: str) -> str:
    out, group = "", None
    for page in pages:
        if page.group != group:
            out += ("</ul></div>" if group else "") + f"<div><h2>{page.group}</h2><ul>"
            group = page.group
        out += f'<li><a href="{page.url}"{" aria-current=page" if page.url == here else ""}>{page.short}</a></li>'
    return out + "</ul></div>"


def footer(pages: list[Page], call: bool = True) -> str:
    known = {p.name: p.url for p in pages}

    def column(title: str, rows: list[tuple[str, str]]) -> str:
        return f"<div><h2>{title}</h2><ul>" + "".join(f'<li><a href="{href}">{text}</a></li>' for text, href in rows) + "</ul></div>"
    product = [("What it does", "/#works"), ("Install it", "/#install"), ("Enterprise", "/enterprise/"), ("Test results", known["test-results"]), ("Changelog", "/changelog/")]
    reading = [("Installation", known["installation"]), ("Your first question", known["first-question"]), ("Settings", known["settings"]),
               ("Safety", known["safety"]), ("Questions people ask", known["questions"])]
    apps = [("Data sources", known["sources"]), ("Slack", known["slack"]), ("Telegram", known["telegram"]), ("WhatsApp", known["whatsapp"]), ("Microsoft Teams", known["teams"])]
    family = "".join(f'<li><a href="{href}">{name}</a></li>' for name, href, _ in FAMILY)
    ask = ('<div class="last"><p>Free and open source.<br>Runs on your Mac or any server.</p>' + copy_line(SITE["install"]) + "</div>") if call else ""
    return (f'<footer class="foot"><div class="wrap">{ask}<div class="lists">{column("Product", product)}{column("Documentation", reading)}{column("Sources and apps", apps)}'
            f'<div class="kin"><h2>Also from Velofy</h2><ul>{family}</ul></div></div>'
            f'<p class="legal"><span>MIT licence. Made by <a href="https://velofy.co/">Velofy</a> in Delhi.</span><span><a href="{GITHUB}">Source code</a><a href="{GITHUB}/issues">Report a problem</a>'
            f'<a href="{known["pictures"]}">Pictures</a></span></p></div><div class="plate" aria-hidden="true">{BIG_WORD}<canvas></canvas></div></footer>')


def copy_line(command: str) -> str:
    return f'<div class="get"><button class="copy" type="button"><code>{html.escape(command)}</code><span role="status">Copy</span></button></div>'


def frame(*, path: str, title: str, about: str, body: str, pages: list[Page], css: tuple[str, ...] = (), js: tuple[str, ...] = (), data: dict | None = None,
          kind: str = "", hidden: bool = False, call: bool = True) -> str:
    link = URL + path
    e = lambda s: html.escape(s, quote=True)
    sheets = "".join(f'<link rel="stylesheet" href="/assets/css/{n}.css">' for n in ("site", *css))
    scripts = "".join(f'<script type="module" src="/assets/js/{n}.js"></script>' for n in ("site", "plate", *js))
    ld = f'<script type="application/ld+json">{json.dumps(data, ensure_ascii=False)}</script>\n' if data else ""
    robots = '<meta name="robots" content="noindex">\n' if hidden else f'<link rel="canonical" href="{link}">\n'
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(about)}">
{robots}<meta property="og:type" content="website"><meta property="og:site_name" content="Querion by Velofy"><meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(about)}"><meta property="og:url" content="{link}"><meta property="og:image" content="{URL}/og.png"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630"><meta property="og:image:alt" content="The word Querion beside a Sibyl printed in gold dots">
<meta name="twitter:card" content="summary_large_image">
<meta name="theme-color" content="#faf9f5" media="(prefers-color-scheme: light)"><meta name="theme-color" content="#0d0c0a" media="(prefers-color-scheme: dark)">
<link rel="icon" href="/favicon.ico?v=2" sizes="32x32"><link rel="icon" href="/favicon.svg?v=2" type="image/svg+xml"><link rel="apple-touch-icon" href="/apple-touch-icon.png?v=2">
<link rel="preload" href="/fonts/schibsted.woff2" as="font" type="font/woff2" crossorigin><link rel="preload" href="/fonts/sofia-condensed.woff2" as="font" type="font/woff2" crossorigin>
<script src="/assets/js/theme.js"></script>
{sheets}
<noscript><style>[role=tabpanel][hidden]{{display:block!important}}[role=tablist],.theme,.open,.take,.seek,.proof,.stage,.oracle canvas{{display:none!important}}.room{{grid-column:1/-1;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr))!important}}.room>div{{grid-area:auto!important;display:flex!important}}.oracle .print{{background:url(/assets/img/sibyl.webp) 50% 0/cover}}</style></noscript>
{ld}</head>
<body{f' class="{kind}"' if kind else ""}>
<a class="skip" href="#main">Skip to the content</a>
{header(pages, path)}{body}
{footer(pages, call)}
{scripts}
</body>
</html>
"""


# ---- the documentation ----

def curly(text: str) -> str:
    return re.sub(r"(?<=\w)'(?=\w)", "\u2019", text)


class Page:
    def __init__(self, path: Path) -> None:
        head, _, self.text = path.read_text().partition("\n---\n")
        self.meta = tomllib.loads(head)
        self.name = path.stem.split("-", 1)[1]
        self.url = "/docs/" if self.name == "index" else f"/docs/{self.name}/"
        self.title, self.about, self.group = curly(self.meta["title"]), curly(self.meta["about"]), self.meta["group"]
        self.short = self.meta.get("short", self.title)

    @property
    def shown(self) -> bool:
        return all(str(SITE[k]) in v.split(",") for k, v in self.meta.get("when", {}).items())


def crown(page: Page) -> str:
    art = page.meta["art"]
    return (f'<div class="crown"><div class="wrap"><div><h1>{fill(page.title)}</h1><p class="lede">{fill(page.about)}</p></div></div>'
            f'<div class="print"><canvas data-src="/assets/img/docs/{art["file"]}.webp" data-focus="{art.get("focus", ".5 .3")}" {"data-whole" if art.get("whole") else 'data-clear="1"'} aria-hidden="true"></canvas></div></div>')


def reading(page: Page, pages: list[Page]) -> tuple[str, list[dict]]:
    markup, heads = article(fill(page.text))
    i = pages.index(page)
    before, after = pages[i - 1] if i else None, pages[i + 1] if i + 1 < len(pages) else None
    toc = "".join(f'<li><a href="#{key}">{plain(text)}</a></li>' for level, key, text in heads if level == 2)
    toc = f'<nav class="toc" aria-label="On this page"><h2>On this page</h2><ul>{toc}</ul></nav>' if toc.count("<li>") > 1 else ""
    turn = '<nav class="turn" aria-label="Next and previous page">' + (f'<a rel="prev" href="{before.url}"><span>Previous</span>{before.title}</a>' if before else "<span></span>") + (
        f'<a rel="next" href="{after.url}"><span>Next</span>{after.title}</a>' if after else "") + "</nav>"
    art = page.meta["art"]
    source = f"{GITHUB}/edit/main/docs/_source/pages/{page.meta['file']}"
    body = (f'<main id="main" class="docs">{crown(page)}'
            f'<div class="wrap book"><aside class="side">{seek("side")}<nav aria-label="Documentation">{rail(pages, page.url)}</nav></aside>'
            f'<article>{markup}{turn}<p class="end"><a href="{source}">Correct this page</a><span>Picture: {art["by"]}</span></p></article>{toc}</div></main>')
    index = [{"u": page.url, "p": plain(page.short), "g": page.group, "h": "", "t": plain(fill(page.about))}]
    parts = re.split(r'<h[23] id="([^"]+)">(.*?)<a class="at".*?</a></h[23]>', markup)
    if plain(parts[0]):
        index[0]["t"] += " " + plain(parts[0])
    for key, head, text in zip(parts[1::3], parts[2::3], parts[3::3]):
        index.append({"u": f"{page.url}#{key}", "p": plain(page.short), "g": page.group, "h": plain(head), "t": plain(text)})
    return body, index


def write(path: str, text: str) -> None:
    file = OUT / path
    file.parent.mkdir(parents=True, exist_ok=True)
    if not file.exists() or file.read_text() != text:
        file.write_text(text)


def main() -> None:
    every = []
    for path in sorted((HERE / "pages").glob("*.md")):
        page = Page(path)
        page.meta["file"] = path.name
        every.append(page)
    pages = [p for p in every if p.shown and p.group]
    apart = [p for p in every if p.shown and not p.group]
    for page in every:
        if not page.shown and (gone := OUT / page.url.strip("/") / "index.html").exists():
            gone.unlink()
            gone.parent.rmdir()

    software = {"@type": "SoftwareApplication", "@id": URL + "/#querion", "name": "Querion", "url": URL + "/", "description": SITE["about"], "applicationCategory": "BusinessApplication",
                "operatingSystem": "macOS, Linux", "softwareVersion": SITE["version"], "license": "https://opensource.org/license/mit", "image": URL + "/querion-logo.png",
                "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"}, "sameAs": [GITHUB], "publisher": {"@type": "Organization", "name": "Velofy", "url": "https://velofy.co/"}}
    groups: dict[str, list[Page]] = {}
    for p in pages:
        groups.setdefault(p.group, []).append(p)
    NAMES["contents"] = '<div class="all">\n' + "".join(f'<div><h3 class="g">{g}</h3><ul>' + "".join(f'<li><a href="{p.url}">{p.title}</a></li>' for p in ps if p.name != "index") + "</ul></div>" for g, ps in groups.items()) + "\n</div>"
    where = {p.name: p for p in [*pages, *apart]}
    NAMES["credits"] = "| Page | Picture | Rights |\n|---|---|---|\n| Home | [Domenichino, A Sibyl, 1622, The Wallace Collection](https://commons.wikimedia.org/wiki/File:Domenichino_(1581-1641)_-_A_Sibyl_-_P131_-_The_Wallace_Collection.jpg) | Public domain |\n| Enterprise | A temple with the sun behind it, drawn for this page | Ours, MIT |\n" + "\n".join(
        f"| {where[n].short} | [{c['by']}]({c['page']}) | {c['licence']} |" for n, c in CREDITS.items() if n in where)

    home = tall_money(drawn(fill((HERE / "home.html").read_text())))
    write("index.html", frame(path="/", title=SITE["title"], about=SITE["about"], body=home, pages=pages, css=("home",), js=("ask", "sibyl", "scenes"), kind="home", call=False,
                              data={"@context": "https://schema.org", "@graph": [software, {"@type": "WebSite", "name": "Querion", "url": URL + "/"}]}))

    about = "A data analyst that hunts through your live data, finds what changed and why, and hands you the report. In your cloud, or with a model hosted inside your own network. Book a call."
    company = fill((HERE / "enterprise.html").read_text())
    write("enterprise/index.html", frame(path="/enterprise/", title="Querion Enterprise: it hunts, you decide", about=about, body=company, pages=pages, css=("enterprise",), js=("sibyl", "hunt"), kind="firm", call=False,
                                         data={"@context": "https://schema.org", "@graph": [{"@type": "WebPage", "name": "Querion Enterprise", "description": about, "url": URL + "/enterprise/", "about": {"@id": URL + "/#querion"}}]}))

    index: list[dict] = [{"u": "/enterprise/", "p": "Enterprise", "g": "Product", "h": "", "t": plain(re.sub(r"<pre.*?</pre>", " ", company, flags=re.S))}]
    for page in pages:
        body, found = reading(page, pages)
        index += found
        crumbs = [{"@type": "ListItem", "position": 1, "name": "Querion", "item": URL + "/"}, {"@type": "ListItem", "position": 2, "name": "Documentation", "item": URL + "/docs/"}]
        if page.name != "index":
            crumbs.append({"@type": "ListItem", "position": 3, "name": plain(page.title), "item": URL + page.url})
        data: list[dict] = [{"@type": "TechArticle", "headline": plain(page.title), "description": plain(fill(page.about)), "url": URL + page.url, "about": {"@id": URL + "/#querion"}},
                            {"@type": "BreadcrumbList", "itemListElement": crumbs}]
        if page.meta.get("faq"):
            asked = re.split(r"^## (.+)$", fill(page.text), flags=re.M)[1:]
            data.append({"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": plain(md.render(a))}} for q, a in zip(asked[::2], asked[1::2])]})
        write(page.url.strip("/") + "/index.html", frame(path=page.url, title=f"{plain(page.title)} | Querion", about=plain(fill(page.about)), body=body, pages=pages, css=("docs",),
                                                         js=("sibyl", "docs"), kind="inner", data={"@context": "https://schema.org", "@graph": data}))
    for page in apart:                                  # pages outside the documentation: changelog and 404
        markup, _ = article(fill(page.text))
        path = page.meta["path"]
        body = f'<main id="main">{crown(page)}<div class="wrap book apart"><article>{markup}<p class="end"><span>Picture: {page.meta["art"]["by"]}</span></p></article></div></main>'
        if page.name == "404":
            body = body.replace('<main id="main"', f'<main id="main" data-pages="{" ".join(p.name for p in pages)}"')
        write(path.strip("/") + ("" if path.endswith(".html") else "/index.html"), frame(path=path, title=f"{page.title} | Querion", about=page.about, body=body, pages=pages, css=("docs",),
                                                                                         js=("sibyl", *(("gone",) if page.name == "404" else ())), kind="inner", hidden=page.meta.get("hidden", False)))
    write("assets/js/index.js", "// Written by docs/_source/build.py: the text of every documentation page, for the search.\nexport default " + json.dumps(index, ensure_ascii=False, separators=(",", ":")) + ";\n")
    write("assets/js/functions.js", functions())

    urls = ["/", "/enterprise/", *(p.url for p in pages), *(p.meta["path"] for p in apart if not p.meta.get("hidden"))]
    write("sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n' + "".join(
        f"  <url>\n    <loc>{URL}{u}</loc>\n    <lastmod>{SITE['date_iso']}</lastmod>\n" + (f"    <image:image><image:loc>{URL}/og.png</image:loc></image:image>\n" if u == "/" else "") + "  </url>\n"
        for u in urls) + "</urlset>\n")
    write("robots.txt", f"User-agent: *\nAllow: /\n\nSitemap: {URL}/sitemap.xml\n")
    write("llms.txt", fill((HERE / "llms.txt").read_text()).rstrip() + "\n\n" + "\n\n".join(
        f"## {g}\n\n" + "\n".join(f"- [{plain(p.title)}]({URL}{p.url}): {plain(fill(p.about))}" for p in ps) for g, ps in groups.items()) + f"\n\n## Source\n\n- [anishfyi/querion]({GITHUB})\n")
    write("setup.md", fill((HERE / "setup.md").read_text()))
    if (REPO / "install.sh").exists():
        write("install.sh", (REPO / "install.sh").read_text())
    print(f"{len(pages) + len(apart) + 2} pages, {len(index)} parts in the search")


def functions() -> str:
    """The list of functions that only calculate, straight from the check itself, for the copy on the home page."""
    file = REPO / "querion/guard/sql.py"
    kept = OUT / "assets/js/functions.js"
    if not file.exists():
        return kept.read_text() if kept.exists() else "export default new Set();\n"
    words = re.search(r'_CALCULATES = frozenset\("""(.*?)"""', file.read_text(), re.S)
    if not words:
        return kept.read_text() if kept.exists() else "export default new Set();\n"
    names = sorted(set(words[1].split()) - {"crosstab"})
    return "// Written by docs/_source/build.py from querion/guard/sql.py: functions that only calculate.\nexport default new Set('" + " ".join(names) + "'.split(' '));\n"


PROOF = proofs()
CREDITS = json.loads((HERE / "credits.json").read_text())
NAMES |= {
    "install": SITE["install"], "results": results(), "before": before(),
    "proof_sources": tested("sources", "Source"), "proof_channels": tested("channels", "App"), "proof_files": tested("outputs", "File"),
    "chert_prices": "The first 24 hours cost $0, a shared line $25 a month and a line of your own $250 a month ([Chert's prices](https://chert.dev/pricing), read on 24 December 2026).",
    "call_about": "Call your data and see the chart while you talk." if SITE["calls"] == "on" else "Soon you can call your data and see the chart while you talk. This is how it will work.",
}


if __name__ == "__main__":
    sys.exit(main())
