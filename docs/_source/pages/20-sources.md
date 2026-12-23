title = "Data sources"
about = "Databases, files, business apps and web APIs. Each one gets a login that can only read, and each says how it was tested."
group = "Your data"
art = { file = "sources", focus = ".3 .2", by = "Diego Velázquez, Female Figure (Sibyl with Tabula Rasa), about 1648" }
---
## Add a source

Run `querion setup`, or write it in `querion.yaml` yourself:

```yaml
sources:
  - name: shop                       # one word, used in answers and queries
    kind: postgres
    url: ${SHOP_DATABASE_URL}        # kept in .env, never here
    about: |
      Orders from the website and all stores. Loaded every morning at 9:00.
```

`about` is worth two minutes. Tell Querion what a new colleague would have to know: what is in here, when it is loaded, which columns mislead. It can also be the name of a Markdown file.

Then run `querion check`. It connects, and it warns you when the login could write.

A question can use several sources. Querion reads each one, then joins the results in a small database of its own on the same computer. Nothing is written back.

## Databases

For each database, make a login that can only read. The statements below do that. Change `choose-one` to a long password.

### Postgres

```sql
CREATE ROLE querion LOGIN PASSWORD 'choose-one';
GRANT USAGE ON SCHEMA public TO querion;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO querion;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO querion;
```

```yaml
  - name: shop
    kind: postgres
    url: ${SHOP_DATABASE_URL}        # postgres://querion:password@host:5432/shop
    schemas: [public]                # optional
```

This also works for services built on Postgres, such as Supabase, Neon and Amazon RDS. Every query runs in a read-only transaction that is always undone. Use `kind: redshift` for Amazon Redshift.

### MySQL and MariaDB

```sql
CREATE USER 'querion'@'%' IDENTIFIED BY 'choose-one';
GRANT SELECT, SHOW VIEW ON shop.* TO 'querion'@'%';
```

```yaml
  - name: shop
    kind: mysql                      # or mariadb
    url: ${SHOP_DATABASE_URL}        # mysql://querion:password@host:3306/shop
```

### SQL Server and Azure SQL

```sql
CREATE LOGIN querion WITH PASSWORD = 'choose-one';
USE shop;
CREATE USER querion FOR LOGIN querion;
ALTER ROLE db_datareader ADD MEMBER querion;
GRANT VIEW DEFINITION TO querion;
```

```yaml
  - name: shop
    kind: sqlserver
    url: ${SHOP_DATABASE_URL}        # sqlserver://querion:password@host:1433/shop
```

SQL Server has no read-only session, so this login is what protects your data.

### ClickHouse

```sql
CREATE USER querion IDENTIFIED BY 'choose-one' SETTINGS readonly = 2;
GRANT SELECT ON shop.* TO querion;
```

```yaml
  - name: events
    kind: clickhouse
    url: ${EVENTS_URL}               # https://querion:password@host:8443/shop
```

### Snowflake

```sql
CREATE ROLE querion;
GRANT USAGE ON WAREHOUSE compute TO ROLE querion;
GRANT USAGE ON DATABASE shop TO ROLE querion;
GRANT USAGE ON ALL SCHEMAS IN DATABASE shop TO ROLE querion;
GRANT SELECT ON ALL TABLES IN DATABASE shop TO ROLE querion;
GRANT SELECT ON FUTURE TABLES IN DATABASE shop TO ROLE querion;
CREATE USER querion TYPE = SERVICE DEFAULT_ROLE = querion
  DEFAULT_SECONDARY_ROLES = () RSA_PUBLIC_KEY = '...';
GRANT ROLE querion TO USER querion;
```

```yaml
  - name: warehouse
    kind: snowflake
    account: myorg-myaccount
    user: querion
    private_key_file: snowflake.p8
    database: shop
    warehouse: compute
    role: querion
```

Snowflake wants a key pair here, not a password. [How to make one](https://docs.snowflake.com/en/user-guide/key-pair-auth)

### BigQuery

Make a service account with two roles: BigQuery Data Viewer on the datasets, and BigQuery Job User on the project. Download its JSON key.

```yaml
  - name: warehouse
    kind: bigquery
    project: my-project
    credentials: bigquery.json
    max_gb: 50                       # refuse a query that would read more
```

Before a query runs, Querion asks Google how much it would read.

### Databricks

```sql
GRANT USE CATALOG ON CATALOG shop TO `querion`;
GRANT USE SCHEMA, SELECT ON CATALOG shop TO `querion`;
```

```yaml
  - name: lake
    kind: databricks
    host: dbc-1234.cloud.databricks.com
    warehouse: 1234567890abcdef
    client_id: ${DATABRICKS_CLIENT_ID}
    client_secret: ${DATABRICKS_CLIENT_SECRET}
```

### SQLite and DuckDB

```yaml
  - name: office
    kind: sqlite                     # or duckdb
    path: data/office.sqlite
```

The file is opened read-only.

## Files and sheets

### A folder of files

```yaml
  - name: exports
    kind: files
    path: data/exports               # a folder, one file, or data/*.csv
    tables:
      orders: orders_*.csv           # optional: many files as one table
```

CSV, TSV, Excel, JSON and Parquet files become tables. Querion reads only what is inside that folder, and notices when a file changes.

### Google Sheets

```yaml
  - name: targets
    kind: sheets
    sheet: https://docs.google.com/spreadsheets/d/...
    credentials: google-key.json     # not needed when anyone with the link may see the sheet
    tabs: [Targets, Costs]           # optional
```

Share the sheet with the service account as a viewer. Each tab becomes a table, and Querion reads the sheet again when its copy is older than five minutes.

## Business apps

These read through each company's own API. Make a key that can only read.

### Stripe

Make a restricted key at [dashboard.stripe.com/apikeys](https://dashboard.stripe.com/apikeys), with Read for what Querion may see and None for the rest.

```yaml
  - name: payments
    kind: stripe
    key: ${STRIPE_KEY}
```

### Shopify

Give the app only scopes that begin with `read_`, such as `read_orders`, `read_products` and `read_customers`.

```yaml
  - name: store
    kind: shopify
    shop: my-shop                    # the part before .myshopify.com
    client_id: ${SHOPIFY_CLIENT_ID}
    client_secret: ${SHOPIFY_CLIENT_SECRET}
```

### Razorpay

Razorpay has no keys that can only read. Querion's own list of reads is what protects you here, so think about whether that is enough for you.

```yaml
  - name: razorpay
    kind: razorpay
    key_id: ${RAZORPAY_KEY_ID}
    key_secret: ${RAZORPAY_KEY_SECRET}
```

### HubSpot

In HubSpot, open Development, Keys, Service keys. Make a key with only scopes that end in `.read`.

```yaml
  - name: crm
    kind: hubspot
    token: ${HUBSPOT_TOKEN}
```

### Google Analytics 4

Add a service account to the property as a Viewer.

```yaml
  - name: web
    kind: ga4
    property: "123456789"            # Admin, Property details
    credentials: google-key.json
```

## Any web API

```yaml
  - name: loyalty
    kind: http
    base_url: https://api.example.com
    headers: {Authorization: "Bearer ${LOYALTY_KEY}"}
    allow:                           # without this list, nothing can be read
      - /v1/members                  # exactly this path
      - path: /v1/members/*          # one more step, such as an id
        about: One member with their points
      - /v1/reports/**               # everything below
    docs: loyalty.md                 # what the paths return, in your words
```

Querion sends GET requests only, and only to paths on your list. The list from Querion 0.1, `safe_get`, still works.

## MCP servers

If a tool you use has an MCP server, name the reads it may use:

```yaml
  - name: tracker
    kind: mcp
    url: https://mcp.example.com/mcp     # or a program: command: [npx, -y, some-server]
    headers: {Authorization: "Bearer ${TRACKER_TOKEN}"}
    tools: [list_issues, get_issue]      # without this list, nothing can be called
```

An MCP server can do anything with a call, so the list is the only protection. Put only tools on it that read.

## How each source was tested

We say what we tried and where. `querion check` prints the same line for each source you use.

{{proof_sources}}
