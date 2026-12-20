# DataSentinel 2.0
A local reliability console for order-to-customer pipelines. Check incoming records against a separate ledger, catch joins that lose or multiply orders, and preview repairs before releasing verified output.

## Start here

Extract the archive. In the extracted DataSentinel-2.0 folder, run the following with Python 3.11 or newer. The core app only uses the Python standard library.

```sh
python3 app.py --open
```

Windows users can run `py -3 app.py --open`. The server opens [localhost:8000](http://localhost:8000). Leave the terminal running. Press Ctrl+C to stop. Use `--port 8080` to change the port or `--db mytest.sqlite3` to create a separate workspace. Use a fresh database for v2. The older release and its measurements are separate. Local files contain plaintext rows and evidence. Use non-sensitive data on a trusted computer. This is a single-operator service without identity or tenant isolation.

## Three-minute demonstration

1. Open the newest investigation. Four customer keys contain trailing spaces. The SQL join drops $4M of synthetic revenue. Inspect Samples, Lineage, Reference and the SQL preview. Approve the repair and download the verified 12-row output.
2. Open the first run. Both observed totals match even though an order disappeared. The independent ledger exposes the missing order. Inspect the Reference tab and download the quarantine CSV. A blocked run cannot release an enriched CSV.
3. Try the new scenarios for altered amounts, customer substitutions and currency discrepancies. Inspect the analysis and audit history.
4. For a custom example, upload examples/orders.csv and examples/customers.csv with examples/reference_orders.csv and examples/reference_customers.csv. Repeat the identical submission to verify reuse.

A reference must be authoritative and independent in real use. Supplying two copies of the same wrong data cannot establish correctness. Custom uploads without references receive join checks only. Set `DS_REQUIRE_REFERENCE=1` before launching both the server and any folder watcher to reject such uploads. In the included demo, fixtures and altered copies make outcomes reproducible.

## Connect a source

| Workflow | Guide |
| --- | --- |
| Watch incoming directories or call HTTP | [Architecture and contract](docs/design.md) |
| Read SQLite, PostgreSQL, Snowflake or Databricks SQL | [Database connectors](docs/sources.md) |
| Consume bounded Kafka batches | [Streaming](streaming/README.md) |
| Prepare a dated customer master | [History adapter](docs/asof.md) |
| Historical alerts, model drafts and Slack or Teams | [Investigation and alerts](docs/insights.md) |
| Replay the 3,478-case evaluation | [Regression results](regression/README.md) |

## Validate the release

Use an isolated environment with incident webhooks unset. Commands below assume macOS or Linux.

```sh
SENTINEL_LARGE=1 python3 -m unittest discover -v
python3 regression/run.py
python3 million_http.py
```

The first command runs 50 tests including the optional large case. The second reconstructs public data tests and fault injections. The third posts a million synthetic orders and matching controls to a temporary loopback API and verifies export size and final row. Allow several hundred MB of RAM and disk. [One recorded run](docs/million.json) measured 7.728 seconds for ingestion, reference comparison, persistence and receipt of the POST response. Export verification was timed separately from that measure. The reference file in this load test is a synthetic copy. Timings are machine-dependent.

For the optional UI smoke test install Playwright and Chromium, start a fresh disposable database on port 8131, then run `python3 browser_check.py http://127.0.0.1:8131`. This changes the seeded demo. To build the optional container use `docker build -t datasentinel .` then `docker run --rm -p 127.0.0.1:8000:8000 -v sentinel-data:/data datasentinel`. The Docker build and GitHub Actions workflow have not been executed here.

## Verification boundary

Local Kafka 3.9.1, PostgreSQL 16.2, SQLite and Chromium were exercised. PostgreSQL testing used a temporary database and SQLite reference. Two Kafka groups consumed three synthetic envelopes each and created three durable runs. The regression datasets are frozen observations from the preceding test cycle. The Ollama model call, Slack and Teams transports were tested with mocks. No real notifications were sent. Snowflake and Databricks SQL need live credentials and remain unverified. Statistical warnings are advisory. Generated text cannot run SQL or approve a change. No public service is provisioned.
