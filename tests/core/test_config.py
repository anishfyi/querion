"""The settings file: common ways to write it work, and a mistake is one plain line."""
import pytest

from querion.config import Config, ConfigError

SHOP = [{"name": "shop", "kind": "duckdb", "path": "shop.duckdb"}]


def test_sources_by_name_are_the_same_as_a_list():
    by_name = Config.from_dict({"sources": {"shop": {"type": "duckdb", "path": "shop.duckdb"}}})
    assert by_name.sources == Config.from_dict({"sources": SHOP}).sources


def test_one_rule_without_a_list_is_that_rule():
    """As a list of letters it would hide nothing."""
    made = Config.from_dict({"people": {"roles": {"sales": {"hide": "shop.salaries", "tables": None}}}})
    assert made.roles["sales"].hide == ["shop.salaries"] and made.roles["sales"].tables == []


def test_an_app_without_settings_and_a_number_in_quotes():
    made = Config.from_dict({"channels": {"slack": None}, "limits": {"per_day": "20", "query_seconds": 10}})
    assert made.channels == {"slack": {}} and made.limits.per_day == 20 and made.limits.query_seconds == 10.0


def test_a_file_of_version_01_still_works():
    made = Config.from_dict({"company": "Acme", "model": "opus", "trove": {"enabled": False}, "claude_bin": "",
                             "database": {"dsn": "postgres://x"}, "limits": {"daily_per_user": 50, "max_steps": 7}})
    assert made.brain.model == "claude-opus-5-6" and made.limits.per_day == 50 and made.sources[0].kind == "postgres"


@pytest.mark.parametrize(("raw", "words"), [
    ({"pepole": {}}, "Did you mean `people`?"), ({"roles": {}}, "There is no `roles` in the settings"),
    ({"people": {"role": {}}}, "Did you mean `roles`?"), ({"people": {"roles": ["sales"]}}, "people.roles"),
    ({"people": {"roles": {"sales": {"hidden": ["shop.x"]}}}}, "hidden"), ({"people": {"roles": {"sales": {"hide": [1]}}}}, "people.roles.sales.hide"),
    ({"people": {"roles": {"sales": {"hide": {"shop": "x"}}}}}, "people.roles.sales.hide"), ({"people": {"roles": {"sales": {"manage": "no"}}}}, "true or false"),
    ({"people": {"members": ["Asha"]}}, "a name and a role"), ({"sources": "shop"}, "should be a list"), ({"sources": {"shop": "x"}}, "should be a list"),
    ({"limits": {"per_day": "many"}}, "limits.per_day"), ({"limits": {"steps": True}}, "limits.steps"), ({"channels": ["slack"]}, "channels"),
])
def test_a_mistake_is_told_in_one_line(raw, words):
    with pytest.raises(ConfigError) as told:
        Config.from_dict(raw)
    assert words in str(told.value) and "\n" not in str(told.value)


def test_a_bare_on_is_a_word_and_not_the_value_true(tmp_path):
    path = tmp_path / "querion.yaml"
    path.write_text("company: Acme\nchannels:\n  slack: {on: false, bot_token: x}\ncall: {on: true, only: Asha}\n")
    config = Config.load(path)
    assert config.channels["slack"] == {"on": False, "bot_token": "x"} and config.call == {"on": True, "only": "Asha"}
