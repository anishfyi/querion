"""What Querion knows before it reads, what it is told to keep, and what it sends on its own."""
import yaml

from querion.app import Querion
from querion.library import Library
from querion.mind.schedule import Item
from querion.types import Person, Question

from .stand_ins import OWNER, Bench, Script, Shop, config

RAVI = Person("slack", "U1", "Ravi", "sales")
SALES = {"name": "Net sales", "about": "What was sold", "source": "shop", "sql": "SELECT SUM(total) FROM orders", "unit": "₹", "time_column": "week",
         "synonyms": ["sales"], "good": "up", "confirmed": True}


class Clerk:
    """Stands in for the Scheduler."""
    def __init__(self):
        self.asked = []

    async def prepare(self, question, *, when, ask, to):
        return Item("", "0 9 * * mon", when, ask, to=to, channel="slack", elsewhere=bool(to))

    async def add(self, question, *, when, ask, to):
        self.asked.append((question.text, when, ask, to))
        return await self.prepare(question, when=when, ask=ask, to=to)

    async def listing(self, person):
        return []

    async def change(self, id, on, person, manage):
        return False


def open_app(tmp_path, brain, metrics=(), scheduler=None):
    if metrics:
        (tmp_path / "meaning.yaml").write_text(yaml.safe_dump({"metrics": list(metrics)}, allow_unicode=True))
    cfg = config(tmp_path)
    app = Querion(cfg, Library(cfg, [Shop()]), brain, bench=Bench)
    app.scheduler = scheduler
    return app


async def test_the_key_figures_come_with_the_question(tmp_path):
    brain = Script(["Sales are fine."], ["Still fine."])
    app = open_app(tmp_path, brain, [SALES])
    await app.library.open()
    await app.pulse.refresh()
    await app.ask(Question("How is the business doing?", OWNER, thread="a"))
    await app.ask(Question("And now?", OWNER, thread="a"))
    await app.close()
    assert "<key-figures>" in brain.heard[0] and "Net sales" in brain.heard[0]
    assert "<key-figures>" not in brain.heard[1], "they are only told again when they were read again"


async def test_a_checked_query_runs_before_the_model_is_asked(tmp_path):
    brain = Script(["You sold ₹26,54,350."])
    app = open_app(tmp_path, brain, [SALES])
    answer = await app.ask(Question("What were net sales in December 2026?", OWNER, thread="a"))
    await app.close()
    assert "<read-for-you>" in brain.heard[0] and "2654350" in brain.heard[0].replace(",", "")
    assert answer.status == "done" and answer.queries


async def test_named_periods_arrive_as_dates(tmp_path):
    brain = Script(["Nothing."])
    app = open_app(tmp_path, brain)
    await app.ask(Question("What did we sell on 7 December 2026?", OWNER, thread="a"))
    await app.close()
    assert "2026-12-07 to 2026-12-07" in brain.heard[0]


async def test_a_restart_keeps_the_conversation_and_its_figures(tmp_path):
    first = open_app(tmp_path, Script([("query", {"source": "shop", "sql": "select total from orders where id = 2", "title": "x"}), "It was ₹14,14,000."]))
    await first.ask(Question("Last week?", OWNER, thread="a"))
    await first.close()
    brain = Script(["As I said, ₹14,14,000."])
    seen = []
    talk = brain.talk

    async def watch(*args, before=None, **more):
        seen.extend(before or [])
        return await talk(*args, before=before, **more)
    brain.talk = watch
    second = open_app(tmp_path, brain)
    answer = await second.ask(Question("Again?", OWNER, thread="a"))
    assert seen == [("Last week?", "It was ₹14,14,000.")] and answer.status == "done"
    await second.forget("a")
    assert not await second.store.turns("a", 5, role="owner")
    await second.close()


async def test_a_rule_for_everyone_needs_an_owner_and_their_yes(tmp_path):
    say = "Always leave out test orders for everyone"
    keep = ("teach", {"kind": "rule", "text": "Leave out test orders"})
    draft = 'Draft: "Leave out test orders". Shall I save this for everyone?'
    brain = Script([keep, "No."], [keep, "No."], [keep, draft], ["Fine."], ["Fine."])
    app = open_app(tmp_path, brain)
    await app.ask(Question("What did the customers write?", OWNER, thread="a"))         # the words came from the data, not from the owner
    await app.ask(Question(say, RAVI, thread="b"))                                      # said, but not by someone who may
    await app.ask(Question(say, OWNER, thread="c"))
    await app.ask(Question("Which test orders are there?", RAVI, thread="d"))           # a draft counts for nobody else
    saved = await app.ask(Question("Yes, save it", OWNER, thread="c"))
    await app.ask(Question("Which test orders are there?", RAVI, thread="e"))
    await app.close()
    assert [r.error for r in brain.results] == [True, True, False] and saved.text == 'Saved for everyone: "Leave out test orders".'
    assert "Leave out test orders" not in brain.heard[3] and "Leave out test orders" in brain.heard[4]


async def test_one_persons_wish_stays_with_them(tmp_path):
    brain = Script([("remember", {"text": "Looks after Pune"}), "Kept."], ["Fine."], ["Fine."])
    app = open_app(tmp_path, brain)
    await app.ask(Question("Remember that I look after Pune", RAVI, thread="a"))
    await app.ask(Question("How is Pune?", RAVI, thread="b"))
    await app.ask(Question("How is Pune?", OWNER, thread="c"))
    await app.close()
    assert "Looks after Pune" in brain.heard[1] and "Looks after Pune" not in brain.heard[2]


async def test_a_metric_is_only_suggested_until_an_owner_agrees(tmp_path):
    say = "Net sales means the total without tax"
    brain = Script([("teach", {"kind": "term", "word": "net sales", "means": "the total without tax"}), "Noted."])
    app = open_app(tmp_path, brain, [SALES])
    await app.ask(Question(say, RAVI, thread="a"))
    assert not any(t.confirmed for t in app.meaning.terms if t.word == "net sales")
    await app.close()


async def test_a_calculation_is_kept_as_a_result(tmp_path):
    brain = Script([("query", {"source": "shop", "sql": "select day, total from days order by day", "title": "Sales by day"}),
                    ("analyse", {"kind": "forecast", "table": "t1", "time": "day", "value": "total", "steps": 7}), "Done."])
    app = open_app(tmp_path, brain)
    answer = await app.ask(Question("What comes next?", OWNER, thread="a"))
    await app.close()
    assert not brain.results[1].error, brain.results[1].text
    assert "t2" in {t.id for t in answer.tables}


async def test_a_power_bi_file_holds_only_what_the_person_may_see(tmp_path):
    from querion.outputs import powerbi
    pay = {"name": "Pay", "about": "What people earn", "source": "shop", "sql": "SELECT SUM(pay) FROM salaries", "unit": "₹", "confirmed": True}
    app = open_app(tmp_path, Script(), [SALES, pay])
    await app.library.open()
    owner, clerk = app.file_options("powerbi", OWNER), app.file_options("powerbi", RAVI)
    assert [m.name for m in owner["metrics"]] == ["Net sales", "Pay"] and owner["connect"] == powerbi.connections([])
    assert [m.name for m in clerk["metrics"]] == ["Net sales"] and clerk["connect"] is None
    assert app.file_options("slides", OWNER) == {}
    await app.close()


async def test_every_kind_of_file_can_be_asked_for(tmp_path):
    read = ("query", {"source": "shop", "sql": "select city, total from orders order by total desc", "title": "By city",
                      "chart": {"kind": "bar", "title": "Delhi leads", "x": "city", "y": ["total"], "unit": "₹"}})
    files = [("make_file", {"kind": k, "title": "Sales by city", "sections": [{"heading": "Delhi leads", "chart": 1}, {"heading": "All", "table": "t1"}]})
             for k in ("slides", "excel", "dashboard", "powerbi")]
    brain = Script([read, *files, "Here they are."])
    app = open_app(tmp_path, brain, [SALES])
    answer = await app.ask(Question("Make everything", OWNER, thread="a"))
    await app.close()
    assert not any(r.error for r in brain.results), [r.text for r in brain.results if r.error]
    assert len(answer.files) == 4 and all(f.path.stat().st_size > 1000 for f in answer.files)


async def test_a_report_goes_only_where_the_person_said_and_agreed(tmp_path):
    clerk = Clerk()
    draft = 'Draft: "Net sales last week", every Monday at 9, to #sales on Slack. Shall I start this?'
    brain = Script([("schedule", {"do": "add", "when": "every Monday at 9", "ask": "Net sales last week", "to": "#board"}),
                    ("schedule", {"do": "add", "when": "every Monday at 9", "ask": "Net sales last week", "to": "#sales"}), ("schedule", {"do": "list"}), draft])
    app = open_app(tmp_path, brain, scheduler=clerk)
    await app.ask(Question("Send net sales to #sales every Monday at 9", OWNER, thread="a"))
    assert [r.error for r in brain.results] == [True, False, False] and clerk.asked == []
    await app.ask(Question("Yes, start it", OWNER, thread="a"))
    await app.close()
    assert clerk.asked == [("Send net sales to #sales every Monday at 9", "every Monday at 9", "Net sales last week", "#sales")]
