"""The command line, as a person types it."""
import sys

import pytest

from querion import cli


@pytest.mark.parametrize(("typed", "rest"), [
    (["setup"], []), (["setup", "--chat"], ["--chat"]), (["setup", "--answers", "a.yaml", "--no-input"], ["--answers", "a.yaml", "--no-input"]),
    (["--config", "x.yaml", "setup", "--password"], ["--password"]), (["-v", "setup", "--help"], ["--help"]),
])
def test_setup_gets_its_own_options(typed, rest, monkeypatch):
    got = []
    monkeypatch.setitem(sys.modules, "querion.setup", type("S", (), {"main": staticmethod(lambda r, config=None: got.append((r, config)) or 0)}))
    monkeypatch.setattr(cli, "_part", lambda name: sys.modules[name])
    assert cli.main(typed) == 0
    assert got == [(rest, "x.yaml" if "--config" in typed else None)]


def test_a_question_may_hold_the_word_setup(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "do_ask", lambda args: seen.append(args.question) or 0)
    assert cli.main(["ask", "setup", "costs"]) == 0 and seen == [["setup", "costs"]]


def test_an_unknown_option_is_refused():
    with pytest.raises(SystemExit):
        cli.main(["doctor", "--chat"])


async def test_a_rule_that_hides_nothing_is_told(tmp_path, capsys):
    """`shop.salries` hides nothing, and nobody would notice before it matters."""
    import duckdb

    from querion.setup.health import examine
    with duckdb.connect(str(tmp_path / "shop.duckdb")) as db:
        db.execute("CREATE TABLE salaries (name TEXT, pay INT)")
    settings = tmp_path / "querion.yaml"

    async def told(hide):
        settings.write_text(f"sources: [{{name: shop, kind: duckdb, path: shop.duckdb}}]\npeople: {{roles: {{sales: {{hide: [{hide}]}}}}}}\n")
        code = await cli.do_check(cli.parser().parse_args(["--config", str(settings), "check"]))
        return code, " ".join(capsys.readouterr().out.split()), [f for f in await examine(settings) if f.part == "Roles"]
    code, words, found = await told("shop.salries")
    assert code == 1 and "`hide: shop.salries` matches nothing" in words and [f.state for f in found] == ["bad"]
    code, words, found = await told("shop.salaries.pay")
    assert code == 0 and "matches nothing" not in words and [f.state for f in found] == ["ok"]
    (tmp_path / "shop.duckdb").write_bytes(b"not a database")
    code, words, found = await told("shop.salries")
    assert code == 1 and [f.state for f in found] == ["warn"] and "couldn't be compared" in found[0].words
