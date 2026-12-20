# DataSentinel 2.0 engineering design

## Boundaries

```mermaid
flowchart TD
  A[CSV or folder watcher] --> C[Submission coordinator]
  B[SQL snapshots or Kafka] --> C
  C --> D{Existing batch identity?}
  D -->|Same input| E[Return original run]
  D -->|Different input| F[Reject conflicting revision]
  D -->|New| G[Isolated SQL validation]
  G --> H[Compare source reference]
  H --> I[Profile historical metrics]
  I --> J{Release decision}
  J -->|Mismatch| K[Hold and record exceptions]
  J -->|Safe proposal| L[Operator review]
  J -->|Clean| M[Publish CSV]
  L -->|Approve| N[Recheck stored inputs]
  N -->|Verified| M
  L -->|Reject| O[Close without export]
```

The local Python service serializes writers with SQLite BEGIN IMMEDIATE. Validation occurs in a disposable SQL workspace. The ledger stores both observed and reference CSVs alongside the run JSON, output, exception list and stable batch metadata. Events are committed with decisions. The optional alerts run after commit. HTTP returns the full history, which grows with usage. Long-running multi-user deployments need pagination, authentication, storage retention and asynchronous processing.

## Inputs

Use UTF-8 CSV with printable fields up to 100 characters. Each file permits 1 to 1,000,000 data rows and up to 100 MiB. The JSON request limit is 450 MiB. Fields beginning with spreadsheet formula prefixes are refused. Identifiers use NFC normalization checks, reject literal NULL and require canonical boundaries. Currency is USD, GBP or EUR, all using two decimal places. Values use integer minor units without FX conversion. Negative invoices must be handled in a separate returns pipeline.

| CSV | Required columns |
| --- | --- |
| orders and reference_orders | order_id,customer_id,amount_cents |
| customers and reference_customers | customer_id,region |

Reference customers must be unique and cover every expected order. Scope both customer extracts to the same population, including unused keys. With a repair proposal, controls compare the projected trim, exact customer deduplication or known total_cents alias before allowing review. Compare every ID, assignment, amount, customer-to-region mapping, count, total and currency. A revision to underlying reference evidence requires a new run. Output is withheld for any blocking issue. Quarantine is a diagnostic list, not a count of distinct failed orders. No partial batch is released. The 2 million ceiling is per order in the declared currency. Historical alerts compare comparable accepted runs and do not prevent release.

## API

- GET /api/state reads runs and events. GET /health checks process availability.
- POST /api/runs accepts application/json. Use scenario custom with orders and customers as CSV strings, optional reference_orders and reference_customers together, currency and reference_currency, dataset and batch_id. A successful response includes run_id, reused and the complete state. Always inspect the run status. A 200 may mean blocked.
- The unique key combines dataset and batch_id. An omitted custom ID is derived from the exact payload fields. Changing a supplied batch ID intentionally creates a revision. A reused key with different bytes returns 409. Demo buttons intentionally create fresh runs.
- POST /api/runs/{id}/approve and /reject accept a version number as a JSON field. Approval repeats plan generation, reference comparison and replay under the write lock. Only a matching preview and passing checks release output. A stale decision returns 409.
- GET /api/runs/{id}/export releases only passed or resolved data. GET /api/runs/{id}/quarantine returns exception details for blocked batches. GET /api/runs/{id}/analysis provides a read-only summary.

## Folder intake

Run `python3 watch.py inbox` alongside the service using the same database. Create a fresh subdirectory for each window. Put orders.csv and customers.csv there, optionally both reference files and batch.json. Create an empty READY file last. The watcher scans every ten seconds. Refresh the console after import. Directories are immutable and imported once. Use new names and IDs for revisions. Example metadata follows.

```json
{"dataset":"store-17","batch_id":"2026-12-20-r1","currency":"GBP","reference_currency":"GBP"}
```

The underlying join and research notes are archived under v1. The limits, schema extensions and operational details here supersede that material. The lineage display is declared for this order pipeline. It does not discover arbitrary warehouse dependencies.
