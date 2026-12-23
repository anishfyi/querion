import random

import pytest

from querion.mind import yamledit
from querion.mind.yamledit import YamlError, append, read, remove, update

TEXT = '''# Our words. Ask Meera before you change revenue.

metrics:
  - name: Revenue        # agreed in the March meeting
    sql: |
      SELECT SUM(total)
      FROM orders
      WHERE status <> 'cancelled'   # not a YAML comment
    synonyms: [sales, turnover]
    # finance wants this one up
    good: up

  # The next one is a draft
  - name: Orders
    sql: SELECT COUNT(*) FROM orders
    confirmed: true

terms:
  - word: GMV
    means: >
      Everything that was sold,
      refunds included.
  - {word: AOV, means: average order value}

# end of file
'''


def comments(text):
    return [line[line.index("#"):] for line in text.splitlines() if "#" in line]


def test_one_value_changes_and_nothing_else():
    out = update(TEXT, "metrics", 0, {"good": "down"})
    assert out == TEXT.replace("good: up", "good: down")
    assert update(TEXT, "metrics", 1, {"confirmed": False}) == TEXT.replace("confirmed: true", "confirmed: false")


def test_a_query_in_a_block_changes():
    out = update(TEXT, "metrics", 0, {"sql": "SELECT 1\nFROM orders\n"})
    assert read(out)["metrics"][0]["sql"] == "SELECT 1\nFROM orders\n"
    assert "    sql: |\n      SELECT 1\n      FROM orders\n    synonyms: [sales, turnover]" in out
    assert [c for c in comments(TEXT) if "YAML" not in c] == comments(out)
    short = update(TEXT, "metrics", 0, {"sql": "SELECT 2"})
    assert "    sql: SELECT 2\n    synonyms" in short


def test_new_and_removed_keys():
    out = update(TEXT, "metrics", 1, {"unit": "orders", "synonyms": ["order count", "number: of"]})
    assert read(out)["metrics"][1]["synonyms"] == ["order count", "number: of"] and comments(out) == comments(TEXT)
    back = update(out, "metrics", 1, {"unit": None, "synonyms": None})
    assert back == TEXT


def test_add_to_a_section():
    out = append(TEXT, "metrics", {"name": "Refunds", "sql": "SELECT SUM(amount)\nFROM refunds", "confirmed": False})
    assert comments(out) == comments(TEXT) and [m["name"] for m in read(out)["metrics"]] == ["Revenue", "Orders", "Refunds"]
    assert "    confirmed: true\n\n  - name: Refunds\n    sql: |-\n      SELECT SUM(amount)\n" in out
    out = append(TEXT, "terms", {"word": "on", "means": "yes: really"})
    assert read(out)["terms"][-1] == {"word": "on", "means": "yes: really"} and out.endswith("\n# end of file\n")


@pytest.mark.parametrize("text", ["", "# only a comment\n", "terms:\n", "terms: []\n", "terms: []   # none yet\nmetrics:\n  - name: a\n", "metrics:\n- name: a",
                                  "terms:\n# later\n", "terms: ~\n"])
def test_add_where_there_was_nothing(text):
    out = append(text, "terms", {"word": "GMV", "means": "all sales"})
    assert read(out)["terms"] == [{"word": "GMV", "means": "all sales"}]
    assert comments(out) == comments(text)
    assert "terms" in read(remove(out, "terms", 0)) and not read(remove(out, "terms", 0))["terms"]


def test_remove():
    out = remove(TEXT, "metrics", 1)
    assert [m["name"] for m in read(out)["metrics"]] == ["Revenue"] and comments(out) == comments(TEXT)
    assert [t["word"] for t in read(remove(TEXT, "terms", 0))["terms"]] == ["AOV"]


def test_one_line_entries():
    out = update(TEXT, "terms", 1, {"means": "sales, divided by orders"})
    assert "  - {word: AOV, means: 'sales, divided by orders'}\n" in out and comments(out) == comments(TEXT)
    flow = "terms: [{word: a, means: b}, {word: c, means: d}]\nmetrics: []\n"
    assert len(read(append(flow, "terms", {"word": "e", "means": "f"}))["terms"]) == 3
    assert len(read(remove(flow, "terms", 0))["terms"]) == 1


def test_lists_written_in_two_ways():
    text = "metrics:\n- name: a\n  synonyms:\n  - one\n  - two\n  good: up\n"
    out = update(text, "metrics", 0, {"synonyms": ["three"]})
    assert out == "metrics:\n- name: a\n  synonyms: [three]\n  good: up\n"


def test_words_stay_words():
    data = read("terms:\n  - {word: on, means: no}\n  - {word: 12:30, means: 2026-12-23}\n  - {word: 007, means: 1e3}\n")
    assert data["terms"][0] == {"word": "on", "means": "no"} and data["terms"][1] == {"word": "12:30", "means": "2026-12-23"}


def test_faults_name_the_line():
    with pytest.raises(YamlError, match="line 3"):
        read("metrics:\n  - name: a\n   sql: b\n")
    with pytest.raises(YamlError, match="sections"):
        read("- a\n- b\n")
    with pytest.raises(YamlError):
        read("a: !!python/object/apply:os.system ['true']")


def test_windows_line_ends():
    text = TEXT.replace("\n", "\r\n")
    out = update(text, "metrics", 0, {"good": "down"})
    assert read(out)["metrics"][0]["good"] == "down"


def test_random_edits_never_lose_data_or_comments():
    values = ["plain", "with: colon", "# not a comment", "two\nlines", "two\nlines\n", " lead", "trail \nx", "", "'q\"", "no", "12", "ह\nx", "- dash",
              "{start} and {end}", "a" * 300, "x\n\n\ny\n", ["a", "b, c"], ["long " * 30, "b"], [], True, 5, "\ttab", "%", "@at", "| pipe", "null", "end:"]
    r = random.Random(5)
    for _ in range(60):
        text = TEXT
        for _ in range(12):
            data = read(text)
            section = r.choice(["metrics", "terms", "joins"])
            items = data.get(section) or []
            what = r.choice(["append", "update", "update", "remove"])
            if what == "append" or not items:
                text = append(text, section, {"name": r.choice(values[:4]), "sql": r.choice(values), "x": r.choice(values)})
            elif what == "remove":
                text = remove(text, section, r.randrange(len(items)))
            else:
                text = update(text, section, r.randrange(len(items)), {r.choice(["sql", "x", "good"]): r.choice([*values, None])})
        assert "# Our words. Ask Meera before you change revenue." in text and "# end of file" in text
    assert yamledit.read(text) is not None
