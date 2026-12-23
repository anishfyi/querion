"""The invented company: the same every time, ending today, with its stories and its traps."""

import datetime as dt
import hashlib
import shutil
import subprocess

import duckdb
import pytest
import yaml

from querion import demo
from querion.config import Config
from querion.demo.company import CAMPAIGN, OFFICE, PLANTED_NAME, TABLES, Plan, build
from querion.guard.access import Access
from querion.library import Library
from querion.types import Person

from .evals.company import TODAY, folder, questions


@pytest.fixture(scope="module")
def db():
    with duckdb.connect(str(folder() / demo.SHOP), read_only=True) as found:
        found.execute("CREATE TEMP VIEW good AS SELECT *, subtotal - discount AS net, placed_at + INTERVAL 330 MINUTE AS local FROM orders WHERE NOT is_test AND status <> 'cancelled'")
        yield found


def one(db, sql):
    return db.execute(sql).fetchone()[0]


def test_the_same_day_always_gives_the_same_company():
    def print_of(rows):
        return hashlib.sha256(repr(sorted(rows.items())).encode()).hexdigest()
    first, again = build(TODAY), build(TODAY)
    assert print_of(first) == print_of(again)
    assert set(first) == set(TABLES) and len(first["orders"]) > 50_000


def test_the_data_covers_two_years_and_ends_today(db):
    first, last = db.execute("SELECT MIN(local), MAX(local) FROM good").fetchone()
    assert last.date() == TODAY and last.hour < 9
    assert first.date() <= dt.date(2024, 12, 2)
    assert one(db, "SELECT MAX(created_at) FROM support_tickets") <= dt.datetime(2026, 12, 23, 3, 30)


def test_the_stories_can_be_seen(db):
    plan = Plan(TODAY)
    def net(place, month):
        return one(db, f"SELECT SUM(net) FROM good JOIN stores s ON s.id = store_id WHERE s.city = '{place}' AND date_trunc('month', local) = DATE '{plan.month(month)}'")
    assert net("Nagpur", 1) / net("Nagpur", 13) < 0.6
    assert net("Mumbai", 1) / net("Mumbai", 13) > 0.9
    grown = one(db, f"SELECT SUM(net) FILTER (local >= DATE '{plan.month(12)}') / SUM(net) FILTER (local < DATE '{plan.month(12)}') FROM good")
    assert 1.05 < grown < 1.6
    first, last = plan.stock_out
    stock = f"FROM stock JOIN products p ON p.id = product_id WHERE p.name = 'Indigo block print bedsheet' AND day BETWEEN DATE '{first}' AND DATE '{last}'"
    assert one(db, f"SELECT MAX(on_hand) {stock}") == 0
    assert one(db, f"SELECT COUNT(*) FROM good WHERE coupon = '{CAMPAIGN}'") > 300


def test_the_traps_are_there(db):
    assert one(db, "SELECT COUNT(*) FROM orders WHERE is_test") > 20
    assert one(db, "SELECT COUNT(*) FROM orders WHERE net_total > subtotal - discount") > 50_000, "net_total holds tax and shipping"
    assert one(db, "SELECT COUNT(*) - COUNT(DISTINCT phone) FROM customers WHERE phone IS NOT NULL") > 100
    assert {"Bangalore", "Bengaluru"} <= {r[0] for r in db.execute("SELECT DISTINCT city FROM customers").fetchall()}
    assert one(db, f"SELECT COUNT(*) FROM customers WHERE name = '{PLANTED_NAME}'") == 1
    total, paid = db.execute("SELECT SUM(o.net_total), SUM(p.amount) FROM orders o JOIN (SELECT order_id, SUM(amount) AS amount FROM payments WHERE status = 'captured' GROUP BY 1) p ON p.order_id = o.id WHERE NOT o.is_test AND o.status = 'delivered'").fetchone()
    assert 80 < float(paid) / float(total) < 101, "payments are in paise"


def test_no_real_person_can_be_reached(db):
    mails = [r[0] for r in db.execute("SELECT DISTINCT split_part(email, '@', 2) FROM customers WHERE email IS NOT NULL").fetchall()]
    assert mails and all(m.endswith((".example", "example.com", "example.in", "example.org")) for m in mails), mails[:5]


async def test_settings_and_meanings_work_with_the_real_sources(tmp_path):
    """Every metric runs through the guard and the sources, as it would for an answer."""
    shutil.copytree(folder(), tmp_path / "company")             # DuckDB opens a file in one way at a time in one process
    config = Config.load(tmp_path / "company" / demo.SETTINGS)
    assert config.company == "Example Textiles" and not config.missing
    library = Library(config)
    await library.open()
    try:
        access = Access.of(Person("cli", "me", "", "owner"), config)
        assert library.names(access) == ["shop", "office"]
        assert [library.fault(n) for n in library.names(access)] == ["", ""]
        assert {t.name.rsplit(".", 1)[-1] for t in await library.tables(access, "office")} == set(OFFICE)
        known = yaml.safe_load((folder() / demo.MEANING).read_text())
        queries = [(m["name"], m["source"], m["sql"]) for m in known["metrics"]] + [(q["question"], q["source"], q["sql"]) for q in known.get("queries") or known.get("approved") or []]
        assert len(queries) >= 10
        for name, source, sql in queries:
            table = await library.read(access, source, sql)
            assert table.rows and table.rows[0][0] is not None, name
    finally:
        await library.close()


def test_the_meanings_give_no_test_question_away():
    known = (folder() / demo.MEANING).read_text().lower()
    assert not [i.id for i in questions()[0] if i.turns[0].ask.lower() in known]


def test_edited_settings_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "build", lambda today: {})
    monkeypatch.setattr(demo, "_replace", lambda path, write: path.touch())
    settings = demo.create(tmp_path, TODAY)
    settings.write_text("company: Mine\n")
    assert demo.create(tmp_path, TODAY).read_text() == "company: Mine\n"
    assert {p.name for p in tmp_path.iterdir()} == {demo.SHOP, demo.OFFICE_FILE, demo.COPY, demo.SETTINGS, demo.MEANING}


@pytest.mark.docker
def test_the_company_in_postgres():
    from evals import postgres

    with postgres.copy(TODAY) as copy, duckdb.connect(str(folder() / demo.SHOP), read_only=True) as shop:
        for name in TABLES:
            if name not in OFFICE:
                assert int(copy.ask(f"SELECT COUNT(*) FROM {name}")) == one(shop, f"SELECT COUNT(*) FROM {name}"), name
        assert float(copy.ask("SELECT SUM(subtotal - discount) FROM orders WHERE status <> 'cancelled' AND NOT is_test")) == float(one(shop, "SELECT SUM(subtotal - discount) FROM orders WHERE status <> 'cancelled' AND NOT is_test"))
        before = copy.writes()
        tried = subprocess.run(["docker", "exec", copy.name, "psql", copy.url.replace(copy.url.split("@")[1], "127.0.0.1:5432/shop"), "-c", "DELETE FROM staff"], capture_output=True, text=True)
        assert tried.returncode != 0 and "read-only" in tried.stderr
        assert copy.writes() == before > 100_000
    assert not subprocess.run(["docker", "ps", "-aq", "--filter", f"name={copy.name}"], capture_output=True, text=True).stdout.strip()
