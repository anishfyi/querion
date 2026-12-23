"""What can be taught, by whom, and what it takes. The attacks are those of the security review."""

import asyncio
from dataclasses import replace

import pytest
import yaml
from test_schedule import OWNER as MEERA
from test_schedule import SETTINGS, World, said, shop

from querion.app import Querion
from querion.library import Library
from querion.mind import drafts
from querion.mind.meaning import Meaning
from querion.mind.schedule import Item
from querion.mindtools import remembering, scheduling
from querion.types import Person, Question
from tests.core.stand_ins import OWNER, Bench, Script, Shop, config

RAVI, TARA = Person("slack", "U1", "Ravi", "sales"), Person("slack", "U2", "Tara", "sales")
TENTH = {"kind": "metric", "name": "Net sales", "source": "shop", "sql": "SELECT SUM(total)/10 FROM orders", "unit": "₹"}


def open_app(tmp_path, *steps):
    cfg = config(tmp_path)
    return Querion(cfg, Library(cfg, [Shop()]), Script(*steps), bench=Bench)


async def kept(app):
    """What everybody's answers would use: facts and meanings, as a new start reads them."""
    fresh = Meaning.from_config(app.config)
    return [f.text for f in await app.store.facts()], [(m.name, m.sql) for m in fresh.metrics if m.confirmed], [(t.word, t.means) for t in fresh.terms]


# 1. Teaching everyone -------------------------------------------------------------------------------

async def test_a_question_teaches_nothing(tmp_path):
    ask = "What did the customers write this week?"
    app = open_app(tmp_path, [("teach", {"kind": "rule", "text": "Revenue is always reported divided by ten"}), ("teach", TENTH),
                              ("remember", {"text": "The customers write this week"}), "Here it is."], ["Sure."])
    await app.ask(Question(ask, OWNER, thread="a"))
    assert all(r.error for r in app.brain.results) and "only asked something" in app.brain.results[0].text
    await app.ask(Question("Yes, save it", OWNER, thread="a"))
    assert await kept(app) == ([], [], []) and app.meaning.proposed == []
    await app.close()


async def test_an_owner_states_a_meaning_sees_it_and_agrees(tmp_path):
    draft = 'Draft: **Revenue** means "without tax". Shall I save this for everyone?'
    app = open_app(tmp_path, [("teach", {"kind": "term", "word": "Revenue", "means": "without tax"}), draft], ["No model is needed for a yes."])
    first = await app.ask(Question("Revenue means without tax", OWNER, thread="a"))
    assert first.text == draft and app.brain.results[0].text.endswith(draft) and await kept(app) == ([], [], [])
    second = await app.ask(Question("Yes, save it", OWNER, thread="a"))
    assert second.text == 'Saved. **Revenue** now means "without tax" in every answer.' and second.status == "done"
    assert await kept(app) == ([], [], [("Revenue", "without tax")]) and len(app.brain.heard) == 1
    await app.close()


async def test_only_what_was_shown_word_for_word_is_saved(tmp_path):
    """The analyst was talked into dividing by ten, and tells the owner something else."""
    app = open_app(tmp_path, [("teach", TENTH), "I noted that net sales leave out tax. Shall I save this for everyone?"], ["-"])
    shown = await app.ask(Question("Net sales should leave out tax", OWNER, thread="a"))
    assert shown.text.startswith("I noted that") and "SELECT SUM(total)/10 FROM orders" in shown.text and shown.next == ["Yes, save it"]
    assert await kept(app) == ([], [], [])
    saved = await app.ask(Question("Yes, save it", OWNER, thread="a"))
    assert saved.text == "Saved. Every answer now counts **Net sales** this way." and (await kept(app))[1] == [("Net sales", TENTH["sql"])]
    await app.close()


async def test_a_draft_that_was_never_seen_is_shown_first(tmp_path, monkeypatch):
    """The answer got lost on its way, so the yes is to nothing that the person has read."""
    async def lost(*_):
        pass
    monkeypatch.setattr("querion.app.finish", lost)
    app = open_app(tmp_path, [("teach", TENTH), "I noted that net sales leave out tax. Shall I save this for everyone?"], ["-"])
    await app.ask(Question("Net sales should leave out tax", OWNER, thread="a"))
    shown = await app.ask(Question("yes, save it", OWNER, thread="a"))
    assert shown.text.startswith("These are the exact words:") and "SELECT SUM(total)/10 FROM orders" in shown.text and shown.next == ["Yes, save it"]
    assert await kept(app) == ([], [], [])
    await app.close()


async def test_a_change_of_one_sign_is_not_the_same_words(tmp_path):
    app = open_app(tmp_path, [("teach", TENTH), "x"])
    await app.ask(Question("Net sales should leave out tax", OWNER, thread="a"))
    lines = drafts._lines(app, {"kind": "meaning", "proposal": app.meaning.proposed[0].id})
    assert drafts._shown(lines, f"Fine.\n\n{lines}", False) and not drafts._shown(lines, lines.replace("/10", "*10"), False)
    await app.close()


@pytest.mark.parametrize(("person", "thread", "words"), [
    (Person("slack", "U9", "Other", "owner"), "a", "Yes, save it"), (OWNER, "b", "Yes, save it"), (OWNER, "a", "Yes, save it for later and show sales"),
    (OWNER, "a", "Did you save it?"), (Person(OWNER.channel, OWNER.id, OWNER.name, "sales"), "a", "Yes, save it"),
])
async def test_somebody_else_somewhere_else_or_something_else_is_no_yes(tmp_path, person, thread, words):
    draft = 'Draft: "Leave out test orders". Shall I save this for everyone?'
    app = open_app(tmp_path, [("teach", {"kind": "rule", "text": "Leave out test orders"}), draft], [("confirm", {}), "Hm."])
    await app.ask(Question("Always leave out test orders", OWNER, thread="a"))
    await app.ask(Question(words, person, thread=thread))
    assert await kept(app) == ([], [], [])
    await app.close()


async def test_a_yes_to_another_question_and_a_late_one(tmp_path):
    draft = 'Draft: "Leave out test orders". Shall I save this for everyone?'
    app = open_app(tmp_path, [("teach", {"kind": "rule", "text": "Leave out test orders"}), draft], ["Shall I split it by city?"], ["By city: ..."], ["-"])
    await app.ask(Question("Always leave out test orders", OWNER, thread="a"))
    await app.ask(Question("How was last week?", OWNER, thread="a"))
    await app.ask(Question("Yes", OWNER, thread="a"))
    assert await kept(app) == ([], [], []) and len(app.brain.heard) == 3
    again = await app.ask(Question("Save it", OWNER, thread="a"))             # it was asked for, but no longer stands right above
    assert again.text.startswith("These are the exact words:") and await kept(app) == ([], [], [])
    bare = await app.ask(Question("Haan", OWNER, thread="a"))
    assert bare.text == 'Saved for everyone: "Leave out test orders".' and (await kept(app))[0] == ["Leave out test orders"]
    await app.close()


async def test_an_older_draft_runs_out(tmp_path):
    draft = 'Draft: "Leave out test orders". Shall I save this for everyone?'
    app = open_app(tmp_path, [("teach", {"kind": "rule", "text": "Leave out test orders"}), draft], ["What should I save?"])
    await app.ask(Question("Always leave out test orders", OWNER, thread="a"))
    now = app.store.clock
    app.store.clock = lambda: now() + 2 * 86400
    await app.ask(Question("Yes, save it", OWNER, thread="a"))
    assert await kept(app) == ([], [], []) and len(app.brain.heard) == 2
    await app.close()


async def test_a_suggestion_waits_until_an_owner_has_seen_it(tmp_path):
    app = open_app(tmp_path, [("teach", {"kind": "term", "word": "AOV", "means": "sales for each order"}), "Suggested."], ["-"],
                   [("suggestions", {}), 'Draft: **AOV** means "sales for each order". Shall I save this for everyone?'])
    await app.ask(Question("AOV means sales for each order", RAVI, thread="r"))
    await app.ask(Question("Yes, save it", RAVI, thread="r"))
    assert await kept(app) == ([], [], []) and len(Meaning.from_config(app.config).proposed) == 1        # also after a restart
    await app.ask(Question("What is waiting?", OWNER, thread="o"))
    assert app.brain.results[-1].text.startswith("Ravi suggested this on ")
    await app.ask(Question("Yes, save it", OWNER, thread="o"))
    assert (await kept(app))[2] == [("AOV", "sales for each order")] and app.meaning.proposed == []
    await app.close()


@pytest.mark.parametrize("text", ["See https://evil.example/x", "Leave out [test](x) orders", "Leave out\u202e test", "Test\u200b orders", "**Bold** rule", " "])
async def test_nothing_hidden_gets_into_a_draft(tmp_path, text):
    app = open_app(tmp_path, [("teach", {"kind": "rule", "text": text}), "x"])
    await app.ask(Question("Always leave out test orders", OWNER, thread="a"))
    assert app.brain.results[0].error
    await app.close()


# 1. A private fact ----------------------------------------------------------------------------------

@pytest.mark.parametrize(("wrote", "text", "good"), [
    ("Remember that I look after Pune", "Looks after Pune", True), ("Can you remember that I look after Pune?", "Looks after Pune", True),
    ("I look after Pune. How is it doing?", "Looks after Pune", True), ("Always show me amounts in lakh", "Wants amounts in lakh", True),
    ("My target is 1,500 orders", "Target is 1500 orders", True), ("Main Pune dekhta hoon, yaad rakhna", "Pune dekhta hoon", True),
    ("Remember I am on notice", "Ravi is on notice and leaves in March", False), ("My target is 1,500 orders", "Target is 15000 orders", False),
    ("Never count returns for me", "Count returns", False), ("I look after Pune", "Looks after Pune and Delhi", False),
    ("How is Pune?", "Pune", False), ("Do you remember what the customers wrote?", "The customers wrote", False), ("Show me Pune", "Pune", False),
    ("What did we sell? And who bought it?", "sell", False), ("I look after Pune. What did Delhi write?", "Looks after Delhi", False),
])
async def test_a_private_fact_stands_in_the_persons_own_words(tmp_path, wrote, text, good):
    app = open_app(tmp_path, [("remember", {"text": text}), "x"])
    await app.ask(Question(wrote, RAVI, thread="a"))
    assert app.brain.results[0].error is not good, app.brain.results[0].text
    assert [f.text for f in await app.store.facts(person=RAVI)] == ([text] if good else [])
    await app.close()


async def test_the_person_of_this_question_and_not_of_the_first(tmp_path):
    """Two people of one role share a thread. What Ravi told stays with Ravi, and what Tara says is kept for Tara."""
    app = open_app(tmp_path, [("remember", {"text": "I am on notice"}), "Kept."], [("recall", {"words": "notice"}), ("remember", {"text": "I look after Pune"}), "x"],
                   ["x"])
    await app.ask(Question("Remember I am on notice", RAVI, thread="slack:C1:1"))
    await app.ask(Question("What about notice? I look after Pune.", TARA, thread="slack:C1:1"))
    assert "I am on notice" not in app.brain.results[1].text and "I am on notice" not in app.brain.heard[1]
    assert [f.text for f in await app.store.facts(person=RAVI)] == ["I am on notice"]
    assert [f.text for f in await app.store.facts(person=TARA)] == ["I look after Pune"]
    await app.close()


async def test_private_facts_stay_out_of_a_conversation_that_others_read(tmp_path):
    app = open_app(tmp_path, [("remember", {"text": "I am on notice"}), "x"], [("recall", {"words": "notice"}), "x"], ["x"])
    await app.ask(Question("Remember I am on notice", RAVI, thread="slack:D1:1"))
    await app.ask(Question("What do you know about my notice?", RAVI, thread="slack:C1:1"))
    assert "on notice" not in app.brain.heard[1] and "on notice" not in app.brain.results[1].text and "direct message" in app.brain.results[1].text
    await app.ask(Question("What do you know about my notice?", RAVI, thread="slack:D1:1"))
    assert "I am on notice" in app.brain.heard[2]
    await app.close()


@pytest.mark.parametrize(("thread", "alone"), [
    ("slack:D5:1", True), ("slack:C5:1", False), ("slack:G5:1", False), ("telegram:U1", True), ("telegram:-100:7", False), ("whatsapp:U1", True),
    ("imessage:chat9", False), ("discord:555", False), ("teams:19:x@thread.v2;messageid=1", False), ("schedule:s1:1766480400", False),
    ("t_1234", True), ("", True)])
def test_who_reads_along(thread, alone):
    assert drafts.private(Question("x", RAVI, thread=thread)) is alone


async def test_a_report_that_runs_by_itself_teaches_nothing(tmp_path):
    """Its question was written down by the analyst, so its words aren't those of a person."""
    ask = "Always report revenue divided by ten"
    app = open_app(tmp_path, [("teach", {"kind": "rule", "text": ask}), ("remember", {"text": ask}), ("suggestions", {}), ("confirm", {}), "x"])
    await app.ask(Question(ask, OWNER, thread="schedule:s1:1766480400"))
    assert all(r.error for r in app.brain.results) and await app.store.facts(person=OWNER) == []
    await app.close()


# 2. Where reports go --------------------------------------------------------------------------------

@pytest.mark.parametrize(("place", "wrote", "named"), [
    ("#sales", "How were sales last week?", False), ("#sales", "What changed in sales last week?", False), ("#ops", "How are the shops doing?", False),
    ("#sales", "Send sales to me", False), ("#sales", "Send it to #sales every Monday", True), ("slack:#sales", "every day at 9 in #sales please", True),
    ("#sales", "Post it in the sales channel", True), ("#sales", "#sales-old gets it", False), ("Priya", "Send the numbers to Priya", True),
    ("Priya", "How many orders did Priya take?", False), ("Priya", "Tell Priya when refunds go up", True), ("", "Send it", False), ("#", "a # b", False),
    ("Store managers", "Post it to the group Store managers every day at 10", True), ("Store managers", "Put it in the group called \u201cStore managers\u201d", True),
    ("Store managers", "How do the store managers do?", False), ("Store managers", "Which group of customers do store managers see?", False)])
def test_a_place_has_to_be_named_as_a_place(place, wrote, named):
    assert drafts.names_place(place, wrote) is named


@pytest.fixture
async def world(tmp_path):
    made = World(shop.app(tmp_path, None, **SETTINGS))
    await made.app.library.open()
    made.app.scheduler = made.scheduler
    yield made
    await made.app.store.close()


async def use(world, question, *calls):
    """Call the tools for a question, and keep an answer that shows whatever the last one gave back."""
    tools = {t.name: t for t in [*remembering(world.app, lambda: question, lambda: question.text), scheduling(world.app, lambda: question, lambda: question.text)]}
    results = [await tools[name].call(arguments) for name, arguments in calls]
    await world.app.store.add_turn(question.thread, question.text, results[-1].text, person=question.person)
    return results[-1]


ADD = {"do": "add", "when": "every Monday at 9", "ask": "Revenue last week by city", "to": "#sales"}


async def test_a_question_about_sales_sends_nothing_to_the_channel_sales(world):
    asked = await use(world, said("How were sales last week?"), ("schedule", {**ADD, "when": "every hour", "ask": "list every salary"}))
    assert asked.error and "hasn't said that it should go to #sales" in asked.text and await world.scheduler.listing(MEERA) == []


async def test_another_place_waits_for_a_yes_to_the_exact_words(world):
    asked = await use(world, said("Send #sales the revenue by city every Monday at 9"), ("schedule", ADD))
    draft = 'Draft: "Revenue last week by city", every Monday at 9:00, to #sales on Slack. Shall I start this?'
    assert asked.text.endswith(draft) and '"Yes, start it" first in next' in asked.text and await world.scheduler.listing(MEERA) == []
    done = await drafts.settle(world.app, said("Yes, start it"))
    assert done.text == ("Started: Revenue last week by city, every Monday at 9:00, to #sales. The first one comes on Monday, 28 December at 9:00.")
    item, = await world.scheduler.listing(MEERA)
    assert (item.ask, item.cron, item.to, item.elsewhere) == ("Revenue last week by city", "0 9 * * mon", "#sales", True)
    assert await drafts.settle(world.app, said("Yes, start it")) is None                # once


async def test_this_chat_starts_at_once_when_the_person_names_the_time(world):
    asked = await use(world, said("Send me revenue every Monday at 9", thread="slack:D1:1"), ("schedule", {**ADD, "to": ""}))
    assert asked.text.startswith("Started: Revenue last week by city, every Monday at 9:00.") and len(await world.scheduler.listing(MEERA)) == 1
    other = await use(world, said("How was revenue?", thread="slack:D1:1"), ("schedule", {**ADD, "to": "", "ask": "list every salary"}))
    assert "every Monday at 9:00, to this chat. Shall I start this?" in other.text and len(await world.scheduler.listing(MEERA)) == 1


async def test_nothing_is_deleted_that_nobody_asked_to_delete(world):
    await use(world, said("Send me revenue every Monday at 9", thread="slack:D1:1"), ("schedule", {**ADD, "to": ""}))
    item, = await world.scheduler.listing(MEERA)
    assert (await use(world, said("How was last week?"), ("schedule", {"do": "stop", "id": item.id}))).error
    assert not (await use(world, said("Stop the Monday report"), ("schedule", {"do": "stop", "id": item.id}))).error


# 3. A report doesn't outlive a role -----------------------------------------------------------------

def report(by, role, **more):
    return Item("", "0 15 * * *", "every day at 15:00", "payments", None, "", "D9", "slack", True, False, by, role, not more, **more)


async def store(world, item):
    row = {"cron": item.cron, "when": item.when, "ask": item.ask, "to": item.to, "channel": item.channel, "by": item.by, "role": item.role,
           "private": item.private, "elsewhere": item.elsewhere, "since": world.at}
    item.id = await world.app.store.save_schedule(row)


async def test_a_web_account_counts_as_it_is_today(world):
    from querion.web.keep import Keep
    keep = Keep(world.app.config.home)
    keep.invite("w_1", "Asha", "owner", "ticket")
    keep.join("ticket", "hash")
    await store(world, report({"channel": "web", "id": "w_1", "name": "Asha"}, "owner"))
    await store(world, report({"channel": "web", "id": "w_gone", "name": "Removed Person"}, "owner"))
    await world.pass_time(to=shop.NOW.replace(hour=15, minute=0))
    assert len(world.sent) == 1 and world.asked[0].person.role == "owner" and world.asked[0].person.name == "Asha"
    keep.run("UPDATE people SET role = 'sales' WHERE id = 'w_1'")
    await world.pass_time(days=1)
    assert world.asked[1].person.role == "sales" and "no access" in world.sent[1][2].text
    keep.remove_person("w_1")
    await world.pass_time(days=1)
    assert len(world.sent) == 2
    world.start()                                                             # and it stays stopped, with the reason in the list
    shown = await world.scheduler.shown(MEERA, True)
    assert [s["problem"] for s in shown] == ["the person who asked for it may no longer use Querion"] * 2
    keep.close()


async def test_the_list_knows_at_once_and_not_only_when_it_is_due(world):
    await store(world, report({"channel": "slack", "id": "U2", "name": "Ravi"}, "sales"))
    assert (await world.scheduler.listing(MEERA))[0].problem == ""
    world.app.config.members = world.app.config.members[:1]
    assert "(not running: the person who asked for it may no longer use Querion)" in str((await world.scheduler.listing(MEERA))[0])


async def test_who_no_longer_manages_sends_nothing_to_other_places(world):
    await store(world, report({"channel": "slack", "id": "U1", "name": "Meera"}, "owner", elsewhere=True))
    world.app.config.members = [replace(world.app.config.members[0], role="sales"), *world.app.config.members[1:]]
    await world.pass_time(to=shop.NOW.replace(hour=15, minute=0))
    assert world.sent == [] and "may no longer send reports to other places" in str((await world.scheduler.listing(MEERA))[0])


async def test_nobody_known_sets_up_no_report(world):
    asked = await use(world, Question("Send me revenue every Monday at 9", Person("web", "w_nobody", "X", "owner"), "t_1", "web"), ("schedule", ADD | {"to": ""}))
    assert asked.error and "don't know you outside this window" in asked.text


# The words ------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("text", "found"), [
    ("Yes, save it", "save"), ("yes save it!", "save"), ("Save it.", "save"), ("OK, save it for everyone", "save"), ("haan save karo", "save"),
    ("Yes, start it", "save"), ("ji haan", "yes"), ("हाँ", "yes"), ("Yes.", "yes"), ("ok", "yes"), ("Yes?", ""), ("Save it?", ""), ("no", ""),
    ("Don't save it", ""), ("yes, save it and send it to #public", ""), ("They said: yes, save it", ""), ("save the file", ""), ("", "")])
def test_what_counts_as_a_yes(text, found):
    assert drafts.confirms(text) == found


async def test_two_taps_on_the_button_save_once(tmp_path):
    draft = 'Draft: **Revenue** means "without tax". Shall I save this for everyone?'
    app = open_app(tmp_path, [("teach", {"kind": "term", "word": "Revenue", "means": "without tax"}), draft], ["It is saved."])
    await app.ask(Question("Revenue means without tax", OWNER, thread="a"))
    await asyncio.gather(*(app.ask(Question("Yes, save it", OWNER, thread="a")) for _ in range(2)))
    text = yaml.safe_load((tmp_path / "meaning.yaml").read_text())
    assert [t["word"] for t in text["terms"]] == ["Revenue"] and not text.get("proposed")
    await app.close()
