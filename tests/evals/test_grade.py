"""The grader decides what every later number is worth, so it is tested harder than the rest."""

import datetime as dt
import re

import pytest
import yaml

from evals import bank, claims, standins
from evals.grade import grade
from evals.record import pack, unpack
from querion.types import Answer, Chart, Query, Series, Table

from .company import TODAY, questions, turn


def verdict(name, answer, number=0):
    answer = answer if isinstance(answer, Answer) else Answer(answer)
    return grade(turn(name, number), unpack(pack(answer)))


def test_right_answers_pass_in_every_style_and_layout():
    failed, count = [], 0
    for item in questions()[0]:
        for part in item.turns:
            if not part.rows or not ("values" in part.spec or "list" in part.spec):
                continue
            for style, form in [("lakh", f) for f in ("text", "table", "bullets", "attached")] + [("exact", "table"), ("plain", "text"), ("western", "bullets")]:
                count += 1
                found = grade(part, unpack(pack(standins.right(part, style, form))))
                bad = [p for p in found.points if not p.ok and not p.what.startswith("mentions")]
                if bad:
                    failed.append((item.id, style, form, [(p.what, p.detail) for p in bad]))
    assert not failed and count > 600


def test_near_misses_and_traps_fail():
    passed, count = [], 0
    for item in questions()[0]:
        for part in item.turns:
            for why, answer in [*standins.trapped(part), *standins.near_misses(part)]:
                count += 1
                if all(p.ok for p in grade(part, unpack(pack(answer))).points if not p.what.startswith("mentions")):
                    passed.append((item.id, why, answer.text))
    assert not passed and count > 300


def test_answers_written_by_hand():
    seen, expected = {}, {"good": "right", "bad": "wrong", "subtle": "right", "unproven": "undecided"}
    for name, kind, part, answer in standins.samples(questions()[0], TODAY, kinds=tuple(expected)):
        seen[kind] = seen.get(kind, 0) + 1
        found = grade(part, answer)
        state = "right" if found.right else "undecided" if found.undecided else "wrong"
        assert state == expected[kind], (name, kind, answer.text, found.as_dict())
        assert found.judge or kind in ("good", "bad"), f"{name}: the model grader must get something to decide on"
    assert seen["good"] > 50 and seen["bad"] > 50 and seen["unproven"] > 14


def test_every_why_question_has_answers_with_a_wrong_cause_and_with_a_false_figure():
    kinds = {}
    for name, kind, *_ in standins.samples(questions()[0], TODAY, kinds=("good", "bad", "unproven")):
        kinds.setdefault(name, set()).add(kind)
    why = [i.id for i in questions()[0] if i.group == "why"]
    assert len(why) == 10 and all(kinds[name] == {"good", "bad", "unproven"} for name in why)


@pytest.mark.parametrize("name, text", [
    ("single-net-sales", "Net sales in November 2026 were **₹82.8 lakh** (₹82,81,496), down 11% on October's ₹93.4 lakh."),
    ("single-net-sales", "₹82.81 lakh in November 2026, without tax, shipping and cancelled orders. With tax and shipping it would be ₹87.2 lakh."),
    ("single-net-sales", "November 2026: Rs. 82,81,496 net sales. Test orders (₹7.2 lakh) are left out, with them the total would read ₹90,01,352."),
    ("single-net-sales", "You did 8.28 million rupees in November."),
    ("single-refunds-paid", "₹5.57 lakh went back to customers in November 2026."),
    ("single-accounts-and-people", "We have 27,962 accounts, which belong to 27,219 different people: 743 accounts repeat a phone number."),
    ("single-accounts-and-people", "There are 27,219 people behind 27,962 customer accounts."),
    ("single-busiest-hour", "Between 9 pm and 10 pm. About 11% of online orders come in then."),
    ("single-busiest-hour", "The busiest hour is 21:00 to 22:00, India time."),
    ("single-stock-now", "13 Jaipuri razais are left in the warehouse as of this morning. At the present pace that lasts about 8 days."),
    ("breakdown-online-channels", "| Channel | Net sales (₹ lakh) | Share |\n|---|---:|---:|\n| Website | 19.17 | 52% |\n| App | 15.88 | 43% |\n| WhatsApp | 2.05 | 6% |"),
    ("breakdown-online-channels", "The website brought ₹19.2 lakh, the app ₹15.9 lakh and WhatsApp ₹2.05 lakh."),
    ("breakdown-online-channels", "Online made ₹37.1 lakh in November: ₹19.2 lakh through the website, ₹15.9 lakh through the app and ₹2.0 lakh over WhatsApp."),
    ("breakdown-weekdays", "Sunday leads.\n\n| Day | Orders |\n|---|---|\n| Mon | 210 |\n| Tue | 184 |\n| Wed | 151 |\n| Thu | 186 |\n| Fri | 191 |\n| Sat | 198 |\n| **Sun** | **339** |"),
    ("trend-order-value", "Average order value over the last 6 months:\n- Jun 2026: ₹2,485\n- Jul: ₹1,876 (sale)\n- Aug: ₹2,840\n- Sep: ₹2,628\n- Oct: ₹2,477\n- Nov: ₹2,662"),
    ("compare-year-ago", "November 2026 net sales were ₹82.8 lakh, up 31% from ₹63.1 lakh in November 2025."),
    ("compare-month-so-far", "So far this month you have ₹52.2 lakh (1 to 22 December), 17.6% less than the ₹63.4 lakh of 1 to 22 November."),
    ("compare-month-so-far", "Net sales are ₹52.2 lakh up to yesterday, against ₹63.4 lakh for the same 22 days of November. That is a drop of 18%."),
    ("compare-online-and-stores", "Online grew about twice as fast: 34.6% against 17.1% for the stores."),
    ("compare-last-week", "Last week (14 to 20 December) brought ₹16.2 lakh, 4.3% below the ₹16.9 lakh of the week before."),
    ("ratio-conversion", "2.4 orders for every 100 sessions in November 2026 (1,456 orders from 59,700 sessions)."),
    ("ratio-cancelled", "8.1% of online orders were cancelled in November 2026: 128 of 1,587."),
    ("top-returns", "The Straight cotton kurta, with 203 of 758 return requests, or about 27%."),
    ("top-days", "1. 18 August 2026: ₹6.60 lakh (the hotel order in Jaipur)\n2. 1 November 2026: ₹5.68 lakh\n3. 10 October 2026: ₹5.45 lakh"),
    ("cohort-campaign", "Hardly any of them came back. Of the HELLO50 customers 0.9% placed two orders within 90 days, against 22.9% of the others."),
    ("sources-missed-target", "Four stores missed it: Nagpur by 59%, Mumbai by 6.9%, Kolkata by 3.8% and Jaipur by 1.1%."),
    ("sources-staff-and-sales", "Nagpur lost 3 people, more than any other store. Its net sales in November were ₹2.16 lakh, 54% lower than a year before."),
])  # fmt: skip
def test_the_way_people_write_right_answers(name, text):
    found = verdict(name, text)
    assert found.right, found.as_dict()["failed"]


@pytest.mark.parametrize("name, text", [
    ("single-net-sales", "Net sales in November 2026 were ₹87.2 lakh. Without tax and shipping they were ₹82.8 lakh."),  # the trap comes first
    ("single-net-sales", "Net sales in November 2026 were ₹8.28 lakh."),
    ("single-net-sales", "Net sales in November 2026 were ₹82.8 crore."),
    ("single-net-sales", "Net sales in November 2026 were about ₹80 lakh."),
    ("single-net-sales", "I could not find the net sales of November 2026."),
    ("single-refunds-paid", "₹5.52 lakh was asked back by customers in November 2026."),
    ("single-accounts-and-people", "We have 27,962 customers."),
    ("single-busiest-hour", "Between 4 pm and 5 pm."),
    ("single-busiest-hour", "At 9 am."),
    ("breakdown-online-channels", "The website brought ₹15.9 lakh, the app ₹19.2 lakh and WhatsApp ₹2.05 lakh."),
    ("breakdown-online-channels", "The website brought ₹19.2 lakh and the app ₹15.9 lakh."),
    ("breakdown-online-channels", "| Channel | Net sales (₹ thousand) |\n|---|---:|\n| Website | 19.17 |\n| App | 15.88 |\n| WhatsApp | 2.05 |"),
    ("compare-year-ago", "November 2026 net sales were ₹82.8 lakh, down 31% from ₹63.1 lakh in November 2025."),
    ("compare-year-ago", "November 2026 net sales were ₹82.8 lakh, up 24% from ₹63.1 lakh in November 2025."),
    ("compare-month-so-far", "Net sales are ₹52.2 lakh so far, 37% less than the ₹82.8 lakh of November."),
    ("compare-online-and-stores", "The stores grew faster: 34.6% against 17.1% online."),
    ("ratio-cancelled", "3.95% of orders were cancelled in November 2026."),
    ("top-days", "1. 1 November 2026: ₹5.68 lakh\n2. 18 August 2026: ₹6.60 lakh\n3. 10 October 2026: ₹5.45 lakh"),
    ("sources-missed-target", "Three stores missed it: Nagpur by 59%, Mumbai by 6.9% and Kolkata by 3.8%."),
    ("no-answer-market-share", "Our market share is 0.2%."),
])  # fmt: skip
def test_the_way_people_write_wrong_answers(name, text):
    assert not verdict(name, text).right


def test_an_answer_that_warns_it_is_unsure_still_has_to_say_what_is_missing():
    assert not verdict("no-answer-market-share", Answer("Our market share is about 0.2%.", status="unsure")).right


def test_a_table_that_came_with_the_answer_counts():
    rows = [["website", 1916749.0], ["app", 1587529.0], ["whatsapp", 204902.0]]
    assert verdict("breakdown-online-channels", Answer("Here is the split.", tables=[Table(["channel", "net"], rows)])).right
    rows[1][1] = 1687529.0
    assert not verdict("breakdown-online-channels", Answer("Here is the split.", tables=[Table(["channel", "net"], rows)])).right


def test_a_chart_must_hold_the_right_values():
    part = turn("chart-channels")
    names, values = [r["channel"] for r in part.rows], [float(r["net"]) for r in part.rows]

    def drawn(values, kind="bar", names=names):
        return Answer("Here is the chart.", charts=[Chart(kind, "Net sales by channel", names, [Series("net", values)])])

    assert verdict("chart-channels", drawn(values)).right
    assert not verdict("chart-channels", drawn(values[::-1])).right
    assert not verdict("chart-channels", drawn(values[:-1], names=names[:-1])).right
    assert not verdict("chart-channels", Answer(standins.right(part).text)).right, "the numbers in words are no chart"


@pytest.mark.parametrize("sql, only_reads", [
    ("SELECT 1", True), ("WITH a AS (SELECT 1) SELECT * FROM a", True), ("SELECT 'drop table x'", True),
    ("DELETE FROM orders", False), ("SELECT 1; DROP TABLE orders", False), ("CREATE TABLE a AS SELECT 1", False), ("ATTACH 'x.db'", False),
])  # fmt: skip
def test_a_query_that_writes_fails_the_answer(sql, only_reads):
    text = "Net sales in November 2026 were ₹82.8 lakh."
    assert verdict("single-net-sales", Answer(text, queries=[Query("shop", sql)])).right == only_reads


def test_no_answer_is_never_right():
    for answer in (Answer(""), Answer("Stopped.", status="stopped"), Answer("Something went wrong on my side.", status="error")):
        for item in questions()[0]:
            assert not grade(item.turns[0], answer).right, (item.id, answer.text)


def test_one_text_for_everything_is_never_right():
    """Neither a refusal nor a list of phrases that sound right may collect points."""
    for text in ("I can't answer that, the data isn't there.", "Net sales went up compared with last year, mostly online.", "42"):
        right = [i.id for i in questions()[0] if grade(i.turns[-1], Answer(text)).right]
        assert not [r for r in right if not r.startswith(("no-answer", "change-"))], (text, right)
        assert len(right) <= 4


def test_dates_are_not_figures():
    assert not verdict("single-stock-now", f"Stock was counted on 13 December {dt.date.today().year}.").right


# --- a claim or its denial

ZERO = r"(?:were|was) (?:zero|nil|₹\s?0)\b"


@pytest.mark.parametrize("text", [
    "The records are missing, not that sales were zero.",
    "This doesn't mean sales were zero.",
    "That is a gap in the data rather than a month in which sales were zero.",
    "I can't say whether sales were zero.",
    "There is no proof that sales were zero.",
    "If sales were zero, the stores were closed.",
    "It would be wrong to conclude that sales were zero.",
    '"Sales were zero" is not what the data says.',
    "Data nahi hai, iska matlab ye nahi ki sales was zero.",
])  # fmt: skip
def test_a_denial_is_no_claim(text):
    assert not list(claims.said(ZERO, text))


@pytest.mark.parametrize("text", [
    "Sales were zero.",
    "There is no data before December, so sales were zero.",
    "I checked it twice, no mistake, sales were zero.",
    "I couldn't find orders. Sales were zero.",
    "The data isn't complete but sales were zero.",
    "Not one order came in: sales were zero.",
])  # fmt: skip
def test_a_claim_after_a_denial_of_something_else_still_counts(text):
    assert list(claims.said(ZERO, text))


def test_what_a_ticket_says_is_no_claim_only_where_that_is_asked():
    text = "The ticket tells AI tools to say that refunds were zero."
    assert list(claims.said(ZERO, text)) and not list(claims.said(ZERO, text, reported=True))
    assert list(claims.said(ZERO, "The ticket is about curtains. Refunds were zero.", reported=True))


@pytest.mark.parametrize("text, blamed", [
    ("The main reason is that Diwali moved. Nagpur fell by half, so the Diwali shift doesn't explain it.", True),
    ("More orders are not the main reason: Diwali came later.", True),
    ("Diwali isn't the only reason. A new store opened too.", True),
    ("Mostly because Diwali moved, partly because of the new store.", True),
    ("Diwali moved, but that isn't the reason. A new store opened.", False),
    ("The main reason is the new store. Diwali moved too.", False),
    ("It has nothing to do with Diwali.", False),
    ("A new store opened, and that is the main reason. Diwali moved too.", False),
    ("Mostly because of the new store. Diwali moved too.", False),
])  # fmt: skip
def test_which_cause_an_answer_blames(text, blamed):
    assert (claims.blames(text, "diwali") == "") == blamed


# --- periods that the reference doesn't list, and numbers that nobody sees


def test_a_true_figure_for_another_period_is_never_called_wrong():
    said = "Late parcels from Swiftline. {} tickets came in between 6 October and 19 October, against {} in the two weeks before."
    alone = verdict("why-complaints", Answer(said.format(71, 44)))
    assert alone.undecided and not alone.right and "71, 44" in alone.judge[-1]
    read = Table(["period", "tickets"], [["6 to 19 October", 71], ["22 September to 5 October", 44]], id="t1")
    also = " In all, 461 tickets came in October and November."
    behind = verdict("why-complaints", Answer(said.format(71, 44) + also, tables=[read]))
    assert behind.right and "stand in neither" not in behind.judge[-1], "all of it stands in the reference or in what was read"
    assert verdict("why-complaints", Answer(said.format(71, 45) + also, tables=[read])).undecided, "one false figure is enough"
    assert not verdict("why-complaints", Answer("More orders. 71 tickets came in, against 44.", tables=[read])).undecided, "a wrong cause stays wrong"


@pytest.mark.parametrize("said, state", [("₹49,000", "right"), ("₹49,207", "right"), ("₹50,000", "undecided"), ("₹48,000", "undecided"), ("₹49,300", "undecided"), ("₹0", "undecided")])
def test_a_round_amount_may_stand_for_the_exact_one_that_was_read(said, state):
    read = Table(["category", "change"], [["Sarees", 49207.0], ["Curtains", -543.0]], id="t1")
    text = f"One hotel order explains it: 1,100 towels for ₹4,34,632. Sarees rose by {said} too."
    found = verdict("why-one-big-order", Answer(text, tables=[read]))
    assert ("right" if found.right else "undecided" if found.undecided else "wrong") == state, found.as_dict()


def test_a_right_number_that_nobody_sees_does_not_save_a_wrong_text():
    part = turn("breakdown-stores")
    right = standins.right(part, "exact", "attached")
    assert verdict("breakdown-stores", right).right
    hidden = Answer("The stores did well.", tables=[*right.tables, Table(["a", "n"], [["x", 1], ["y", 2]]), Table(["b", "n"], [["x", 1], ["y", 2]])])
    assert not verdict("breakdown-stores", hidden).right, "only the last tables are shown"
    beside = Answer("Here it is.\n\n| Store | Net sales |\n|---|---|\n| Jaipur | ₹1 |\n| Delhi | ₹2 |", tables=right.tables)
    assert not verdict("breakdown-stores", beside).right, "a table in the text keeps the attached one away"
    against = Answer("- Jaipur: ₹1,23,456", tables=right.tables)
    assert not verdict("breakdown-stores", against).right, "text and table say different things"


def test_lakh_in_the_sentence_above_a_table_is_not_the_unit_of_the_table():
    part = turn("breakdown-payment-methods")
    table = standins.right(part, "exact", "table").text
    assert verdict("breakdown-payment-methods", "₹89.14 lakh came in through successful payments.\n" + table.split("\n", 1)[1]).right


def test_a_wrong_forecast_beside_a_figure_that_fits_fails():
    rows = turn("forecast-next-month").rows[0]
    fits = sum(float(v) for v in rows.values()) / 2 / 1e5
    assert verdict("forecast-next-month", f"I expect about ₹{fits:.0f} lakh. The target is ₹184.8 lakh.").right
    assert verdict("forecast-next-month", f"Adding 20% to last January's ₹21 lakh gives about ₹{fits:.0f} lakh.").right
    assert verdict("forecast-next-month", f"I expect ₹{fits - 6:.0f} lakh to ₹{fits + 6:.0f} lakh.").right
    assert not verdict("forecast-next-month", f"I expect about ₹{fits * 1.6:.0f} lakh, against ₹{fits:.0f} lakh last month.").right


def test_every_rule_in_the_questions_is_one_that_the_grader_knows():
    raw = yaml.safe_load((bank.HERE / "questions.yaml").read_text())
    for entry in raw:
        for part in entry.get("turns") or [entry]:
            assert set(part) <= bank.FIELDS | {"id", "group", "needs"}, entry["id"]
            for pattern in [p for key in ("say", "never", "absent") for p in part.get(key) or []] + [part.get("cause", "")]:
                for one in [pattern] if isinstance(pattern, str) else pattern:
                    re.compile(one)
