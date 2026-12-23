"""Works out every example number on the home page from the company in `querion demo`.

    uv run python docs/_source/figures.py      (in the repository, after `uv sync`)

The company is the same for the same date, so the numbers on the site can be made again
at any time. They land in figures.json, and build.py puts them into the pages.
"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
from decimal import Decimal
from pathlib import Path

import duckdb

from querion.demo import create

TODAY = dt.date(2026, 12, 23)
OUT = Path(__file__).with_name("figures.json")
ANSWERS = Path(__file__).with_name("answers.json")
SOLD = "status <> 'cancelled' AND NOT is_test"
LOCAL = "placed_at + INTERVAL 330 MINUTE"


def money(value: float) -> str:
    return f"₹{value:,.0f}"


def change(now: float, before: float) -> float:
    return round(100 * (now - before) / before, 1)


def day(value: dt.date) -> str:
    return f"{value.day} {value:%b}"


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        create(folder, TODAY)
        db = duckdb.connect(f"{folder}/shop.duckdb", read_only=True)
        ask = lambda sql: [tuple(float(v) if isinstance(v, Decimal) else v for v in row) for row in db.execute(sql).fetchall()]                                       # noqa: E731
        weeks = ask(f"""SELECT CAST(date_trunc('week', {LOCAL}) AS DATE) AS week, SUM(subtotal - discount),
                               SUM(subtotal - discount) FILTER (store_id IS NULL), SUM(subtotal - discount) FILTER (store_id IS NOT NULL), COUNT(*), SUM(net_total)
                        FROM orders WHERE {SOLD} AND {LOCAL} >= '2026-10-26' AND {LOCAL} < '2026-12-21' GROUP BY 1 ORDER BY 1""")
        last, before = weeks[-1], weeks[-2]
        by = {str(w[0]): w for w in weeks}
        low, after = by["2026-11-16"], by["2026-11-23"]
        best = ask(f"""SELECT p.name, SUM(i.line_total) AS sales FROM order_items i JOIN orders o ON o.id = i.order_id JOIN products p ON p.id = i.product_id
                       WHERE o.{SOLD.replace("is_test", "o.is_test")} AND o.{LOCAL} >= '2026-10-01' GROUP BY 1 ORDER BY 2 DESC LIMIT 5""")
        online = """SELECT COUNT(*), COUNT(*) FILTER (p.status = 'failed') FROM payments p JOIN orders o ON o.id = p.order_id
                    WHERE p.method = 'upi' AND o.store_id IS NULL AND NOT o.is_test AND CAST(p.created_at + INTERVAL 330 MINUTE AS DATE)"""
        upi, usual = ask(f"{online} BETWEEN '2026-11-17' AND '2026-11-20'")[0], ask(f"{online} NOT BETWEEN '2026-11-17' AND '2026-11-20'")[0]
        failed = [(d, ask(f"{online} = '{d}'")[0]) for d in (dt.date(2026, 11, 15 + i) for i in range(8))]
        ordered = dict(ask(f"""WITH o AS (SELECT RIGHT(regexp_replace(c.phone, '[^0-9]', '', 'g'), 10) AS who, {LOCAL} AS made FROM orders JOIN customers c ON c.id = customer_id WHERE {SOLD}),
                                    f AS (SELECT who, date_trunc('month', MIN(made)) AS began FROM o GROUP BY 1)
                               SELECT concat(began = date_trunc('month', made), month(made)), COUNT(DISTINCT who) FROM o JOIN f USING (who)
                               WHERE made >= '2026-12-01' OR made >= '2026-11-01' AND made < '2026-11-23 08:59' GROUP BY 1"""))
        lost = ask(f"""SELECT COUNT(*), SUM(subtotal - discount) FROM orders WHERE status = 'cancelled' AND cancel_reason = 'payment failed'
                       AND {LOCAL} >= '2026-11-17' AND {LOCAL} < '2026-11-21' AND store_id IS NULL AND NOT is_test""")[0]
        visits = dict(ask("SELECT CAST(date_trunc('week', day) AS DATE), SUM(sessions) FROM web_sessions WHERE day BETWEEN '2026-11-16' AND '2026-11-29' GROUP BY 1"))
        empty = ask("SELECT COUNT(DISTINCT product_id) FROM stock WHERE on_hand = 0 AND day BETWEEN '2026-11-16' AND '2026-11-22'")[0][0]
        prices = ask("SELECT COUNT(*) FROM price_changes WHERE changed_on BETWEEN '2026-11-01' AND '2026-11-22'")[0][0]
        stock = ask("""SELECT p.name, s.on_hand FROM stock s JOIN products p ON p.id = s.product_id
                       WHERE s.day = (SELECT MAX(day) FROM stock) ORDER BY s.on_hand LIMIT 4""")
        festival = [ask(f"SELECT SUM(subtotal - discount) FROM orders WHERE {SOLD} AND {LOCAL} >= '{a}' AND {LOCAL} < '{b}'")[0][0]
                    for a, b in (("2026-10-12", "2026-11-09"), ("2025-09-23", "2025-10-21"))]        # the 28 days that end on Diwali
        late = ask("""SELECT courier, 100.0 * AVG(CASE WHEN CAST(delivered_at + INTERVAL 330 MINUTE AS DATE) > promised_on THEN 1 ELSE 0 END) FROM shipments
                      WHERE status = 'delivered' AND delivered_at + INTERVAL 330 MINUTE >= '2026-11-01' AND delivered_at + INTERVAL 330 MINUTE < '2026-12-01' GROUP BY 1 ORDER BY 2 DESC""")
    gap = after[2] - low[2]
    found = {
        "weeks": [[day(w[0]), round(w[1])] for w in weeks],
        "weeks_total": money(sum(w[1] for w in weeks)),
        "last_week": money(last[1]), "last_week_raw": round(last[1]), "week_before": money(before[1]), "last_change": abs(change(last[1], before[1])),
        "last_orders": f"{last[4]:,}", "last_average": money(last[1] / last[4]),
        "stores_last": money(last[3]), "stores_change": abs(change(last[3], before[3])), "online_last": money(last[2]), "online_change": abs(change(last[2], before[2])),
        "with_tax": money(last[5]), "tax_gap": money(last[5] - last[1]),
        "low_week": money(low[2]), "low_after": money(after[2]), "low_drop": round(abs(change(low[2], after[2]))), "low_gap": money(gap),
        "low_total": money(low[1]),
        "upi_tried": upi[0], "upi_failed": upi[1], "upi_share": round(100 * upi[1] / upi[0]), "upi_usual": round(100 * usual[1] / usual[0], 1),
        "lost_orders": lost[0], "lost_sales": money(lost[1]), "lost_share": round(100 * float(lost[1]) / float(gap)),
        "visits_low": f"{visits[dt.date(2026, 11, 16)]:,}", "visits_drop": round(abs(change(visits[dt.date(2026, 11, 16)], visits[dt.date(2026, 11, 23)]))),
        "stock_out": empty, "price_changes": prices,
        "stores_low": money(low[3]), "stores_more": round(change(low[3], after[3])),
        "best": [[n, round(v)] for n, v in best], "stock": [[n, v] for n, v in stock],
        "festival_now": round(festival[0]), "festival_then": round(festival[1]), "festival": money(festival[0]), "festival_before": money(festival[1]), "festival_change": change(festival[0], festival[1]),
        "late": [[n, round(v, 1)] for n, v in late],
    }
    # The words on the home page say these things, so they have to be true.
    assert last[1] < before[1] and last[2] < before[2] and last[3] < before[3] and found["online_change"] > found["stores_change"], "last week fell, online more than the stores"
    assert round(last[1] / 1e6, 1) == 1.6 and round(found["last_change"]) == 4, "one point six million, four percent less"
    assert late[0][0] == "Swiftline" and 45 <= late[0][1] < 50, "nearly half of Swiftline's parcels were late"
    assert low[2] < after[2] and low[3] > after[3] and not empty and not prices and found["lost_share"] < 60, "what the helpers found"
    assert round(sum(w[1] for w in weeks) / 1e7, 2) == 1.55 and round(max(w[1] for w in weeks) / 1e5, 1) == 31.5 and weeks[1][1] == max(w[1] for w in weeks), "the first answer"
    assert best[0][0] == "Chanderi silk saree" and round(best[0][1] / 1e5, 1) == 16.4, "the second answer"
    assert (ordered["true12"], ordered["false12"]) == (665, 783) and (change(665, ordered["true11"]), change(783, ordered["false11"])) == (-21.0, -17.5), "the third answer"
    assert min(100 * f / t for d, (t, f) in failed if 17 <= d.day <= 20) >= 93, "the fourth answer"
    OUT.write_text(json.dumps(found, ensure_ascii=False, indent=1, default=float) + "\n")
    answers = json.loads(ANSWERS.read_text())
    lakh = lambda v: f"₹{v / 1e5:.1f}L"                                                     # noqa: E731
    answers[0]["rows"] = [[day(w[0]), round(w[1]), lakh(w[1])] for w in weeks]
    answers[1]["rows"] = [[n, round(v), lakh(v)] for n, v in best]
    answers[2]["rows"] = [[f"{who}, {month}", ordered[key], f"{ordered[key]:,}"] for who, month, key in
                          (("New", "November", "true11"), ("New", "December", "true12"), ("Returning", "November", "false11"), ("Returning", "December", "false12"))]
    answers[3]["rows"] = [[day(d), round(100 * f / t, 1), f"{100 * f / t:.0f}%"] for d, (t, f) in failed]
    ANSWERS.write_text(json.dumps(answers, ensure_ascii=False, indent=1) + "\n")
    print(OUT.read_text())


if __name__ == "__main__":
    main()
