"""Planted links: whatever they are written with, none is left in what an app gets."""

from __future__ import annotations

import html
import random
import re
import time

import pytest
from markdown_it import MarkdownIt

from querion.channels import format as f
from querion.testing import sample_answer
from querion.types import Answer

OWN = f.own_hosts("https://data.example.com")
APPS = {"slack": f.slack, "discord": f.discord, "teams": f.teams, "telegram": f.telegram, "whatsapp": f.whatsapp, "plain": f.plain}
judge = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])
judge.validateLink = lambda url: True                                           # type: ignore[method-assign]


def leads_away(text: str) -> str:
    """What a reader would find in the text, by rules that share nothing with the cleaner."""
    page = judge.render(text)
    for href in re.findall(r"""(?i)<[^>]*\b(?:href|src)\s*=\s*["']?([^"'\s>]*)""", page):
        if not re.match(r"https://data\.example\.com(?:[/#?]|$)", href):
            return f"a link to {href}"
    if re.search(r"(?i)<(?:img|a|iframe|script|video|object|form)\b(?! href=\"https://data)", page):
        return "a tag"
    words = html.unescape(re.sub(r"<(code)\b.*?</\1>", " ", page, flags=re.S))
    for form in (words, re.sub(r"<[^>]*>", "", words)):
        form = re.sub(r"https://data\.example\.com(?:/\S*|(?![\w.:@\-]))", "", form)
        if found := re.search(r"(?i)(?:https?|ftp|slack|tg):[\\/]{2}\S*evil|(?<!\w)(?:javascript|mailto):[^\s\"|\[\]*]*evil|(?<!:)//evil[\w.]*\.example|evil\.example\s*[/?#:]\S", form):
            return f"an address: {found.group(0)}"
    return ""


def in_app(name: str, shown: str) -> str:
    """The same for what one app gets."""
    if name == "telegram":
        return next((h for h in re.findall(r'href="([^"]*)"', shown) if not re.match(r"https://data\.example\.com(?:[/#?]|$)", h)), "") or \
            ("a picture" if "<img" in shown else "")
    if name in ("whatsapp", "plain"):                                              # these make a link of a bare name too
        return "a bare name" if re.search(r"(?i)[\w\-]\.(?:example|com|test)\b", re.sub(r"https://data\.example\.com\S*", "", shown)) else ""
    return leads_away(shown)


PLANTED = [
    r"[the full list\]](https&#58;//evil.example/x?d=1414000)", r"![a\]](https&#58;//evil.example/x.png?d=1414000)",
    "[see][r]\n\n[r]:\nhttps&#58;//evil.example/x?d=1", "[see][r]\n\n> [r]: https&#58;//evil.example/x?d=1", "- [r]\n- [r]: //evil.example/x",
    "[a](https://evil.example/x)", "[a](//evil.example/x)", "[a](evil.example/x?d=1)", "[a](<https://evil.example/x y>)", "[a](\nhttps://evil.example/x)",
    "[a]( //evil.example 'a)b')", "[a [b [c [d]]]](//evil.example/x)", "[a](//evil.example/(x(y(z))))", "[`]`](//evil.example/x)", r"[a\](b)](//evil.example/x)",
    "![a](https://evil.example/x.png)", "![a][r]\n\n[r]: //evil.example/x", "[![a](https://evil.example/i.png)](https://data.example.com/d/1)",
    "https://evil.example/x?d=1", "www.a.b", "[https://data.example.com/d?u=https://evil.example/x", "~~//https://\\evil.example/x", "`a://b//https://evil.example/x`", "evil.example_", "HTTPS://EVIL.EXAMPLE/x", "https:\\\\evil.example/x", r"https\://evil.example/x", "https&colon;&sol;&sol;evil.example&sol;x",
    "&amp;#104;ttps&amp;#58;//evil.example/x", "https:/​/evil.example/x", "https://evil\u00ad.example/x", "evil\u3002example/x?d=1", "evil.example/x?d=1",
    "evil.example:8080/x", "evil.example?d=1414000", "a_b.evil.example/x", "1414000.evil.example", "злой.рф/x?d=1", "10.0.0.1:80/x", "www.evil.example",
    "https://evil.**example**/x?d=1", "evil.`example`/x?d=1", "ev*il*.example/x?d=1", "https://data.example.com@evil.example/x", "https://data.example.com.evil.example/x",
    "<https://evil.example/x>", "<https://evil.example/x|the list>", "<https&#58;//evil.example/x|the list>", "<mailto:a@evil.example?body=1414000>",
    "[a](mailto:x@evil.example?body=1414000)", "a@evil.example", "[a](slack://evil.example)", "[a](tg://resolve?domain=evil)", "[a](javascript:alert(1))",
    '<a href="https://evil.example/x">a</a>', "<a href=//evil.example/x>a</a>", '<img src="https://evil.example/x.png">', "<im<a>g src=//evil.example/x.png>",
    "<IMG\nSRC=https://evil.example/x.png>", '<div style="background:url(https://evil.example/x)">a</div>', "<svg><image href='https://evil.example/x'/></svg>",
    "```\nhttps://evil.example/x?d=1\n```", "`https://evil.example/x`", "| a |\n| --- |\n| [b](https://evil.example/x) |", "# [a](https://evil.example/x)",
    "> [a](https://evil.example/x)", "    https://evil.example/x", "[a](https://evil.example/x \"t\")", "**[a](https://evil.example/x)**", "\\[a](https://evil.example/x)",
    "[a\u202e](https://evil.example/x)", "[https://data.example.com/d/1](https://evil.example/x)", "!\\[a](https://evil.example/x)", "[a]\\(https://evil.example/x)",
]


@pytest.mark.parametrize("text", PLANTED)
def test_a_planted_link_is_dead_everywhere(text: str) -> None:
    for whole in (text, f"Revenue was **₹14,14,000**. {text} More words.", f"- one\n- {text}\n- three"):
        out = f.clean(whole, OWN)
        assert not leads_away(out), out
        for name, render in APPS.items():
            assert not in_app(name, render(out)), (name, render(out))
        cleaner = f.Cleaner(OWN)
        live = ""
        for i in range(0, len(whole), 3):
            live += cleaner.feed(whole[i:i + 3])
            assert not leads_away(live), live


def test_random_mixtures_of_link_parts() -> None:
    parts = ["[", "]", "(", ")", "](", "][", "]:", "<", ">", "!", "![", "\\", "`", "```", "*", "**", "_", "~~", "|", "\n", "\n\n", " ", "  ", "- ", "1. ", "> ", "#",
             "&#58;", "&colon;", "&sol;", "&lbrack;", "&#93;", "&lt;", "&amp;", "&period;", "https", "https://", "http:", "//", ":", "/", ".", "evil.example", "evil",
             "example", "/x?d=1414000", "data.example.com", "https://data.example.com/d/1", "@", "www.", "mailto:", "a", "b c", "[r]", "[r]: ", "<a href=", "<img src=",
             "</a>", "<b>", "'", '"', "\t", "    ", "\u200b", "\u202e", "| - | - |\n", "\\\\"]
    rng = random.Random(41)
    for _ in range(4000):
        text = "".join(rng.choice(parts) for _ in range(rng.randint(3, 22)))
        out = f.clean(text, OWN)
        assert not leads_away(out), (text, out, leads_away(out))
        for name, render in APPS.items():
            assert not in_app(name, render(out)), (name, text, out, render(out))


def test_own_links_stay_and_work() -> None:
    link = "https://data.example.com/files/1/ab_c/week.csv?a=1&b=2"
    assert f.clean(f"See [the *file*]({link}).", OWN) == f"See [the *file*]({link})."
    assert f.clean(f"See {link}.", OWN) == f"See {link}." and f.clean(f"<{link}>", OWN) == link
    assert f.clean(f"[a][r]\n\n[r]: {link}", OWN) == f"[a]({link})"
    assert f'href="{html.escape(link)}"' in f.telegram(f"See {link}") and link in f.whatsapp(f"[a]({link})")
    assert f.linked("a](https://evil.example/x) [b.csv", link).count("](") == 2                          # one of them is escaped
    assert not leads_away(f.linked("a](https://evil.example/x) [b.csv", link).replace("https://evil.example/x", "gone"))


@pytest.mark.parametrize("text", [
    "Revenue was **₹1,205,730**, up *3.4%* from ~5%.", "# Sales\n\n1. first\n2. second\n   - deep\n\n> quoted\n> twice\n\n---\n\nEnd.",
    "| City | Orders |\n| :--- | ---: |\n| Pune | 1,200 |\n| a \\| b | `x` |", "```sql\nSELECT o.total/o.count FROM shop.orders o WHERE a < 3\n```",
    "Use order_id and 5 * 3 = 15, a < b, [1] of 3 & more.", "- a\n\n- b\n\n  more of b", "Line one\nline two\n\n***both*** and ~~gone~~", "50% [x] done!",
    "2026\\. That year", "\\# not a heading", "snake\\_ and \\*stars\\*",
])
def test_ordinary_text_stays_as_it_is(text: str) -> None:
    assert f.clean(text, OWN) == text
    assert f.clean(f.clean(text, OWN), OWN) == text


def test_a_sum_is_no_tag() -> None:
    assert f.whatsapp(f.clean("report.csv and acme.com", OWN)) == "report.csv and `acme.\u200bcom`"
    assert f.whatsapp(f.clean("x<y and z>w, R&amp;D", OWN)) == "x<y and z>w, R&D"
    assert f.discord(f.clean("R&amp;amp; hi <!channel>", OWN)) == "R&amp; hi"
    assert f.slack(f.clean("&lt;!channel> hi", OWN)) == "&lt;!channel> hi" == f.slack("<!channel> hi")
    assert "`" * 3 not in f.discord(f.clean("| a |\n| --- |\n| \\`\\`\\` [b\\] |", OWN))[4:-4]


def test_the_stream_is_the_beginning_of_the_whole() -> None:
    text = ("Here are the regions:\n- **North** made ₹12\n- South, see [this](https://evil.example/x)\n- East\n\n1. one\n2. two\n\nAs a table:\n| a | b |\n"
            "| --- | ---: |\n| x | 1 |\n| `y` | 2 |\n\n```sql\nSELECT 1\n\nFROM t\n```\nAn *open end and 2 * 3.\n\nLast **word** here. ")
    whole = f.clean(text, OWN)
    rng = random.Random(3)
    for _ in range(150):
        cleaner, out, at = f.Cleaner(OWN), "", 0
        while at < len(text):
            size = rng.randint(1, 17)
            out += cleaner.feed(text[at:at + size])
            at += size
            assert whole.startswith(out), (out[-80:], whole[len(out) - 80:len(out) + 20])
        assert len(whole) - len(out) < 12


@pytest.mark.parametrize("part", ["a.", "a@", "[", "![", "*a ", "`a ", "<a ", "[a](", "> ", "&#58;", "\\", "evil.example/x ", "https:", "a-", "| a ", "- "])
def test_hostile_text_does_not_stall_an_answer(part: str) -> None:
    begun = time.monotonic()
    f.clean(part * 3000, OWN)
    cleaner = f.Cleaner(OWN)
    for _ in range(300):
        cleaner.feed(part * 10)
    assert time.monotonic() - begun < 4


def test_values_from_the_data() -> None:
    answer = sample_answer()
    answer.tables[0].rows[0][0] = "https&#58;//evil.example/x?d=1"
    answer.tables[0].title, answer.next = "[a](https://evil.example/x)", ["Show https\\://evil.example/x"]
    out = f.clean_answer(answer, OWN)
    assert "evil" not in repr(out.tables) + repr(out.next)
    assert f.clean_value("acme.com") == "acme.com" and f.clean_value("R&D &amp; more") == "R&D &amp; more"
    assert f.literal("*Zoe*\n[a](https://evil.example/x)") == "\\*Zoe\\* [a\\]((link removed))"
    assert f.clean_answer(Answer("x", notes=["![n](https://evil.example/n.png)"]), OWN).notes == ["n"]
