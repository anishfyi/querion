import pytest

from querion.guard.sql import Known, Refused, check

KNOWN = ["shop.orders", "shop.customers", "shop.tickets", "crm.notes", "sales.notes", "items"]


def ok(sql, dialect="postgres", **more):
    return check(sql, dialect, KNOWN, **more)


def no(sql, dialect="postgres", **more):
    with pytest.raises(Refused) as caught:
        check(sql, dialect, KNOWN, **more)
    return str(caught.value)


@pytest.mark.parametrize("sql", [
    "select comment from tickets",                                   # 0.1 refused these three
    "select count(*) from orders where status = 'set aside'",
    "select count(*) from orders where note = 'a; drop table x'",
    "select o.total::numeric, date_trunc('week', o.created_at at time zone 'Asia/Kolkata') from shop.orders o",
    "with w as (select * from orders) select count(*) from w",
    "with recursive n(i) as (select 1 union all select i + 1 from n where i < 5) select i from n",
    "select * from orders union all select * from orders;",
    "select percentile_cont(0.5) within group (order by total) from orders",
    "select sum(total) filter (where paid), rank() over (order by sum(total)) from orders group by customer_id",
    "select d::date from generate_series('2026-01-01'::date, '2026-01-31', '1 day') d",
    "select (select max(total) from orders), 'delete from orders' as words",
    "select \"Update\" from orders -- insert into x",
    "select data->>'city', jsonb_array_length(data->'tags') from customers",
])
def test_plain_reads_pass(sql):
    assert ok(sql).sql.lower().startswith(("select", "with"))


@pytest.mark.parametrize("sql", [
    "delete from orders", "update orders set total = 0", "insert into orders values (1)", "drop table orders", "truncate orders",
    "create table x as select * from orders", "select * into x from orders", "alter table orders add x int", "grant all on orders to x",
    "with gone as (delete from orders returning *) select * from gone",
    "with gone as (update orders set total = 0 returning *) select * from gone",
    "select 1; drop table orders", "select 1; select 2", "copy orders to '/tmp/x'", "copy orders to program 'sh'",
    "select * from orders for update", "explain analyze delete from orders", "set role postgres", "begin", "call pay()", "do $$ begin end $$",
    "vacuum", "listen x", "refresh materialized view x", "", "   ", "-- nothing", "not sql at all (", "select '\x00'",
])
def test_changes_and_noise_are_refused(sql):
    no(sql)


@pytest.mark.parametrize("sql", [
    "select pg_terminate_backend(1)", "select pg_read_file('/etc/passwd')", "select lo_import('/etc/passwd')", "select set_config('a', 'b', false)",
    "select nextval('s')", "select pg_sleep(100)", "select * from dblink('host=x', 'delete from t') as t(a int)", "select my_function(1)",
    "select query_to_xml('delete from orders', true, true, '')", "select * from pg_ls_dir('/')", "select public.pay_everyone()",
    "select * from crosstab('delete from orders') as c(a int)", "select current_setting('x')", "select pg_advisory_lock(1)",
])
def test_functions_that_do_more_than_calculate_are_refused(sql):
    no(sql)


@pytest.mark.parametrize(("dialect", "sql"), [
    ("tsql", "exec xp_cmdshell 'dir'"), ("tsql", "select * from openrowset('x', 'y', 'z')"), ("tsql", "select * from openquery(s, 'delete')"),
    ("tsql", "select @@version"),
    ("mysql", "select * from items into outfile '/x'"), ("mysql", "select sleep(10)"), ("mysql", "select load_file('/etc/passwd')"),
    ("mysql", "select benchmark(1000000000, md5('a'))"), ("mysql", "select get_lock('a', 10)"),
    ("duckdb", "select * from read_csv('/etc/passwd')"), ("duckdb", "select * from '/etc/passwd'"), ("duckdb", "attach 'x'"),
    ("duckdb", "select getenv('HOME')"), ("duckdb", "pragma database_list"), ("duckdb", "select * from read_text('/etc/passwd')"),
    ("duckdb", "select * from glob('/*')"), ("duckdb", "copy items to '/tmp/x'"), ("duckdb", "install httpfs"),
    ("clickhouse", "select * from url('http://x')"), ("clickhouse", "select * from file('x')"), ("clickhouse", "select * from remote('h', d, t)"),
    ("clickhouse", "select * from items format CSV"), ("clickhouse", "select * from items settings max_threads = 1"),
    ("snowflake", "select system$cancel_all_queries(1)"), ("snowflake", "select * from @stage/file"),
    ("snowflake", "select * from table(result_scan(last_query_id()))"),
    ("bigquery", "select * from external_query('c', 'delete from t')"), ("bigquery", "select * from ml.predict(model m, table items)"),
    ("sqlite", "select load_extension('x')"), ("sqlite", "pragma writable_schema = 1"), ("sqlite", "select writefile('a', 'b')"),
])
def test_each_database_has_its_own_ways_out(dialect, sql):
    no(sql, dialect)


def test_text_hidden_in_a_comment_never_reaches_the_database():
    out = ok("select /*!50000 sleep(9), */ count(*) from items -- ; drop table items", "mysql").sql
    assert "sleep" not in out.lower() and "drop" not in out.lower() and "--" not in out


def test_only_known_tables():
    assert "no table called payroll" in no("select * from payroll")
    no("select * from pg_catalog.pg_authid")
    no("select * from information_schema.tables")
    no("select (select max(pay) from hr.salaries) from orders")
    assert ok("select * from orders").tables == ["shop.orders"]
    assert ok('select * from "shop"."orders"').tables == ["shop.orders"]
    assert ok("select * from public.items").tables == ["items"]
    no("select * from other.items")


def test_a_name_that_could_be_two_tables_is_not_guessed():
    assert "Write the full name" in no("select * from notes")
    assert ok("select * from crm.notes").tables == ["crm.notes"]


def test_a_cte_elsewhere_does_not_vouch_for_an_unknown_table():
    no("select * from payroll where 1 in (with payroll as (select 1 as a) select a from payroll)")
    no("with a as (select * from payroll), payroll as (select 1) select * from a")
    no("with payroll as (select * from payroll) select * from payroll")
    ok("with a as (select 1 as x), b as (select * from a) select * from b")


PART = {**{n: Known() for n in KNOWN}, "shop.customers": Known(["id", "city", "data"], ["email", "phone"])}
OPEN = '(SELECT "id", "city", "data" FROM shop.customers)'


def part(sql, dialect="postgres", **more):
    return check(sql, dialect, PART, taken=[*KNOWN, "hr.salaries", "salaries"], **more).sql


@pytest.mark.parametrize("sql", [
    "select email from customers", "select c.email from customers c", "select \"EMAIL\" from customers", "select id from customers where email like 'a%'",
    "select id from customers order by phone", "select count(distinct email) from customers",
    "select o.id from orders o join customers c on c.email = o.note",
])
def test_a_hidden_column_is_refused_with_a_clear_word(sql):
    with pytest.raises(Refused, match="There is no column"):
        part(sql)


@pytest.mark.parametrize("sql", [
    "select * from customers", "select c.* from customers c join orders o on o.customer_id = c.id", "select c from customers c",
    "select customers from customers", "select row_to_json(c) from customers c", "select (c).email from customers c", "select b from customers c(a, b)",
    "select o.id from orders o join customers c using (email)", "select o.id from orders o natural join customers c",
    "with c as (select * from customers) select id from c", "select x.id from (select id, email from customers) x",
    "select 1 from orders o where exists (select 1 from customers where email = o.note)",
    "select x.* from customers c cross join lateral (select c.*) x", "select x.* from (customers c cross join orders o) as x",
    "select x.c from (customers c cross join orders o) as x(a, b, c, d, e)", "select * from (table customers) x", "table customers",
    "select * from only customers c", "select * from customers tablesample system (10)", "select shop.customers.id from shop.customers",
])
def test_everything_else_sees_only_the_open_columns(sql):
    """The table itself appears nowhere but inside the subquery that lists the open columns, so the rest can't come out."""
    out = part(sql)
    rest = out.replace('(SELECT "id", "city", "data" FROM', "(OPEN")
    assert out != rest and "FROM shop.customers" not in rest and "JOIN shop.customers" not in rest and 'FROM "' not in rest


def test_the_subquery_takes_the_place_of_the_table_with_its_name():
    assert part("select customers.id, c.city from customers join customers c on c.id = customers.id") == (
        f"SELECT customers.id, c.city FROM {OPEN} AS customers JOIN {OPEN} AS c ON c.id = customers.id")
    assert part("select count(*) from shop.customers where shop.customers.id > 1") == f"SELECT COUNT(*) FROM {OPEN} AS customers WHERE customers.id > 1"
    assert part("select #3 from customers", "duckdb") == f"SELECT #3 FROM {OPEN} AS customers"
    assert part("select x.* from customers c cross apply (select c.*) x", "tsql").count("[data] AS [data] FROM shop.customers) AS c CROSS APPLY") == 1
    assert part("select * from customers as c final", "clickhouse") == "SELECT * FROM (SELECT \"id\", \"city\", \"data\" FROM shop.customers FINAL) AS c"


def test_a_table_without_an_open_column_is_not_there():
    with pytest.raises(Refused, match="There is no table called orders"):
        check("select 1 from orders", "postgres", {"orders": Known([], ["id"])})


def test_a_text_that_only_names_a_hidden_column_is_refused_when_it_would_be_read():
    for sql in ("with c as (select id, email from customers) select id from c", "select o.id from orders o join customers c using (phone)"):
        part(sql)
        with pytest.raises(Refused):
            part(sql, strict=True)
    part("select o.email from orders o join customers c on c.id = o.customer_id", strict=True)


@pytest.mark.parametrize("name", ['"SALARIES"', '"salaries "', '" Salaries"', "salaries", "Salaries"])
def test_a_part_of_with_can_not_lend_its_name_to_a_hidden_table(name):
    """The database may see two names where this parser sees one. Then the query must fail and not read the table."""
    out = part(f"with {name} as (select 1 as x) select s.* from salaries s, orders o")
    assert "salaries_part" in out and "FROM salaries_part AS s" in out and "AS (SELECT 1 AS x)" in out
    assert "FROM salaries " not in out and '"SALARIES"' not in out


def test_a_part_of_with_can_not_lend_its_name_to_a_system_table():
    out = part('with "PG_USER" as (select 1 as x) select s.usename from pg_user s, orders o')
    assert "pg_user_part" in out and "FROM pg_user " not in out


def test_a_part_of_with_named_like_an_open_table_still_works():
    assert part("with orders as (select * from orders where total > 1) select orders.id from orders") == (
        "WITH orders_part AS (SELECT * FROM shop.orders WHERE total > 1) SELECT orders.id FROM orders_part AS orders")


def test_a_named_value_in_clickhouse_is_not_a_table():
    with pytest.raises(Refused, match="no table called salaries"):
        part("with 1 as salaries select * from salaries, items", "clickhouse")


@pytest.mark.parametrize("dialect", ["sqlite", "clickhouse"])
def test_in_followed_by_a_name_reads_a_table(dialect):
    with pytest.raises(Refused, match="After IN"):
        part("select 1 from items where 'Ravi' in salaries", dialect)
    part("select 1 from items where id in (1, 2) and id in (select id from items)", dialect)


def test_each_table_is_read_under_the_name_that_the_source_gave_it():
    assert ok("select * from orders").sql == "SELECT * FROM shop.orders"
    assert ok("select orders.id from ORDERS join customers c on true").sql == "SELECT orders.id FROM shop.orders AS ORDERS JOIN shop.customers AS c ON TRUE"
    assert check('select * from "Order Details"', "postgres", ['"Order Details"']).sql == 'SELECT * FROM "Order Details"'
    assert check("select * from salaries", "postgres", ["crm.salaries"], taken=["salaries", "crm.salaries"]).sql == "SELECT * FROM crm.salaries"
    no("select * from other.dbo.orders", "tsql")
    assert "Two tables are called notes" in no("select crm.notes.id from crm.notes join sales.notes on true")


@pytest.mark.parametrize(("dialect", "sql"), [
    ("snowflake", "select s.* from identifier('SALARIES') s, items o"), ("snowflake", "select s.* from table('SALARIES') s, items o"),
    ("databricks", "select transform(id) using 'cat /etc/passwd' as (x) from items"), ("tsql", "select * from items option (maxdop 1)"),
    ("clickhouse", "select * from (select * from items settings readonly = 0)"), ("postgres", "select 1 operator(pg_catalog.+) 2 from items"),
    ("tsql", "select object_id('x') from items"), ("postgres", "select current_user from items"), ("postgres", "select version() from items"),
    ("duckdb", "select * from query_table('salaries'), items"), ("duckdb", "select * from query('select 1'), items"),
    ("snowflake", "select * from items changes(information => default) at(offset => -60)"), ("mysql", "select @@version from items"),
])
def test_only_what_stands_on_the_list_may_be_used(dialect, sql):
    no(sql, dialect)


def test_advice_to_the_database_is_left_out():
    assert ok("select * from items with (updlock, tablock, holdlock)", "tsql").sql == "SELECT * FROM items"
    assert "SET_VAR" not in ok("select /*+ SET_VAR(max_execution_time = 0) */ * from items use index (a)", "mysql").sql


def test_the_owner_can_allow_a_function():
    ok("select fiscal_week(created_at) from orders", functions=["fiscal_week"])
    no("select fiscal_week(created_at) from orders")


def test_very_long_and_very_deep_queries_are_refused_calmly():
    no("select " + "1," * 20_000 + "1")
    no("select " + "(" * 4000 + "1" + ")" * 4000)


@pytest.mark.parametrize("sql", [
    "SELECT repeat('x', 1000000000) FROM orders", "SELECT repeat('x', id) FROM orders", "SELECT lpad('x', 100000000, 'y') FROM orders",
    "SELECT rpad('x', 5000) FROM orders", "SELECT repeat('x', 1000 * 1000 * 1000) FROM orders",
    "SELECT count(*) FROM orders, generate_series(1, 1000000000) AS g", "SELECT count(*) FROM orders, range(1000000000) AS g",
])
def test_a_short_query_can_not_fill_the_memory(sql):
    with pytest.raises(Refused, match="at most"):
        check(sql, "duckdb", {"orders": Known(["id"], ())})


@pytest.mark.parametrize("sql", [
    "SELECT lpad(CAST(id AS TEXT), 6, '0'), repeat('*', 5) FROM orders", "SELECT g.d FROM orders, generate_series(DATE '2026-01-01', DATE '2026-12-31', INTERVAL 1 DAY) AS g(d)",
    "SELECT count(*) FROM orders, range(24) AS g(hour)",
])
def test_ordinary_lengths_pass(sql):
    assert check(sql, "duckdb", {"orders": Known(["id"], ())}).tables == ["orders"]
