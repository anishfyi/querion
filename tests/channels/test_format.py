"""What leaves for a chat app: no strangers' links, the app's own marks, and parts that fit."""

from __future__ import annotations

import datetime as dt
import random
import re
import time

import pytest

from querion.channels import format as f
from querion.testing import sample_answer, sample_table
from querion.types import Answer, Table
from tests.pace import SLOWER

OWN = f.own_hosts("https://data.example.com")


@pytest.mark.parametrize(("text", "expected"), [
    ("See [the page](https://evil.test/a?x=1) now", "See the page now"),
    ("See [the page](https://data.example.com/d/1) now", "See [the page](https://data.example.com/d/1) now"),
    ("Go to https://evil.test/pay.", "Go to (link removed)."),
    ("Open https://data.example.com/d/1.", "Open https://data.example.com/d/1."),
    ("![chart](https://evil.test/p.png?d=secret)", "chart"),
    ("[![x](https://evil.test/i.png)](https://evil.test/)", "x"),
    ("<https://evil.test/x>", "(link removed)"),
    ('<a href="https://evil.test">Pay</a> now', "Pay now"),
    ('<img src="https://evil.test/x.png">Total', "Total"),
    ("[a](https://data.example.com@evil.test/)", "a"),
    ("[a](https://data.example.com.evil.test/)", "a"),
    ("[a](https&#58;//evil.test/)", "a"),
    ("[a](//evil.test/x)", "a"),
    ("[a](javascript:alert(1))", "a"),
    ("[a](<https://evil.test/b c>)", None),
    ("[a](https://evil.test/ \"title\") b", "a b"),
    ("www.evil.test/login today", "(link removed) today"),
    ("evil.com/login today", "(link removed) today"),
    ("tg://resolve?domain=x and slack://open", "(link removed) and (link removed)"),
    ("The top site is acme.com.", "The top site is `acme.com`."),
    ("Mail priya@acme.com", "Mail `priya@acme.com`"),
    ("Read shop.orders for 1.5 days, e.g. now", "Read `shop.orders` for 1.5 days, e.g. now"),
    ("It rose 3.4% to ₹1,205,730.50", "It rose 3.4% to ₹1,205,730.50"),
    ("a < b and c > d", "a < b and c > d"),
])
def test_links_lead_only_home(text: str, expected: str | None) -> None:
    out = f.clean(text, OWN)
    if expected is not None:
        assert out == expected
    assert "evil.test" not in out and "evil.com" not in out


def test_reference_links_lose_their_target() -> None:
    out = f.clean("Read [this][1].\n\n[1]: https://evil.test/x\nEnd", OWN)
    assert "evil" not in out and out.endswith("End")


def test_every_link_goes_without_an_own_address() -> None:
    assert f.own_hosts("") == frozenset()
    assert f.clean("[a](https://data.example.com/)", ()) == "a"


LONG = ("Revenue was **₹1,205,730**, see [the page](https://evil.test/a?b=c) and [ours](https://data.example.com/d/1).\n\n"
        "| Week | Revenue |\n| --- | ---: |\n| 26 Oct | 138,370 |\n\n```sql\nSELECT a FROM shop.orders WHERE x < 3\n```\n"
        "Then `a b` and https://evil.test/z or acme.com, [1] of 3.\n\n[x]: https://evil.test/ref\nDone. <b>Bold</b> ")


def test_streamed_text_is_the_same_as_the_whole() -> None:
    rng = random.Random(7)
    for _ in range(200):
        cleaner, out, at = f.Cleaner(OWN), "", 0
        while at < len(LONG):
            size = rng.randint(1, 14)
            out += cleaner.feed(LONG[at:at + size])
            assert "evil.test" not in out
            at += size
        whole = f.clean(LONG, OWN)
        assert whole.startswith(out)
        assert len(whole) - len(out) < 12


def test_streaming_does_not_wait_for_a_bracket_that_never_closes_for_long_answers() -> None:
    cleaner = f.Cleaner(OWN)
    out = cleaner.feed("Look at [this. " + "word " * 800)
    assert "Look at" in out


@pytest.mark.parametrize("limit", [120, 700, 2000, 4096])
def test_split_keeps_every_word_and_the_limit(limit: int) -> None:
    text = "\n\n".join([
        "First paragraph with a few words. And a second sentence here.", "- one\n- two\n- three",
        "```sql\n" + "\n".join(f"SELECT {i} FROM orders" for i in range(80)) + "\n```",
        "| a | b |\n| --- | --- |\n" + "\n".join(f"| row {i} | {i * 7} |" for i in range(90)), "word " * 900, "x" * 900])
    parts = f.split(text, limit)
    assert all(0 < len(p) <= limit for p in parts)
    for part in parts:
        assert part.count("```") % 2 == 0
    joined = " ".join(parts)
    for i in range(80):
        assert f"SELECT {i} FROM orders" in joined
    for i in range(90):
        assert f"| row {i} |" in joined
    assert len(re.findall(r"\bword\b", joined)) == 900 and joined.replace(" ", "").count("x" * 100) >= 1


def test_split_prefers_paragraphs() -> None:
    assert f.split("One.\n\nTwo.\n\nThree.", 12) == ["One.\n\nTwo.", "Three."]


def test_parts_fit_after_escaping() -> None:
    text = "<<<>>> & " * 700
    out = f.parts(text, 1000, f.telegram)
    assert all(len(p) <= 1000 for p in out) and len(out) > 5


def test_parts_do_not_crumble() -> None:
    text = "\n\n".join(f"Paragraph {i} & <more> " + "word " * 80 for i in range(200))
    out = f.parts(text, 30_000, f.telegram)
    assert len(out) <= 6 and all(f"Paragraph {i} " in " ".join(out) for i in range(200))


def test_a_long_stream_stays_quick() -> None:
    text = "\n\n".join(f"Paragraph {i} see [x](https://evil.test/{i}) and `a b` " + "word " * 80 for i in range(200))
    cleaner, begun = f.Cleaner(OWN), time.monotonic()
    out = "".join(cleaner.feed(text[i:i + 20]) for i in range(0, len(text), 20))
    assert time.monotonic() - begun < 2 * SLOWER
    assert f.clean(text, OWN).startswith(out) and len(out) > 80_000


def test_whatsapp_marks() -> None:
    out = f.whatsapp("# Sales\n\nRevenue was **₹1,205,730**, *up* ~~down~~.\n\n- one\n- two\n  - deep\n\n1. first\n2. second\n\n> quoted")
    assert out == "*Sales*\n\nRevenue was *₹1,205,730*, _up_ ~down~.\n\n- one\n- two\n  - deep\n\n1. first\n2. second\n\n> quoted"


def test_whatsapp_table_is_narrow() -> None:
    out = f.whatsapp("| City | Orders |\n| --- | ---: |\n| Bengaluru and the whole district around it | 12,040 |\n| Pune | 900 |")
    assert out.startswith("```") and max(len(line) for line in out.split("\n")) <= 34
    assert "12,040" in out and re.search(r"Pune +900", out)


def test_plain_has_no_marks() -> None:
    out = f.plain("## Sales\n\n**Up** 3% in `shop`, see [the page](https://data.example.com/d)."
                  "\n\n| City | Orders |\n|---|---|\n| Pune | 900 |")
    assert out == "Sales\n\nUp 3% in shop, see the page: https://data.example.com/d.\n\nPune: 900"


def test_telegram_uses_only_listed_tags() -> None:
    out = f.telegram("# A\n\nB **c** _d_ ~~e~~ `f` & <script>\n\n"
                     "| x | y |\n| :-- | --: |\n| 1 | 2 |\n\n- l\n\n```sql\nSELECT 1 < 2\n```\n\n---\n")
    tags = set(re.findall(r"</?([a-z0-9]+)", out))
    assert tags <= {"h1", "p", "strong", "em", "s", "code", "table", "tr", "th", "td", "ul", "li", "pre", "hr", "br"}
    assert "&lt;script&gt;" in out and '<td align="right">2</td>' in out and "1 &lt; 2" in out


def test_teams_keeps_dollars_and_slack_does_not_shout() -> None:
    assert f.teams("From $100 to $200, `$x`") == "From \\$100 to \\$200, `$x`"
    assert f.slack("Hi <!channel> <@U1> a < b") == "Hi &lt;!channel> &lt;@U1> a < b"


def test_discord_draws_tables() -> None:
    out = f.discord("Before\n\n| a | b |\n|---|---|\n| x | 1,200 |\n| y | 30 |\n\nAfter")
    assert "```\n" in out and "|" not in out and "After" in out and re.search(r"y +30", out)


def test_values_read_like_people_write_them() -> None:
    values = (1234567, 1234.5, -2.0, None, True, dt.date(2026, 10, 26), dt.datetime(2026, 10, 26), dt.datetime(2026, 10, 26, 9, 5))
    assert [f.show(v) for v in values] == \
        ["1,234,567", "1,234.5", "-2", "-", "yes", "26 Oct 2026", "26 Oct 2026", "26 Oct 2026, 09:05"]
    assert (f.show(-1200, "₹"), f.show(4.25, "%"), f.show(12, "orders")) == ("-₹1,200", "4.25%", "12 orders")


def test_narrow_says_what_is_left_out() -> None:
    table = Table(["day", "city", "note", "orders", "revenue"], [["a", "b", "c", 1, 2.5]] * 30)
    small, note = f.narrow(table, columns=3, rows=8)
    assert small.columns == ["day", "orders", "revenue"] and len(small.rows) == 8
    assert note == "22 more rows and 2 more columns. Ask for a spreadsheet to get them all."
    assert max(len(line) for line in f.grid(small, 34).split("\n")) <= 34


def test_tables_to_show() -> None:
    answer = sample_answer()
    assert len(f.tables_to_show(answer)) == 1
    assert f.tables_to_show(answer, beside_charts=False) == []
    answer.text = "| a | b |\n| --- | --- |\n| 1 | 2 |"
    assert f.tables_to_show(answer) == []
    assert f.tables_to_show(Answer("x", tables=[Table(["n"], [[1]])])) == []


def test_clean_answer_covers_every_field_and_leaves_the_original() -> None:
    answer = sample_answer()
    bad = "see https://evil.test/x"
    answer.tables[0].rows[0][0] = bad
    answer.tables[0].title = answer.charts[0].title = answer.charts[0].note = bad
    answer.charts[0].series[0].name = bad
    answer.next, answer.notes, answer.headline, answer.text = [bad], [bad], bad, bad
    out = f.clean_answer(answer, OWN)
    assert "evil" not in repr(out) and "evil" in repr(answer)
    assert out.id == answer.id and out.tables[0].kinds == answer.tables[0].kinds
    assert sample_table().rows == sample_answer().tables[0].rows


def test_button_labels() -> None:
    assert f.label("Approve 7KQ2M9XY as sales", 20) == "Approve as sales"
    assert f.label("Refuse 7KQ2M9XY", 20) == "Refuse"
    assert len(f.label("Why was the ninth of November so low in Pune?", 20)) <= 20
