"""From a question in Slack to the report that goes out later, with the real analyst, store, guard, scheduler and gateway.

Only the model and Slack's servers are stand-ins.
"""

import asyncio
import datetime as dt

import pytest
import shop
from shop import NOW
from test_schedule import SETTINGS

from querion.app import Querion
from querion.channels.gateway import Gateway
from querion.config import Config, Member
from querion.library import Library
from querion.mind.schedule import Scheduler
from tests.channels.fake_slack import FakeSlack
from tests.channels.helpers import running, until
from tests.core.stand_ins import Script

COUNT = ("query", {"source": "shop", "title": "Orders", "sql": "SELECT COUNT(*) AS n FROM orders"})


DRAFT = 'Draft: "How many orders are there?", every day at 15:00, to #sales on Slack. Shall I start this?'


class Place:
    def __init__(self, slack, tmp_path, *steps):
        more = {**SETTINGS, "channels": {"slack": slack.settings()}, "members": [Member("Priya", "owner", {"slack": "UPRIYA"})]}
        self.config = Config(company="Example", timezone="Asia/Kolkata", home=tmp_path, **more)
        self.at = NOW.replace(tzinfo=dt.timezone(dt.timedelta(minutes=330))).timestamp()
        self.brain, self.slack, self.home = Script(*steps), slack, tmp_path

    async def open(self):
        self.app = Querion(self.config, Library(self.config, [shop.Duck("shop", shop.shop())]), self.brain)
        await self.app.library.open()
        await self.app.store.open()
        self.gateway = Gateway(self.app, self.config, self.app.store)
        self.app.scheduler = self.gateway.scheduler = Scheduler(self.app, self.gateway, clock=lambda: self.at)
        return self

    def later(self, **span):
        self.at += dt.timedelta(**span).total_seconds()
        self.app.scheduler._wake.set()


@pytest.fixture
async def slack():
    async with FakeSlack() as fake:
        yield fake


def posts(slack, words):
    return [m for m in slack.named("chat.postMessage") if words in str(m)]


async def test_asked_in_slack_and_sent_when_it_is_due(slack, tmp_path):
    here = await Place(slack, tmp_path, [("schedule", {"do": "add", "when": "every day at 15:00", "ask": "How many orders are there?", "to": "#sales"}),
                                         DRAFT], [COUNT, "There are 905 orders."]).open()
    task = asyncio.create_task(here.app.scheduler.run())
    async with running(here.gateway):
        await slack.say("Tell #sales every day at 15:00 how many orders there are", thread="1766480000.000001")
        await until(lambda: "Shall I start this?" in str(slack.messages))
        await asyncio.sleep(0.05)
        assert here.app.scheduler.items == {}                                  # nothing goes to a channel before the yes
        await slack.say("Yes, start it", thread="1766480000.000001")
        item, = await until(lambda: list(here.app.scheduler.items.values()))
        assert str(item) == "How many orders are there?, every day at 15:00, to #sales"
        here.later(minutes=10)
        sent, = await until(lambda: posts(slack, "905 orders"))
        assert sent["channel"] == "#sales"
        await here.app.scheduler.settle()
        here.later(minutes=1)
        await asyncio.sleep(0.1)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert len(posts(slack, "905 orders")) == 1 and (await here.app.store.runs(item.id, 1))[0]["state"] == "sent"
    await here.app.close()


async def test_a_time_that_cannot_be_read_is_said_and_nothing_is_set_up(slack, tmp_path):
    here = await Place(slack, tmp_path, [("schedule", {"do": "add", "when": "now and then", "ask": "Orders"}), "When should it come?"]).open()
    async with running(here.gateway):
        await slack.say("Send me the orders now and then")
        await until(lambda: here.brain.results)
        assert here.brain.results[0].error and "couldn't read when" in here.brain.results[0].text
    assert here.app.scheduler.items == {}
    await here.app.close()
