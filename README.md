# DataSentinel

[![DataSentinel tests and Docker build](https://github.com/Bhanuprasadvakkapatla/DataSentinel/actions/workflows/test.yml/badge.svg)](https://github.com/Bhanuprasadvakkapatla/DataSentinel/actions/workflows/test.yml)

DataSentinel checks an order pipeline before its output reaches a revenue dashboard. It shows which orders went missing or appeared more than once, measures the effect on revenue, and holds disputed results for review.

## The problem · A correct total can hide a wrong report

Imagine a sales report built by joining orders to customers to find each customer's region. The query succeeds. The input and output both contain **12 rows worth $12 million**. Finance sees a balanced report.

But the customer table lists one North customer twice and leaves out an East customer. Two North orders count twice. Two East orders disappear. The errors cancel out in the grand total.

| Region | Expected | Reported | Difference |
| --- | ---: | ---: | ---: |
| North | $2 million | $4 million | +$2 million |
| East | $2 million | $0 | −$2 million |
| Other regions | $8 million | $8 million | $0 |
| **Total** | **$12 million** | **$12 million** | **$0** |

This synthetic example runs in the app. DataSentinel blocks the export and identifies the four affected orders.

## The idea · Check each order twice

A pipeline can lose data before a query starts or while the query runs. Each failure needs a different check.

1. **Did every expected order arrive unchanged?** Compare the incoming batch with an independent ledger for the same period. Check IDs, amounts, currency, customer assignments and regions. A missing order can be invisible to every check that uses only the incoming batch.
2. **Did each order join exactly once?** Count customer matches for each order. Zero matches drop revenue. More than one multiplies it. Show omitted and extra amounts separately so the operator can see both even when the net gap is zero.

The first check requires a trusted reference. Without one, DataSentinel labels the run **Join checks only**. Set `DS_REQUIRE_REFERENCE=1` on the server and folder watcher to require reference files for custom submissions.

## The solution · Decide what can be released

| Finding | What DataSentinel does | Operator action |
| --- | --- | --- |
| Configured checks pass | Makes the enriched CSV available | Download the verified output |
| A known correction passes a preview | Shows the proposed SQL and its effect on the stored batch | Approve a replay or reject the proposal |
| A discrepancy remains | Withholds output and provides a quarantine CSV with diagnostic details | Correct the source and submit a new revision |

Repairs are limited to trimming spaces around customer keys on orders, collapsing identical customer rows and mapping a known column alias. Approval reruns the checks against the stored inputs. The output must match the verified preview. **DataSentinel never edits the source warehouse.** A downstream pipeline should consume only passed or resolved exports.

## Try it locally

The core uses Python 3.11+ and SQLite. No package installation, credentials or cloud services are needed for the demo.

```sh
git clone https://github.com/Bhanuprasadvakkapatla/DataSentinel.git
cd DataSentinel
python3 demo.py
python3 app.py --open
```

On Windows, use `py -3` in place of `python3`. The terminal walkthrough verifies three scenarios in a temporary database. The last command starts the [local console](http://localhost:8000). Stop it with Ctrl+C.

In the console, choose **New run**, select an input and click **Run inspection**.

| Input | What to look for |
| --- | --- |
| **Offsetting join errors** | The gap is $0. Choose **See affected orders** to find the two repeated North orders and the two missing East orders. |
| **Missing source order** | Both observed totals are $11 million. Open **Reference** to see why the ledger expects $12 million. |
| **Padded customer keys** | The join drops $4 million. Inspect **View SQL**, then select **Approve & replay** → **Confirm approval**. Download the 12 restored rows. |

For your own trial, choose **Upload CSV files**. The [examples](examples/) include an order file, a customer file and two reference files. Repeating the same batch ID and identical inputs returns the previous run. Reusing that ID with changed data raises a conflict.

## How it works

```mermaid
flowchart TD
    A[CSV files, SQL snapshots or Kafka batches] --> B[Store batch and check identity]
    B --> C[Check order matches and reference data]
    C --> D{Release decision}
    D -->|Clean| E[Verified CSV]
    D -->|Unresolved| F[Quarantine report]
    D -->|Repairable| G[SQL preview]
    G -->|Approved| H[Replay and verify]
    H -->|Matches preview| E
    H -->|Mismatch| I[Withhold output]
```

- [Architecture and HTTP API](docs/design.md) covers file formats, folder monitoring, batch identity and release decisions.
- [Database connectors](docs/sources.md) read snapshots from SQLite, PostgreSQL, Snowflake and Databricks SQL. The [customer history adapter](docs/asof.md) selects a dated reference.
- [Kafka ingestion](streaming/README.md) handles bounded batches and repeated delivery of the same offset.
- [Monitoring and investigation](docs/insights.md) explains historical alerts, optional Ollama summaries and Slack or Teams notifications. Statistical warnings are advisory. AI summaries cannot approve changes.

## Evidence and limits

The [3,478-case evaluation](regression/README.md) uses frozen retail, market and seismic observations alongside synthetic cases. It blocked **865 of 865** deliberate source changes with reference data supplied. All **519** approved test repairs reproduced the expected rows. These results describe controlled cases. An error shared by both input and reference can still pass.

[One local benchmark](docs/million.json) processed one million synthetic orders and a matching reference in 7.728 seconds through the HTTP response. The timing excludes the export check. Reproduce the checks from the repository root with notification credentials unset.

```sh
SENTINEL_LARGE=1 python3 -m unittest discover -v
python3 regression/run.py
python3 million_http.py
```

The [CI workflow](.github/workflows/test.yml) runs the tests, terminal demo, regression suite, JavaScript syntax check and Docker build on Python 3.11–3.13. For [browser tests](browser_check.py), install Playwright and Chromium and use a disposable database on port 8131.

**Deployment scope.** This is a single-operator application. It stores plaintext inputs and evidence locally. Keep it on a trusted machine with non-sensitive data. The sales contract supports USD, GBP and EUR in separate batches. It excludes signed returns. Local PostgreSQL, SQLite, Kafka and Chromium were exercised. Snowflake and Databricks still need live account verification. Model and webhook tests used mocks.

For an optional local container, run `docker build -t datasentinel .` and `docker run --rm -p 127.0.0.1:8000:8000 -v sentinel-data:/data datasentinel`.
