"""An unchanged grand total can hide incorrect regional totals."""
import csv
import io
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import app
import engine


class BalancedJoin(unittest.TestCase):
    def test_totals_agree_but_cardinality_fails(self):
        orders, customers = engine.demo("balanced")
        proposal, output = engine.inspect_batch(orders, customers)
        before = proposal["before"]
        self.assertEqual((before["source_rows"], before["joined_rows"]), (12, 12))
        self.assertEqual((before["source_cents"], before["joined_cents"]),
                         (1_200_000_000, 1_200_000_000))
        failures = {c["name"]: c["actual"] for c in before["checks"] if not c["passed"]}
        self.assertEqual(failures, {
            "Duplicate customer IDs": "1",
            "Unmatched orders": "2",
            "Multiple matches": "2",
        })
        self.assertEqual(proposal["join_impact"], dict(
            omitted_cents=200_000_000, extra_cents=200_000_000, unmatched=2, repeated=2))
        self.assertIsNone(output)
        self.assertIsNone(proposal["preview"])

    def test_multiple_extra_matches_and_unequal_amounts(self):
        proposal = engine.investigate(
            "order_id,customer_id,amount_cents\n1,A,350\n2,B,120\n",
            "customer_id,region\nA,East\nA,East\nA,East\n")
        self.assertEqual(proposal["join_impact"], dict(
            omitted_cents=120, extra_cents=700, unmatched=1, repeated=1))

    def test_reference_and_quarantine(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "balanced.sqlite3"
            app.initialize(path, seed=False)
            with closing(sqlite3.connect(path)) as db:
                key = app.ingest(db, {"scenario": "balanced"})
                run = app.state(db)["runs"][0]
                self.assertEqual(run["status"], "blocked")
                self.assertFalse(run["control"]["verified"])
                ref_orders, ref_customers, quarantine, output = db.execute(
                    "SELECT ref_orders, ref_customers, quarantine, output FROM runs WHERE id=?",
                    (key,),
                ).fetchone()
                self.assertEqual((ref_orders, ref_customers), engine.demo("clean"))
                affected = {row["order_id"] for row in csv.DictReader(io.StringIO(quarantine))
                            if row["order_id"]}
                self.assertEqual(affected, {"ORD-001", "ORD-002", "ORD-007", "ORD-008"})
                self.assertIsNone(output)
                with self.assertRaises(app.Conflict):
                    app.decide(db, key, "approve", run["version"])
