"""Snowflake, BigQuery and Databricks, against stand-ins that answer as their documentation says. The real services aren't reached here."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
from decimal import Decimal
from urllib.parse import parse_qs

import jwt
import pytest
from api_standin import Asked, Standin
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from querion.sources import make
from querion.sources.base import SourceError

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


@pytest.fixture(autouse=True)
def no_google_login(monkeypatch, tmp_path):
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))


# --- Snowflake ------------------------------------------------------------------

def sf_columns(*pairs):
    return [{"name": n, "type": t, "scale": s, "precision": 38, "nullable": True} for n, t, s in pairs]


class Snowflake:
    """Answers as described in "Snowflake SQL API reference" and "Handling responses"."""

    def __init__(self, tables: dict[str, tuple[list, list]] | None = None) -> None:
        self.running, self.answers, self.stopped = 0, tables or {}, []
        self.statements: dict[str, str] = {}

    def __call__(self, asked: Asked):
        if asked.method == "POST" and asked.path == "/api/v2/statements":
            handle = f"01a-{len(self.statements)}"
            self.statements[handle] = asked.json["statement"]
            return 202, {"code": "333334", "message": "Asynchronous execution in progress.", "statementHandle": handle,
                         "statementStatusUrl": f"/api/v2/statements/{handle}"}
        handle = asked.path.split("/")[4]
        if asked.path.endswith("/cancel"):
            self.stopped.append(handle)
            return 200, {"code": "000604", "sqlState": "57014", "message": "SQL execution canceled", "statementHandle": handle}
        sql = self.statements[handle]
        if "SLOW" in sql or self.running:
            self.running = max(0, self.running - 1)
            return 202, {"code": "333334", "message": "Asynchronous execution in progress.", "statementHandle": handle}
        if "WRONG" in sql:
            return 422, {
                "code": "002003",
                "sqlState": "42S02",
                "message": "SQL compilation error:\nObject 'WRONG' does not exist or not authorized.",
                "statementHandle": handle,
            }
        types, rows = next((v for k, v in self.answers.items() if k in sql), (sf_columns(("1", "fixed", 0)), [["1"]]))
        number = int(asked.query.get("partition", 0))
        if number:
            return 200, {"data": rows[number * 2:number * 2 + 2]}
        parts = [{"rowCount": len(rows[i:i + 2])} for i in range(0, max(1, len(rows)), 2)]
        return 200, {
            "code": "090001",
            "statementHandle": handle,
            "resultSetMetaData": {"numRows": len(rows), "format": "jsonv2", "rowType": types, "partitionInfo": parts},
            "data": rows[:2],
        }


def snowflake(url: str, **more):
    return make("wh", "snowflake", {"account": "myorg-shop", "host": url, "database": "shop", "schema": "public", "warehouse": "compute",
                       "user": "querion", "private_key": PEM, **more})


async def test_snowflake_values_and_request():
    types = sf_columns(
        ("ID", "fixed", 0),
        ("TOTAL", "fixed", 2),
        ("RATE", "real", 0),
        ("PAID", "boolean", 0),
        ("DAY", "date", 0),
        ("AT", "timestamp_ntz", 9),
        ("ZONED", "timestamp_tz", 9),
        ("LOCAL", "timestamp_ltz", 9),
        ("CLOCK", "time", 9),
        ("Mixed", "text", 0),
        ("EMPTY", "text", 0),
    )
    row = [
        "7",
        "19.90",
        "0.5",
        "true",
        "18262",
        "1611871777.123456789",
        "1616173619.000000000 1500",
        "1616173619.000000000",
        "82919.000000000",
        "a",
        None,
    ]
    async with Standin(Snowflake({"FROM orders": (types, [row])})) as server:
        source = snowflake(server.url)
        table = await source.query("SELECT * FROM orders;", limit=10, timeout=30)
        await source.close()
    assert table.columns == ["id", "total", "rate", "paid", "day", "at", "zoned", "local", "clock", "Mixed", "empty"]
    assert table.rows[0] == [
        7,
        Decimal("19.90"),
        0.5,
        True,
        dt.date(2020, 1, 1),
        dt.datetime(2021, 1, 28, 22, 9, 37, 123456),
        dt.datetime(2021, 3, 19, 18, 6, 59, tzinfo=dt.timezone(dt.timedelta(hours=1))),
        dt.datetime(2021, 3, 19, 17, 6, 59, tzinfo=dt.UTC),
        "23:01:59",
        "a",
        None,
    ]
    sent = next(a for a in server.asked if a.method == "POST" and "orders" in a.json["statement"])
    assert sent.json == {"statement": "SELECT * FROM orders", "timeout": 30, "database": "SHOP", "schema": "PUBLIC", "warehouse": "COMPUTE",
                         "parameters": {"multi_statement_count": "1", "rows_per_resultset": 11, "query_tag": "querion"}}
    assert sent.headers["x-snowflake-authorization-token-type"] == "KEYPAIR_JWT"
    claims = jwt.decode(sent.headers["authorization"].split()[1], KEY.public_key(), algorithms=["RS256"])
    assert (
        claims["sub"] == "MYORG-SHOP.QUERION"
        and claims["iss"].startswith("MYORG-SHOP.QUERION.SHA256:")
        and claims["exp"] - claims["iat"] <= 3600
    )


async def test_snowflake_reads_all_parts_and_says_when_there_is_more():
    rows = [[str(i)] for i in range(7)]
    async with Standin(Snowflake({"FROM t": (sf_columns(("N", "fixed", 0)), rows)})) as server:
        source = snowflake(server.url)
        assert [r[0] for r in (await source.query("SELECT n FROM t", limit=10, timeout=30)).rows] == list(range(7))
        part = await source.query("SELECT n FROM t", limit=3, timeout=30)
        assert len(part.rows) == 3 and part.truncated
        await source.close()


async def test_snowflake_errors_time_limit_and_cancel():
    answers = Snowflake()
    async with Standin(answers) as server:
        source = snowflake(server.url)
        with pytest.raises(SourceError, match="Object 'WRONG' does not exist"):
            await source.query("SELECT * FROM WRONG", limit=10, timeout=30)
        with pytest.raises(SourceError, match="longer than 0.3 seconds"):
            await source.query("SELECT SLOW", limit=10, timeout=0.3)
        assert len(answers.stopped) == 1
        task = asyncio.create_task(source.query("SELECT SLOW, 2", limit=10, timeout=30))
        while not any("SLOW, 2" in s for s in answers.statements.values()):  # noqa: ASYNC110
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(answers.stopped) == 2
        await source.close()


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO t VALUES (1)",
        "SELECT 1; DROP TABLE t",
        "SHOW TABLES ->> DROP TABLE t",
        "SHOW TABLES ->> INSERT INTO x SELECT * FROM $1",
        "CALL wipe()",
        "EXECUTE IMMEDIATE 'drop table t'",
        "WITH x AS PROCEDURE () RETURNS INT AS $$ drop $$ CALL x()",
        "COPY INTO @stage FROM t",
        "BEGIN DROP TABLE t; END",
        "USE ROLE accountadmin",
        "SELECT SYSTEM$CANCEL_ALL_QUERIES(1)",
        "SELECT system$wait(60)",
        "SELECT 1 // x\n; DROP TABLE t",
        "SELECT 'a\\\\'; DROP TABLE t --'",
        "/* */ TRUNCATE TABLE t",
        "REMOVE @stage",
        "PUT file://x @stage",
        "ALTER SESSION SET x = 1",
        "",
    ],
)
async def test_snowflake_refuses_before_sending(sql):
    async with Standin(Snowflake()) as server:
        source = snowflake(server.url)
        with pytest.raises(SourceError):
            await source.query(sql, limit=10, timeout=5)
        assert not server.asked


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 'a; drop table t'",
        'SELECT "update" FROM t',
        "WITH a AS (SELECT 1) SELECT * FROM a",
        "SELECT $$it's; $$",
        "SHOW TABLES",
        "SELECT GET(v, 'a') FROM t -- drop\n",
        "SELECT 'a\\'; DROP TABLE t --'",
    ],
)
async def test_snowflake_lets_reads_through(sql):
    async with Standin(Snowflake()) as server:
        source = snowflake(server.url)
        await source.query(sql, limit=10, timeout=5)
        await source.close()


def text_rows(names, rows):
    return sf_columns(*((n, "text", 0) for n in names)), rows


async def test_snowflake_schema_and_check():
    grants = text_rows(
        ["created_on", "privilege", "granted_on", "name"],
        [["x", "USAGE", "DATABASE", "SHOP"], ["x", "SELECT", "TABLE", "SHOP.PUBLIC.ORDERS"]],
    )
    answers = {
        "SELECT COUNT(*) FROM information_schema.tables": (sf_columns(("N", "fixed", 0)), [["2"]]),
        "CURRENT_VERSION()": text_rows("abcd", [["10.1", "QUERION", "QUERION", '{"roles":"","value":""}']]),
        "SHOW GRANTS": grants,
        "FROM information_schema.tables": text_rows(
            "abcd", [["PUBLIC", "ORDERS", "900000", "Paid orders"], ["PUBLIC", "Users 1", None, None]]
        ),
        "FROM information_schema.columns": text_rows(
            "abcdefgh",
            [
                ["PUBLIC", "ORDERS", "ID", "NUMBER", "38", "0", "NO", None],
                ["PUBLIC", "ORDERS", "USER_ID", "NUMBER", "38", "0", "YES", "Buyer"],
                ["PUBLIC", "Users 1", "Id", "NUMBER", "38", "0", "NO", None],
            ],
        ),
        "SHOW PRIMARY KEYS": text_rows(["schema_name", "table_name", "column_name", "key_sequence"], [["PUBLIC", "ORDERS", "ID", "1"]]),
        "SHOW IMPORTED KEYS": text_rows(
            [
                "pk_schema_name",
                "pk_table_name",
                "pk_column_name",
                "fk_schema_name",
                "fk_table_name",
                "fk_column_name",
                "key_sequence",
                "fk_name",
            ],
            [["PUBLIC", "Users 1", "Id", "PUBLIC", "ORDERS", "USER_ID", "1", "fk"]],
        ),
    }
    async with Standin(Snowflake(answers)) as server:
        source = snowflake(server.url)
        orders, users = await source.tables()
        assert (orders.name, orders.rows, orders.about, orders.keys) == ("orders", 900000, "Paid orders", ["id"])
        assert [(c.name, c.type, c.nullable, c.about) for c in orders.columns] == [
            ("id", "NUMBER(38,0)", False, ""),
            ("user_id", "NUMBER(38,0)", True, "Buyer"),
        ]
        assert users.name == '"Users 1"' and orders.links[0].table == '"Users 1"' and orders.links[0].to == ["Id"]
        checked = await source.check()
        assert checked.ok and checked.can_write is False and "2 tables" in checked.detail
        grants[1].append(["x", "INSERT", "TABLE", "SHOP.PUBLIC.ORDERS"])
        checked = await source.check()
        assert checked.can_write is True and "INSERT on SHOP.PUBLIC.ORDERS" in checked.detail
        await source.close()


async def test_snowflake_settings():
    for wrong, said in (
        ({"account": ""}, "account"),
        ({"database": ""}, "database"),
        ({"private_key": "", "password": "hunter22"}, "takes no passwords"),
        ({"private_key": "nonsense"}, "can't be read"),
        ({"user": ""}, "user"),
    ):
        checked = await snowflake("http://127.0.0.1:1", **wrong).check()
        assert not checked.ok and said in checked.detail and "hunter22" not in checked.detail


# --- BigQuery ------------------------------------------------------------------

class Google:
    """Answers as described in the BigQuery REST reference and "Using OAuth 2.0 for server to server applications"."""

    def __init__(self) -> None:
        self.kind, self.bytes, self.waits, self.rows, self.fields = "SELECT", "1000", 0, [["1"]], [{"name": "n", "type": "INTEGER"}]
        self.tables: dict[str, list[dict]] = {}
        self.tokens = 0

    def __call__(self, asked: Asked):
        base = "/bigquery/v2/projects/shop-data"
        if asked.path == "/token":
            self.tokens += 1
            self.grant = parse_qs(asked.body.decode())
            return 200, {"access_token": f"ya29.{self.tokens}", "expires_in": 3599, "token_type": "Bearer"}
        if asked.headers.get("authorization") != f"Bearer ya29.{self.tokens}":
            return 401, {"error": {"code": 401, "message": "Request had invalid authentication credentials."}}
        if asked.method == "POST" and asked.path == f"{base}/queries":
            if "wrong" in asked.json["query"]:
                return 400, {"error": {"code": 400, "message": "Unrecognized name: wrong at [1:8]", "errors": [{"reason": "invalidQuery"}]}}
            if asked.json.get("dryRun"):
                return 200, {
                    "jobComplete": True,
                    "statementType": self.kind,
                    "totalBytesProcessed": self.bytes,
                    "schema": {"fields": self.fields},
                }
            if self.waits:
                return 200, {"jobComplete": False, "jobReference": {"projectId": "shop-data", "jobId": "job_1", "location": "EU"}}
            return 200, self._page(0, asked.json["maxResults"])
        if asked.path == f"{base}/queries/job_1":
            assert asked.query["location"] == "EU" and asked.query["formatOptions.useInt64Timestamp"] == "true"
            self.waits = max(0, self.waits - 1)
            if self.waits:
                return 200, {"jobComplete": False, "jobReference": {"projectId": "shop-data", "jobId": "job_1", "location": "EU"}}
            return 200, self._page(int(asked.query.get("pageToken", 0)), int(asked.query["maxResults"]))
        if asked.path == f"{base}/datasets":
            return 200, {"datasets": [{"datasetReference": {"datasetId": d, "projectId": "shop-data"}} for d in self.tables]}
        _, _, dataset, _, *rest = asked.path.removeprefix(base).split("/")
        if rest:
            return 200, next(t for t in self.tables[dataset] if t["tableReference"]["tableId"] == rest[0])
        at = int(asked.query.get("pageToken", 0))
        more = {"nextPageToken": str(at + 1)} if at + 1 < len(self.tables[dataset]) else {}
        return 200, {"tables": [{k: t[k] for k in ("tableReference", "type") if k in t} for t in self.tables[dataset][at:at + 1]], **more}

    def _page(self, start: int, most: int):
        end = start + min(2, most)
        more = {"pageToken": str(end)} if end < len(self.rows) else {}
        return {
            "jobComplete": True,
            "jobReference": {"projectId": "shop-data", "jobId": "job_1", "location": "EU"},
            "schema": {"fields": self.fields},
            "totalRows": str(len(self.rows)),
            "rows": [{"f": [{"v": v} for v in r]} for r in self.rows[start:end]],
            **more,
        }


def bigquery(url: str, **more):
    account = {
        "type": "service_account",
        "project_id": "shop-data",
        "private_key_id": "k1",
        "private_key": PEM,
        "client_email": "q@shop-data.iam",
        "token_uri": f"{url}/token",
    }
    return make("bq", "bigquery", {"endpoint": url, "credentials": json.dumps(account), "dataset": "sales", **more})


async def test_bigquery_values_and_requests():
    answers = Google()
    answers.fields = [
        {"name": "id", "type": "INTEGER"},
        {"name": "total", "type": "NUMERIC"},
        {"name": "rate", "type": "FLOAT"},
        {"name": "paid", "type": "BOOLEAN"},
        {"name": "day", "type": "DATE"},
        {"name": "at", "type": "TIMESTAMP"},
        {"name": "local", "type": "DATETIME"},
        {"name": "tags", "type": "STRING", "mode": "REPEATED"},
        {"name": "buyer", "type": "RECORD", "fields": [{"name": "id", "type": "INTEGER"}, {"name": "name", "type": "STRING"}]},
        {"name": "none", "type": "STRING"},
    ]
    answers.rows = [["7", "19.9", "0.5", "true", "2026-01-02", "1767312000000000", "2026-01-02T03:04:05", [{"v": "a"}, {"v": "b"}],
                     {"f": [{"v": "3"}, {"v": "Asha"}]}, None]]
    async with Standin(answers) as server:
        source = bigquery(server.url)
        table = await source.query("SELECT * FROM orders", limit=10, timeout=30)
        await source.close()
    row = table.rows[0]
    assert row[:7] == [
        7,
        Decimal("19.9"),
        0.5,
        True,
        dt.date(2026, 1, 2),
        dt.datetime(2026, 1, 2, tzinfo=dt.UTC),
        dt.datetime(2026, 1, 2, 3, 4, 5),
    ]
    assert row[9] is None and "a" in str(row[7]) and "Asha" in str(row[8])
    dry, real = [a.json for a in server.asked if a.path.endswith("/queries")]
    assert dry["dryRun"] is True and "dryRun" not in real and dry["query"] == real["query"]
    assert (
        real["useLegacySql"] is False
        and real["maxResults"] == 11
        and real["maximumBytesBilled"] == "50000000000"
        and real["jobTimeoutMs"] == "30000"
    )
    assert real["defaultDataset"] == {"projectId": "shop-data", "datasetId": "sales"}
    claims = jwt.decode(answers.grant["assertion"][0], KEY.public_key(), algorithms=["RS256"], audience=f"{server.url}/token")
    assert claims["scope"] == "https://www.googleapis.com/auth/bigquery.readonly" and answers.tokens == 1


async def test_bigquery_pages_waiting_and_more():
    answers = Google()
    answers.rows, answers.waits = [[str(i)] for i in range(7)], 3
    async with Standin(answers) as server:
        source = bigquery(server.url)
        assert [r[0] for r in (await source.query("SELECT n FROM t", limit=10, timeout=30)).rows] == list(range(7))
        part = await source.query("SELECT n FROM t", limit=3, timeout=30)
        assert len(part.rows) == 3 and part.truncated
        await source.close()


async def test_bigquery_runs_only_a_select_below_the_size_limit():
    answers = Google()
    async with Standin(answers) as server:
        source = bigquery(server.url, max_gb=10)
        for kind in ("INSERT", "CREATE_TABLE_AS_SELECT", "SCRIPT", "EXPORT_DATA", "CALL", ""):
            answers.kind = kind
            with pytest.raises(SourceError, match="Only reading is allowed"):
                await source.query("INSERT INTO t VALUES (1)", limit=10, timeout=5)
        answers.kind, answers.bytes = "SELECT", "120000000000"
        with pytest.raises(SourceError, match="would read 120 GB, and the limit is 10 GB"):
            await source.query("SELECT * FROM big", limit=10, timeout=5)
        assert all(a.json.get("dryRun") for a in server.asked if a.path.endswith("/queries"))
        with pytest.raises(SourceError, match="Unrecognized name: wrong"):
            await source.query("SELECT wrong", limit=10, timeout=5)
        await source.close()


def bq_table(id, fields=(), **more):
    return {
        "tableReference": {"projectId": "shop-data", "datasetId": "sales", "tableId": id},
        "type": "TABLE",
        "schema": {"fields": list(fields)},
        **more,
    }


async def test_bigquery_schema_and_check():
    answers = Google()
    number = {"name": "id", "type": "INTEGER", "mode": "REQUIRED"}
    answers.tables = {
        "sales": [
            bq_table(
                "orders",
                [
                    number,
                    {"name": "user_id", "type": "INTEGER"},
                    {"name": "device", "type": "RECORD", "fields": [{"name": "os", "type": "STRING"}]},
                    {"name": "items", "type": "RECORD", "mode": "REPEATED", "fields": [{"name": "sku", "type": "STRING"}]},
                ],
                numRows="1200",
                description="Paid orders",
                requirePartitionFilter=True,
                timePartitioning={"type": "DAY", "field": "day"},
                tableConstraints={
                    "primaryKey": {"columns": ["id"]},
                    "foreignKeys": [
                        {
                            "name": "fk",
                            "referencedTable": {"projectId": "shop-data", "datasetId": "sales", "tableId": "users"},
                            "columnReferences": [{"referencingColumn": "user_id", "referencedColumn": "id"}],
                        }
                    ],
                },
            ),
            bq_table("users", [number]),
            bq_table("events_20261220", [number]),
            bq_table("events_20261222", [number]),
            bq_table("events_20261221", [number]),
        ]
    }
    async with Standin(answers) as server:
        source = bigquery(server.url)
        orders, users, events = await source.tables()
        assert (orders.name, orders.rows, orders.keys, orders.links[0].table) == ("orders", 1200, ["id"], "users")
        assert "has to limit day" in orders.about
        assert [(c.name, c.type) for c in orders.columns] == [
            ("id", "INT64"), ("user_id", "INT64"), ("device", "STRUCT"), ("device.os", "STRING"), ("items", "ARRAY<STRUCT<sku STRING>>")]
        assert (events.name, events.newest) == ("`events_*`", "2026-12-22") and "3 days" in events.about
        checked = await source.check()
        assert checked.ok and checked.can_write is False and "3 tables in 1 dataset" in checked.detail
        await source.close()
        source = bigquery(server.url, dataset=None)
        assert [t.name for t in await source.tables()] == ["orders", "users", "`events_*`"]
        await source.close()


async def test_bigquery_settings(tmp_path):
    source = make("bq", "bigquery", {"credentials": "missing.json", "base_dir": str(tmp_path), "project": "shop"})
    checked = await source.check()
    assert not checked.ok and "missing.json" in checked.detail


# --- Databricks ------------------------------------------------------------------

class Databricks:
    """Answers as described in "Statement Execution API"."""

    def __init__(self, *, polls: bool = True) -> None:
        self.columns, self.rows, self.polls = [{"name": "c", "type_name": "STRING", "type_text": "STRING"}], [["main"]], polls
        self.answers: dict[str, tuple[list[str], list]] = {}
        self.statements: dict[str, str] = {}
        self.stopped: list[str] = []

    def __call__(self, asked: Asked):
        path = "/api/2.0/sql/statements"
        if asked.path == "/oidc/v1/token":
            self.form, self.login = parse_qs(asked.body.decode()), asked.headers["authorization"]
            return 200, {"access_token": "limited-token", "scope": "sql:restricted-query", "token_type": "Bearer", "expires_in": 3600}
        if asked.path == path:
            handle = f"st-{len(self.statements)}"
            self.statements[handle] = asked.json["statement"]
            if asked.json["wait_timeout"] == "0s":
                return 200, {"statement_id": handle, "status": {"state": "PENDING"}}
            if "slow" in asked.json["statement"]:
                return 200, {"statement_id": handle, "status": {"state": "CANCELED"}}
            return 200, self._result(handle)
        if not self.polls:
            return 403, {"error_code": "PERMISSION_DENIED", "message": "Provided OAuth token does not have required scopes"}
        handle = asked.path.split("/")[5]
        if asked.path.endswith("/cancel"):
            self.stopped.append(handle)
            return 200, {}
        if "/result/chunks/" in asked.path:
            return 200, self._chunk(self.rows, int(asked.path.rsplit("/", 1)[1]))
        return 200, self._result(handle)

    def _chunk(self, rows, number):
        more = {"next_chunk_index": number + 1} if (number + 1) * 2 < len(rows) else {}
        return {"chunk_index": number, "row_offset": number * 2, "data_array": rows[number * 2:number * 2 + 2], **more}

    def _result(self, handle):
        sql = self.statements[handle]
        if "slow" in sql:
            return {"statement_id": handle, "status": {"state": "RUNNING"}}
        if "wrong" in sql:
            return {
                "statement_id": handle,
                "status": {"state": "FAILED", "error": {"error_code": "BAD_REQUEST", "message": "[TABLE_OR_VIEW_NOT_FOUND] wrong"}},
            }
        columns, rows = self.columns, self.rows
        for key, (names, found) in self.answers.items():
            if key in sql:
                columns, rows = [{"name": n, "type_name": "STRING", "type_text": "STRING"} for n in names], found
                break
        if "current_catalog" in sql:
            columns, rows = [{"name": "c", "type_name": "STRING", "type_text": "STRING"}], [["main"]]
        whole = {"chunk_index": 0, "row_offset": 0, "data_array": rows} if rows is not self.rows else self._chunk(rows, 0)
        return {
            "statement_id": handle,
            "status": {"state": "SUCCEEDED"},
            "manifest": {"format": "JSON_ARRAY", "schema": {"column_count": len(columns), "columns": columns}},
            "result": whole,
        }


def databricks(url: str, **more):
    return make(
        "lake", "databricks", {"host": url, "warehouse": "/sql/1.0/warehouses/abc123", "schema": "sales", "token": "dapi-secret", **more}
    )


async def test_databricks_values_parts_and_request():
    answers = Databricks()
    kinds = ["LONG", "DECIMAL", "DOUBLE", "BOOLEAN", "DATE", "TIMESTAMP", "ARRAY", "STRING"]
    answers.columns = [{"name": k.lower(), "type_name": k, "type_text": k} for k in kinds]
    row = ["7", "19.90", "0.5", "true", "2026-01-02", "2026-01-02T03:04:05.000Z", '["a"]', None]
    answers.rows = [row] * 5
    async with Standin(answers) as server:
        source = databricks(server.url)
        table = await source.query("SELECT * FROM orders", limit=10, timeout=30)
        assert len(table.rows) == 5 and not table.truncated
        assert table.rows[4][:6] == [7, Decimal("19.90"), 0.5, True, dt.date(2026, 1, 2), dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC)]
        assert (await source.query("SELECT * FROM orders", limit=3, timeout=30)).truncated
        await source.close()
    sent = [a for a in server.asked if a.method == "POST" and "orders" in str(a.json)][0]
    assert sent.json == {
        "statement": "SELECT * FROM orders",
        "warehouse_id": "abc123",
        "row_limit": 11,
        "format": "JSON_ARRAY",
        "disposition": "INLINE",
        "catalog": "main",
        "schema": "sales",
        "wait_timeout": "0s",
    }
    assert sent.headers["authorization"] == "Bearer dapi-secret"


async def test_databricks_errors_time_limit_and_cancel():
    answers = Databricks()
    async with Standin(answers) as server:
        source = databricks(server.url)
        with pytest.raises(SourceError, match="TABLE_OR_VIEW_NOT_FOUND"):
            await source.query("SELECT * FROM wrong", limit=10, timeout=30)
        with pytest.raises(SourceError, match="longer than 0.3 seconds"):
            await source.query("SELECT 'slow'", limit=10, timeout=0.3)
        assert len(answers.stopped) == 1
        task = asyncio.create_task(source.query("SELECT 'slow', 2", limit=10, timeout=30))
        while not any("slow', 2" in s for s in answers.statements.values()):  # noqa: ASYNC110
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(answers.stopped) == 2
        await source.close()


async def test_databricks_service_principal_gets_a_token_that_can_only_read():
    answers = Databricks(polls=False)
    answers.answers = {"current_version()": (["u", "v"], [["querion", "2026.1"]]), "SELECT COUNT(*)": (["n"], [["4"]])}
    async with Standin(answers) as server:
        source = databricks(server.url, token=None, client_id="cid", client_secret="s3cret-value")
        checked = await source.check()
        assert checked.ok and checked.can_write is False and "limited to reading" in checked.detail
        assert answers.form == {"grant_type": ["client_credentials"], "scope": ["sql:restricted-query"]}
        sent = server.asked[-1]
        assert sent.headers["authorization"] == "Bearer limited-token"
        assert (sent.json["wait_timeout"], sent.json["on_wait_timeout"]) == ("30s", "CANCEL")
        with pytest.raises(SourceError, match="starting now"):
            await source.query("SELECT 'slow'", limit=10, timeout=5)
        await source.close()
        source = databricks(server.url)                                     # a personal token of the same sort
        assert (await source.query("SELECT 1", limit=10, timeout=5)).rows == [["main"]]
        await source.close()


async def test_databricks_schema_and_check():
    answers = Databricks()
    answers.answers = {
        "current_version()": (["u", "v"], [["anna", "2026.1"]]),
        "table_privileges": (["s", "t", "p"], [["sales", "orders", "MODIFY"]]),
        "SELECT COUNT(*)": (["n"], [["2"]]),
        "FROM information_schema.tables": (["s", "t", "c"], [["sales", "orders", "Paid orders"], ["sales", "order-items", None]]),
        "FROM information_schema.columns": (
            list("abcdef"),
            [["sales", "orders", "id", "bigint", "NO", None], ["sales", "order-items", "order_id", "bigint", "YES", None]],
        ),
        "key_column_usage": (
            list("abcdefg"),
            [["sales", "orders", "pk", "id", None, None, None], ["sales", "order-items", "fk", "order_id", "sales", "orders", "id"]],
        ),
    }
    async with Standin(answers) as server:
        source = databricks(server.url)
        orders, items = await source.tables()
        assert (orders.name, orders.about, orders.keys) == ("orders", "Paid orders", ["id"])
        assert items.name == "`order-items`" and items.links[0].table == "orders"
        checked = await source.check()
        assert checked.can_write is True and "MODIFY on sales.orders" in checked.detail
        await source.close()


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO t VALUES (1)",
        "FROM a INSERT INTO b SELECT *",
        "WITH x AS (SELECT 1) INSERT INTO t SELECT * FROM x",
        "INSERT OVERWRITE t SELECT 1",
        "SELECT 1; DROP TABLE t",
        "SELECT 'a\\\\'; DROP TABLE t --'",
        "/* /* */ */ DROP TABLE t",
        "COPY INTO t FROM 's3://x'",
        "CALL p()",
        "SET x = 1",
        "OPTIMIZE t",
        "EXECUTE IMMEDIATE 'drop table t'",
        "SELECT r'\\'; DROP TABLE t --'",
    ],
)
async def test_databricks_refuses_before_sending(sql):
    async with Standin(Databricks()) as server:
        source = databricks(server.url)
        with pytest.raises(SourceError):
            await source.query(sql, limit=10, timeout=5)
        assert not server.asked
