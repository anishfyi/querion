"""Every kind of source loads, says how it was tested, and costs nothing until it is used. And the second lock on SQL."""

from __future__ import annotations

import subprocess
import sys

import pytest

from querion.sources import KINDS, make
from querion.sources._common import Quoting, mask, only_reads, secrets_in, short
from querion.sources.base import Source, SourceError

HEAVY = "asyncpg pymysql pymssql duckdb openpyxl mcp httpx httpx2 jwt cryptography".split()


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_loads_without_a_connection(kind):
    source = make("one", kind, {"base_dir": "."})
    assert isinstance(source, Source) and source.name == "one"
    assert source.proof and "\n" not in source.proof and source.proof[0].isupper()
    assert source.dialect or type(source).actions is not Source.actions


def test_nothing_heavy_is_loaded_until_a_source_needs_it():
    code = f"import sys, querion.sources; print([m for m in {HEAVY!r} if m in sys.modules])"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip() == "[]"


def test_an_unknown_kind_and_a_missing_driver(monkeypatch):
    with pytest.raises(SourceError, match="unknown kind 'oracle'"):
        make("one", "oracle", {})
    monkeypatch.setitem(KINDS, "gone", "querion.sources.gone:Gone")
    with pytest.raises(SourceError, match="needs a driver"):
        make("one", "gone", {})


READS = {"starts": ("select", "with"), "never": ("insert", "delete", "into", "drop"), "signs": ("->>",)}


@pytest.mark.parametrize(
    ("sql", "how"),
    [
        ("SELECT 1", Quoting()),
        ("  (SELECT 1)", Quoting()),
        ("SELECT 'drop; delete'", Quoting()),
        ("SELECT \"drop\", `into` FROM t", Quoting()),
        ("SELECT 'it''s; drop'", Quoting()),
        ("SELECT 'a\\'; drop table t --'", Quoting(escapes="'")),
        ("SELECT [drop] FROM t", Quoting(brackets=True)),
        ("SELECT $$; drop$$", Quoting(dollars=True)),
        ("SELECT 1 -- ; drop", Quoting()),
        ("SELECT 1 # ; drop", Quoting(comments=("#",))),
        ("SELECT /* ; drop */ 1", Quoting()),
        ("SELECT dropped, insertion FROM t", Quoting()),
    ],
)
def test_reads_pass_the_second_lock(sql, how):
    only_reads(sql, how, **READS)


@pytest.mark.parametrize(
    ("sql", "how"),
    [
        ("", Quoting()),
        ("DROP TABLE t", Quoting()),
        ("/* SELECT */ DROP TABLE t", Quoting()),
        ("SELECT 1; SELECT 2", Quoting()),
        ("WITH x AS (DELETE FROM t RETURNING *) SELECT * FROM x", Quoting()),
        ("SELECT * INTO t2 FROM t", Quoting()),
        ("SELECT 1 ->> DROP", Quoting()),
        ("SELECT 'a\\'; drop table t --'", Quoting()),                       # here the backslash is just a character
        ("SELECT 'a\\\\'; drop table t --'", Quoting(escapes="'")),
        ("SELECT r'\\'; drop table t --'", Quoting(escapes="'", raw=True)),
        ("SELECT 1 --x\n; drop table t", Quoting()),
        ("SELECT 1 --; drop table t", Quoting(spaced_dashes=True)),
        ("SELECT /* /* */ drop */ 1", Quoting()),
        ("SELECT /*! drop */ 1", Quoting()),
        ("SELECT 'open", Quoting()),
        ("SELECT /* open", Quoting()),
        ("SELECT 1\0; drop", Quoting()),
        ("SELECT 1 # \n drop", Quoting(comments=("#",))),
    ],
)
def test_writes_do_not_pass_the_second_lock(sql, how):
    if "/*!" in sql:
        with pytest.raises(SourceError):
            only_reads(sql, how, starts=("select",), never=("/*!",))
        return
    with pytest.raises(SourceError):
        only_reads(sql, how, **READS)


def test_secrets_are_found_and_hidden():
    settings = {
        "url": "postgres://ann:pa55-word@db/x",
        "headers": {"X-Thing": "Bearer tok-123456"},
        "env": {"PLACE": "hidden-123"},
        "about": "token shop",
        "credentials": '{"private_key": "-----KEY-----abc", "client_email": "q@x.iam"}',
        "private_key_file": "keys/me.p8",
        "database": "orders-db",
    }
    found = secrets_in(settings)
    text = mask("pa55-word tok-123456 hidden-123 -----KEY-----abc q@x.iam keys/me.p8 orders-db postgres://ann:pa55-word@db/x", found)
    assert text == "••• ••• ••• ••• q@x.iam keys/me.p8 orders-db postgres://db/x"
    assert secrets_in({"credentials": "google-key.json"}) == []


def test_messages_are_short_and_keep_their_shape():
    assert short("a  \n\n  b\n") == "a\n  b" and len(short("x" * 900)) == 601
