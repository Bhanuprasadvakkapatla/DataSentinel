# DataSentinel engineering design

## High-level design

### What the release protects

The product monitors a revenue dataset built by joining orders to customers. Every order should reach the published output once, with its original amount and the right region. A successful SQL statement alone tells the operator very little about that guarantee.

The built-in incident has 12 orders worth $1 million each. Four customer keys have stray whitespace. The inner join succeeds but reports $8 million. A separate check counts matching dimension rows per order. It identifies the missing matches, shows affected IDs, and tests a repair in isolation. An operator reviews the proposed change and its financial effect before releasing the corrected CSV.

### Deployment boundary

One Python process runs on a trusted local machine. It serves a dashboard and a JSON API. SQLite holds durable evidence and exportable results. Each investigation uses an isolated SQL workspace so a proposed fix cannot update another run. No hosted warehouse, message broker or model subscription is required.

```mermaid
flowchart TD
    A["Operator or local API client"] --> B["HTTP server"]
    B --> C["Run coordinator"]
    C --> D["SQLite run and event store"]
    C --> E["Isolated SQL checks"]
    E --> F["Evidence and proposed repair"]
    F --> G["Preview checks"]
    G --> C
    D --> H["Verified CSV export"]
    H --> A
```

| Boundary | Responsibility | Failure behavior |
| --- | --- | --- |
| Browser | Submit a batch, inspect evidence, send versioned decisions | Reload state after a stale decision |
| HTTP API | Validate payloads, restrict actions and serialize results | Malformed input returns an error |
| Coordinator | Own state transitions and release decisions | Withhold output when evidence is insufficient |
| Check engine | Compare the source with its join, generate a constrained plan and run checks again | Unknown mappings and implausible amounts require source review |
| Repository | Keep inputs, evidence, output and audit events together | Roll back a transaction interrupted before commit |

**Autonomy boundary.** Detection, diagnosis and repair preview run automatically on ingestion. The operator can approve or reject a safe proposal. A passing batch can publish without a repair. The system never sends generated SQL to a customer's warehouse. Monitoring covers submitted snapshots only. Detecting a batch that never arrived requires a scheduler with an expected delivery calendar.

### Lineage and scope

```mermaid
flowchart TD
    A["Orders · amount_cents"] --> C["Joined order amounts"]
    B["Orders and customers · customer_id"] --> D["Match count per order"]
    D --> C
    C --> E["Revenue sum"]
    E --> F["Dashboard total"]
```

The amount contributes directly to revenue. Join keys affect it indirectly by deciding which orders survive or repeat. The lineage is a declared map for this pipeline. A separate ingestion integration would be needed to discover arbitrary warehouse tables and downstream BI consumers.

## Low-level design

### Data contract

| Data | Fields | Semantics |
| --- | --- | --- |
| Orders | `order_id,customer_id,amount_cents` | One order per ID. USD amounts use integer cents. |
| Customers | `customer_id,region` | Each customer ID must identify one region. |
| Report | `source_rows,joined_rows,source_cents,joined_cents,checks,samples` | Counts and monetary totals are evidence. Samples help identify individual failures. |
| Check | `name,passed,actual,expected` | A boolean outcome and human-readable comparison |
| Lineage edge | `source,target,columns` | Field dependencies between two pipeline stages |

The demo assumes that trimming boundary spaces on order customer IDs is valid for these identifiers, identical customer rows are accidental repeats, and `total_cents` is a known alias for `amount_cents`. The $2 million per-order ceiling is a domain rule for this exercise. All four assumptions require validation with a data owner before reuse.

### Check algorithm

1. Parse the two CSV inputs. Reject malformed shapes or values that cannot be evaluated safely. Distinguish known schema drift from a valid canonical schema.
2. Stage rows in SQLite. Compute row counts and sums using integer cents. Use a separate left join for diagnosis because an inner join discards evidence of absent keys.
3. Check match cardinality per source row, key uniqueness and amount bounds, alongside row counts and reconciled sums. A duplicated $100 order and a missing $100 order can leave both totals unchanged.
4. Identify a supported corrective action. Test it against a fresh workspace and keep the original evidence. A missing customer with no unambiguous mapping requires a corrected upload.
5. On approval, regenerate the output from the stored inputs. Release it only when the checks pass. Leave the original report accessible after a successful replay.

The engine counts customers by key before joining to avoid materializing a potentially enormous intermediate result. Each order retains its own match count. Order ID uniqueness is a separate invariant. The following query isolates the rows that violate this check.

```sql
WITH cardinalities AS (
    SELECT customer_id, COUNT(*) AS n FROM customers GROUP BY customer_id
)
SELECT order_id, customer_id, COALESCE(n, 0) AS matches
FROM orders LEFT JOIN cardinalities USING (customer_id)
WHERE COALESCE(n, 0) <> 1;
```

| Scenario | Evidence | Expected behavior |
| --- | --- | --- |
| `clean` | All checks pass | Publish unchanged |
| `whitespace` | Missed joins with matching normalized keys | Preview trimmed keys |
| `duplicate` | Multiple matches from identical repeated customers | Preview deduplication |
| `schema` | Known alternate amount header | Preview canonical name |
| `missing` | Customer absent | Block and request corrected data |
| `spike` | Single order exceeds the limit | Block and investigate the source |
| `custom` | Uploaded CSV pair | Apply the same rules as the examples |

### Persistence and decisions

The `runs` relation stores its integer primary key, JSON `body`, original `orders` and `customers` CSV text, and optional `output` CSV. The body includes the scenario, timestamp, status, version, diagnosis, proposed SQL, lineage and three report slots. `before` is the evidence at ingest, `preview` is the simulated repair and `after` is the verified replay. The replay UUID ties a new execution to the original incident. The events log associates each action and its description with a run and UTC time. These are application-level audit records. Anyone with direct write access to the database can modify them.

```mermaid
flowchart TD
    I["Snapshot checked"] -->|Clean| P["passed"]
    I -->|No safe preview| B["blocked"]
    I -->|Preview passes| O["open"]
    O -->|Reject| R["rejected"]
    O -->|Approve current version| V["Replay and validate"]
    V -->|Pass| S["resolved"]
    P --> X["Export enabled"]
    S --> X
```

Only an open incident is editable. The decision transaction acquires a write lock with `BEGIN IMMEDIATE`, re-reads the run and checks the supplied version and current status. It changes state, stores any verified output and records the event together. Requests racing to approve and reject one run cannot both commit. Before replay, the coordinator compares regenerated evidence, plan, SQL and preview to the stored proposal. A mismatch or replay report that differs from the verified preview returns HTTP 409 and leaves export disabled. After a lost response, read state before retrying. Repeating a new batch submission creates a separate run.

### API and component interfaces

| Request | Body | Result |
| --- | --- | --- |
| `GET /api/state` | None | Runs and events in reverse chronological order |
| `POST /api/runs` | Scenario or a custom CSV pair | Updated state |
| `POST /api/runs/{id}/approve` | Current version | Verified replay and updated state |
| `POST /api/runs/{id}/reject` | Current version | Rejected run and updated state |
| `GET /api/runs/{id}/export` | None | CSV for a passed or resolved run |

See [the wire contract](contract.md) for payload fields. The engine exposes `demo` to generate inputs, `investigate` for evidence and preview, `publish` for a clean batch and `replay` for revalidation plus corrected rows. The API accepts a decision about a stored plan. It has no endpoint for executing arbitrary SQL.

### Failure cases worth testing

- Submit clean, broken and corrected batches and compare exact cent totals at all three report stages.
- Pair one missing customer with one duplicated customer of equal order value. Verify detection when aggregate deltas are zero.
- Attempt to export an open, rejected or blocked incident. Ensure no rows are released.
- Race approval with rejection using the same version. Verify a single committed decision.
- Restart the process after a decision and inspect evidence and the released CSV.
- Supply conflicting customer regions for one ID. No automatic rule should choose a winner.

### Operating limits and scaling path

This is a single-user local application. Use non-sensitive samples. Input rows and exported results persist locally, samples may contain identifiers, and the app has no organizational identity boundary. Treat uploaded text as untrusted when opening exported CSV in spreadsheet software. Keep the service off public networks.

The HTTP request limit is 5 MiB. Each UTF-8 CSV is capped at 1 MiB and 20,000 data rows, with at most 100 characters per field. The parser rejects nonprintable and formula-like fields. For larger batches the first bottlenecks are in-memory copies of CSVs, synchronous replay and SQLite's single writer. Measure batch size, peak memory, lock wait, check latency and replay time before selecting infrastructure. A production evolution would introduce the following changes.

1. Put versioned source partitions and output artifacts in object storage. Retain immutable object identifiers and a ruleset version in PostgreSQL.
2. Queue checks by dataset and partition. Run the same per-order and aggregate assertions in a warehouse or Spark. Use idempotency keys for ingestion and decisions.
3. Run replay outside the metadata lock using a claimed job. Atomically promote a verified artifact pointer under a version check. Expire abandoned claims.
4. Add authenticated reviewers, scoped dataset permissions, redacted samples, retention policies and independent audit storage.
5. Emit OpenLineage events, add freshness schedules and alert on failed checks, overdue partitions and worker outages. Calibrate false-positive rates on reviewed incidents.

## Research and engineering rationale

These are design references. The local implementation runs without these services.

- [dbt data tests](https://docs.getdbt.com/docs/build/data-tests) and [AWS Glue rule types](https://docs.aws.amazon.com/glue/latest/dg/dqdl-rule-types.html) informed key, cross-dataset and aggregate checks.
- [Google Cloud's symmetric aggregates example](https://docs.cloud.google.com/looker/docs/best-practices/understanding-symmetric-aggregates) illustrates how a join can inflate a sum.
- [OpenLineage object model](https://openlineage.io/docs/spec/object-model/) and [column lineage](https://openlineage.io/docs/integrations/spark/spark_column_lineage/) informed replay identity and indirect join dependencies.
- [Airflow best practices](https://airflow.apache.org/docs/apache-airflow/stable/best-practices.html) explain why replay should read a fixed partition.
- [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) informed the review boundary and the need to prevent duplicate effects on resume.

## Optional local processes

The watcher uses the same ingest transaction as the API. An imports table records the absolute batch directory and run ID in the same commit as the snapshot. A READY marker signals a completed batch. A malformed batch is retried on the next scan. Imported directories must remain immutable. The UI reads a snapshot of run history and may require a refresh after external imports.

The optional analyst command reads one stored report via a read-only SQLite connection and sends only aggregate evidence to the local Ollama generate endpoint. It prints a draft summary for the operator. The command has no path to modify a decision or supply SQL. Detection, triage and approval remain operational when the model is unavailable.
