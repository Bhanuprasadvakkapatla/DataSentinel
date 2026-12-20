# Pull a sealed database batch into DataSentinel

Use this command after a partition finishes loading. The importer reads orders and customers from a candidate source and an independent reference, then submits one request to the local review server. Each side can use a different driver. This command does not change either source.

## Two-minute local example

Start the application with `python3 app.py`. In a second terminal, from the same project directory, run the following commands once.

```sh
python3 examples/create_source_demo.py
export DS_SOURCE_PATH="$PWD/source-demo/candidate.db"
export DS_REFERENCE_PATH="$PWD/source-demo/master.db"
python3 sources.py examples/sources.json
```

The demo creates two new synthetic SQLite files. The reference has an extra $145 order, so this batch is blocked and the command exits with code 2. Refresh the dashboard and find the run for dataset demo-ledger. Rerun only the final command to verify that the same run ID is returned. The generator refuses to overwrite an existing directory.

## Use another source

Copy examples/sources.json. Set the dataset name for its history cohort. Choose a batch ID that identifies one immutable partition and revision. Each side specifies kind, orders, customers and currency. Set orders and customers to trusted tables or views using plain identifiers such as sales.daily_orders. The importer generates ordered SELECT statements from those names and a fixed projection.

| View | Columns | Interpretation |
| --- | --- | --- |
| orders | order_id, customer_id, amount_cents | IDs as text, amounts as nonnegative integers in the declared minor unit |
| customers | customer_id, region | One canonical row per key for the partition |

For a historical join, first build an upstream as-of view with an unambiguous time-specific key on both sides. For different column names, publish a view with the expected aliases. Blank database values become blank CSV cells. Currency is a declaration for the entire partition. Use USD, GBP or EUR and split mixed currencies before ingestion. Choose the reference declaration from authoritative metadata.

Set connection variables outside the JSON. Prefix each suffix below with DS_SOURCE_ for the candidate and DS_REFERENCE_ for the control. For example, a PostgreSQL candidate uses DS_SOURCE_DSN.

| kind | Optional package | Environment variable suffixes |
| --- | --- | --- |
| sqlite | Built in | PATH |
| postgres | psycopg[binary] | DSN |
| snowflake | snowflake-connector-python | ACCOUNT, USER, PASSWORD, WAREHOUSE, DATABASE, SCHEMA, ROLE |
| databricks | databricks-sql-connector | HOST, HTTP_PATH, TOKEN |

Use a virtual environment and install only the needed drivers from requirements-sources.txt. Databricks HOST is the SQL warehouse server hostname. HTTP_PATH is its SQL endpoint path. The Snowflake adapter uses password authentication where supported. Give warehouse accounts read-only access to the approved views. Use a secret manager or protected environment for credentials. The receiver is fixed to loopback and defaults to port 8000. Use `--port` to change the port.

## Operational limits

- SQLite opens a read-only snapshot and PostgreSQL uses a read-only repeatable-read transaction. The candidate and reference are separate snapshots. Use matching closed partitions on both sides. Warehouse SELECT statements require immutable views or pinned versions for consistency.
- The importer reads in chunks of 2,048 records and assembles CSVs in memory. Each view permits up to one million rows and 100 MiB, subject to the HTTP request limit. Use smaller partitions on memory-constrained machines.
- Repeated submissions for the same dataset and batch ID return the previous run when inputs match. Changed inputs under that ID cause a conflict. Use a new revision for a correction.
- Exit code 0 indicates passed or resolved, 2 indicates that operator review or correction is needed after a successful submission, and 1 indicates import failure. The command prints only run identity and status. The local application retains uploaded data, so use approved non-sensitive inputs.
- Tests covered SQLite and a temporary local PostgreSQL server. Snowflake and Databricks require credentials and were not exercised against hosted accounts.
