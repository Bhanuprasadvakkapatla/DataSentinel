"""Run three synthetic incidents locally without starting a server or sending alerts."""
from contextlib import closing
import csv
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import app


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def read_run(db, key):
    body, output = db.execute("SELECT body, output FROM runs WHERE id=?", (key,)).fetchone()
    return json.loads(body), output


def inspect(db, scenario, title):
    with db:
        key = app.ingest(db, {"scenario": scenario})
    run, output = read_run(db, key)
    require(output is None, f"{scenario} released data before verification")
    report = run["before"]
    print(f"\n{title}  [{run['status']}]")
    print(f"  Source   {report['source_rows']} orders   ${report['source_cents'] / 100:,.2f}")
    print(f"  Joined   {report['joined_rows']} rows     ${report['joined_cents'] / 100:,.2f}")
    impact = run["join_impact"]
    print(f"  Omitted  ${impact['omitted_cents']/100:,.2f} | Extra  ${impact['extra_cents']/100:,.2f}")
    failures = set()
    for group, evidence in (("Join", report), ("Reference", run["control"])):
        for check in evidence["checks"]:
            if not check["passed"]:
                failures.add(check["name"])
                print(f"  {group} | {check['name']} | expected {check['expected']}, got {check['actual']}")
    return run, failures


def walkthrough(db):
    run, failures = inspect(db, "balanced", "1. Missing and duplicate matches cancel out")
    before = run["before"]
    require(run["status"] == "blocked" and {"Unmatched orders", "Multiple matches"} <= failures
            and before["source_rows"] == before["joined_rows"]
            and before["source_cents"] == before["joined_cents"],
            "Expected equal totals with a blocked join")

    run, failures = inspect(db, "deletion", "2. An order disappeared before the join")
    require(run["status"] == "blocked" and "Missing IDs" in failures
            and all(c["passed"] for c in run["before"]["checks"]),
            "Expected the independent ledger to catch the omission")

    run, failures = inspect(db, "whitespace", "3. Extra spaces hide customer matches")
    require(run["status"] == "open" and "Padded order keys" in failures
            and run["control"]["verified"], "Expected a verified repair preview")
    print(f"  Proposed repair | {run['plan']}")
    print("  Simulating operator approval for this disposable batch.")
    with db:
        app.decide(db, run["id"], "approve", run["version"])
    resolved, output = read_run(db, run["id"])
    require(resolved["status"] == "resolved" and resolved["after"] == run["preview"]
            and output, "Replay did not reproduce the preview")
    rows = list(csv.DictReader(StringIO(output)))
    cents = sum(int(row["amount_cents"]) for row in rows)
    require(len(rows) == len({row["order_id"] for row in rows}) == run["before"]["source_rows"]
            and cents == run["before"]["source_cents"], "Export reconciliation failed")
    print(f"  Verified export | {len(rows)} unique orders | ${cents / 100:,.2f}  [resolved]")


def main():
    print("DataSentinel | Synthetic USD orders in a temporary workspace")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "demo.sqlite3"
        app.initialize(path, seed=False)
        with closing(sqlite3.connect(path)) as db:
            walkthrough(db)
    print("\nAll three outcomes verified. Temporary data removed.")


if __name__ == "__main__":
    main()
