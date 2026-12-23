import asyncio
import datetime as dt

import pytest
import shop
from shop import NOW, fill

from querion.channels.people import People
from querion.config import Config, Member, Role
from querion.guard.access import Access
from querion.guard.sql import Refused
from querion.mind.meaning import Metric
from querion.mind.schedule import Scheduler
from querion.mind.store import Store
from querion.mind.timing import TimingError
from querion.types import Answer, Person, Question

OWNER = Person("slack", "U1", "Meera", "owner")
SELLER = Person("slack", "U2", "Ravi", "sales")
SETTINGS = {
    "roles": {"owner": Role("owner", manage=True), "sales": Role("sales", hide=["shop.payments"])},
    "members": [Member("Meera", "owner", {"slack": "U1", "telegram": "77", "web": "meera"}), Member("Ravi", "sales", {"slack": "U2"})],
    "channels": {"slack": {}, "telegram": {}},
}


class Gateway:
    """Keeps what would have been sent. People and roles are looked up by the real code."""

    def __init__(self, app):
        self.app, self.store = app, app.store
        self.people = People(app.config, app.store)
        self.channels = {"slack": object(), "telegram": object()}
        self.sent = []
        self.fail = None

    async def group_role(self, role, channel, to):
        return await self.people.group_role(role, channel, to)

    async def send(self, channel, to, answer):
        if self.fail:
            raise self.fail
        await asyncio.sleep(0)
        self.sent.append((channel, to, answer))


class World:
    """The shop with a clock, an analyst that runs one real query, and a scheduler that can be stopped and started."""

    def __init__(self, app, when=NOW):
        self.app, self.gateway = app, Gateway(app)
        self.at = when.replace(tzinfo=app.calendar.zone).timestamp()
        self.asked, self.waits, self.status = [], [], ["done"]
        app.ask, app.forget = self.ask, self.forget
        self.start()

    def start(self):
        self.scheduler = Scheduler(self.app, self.gateway, clock=lambda: self.at, pause=self.wait)

    async def wait(self, seconds):
        self.waits.append(seconds)

    async def ask(self, question):
        self.asked.append(question)
        status = self.status[min(len(self.asked) - 1, len(self.status) - 1)]
        if status != "done":
            return Answer("The model couldn't be reached.", status)
        try:
            table = await self.app.library.read(Access.of(question.person, self.app.config), "shop", "SELECT COUNT(*) AS n FROM payments")
        except Refused:
            return Answer("You have no access to payments.", "refused")
        return Answer(f"There are {table.rows[0][0]} payments.", headline="Payments")

    async def forget(self, thread):
        pass

    async def pass_time(self, *, to=None, **span):
        self.at = to.replace(tzinfo=self.app.calendar.zone).timestamp() if to else self.at + dt.timedelta(**span).total_seconds()
        await self.scheduler.load()
        await self.scheduler.tick()
        await self.scheduler.settle()

    @property
    def sent(self):
        return self.gateway.sent


def world_of(tmp_path, connection=None, when=NOW, **more):
    return World(shop.app(tmp_path, connection, **{**SETTINGS, **more}), when)


@pytest.fixture
async def world(tmp_path):
    made = world_of(tmp_path)
    await made.app.library.open()
    yield made
    await made.app.store.close()


def said(text, person=OWNER, thread="slack:C9:1.2"):
    return Question(text, person, thread, person.channel)


async def test_a_report_goes_out_at_its_time_and_once(world):
    item = await world.scheduler.add(said("every Monday at 9 in #sales, how many payments are there"))
    assert str(item) == "How many payments are there, every Monday at 9:00, to #sales"
    assert item.next.isoformat() == "2026-12-28T09:00:00+05:30"
    await world.pass_time(to=dt.datetime(2026, 12, 28, 8, 59))
    assert world.sent == []
    await world.pass_time(minutes=1)
    for _ in range(3):
        await world.pass_time(seconds=30)
    assert len(world.sent) == 1
    channel, to, answer = world.sent[0]
    assert (channel, to) == ("slack", "#sales") and answer.text.startswith("**How many payments are there**\n\n")
    assert world.asked[0].thread.startswith("schedule:") and world.asked[0].text == "how many payments are there"
    await world.pass_time(to=dt.datetime(2027, 1, 4, 9, 0))
    assert len(world.sent) == 2 and "(last time: sent)" in str(item)


async def test_a_restart_never_sends_twice(world):
    await world.scheduler.add(said("every day at 15:00, payments"))
    await world.pass_time(to=NOW.replace(hour=15, minute=0))
    assert len(world.sent) == 1
    world.start()
    await world.scheduler.load()
    await world.scheduler._recover()
    await world.pass_time(minutes=5)
    assert len(world.sent) == 1


async def test_two_schedulers_on_one_store_send_once(world):
    await world.scheduler.add(said("every day at 15:00, payments"))
    other = Scheduler(world.app, world.gateway, clock=lambda: world.at)
    await other.load()
    world.at = NOW.replace(hour=15, minute=0, tzinfo=world.app.calendar.zone).timestamp()
    await asyncio.gather(world.scheduler.tick(), other.tick())
    await world.scheduler.settle()
    await other.settle()
    assert len(world.sent) == 1


async def test_cut_off_before_and_while_sending(world):
    item = await world.scheduler.add(said("every day at 15:00, payments"))
    due = NOW.replace(hour=15, minute=0, tzinfo=world.app.calendar.zone).timestamp()
    store = world.app.store
    await store.claim_run(item.id, due)                                 # stopped while it was working: nothing went out
    world.at = due + 120
    world.start()
    await world.scheduler.load()
    await world.scheduler._recover()
    await world.scheduler.tick()
    await world.scheduler.settle()
    assert len(world.sent) == 1
    await store.claim_run(item.id, due + 86400)
    await store.mark_run(item.id, due + 86400, "sending")               # stopped while it was sending: it may have gone out
    world.at = due + 86400 + 120
    world.start()
    await world.scheduler.load()
    await world.scheduler._recover()
    await world.scheduler.tick()
    await world.scheduler.settle()
    assert len(world.sent) == 1 and (await store.runs(item.id, 1))[0]["state"] == "failed"


async def test_missed_reports_go_out_late_or_not_at_all(world):
    item = await world.scheduler.add(said("every day at 9, payments"))
    world.start()
    await world.pass_time(to=dt.datetime(2026, 12, 26, 11, 0))          # off for three days, back two hours after the last one
    assert len(world.sent) == 1 and "due at 09:00 and is late" in world.sent[0][2].text
    assert [r["state"] for r in await world.app.store.runs(item.id)] == ["sent", "missed", "missed"]
    world.start()
    await world.pass_time(to=dt.datetime(2026, 12, 27, 20, 0))          # eleven hours late helps nobody
    assert len(world.sent) == 1 and (await world.scheduler.listing(OWNER))[0].last.startswith("missed")


async def test_the_model_is_down_for_a_moment_and_for_longer(world):
    world.status = ["error", "error", "done"]
    await world.scheduler.add(said("every day at 15:00, payments"))
    await world.pass_time(to=NOW.replace(hour=15, minute=0))
    assert world.waits == [60, 120] and "payments." in world.sent[0][2].text
    world.status = ["error"]
    await world.pass_time(days=1)
    assert "I couldn't make this report today. The model couldn't be reached." in world.sent[1][2].text and world.sent[1][2].status == "error"


async def test_a_chat_that_cannot_be_reached(world):
    item = await world.scheduler.add(said("every day at 15:00, payments"))
    world.gateway.fail = ConnectionError("token xoxb-123 is wrong")
    await world.pass_time(to=NOW.replace(hour=15, minute=0))
    assert item.last == "failed, ConnectionError"                       # and not the text of a foreign error
    world.gateway.fail = None
    await world.pass_time(days=1)
    assert len(world.sent) == 1


async def test_the_role_of_today_counts(world):
    await world.scheduler.add(said("every day at 15:00, payments", SELLER, "slack:D5:1"))
    await world.scheduler.add(said("every day at 15:00 payments", OWNER, "slack:D1:1"))
    group = await world.scheduler.add(said("every day at 15:00 payments in #all", OWNER))
    await world.pass_time(to=NOW.replace(hour=15, minute=0))
    texts = {to: a.text for _, to, a in world.sent}
    assert "no access" in texts["D5"] and "payments." in texts["D1"]
    assert "no access" in texts["#all"] and not group.private           # Ravi reads #all, too
    world.app.config.members = world.app.config.members[:1]
    await world.pass_time(days=1)
    assert len(world.sent) == 5
    gone = next(i for i in await world.scheduler.listing(OWNER) if i.by["id"] == "U2")
    assert "may no longer use Querion" in str(gone)


async def test_who_may_send_where_and_see_what(world):
    with pytest.raises(TimingError, match="Only an owner"):
        await world.scheduler.add(said("every day at 9 in #board, payments", SELLER))
    mine = await world.scheduler.add(said("every day at 9, payments", SELLER, "slack:D5:1"))
    await world.scheduler.add(said("every day at 10, payments", OWNER, "slack:D1:1"))
    assert [i.id for i in await world.scheduler.listing(SELLER)] == [mine.id] and len(await world.scheduler.listing(OWNER)) == 2
    web = Person("web", "meera", "Meera", "owner")
    assert [s["when"] for s in await world.scheduler.shown(web)] == ["every day at 10:00"] and len(await world.scheduler.shown(web, True)) == 2
    other = (await world.scheduler.shown(web))[0]["id"]
    assert not await world.scheduler.change(other, None, SELLER) and await world.scheduler.change(other, None, web)
    assert not await world.scheduler.change("nope", True, OWNER, True)
    elsewhere = await world.scheduler.add(Question("every day at 9 on Telegram, payments", OWNER, "slack:D1:1", "slack"))
    assert (elsewhere.channel, elsewhere.to, elsewhere.private) == ("telegram", "77", True)


async def test_pause_and_go_on(world):
    item = await world.scheduler.add(said("every day at 15:00, payments"))
    assert await world.scheduler.change(item.id, False, OWNER) and "(paused)" in str(item)
    await world.pass_time(to=NOW.replace(hour=15, minute=1))
    world.start()
    await world.scheduler.load()
    assert world.scheduler.items[item.id].on is False
    await world.scheduler.change(item.id, True, OWNER)
    await world.pass_time(minutes=1)
    assert world.sent == []                                             # what was due while it was off stays off
    await world.pass_time(days=1)
    assert len(world.sent) == 1


async def test_what_is_missing_is_asked_for(world):
    for text, why in [("send me revenue", "couldn't read when"), ("every Monday at 9", "What should I send every Monday at 9:00"),
                      ("every day at 9 on Discord, payments", "isn't switched on"), ("every 5 minutes payments", "15, 20 or 30")]:
        with pytest.raises(TimingError, match=why):
            await world.scheduler.add(said(text))
    with pytest.raises(TimingError, match="in a chat app"):
        await world.scheduler.add(Question("every day at 9 payments", Person("web", "x", "", "sales"), "web:1", "web"))
    first = await world.scheduler.add(said("every day at 9, payments"))
    assert await world.scheduler.add(said("Every day at 9 payments")) is first
    taken_apart = await world.scheduler.add(said("please do that weekly"), when="every Friday at 17:00", ask="revenue this week", to="#sales")
    assert (taken_apart.cron, taken_apart.ask, taken_apart.to) == ("0 17 * * fri", "revenue this week", "#sales")


@pytest.mark.parametrize("wrote", ["How are the shops doing this week?", "How is a day going in public?", "Send me revenue every day at 9", "#public-old?"])
async def test_a_place_that_only_a_model_names_is_not_used(world, wrote):
    for when in ("every day at 9 in #public, all payments", "tell #public when revenue goes above normal"):
        with pytest.raises(TimingError, match="hasn't named #public"):
            await world.scheduler.add(said(wrote), when=when, ask="all payments")
    assert await world.scheduler.listing(OWNER) == []


@pytest.mark.parametrize("wrote", ["send revenue to #public every day at 9", "daily revenue in #Public please"])
async def test_a_place_the_person_names_may_stand_in_when(world, wrote):
    assert (await world.scheduler.add(said(wrote), when="every day at 9 in #public", ask="revenue")).to.lower() == "#public"


async def test_the_settings_file(tmp_path):
    world = world_of(tmp_path, schedules=[
        {"name": "Monday brief", "when": "every Monday at 9:00", "ask": "How was last week?", "to": "slack:#sales"},
        {"when": "every day at 18:00, payments", "to": "#ops"}, {"cron": "0 9 * * *", "ask": "payments", "to": "telegram:77", "role": "sales"},
        {"alert": "revenue goes above normal", "to": "#ops"}, {"when": "sometimes", "ask": "x", "to": "#ops"}, {"when": "every day at 9", "to": "#ops"},
        {"when": "every day at 9", "ask": "x"}, {"cron": "* * * * *", "ask": "x", "to": "#ops"}, {"when": "every day at 9", "ask": "x", "to": "#a", "role": "boss"}])
    await world.app.library.open()
    items = await world.scheduler.listing(OWNER)
    assert [str(i) for i in items[:4]] == [
        "Monday brief, every Monday at 9:00, to #sales", "Payments, every day at 18:00, to #ops", "Payments, every day at 9:00, to 77",
        "Alert when revenue is above normal, every hour from 8:05 to 22:05, to #ops"]
    assert [bool(i.problem) for i in items] == [False] * 4 + [True] * 5 and "can't be read" in items[4].problem and "isn't described" in items[8].problem
    assert await world.scheduler.listing(SELLER) == [] and await world.scheduler.shown(OWNER, True) == []
    assert not await world.scheduler.change(items[0].id, None, OWNER, True)
    await world.pass_time(to=NOW.replace(hour=18, minute=0))
    assert [(c, t) for c, t, _ in world.sent] == [("slack", "#ops")]
    world.start()                                                       # a restart doesn't make it new
    await world.pass_time(to=dt.datetime(2026, 12, 24, 9, 0))
    assert world.sent[1][:2] == ("telegram", "77") and "no access" in world.sent[1][2].text
    await world.app.store.close()


async def test_a_paused_report_and_a_wrong_number_in_the_settings(tmp_path):
    """Through the real settings file: YAML turns the key `on` into true, and a paused report must stay paused."""
    file = tmp_path / "querion.yaml"
    file.write_text("""
company: Example
timezone: Asia/Kolkata
schedules:
  - {when: every day at 15:00, ask: payments, to: "slack:#paused", on: false}
  - {when: every day at 15:00, ask: payments, to: "slack:#wrong", quiet: soon}
  - {when: every day at 15:00, ask: payments, to: "slack:#fine", quiet: 12}
""")
    world = world_of(tmp_path, schedules=Config.load(file).schedules)
    await world.app.library.open()
    items = await world.scheduler.listing(OWNER)
    assert "(paused)" in str(items[0]) and "number of hours" in items[1].problem and items[2].quiet == 12
    await world.pass_time(to=NOW.replace(hour=15, minute=0))
    assert [to for _, to, _ in world.sent] == ["#fine"]
    await world.app.store.close()


# Alerts --------------------------------------------------------------------------------------------

def refunds(today=1, yesterday=2, hours=(10, 12)):
    """Two refunds a day for ₹500 and ₹700, and more when asked for."""
    connection = shop.shop()
    rows = []
    for back in range(80):
        day = NOW.date() - dt.timedelta(days=back)
        count = {0: today, 1: yesterday}.get(back, 2)
        for k in range(count):
            at = dt.datetime.combine(day, dt.time(hours[k % 2], k % 60)) - dt.timedelta(minutes=330)
            rows.append([len(rows), (500, 700)[k % 2] + 10 * (back % 5), at])
    fill(connection, "refunds", "id INTEGER, amount INTEGER, refunded_at TIMESTAMP", rows)
    return connection


REFUNDS = Metric("Refunds", source="shop", sql="SELECT SUM(amount) FROM refunds", unit="₹", time_column="refunded_at", good="down", confirmed=True)


async def alerting(tmp_path, connection, when=NOW):
    world = world_of(tmp_path, connection, when)
    world.app.meaning.metrics.append(REFUNDS)
    await world.app.library.open()
    return world


async def test_an_alert_speaks_up_once(tmp_path):
    world = await alerting(tmp_path, refunds(today=20))
    item = await world.scheduler.add(said("tell me when refunds go above normal in #ops"))
    assert item.alert.metric == "Refunds" and item.note == "" and "Alert when Refunds are above normal, every hour" in str(item)
    await world.pass_time(to=NOW.replace(hour=15, minute=5))
    assert len(world.sent) == 1
    answer = world.sent[0][2]
    assert answer.text.startswith("**Refunds** today until 15:05: ₹12,000. That is unusually high: ₹") and "is normal by this time." in answer.text
    assert answer.charts[0].series[0].values[-1] == 12_000 and answer.charts[0].highlight == [NOW.date()] and answer.queries[0].source == "shop"
    for _ in range(4):
        await world.pass_time(hours=1)
    assert len(world.sent) == 1
    world.start()
    await world.pass_time(to=dt.datetime(2026, 12, 24, 8, 5))            # the whole of yesterday is known already
    assert len(world.sent) == 1
    await world.app.store.close()


async def test_an_ordinary_day_is_quiet_and_cheap(tmp_path):
    world = await alerting(tmp_path, refunds(today=2), when=NOW - dt.timedelta(days=1))
    item = await world.scheduler.add(said("tell me when refunds are unusual"))
    ran = world.app.library.shelves["shop"].source.ran
    await world.pass_time(to=dt.datetime(2026, 12, 22, 15, 5))
    await world.pass_time(to=dt.datetime(2026, 12, 23, 8, 5))            # reads whole days, for the day that is over
    first = max(len(q) for q in ran)
    del ran[:]
    world.app.library._recent.clear()
    await world.pass_time(to=dt.datetime(2026, 12, 23, 15, 5))
    assert world.sent == [] and (await world.app.store.runs(item.id, 1))[0]["state"] == "quiet"
    assert max(len(q) for q in ran) < first / 5                          # older days are remembered and not read again
    await world.app.store.close()


async def test_a_late_evening_is_told_in_the_morning(tmp_path):
    world = await alerting(tmp_path, refunds(yesterday=30, hours=(22, 23)), when=dt.datetime(2026, 12, 22, 21, 0))
    await world.scheduler.add(said("tell me when refunds go above normal"))
    world.start()
    await world.pass_time(to=dt.datetime(2026, 12, 22, 22, 5))
    del world.sent[:]
    await world.app.store.put(f"alert:{next(iter(world.scheduler.items))}", {})
    await world.pass_time(to=dt.datetime(2026, 12, 23, 8, 5))
    assert world.sent[0][2].text.startswith("**Refunds** on Tuesday, 22 December: ₹18,") and "normal for a day" in world.sent[0][2].text
    await world.app.store.close()


async def test_limits(tmp_path):
    world = await alerting(tmp_path, refunds(today=4, yesterday=1))
    over = await world.scheduler.add(said("alert me when refunds are above 2,000 a day"))
    under = await world.scheduler.add(said("tell me when refunds drop below 1000 a day"))
    assert under.cron == "5 9 * * *" and "once a day is over" in under.note and str(over).startswith("Alert when Refunds are over 2,000 in a day")
    await world.pass_time(to=NOW.replace(hour=15, minute=5))
    assert len(world.sent) == 1 and "today until 15:05: ₹2,400. That is over your limit of ₹2,000." in world.sent[0][2].text
    await world.pass_time(to=dt.datetime(2026, 12, 24, 9, 5))            # the 23rd had ₹2,400, so there is nothing below
    assert len(world.sent) == 1
    await world.app.store.close()


async def test_missing_data_is_no_alert(tmp_path):
    connection = refunds(today=0, yesterday=0)
    connection.execute("DELETE FROM orders WHERE placed_at >= '2026-12-21 18:30:00'")
    connection.execute("DELETE FROM payments WHERE paid_at >= '2026-12-21 18:30:00'")
    world = await alerting(tmp_path, connection)
    await world.scheduler.add(said("tell me when refunds are unusual"))
    await world.scheduler.add(said("tell me when orders drop below normal"))
    await world.pass_time(to=NOW.replace(hour=16, minute=5))
    assert world.sent == []
    await world.app.store.close()


async def test_real_silence_is_an_alert(tmp_path):
    connection = refunds()
    connection.execute("DELETE FROM orders WHERE placed_at >= '2026-12-22 18:30:00'")          # payments still come in
    world = await alerting(tmp_path, connection)
    world.app.meaning.metrics.append(Metric("Paid", source="shop", sql="SELECT SUM(amount) FROM payments", time_column="paid_at", confirmed=True))
    world.at -= 9 * 86400
    await world.scheduler.add(said("tell me when revenue drops below normal"))
    for back in range(8, -1, -1):                                       # a week of days on which orders always came until four
        await world.pass_time(to=NOW.replace(hour=16, minute=5) - dt.timedelta(days=back))
        assert len(world.sent) == (back == 0)
    assert "Revenue**: the last entry came at 18:30 yesterday. On other days there are newer ones by 16:05." in world.sent[0][2].text
    await world.app.store.close()


async def test_alerts_that_cannot_work_are_refused_at_once(tmp_path):
    world = await alerting(tmp_path, refunds())
    with pytest.raises(TimingError, match='called "profit". I can watch Revenue'):
        await world.scheduler.add(said("tell me when profit is unusual"))
    world.app.meaning.metrics.append(Metric("Paid", source="shop", sql="SELECT SUM(amount) FROM payments", time_column="paid_at", confirmed=True))
    with pytest.raises(TimingError, match="don't know a metric"):
        await world.scheduler.add(said("tell me when paid is unusual", SELLER))
    noted = await world.scheduler.add(said("tell me when cancelled orders spike"))
    assert "Nobody has confirmed yet" in noted.note
    await world.app.store.close()


async def test_too_little_history_is_said(tmp_path):
    connection = shop.shop(5)
    fill(connection, "visits", "id INTEGER, seen_at TIMESTAMP", [[i, NOW - dt.timedelta(hours=8 + i)] for i in range(30)])
    world = await alerting(tmp_path, connection)
    world.app.meaning.metrics.append(Metric("Average visits", source="shop", sql="SELECT AVG(id) FROM visits", time_column="seen_at", confirmed=True))
    item = await world.scheduler.add(said("tell me when average visits are unusual"))
    assert "too little history" in item.note
    await world.app.store.close()


async def test_it_runs_by_itself(tmp_path):
    world = world_of(tmp_path)
    await world.app.library.open()
    world.gateway.scheduler = world.scheduler
    task = asyncio.create_task(world.scheduler.run())
    await asyncio.sleep(0.05)
    await world.scheduler.add(said("every day at 15:00, payments"))
    world.at = NOW.replace(hour=15, minute=0, tzinfo=world.app.calendar.zone).timestamp()
    world.scheduler._wake.set()
    async with asyncio.timeout(5):
        while not world.sent:
            await asyncio.sleep(0.01)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert len(world.sent) == 1
    await world.app.store.close()


async def test_stopping_gives_the_work_back(tmp_path):
    world = world_of(tmp_path)
    await world.app.library.open()
    item = await world.scheduler.add(said("every day at 15:00, payments"))
    held = asyncio.Event()

    async def slow(question):
        held.set()
        await asyncio.sleep(60)
    world.app.ask = slow
    world.at = NOW.replace(hour=15, minute=0, tzinfo=world.app.calendar.zone).timestamp()
    task = asyncio.create_task(world.scheduler.run())
    await asyncio.wait_for(held.wait(), 5)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert await world.app.store.runs(item.id) == []
    world.app.ask = world.ask
    world.start()
    await world.scheduler.load()
    await world.pass_time(minutes=3)
    assert len(world.sent) == 1
    await world.app.store.close()


async def test_a_store_of_an_older_version(tmp_path):
    world = world_of(tmp_path)
    store = world.app.store
    await store.save_schedule({"cron": "nonsense", "ask": "x"})
    await store.save_schedule({"cron": "0 9 * * *", "when": "every day at 9:00", "ask": "payments", "strange": 1, "to": "D1", "channel": "slack",
                               "by": {"channel": "slack", "id": "U1"}})
    assert [str(i) for i in await world.scheduler.listing(OWNER)] == ["Payments, every day at 9:00, to D1"]
    await store.close()
    assert isinstance(store, Store)
