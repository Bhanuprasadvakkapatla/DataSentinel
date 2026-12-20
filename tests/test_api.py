"""Black-box safety and recovery checks. No external services or packages."""
from concurrent.futures import ThreadPoolExecutor
import csv
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]


def exchange(port, path, payload=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        if payload is None:
            conn.request("GET", path)
        else:
            conn.request("POST", path, json.dumps(payload),
                         {"Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read().decode("utf-8-sig")
        if "application/json" in response.getheader("Content-Type", ""):
            raw = json.loads(raw)
        return response.status, raw
    finally:
        conn.close()


class DataSentinelAPI(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.db = Path(root.name) / "isolated.db"
        self.start()

    def start(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.server = subprocess.Popen(
            [sys.executable, "app.py", "--db", str(self.db), "--port", str(self.port)],
            cwd=ROOT, stdout=subprocess.DEVNULL,
        )
        self.addCleanup(self.stop)
        for _ in range(100):
            self.assertIsNone(self.server.poll(), "Server exited during startup")
            try:
                self.request("/api/state")
                return
            except OSError:
                time.sleep(0.05)
        self.fail("Timed out waiting for HTTP server")

    def stop(self):
        if self.server.poll() is None:
            self.server.terminate()
            self.server.wait(timeout=5)

    def request(self, path, payload=None, *, denied=False):
        code, data = exchange(self.port, path, payload)
        if denied:
            self.assertTrue(400 <= code < 500, (path, code, data))
            self.assertTrue(data["error"])
        else:
            self.assertTrue(200 <= code < 300, (path, code, data))
        return data

    def create(self, scenario, **kwargs):
        result = self.request("/api/runs", dict(scenario=scenario, **kwargs))
        run = result["runs"][0]
        self.assertEqual(run["scenario"], scenario)
        self.assertEqual(run["editable"], run["status"] == "open")
        self.assertTrue(run["before"]["checks"])
        self.assertTrue(any(e["run_id"] == run["id"] for e in result["events"]))
        return run

    def test_approval_rechecks_and_persists(self):
        run = self.create("whitespace")
        path = f"/api/runs/{run['id']}"
        self.assertEqual(run["status"], "open")
        self.assertEqual(run["before"]["source_cents"], 1_200_000_000)
        self.assertEqual(run["before"]["joined_cents"], 800_000_000)
        self.assertTrue(run["before"]["samples"])
        self.assertTrue(run["lineage"])
        self.request(path + "/export", denied=True)
        self.request(path + "/approve", {"version": run["version"] + 1}, denied=True)
        accepted = self.request(path + "/approve", {"version": run["version"]})
        fixed = accepted["runs"][0]
        self.assertEqual(fixed["status"], "resolved")
        self.assertFalse(fixed["editable"])
        self.assertGreater(fixed["version"], run["version"])
        self.assertEqual(fixed["before"], run["before"])
        self.assertEqual(fixed["after"], run["preview"])
        self.assertTrue(fixed["replay_id"])
        self.assertEqual(fixed["after"]["joined_cents"], 1_200_000_000)
        self.assertTrue(all(c["passed"] for c in fixed["after"]["checks"]))
        exported = self.request(path + "/export")
        rows = list(csv.DictReader(io.StringIO(exported)))
        self.assertEqual(len(rows), 12)
        self.assertEqual(len({r["order_id"] for r in rows}), 12)
        self.assertEqual(sum(int(r["amount_cents"]) for r in rows), 1_200_000_000)
        self.stop()
        self.start()
        state = self.request("/api/state")
        self.assertEqual(state["runs"][0], fixed)
        self.assertEqual(state["events"], accepted["events"])
        self.assertEqual(self.request(path + "/export"), exported)

    def test_only_one_concurrent_approval_commits(self):
        run = self.create("duplicate")
        self.assertEqual(run["status"], "open")
        path = f"/api/runs/{run['id']}/approve"
        gate = threading.Barrier(4, timeout=10)

        def approve(_):
            gate.wait()
            return exchange(self.port, path, {"version": run["version"]})[0]

        with ThreadPoolExecutor(max_workers=4) as pool:
            codes = sorted(pool.map(approve, range(4)))
        self.assertEqual(codes, [200, 409, 409, 409])
        fixed = self.request("/api/state")["runs"][0]
        self.assertEqual(fixed["version"], run["version"] + 1)
        self.assertEqual(fixed["status"], "resolved")

    def test_rejection_is_final(self):
        run = self.create("schema")
        self.assertEqual(run["status"], "open")
        path = f"/api/runs/{run['id']}"
        rejected = self.request(path + "/reject", {"version": run["version"]})["runs"][0]
        self.assertEqual(rejected["status"], "rejected")
        self.assertIsNone(rejected["after"])
        self.request(path + "/approve", {"version": rejected["version"]}, denied=True)
        self.request(path + "/export", denied=True)

    def test_clean_publishes_without_approval(self):
        run = self.create("clean")
        self.assertEqual(run["status"], "passed")
        self.assertTrue(all(c["passed"] for c in run["before"]["checks"]))
        self.assertIn("order_id", self.request(f"/api/runs/{run['id']}/export"))

    def test_blocked_never_publishes(self):
        for scenario in ["missing", "spike"]:
            with self.subTest(scenario=scenario):
                run = self.create(scenario)
                self.assertEqual(run["status"], "blocked")
                path = f"/api/runs/{run['id']}"
                self.request(path + "/approve", {"version": run["version"]}, denied=True)
                self.request(path + "/export", denied=True)

    def test_equal_totals_hide_missing_and_duplicated_matches(self):
        run = self.create("custom",
                          orders="order_id,customer_id,amount_cents\nO1,A,100\nO2,B,100\n",
                          customers="customer_id,region\nA,East\nA,West\n")
        report = run["before"]
        self.assertEqual(report["source_rows"], report["joined_rows"])
        self.assertEqual(report["source_cents"], report["joined_cents"])
        self.assertEqual(run["status"], "blocked")
        self.assertTrue(any(not check["passed"] for check in report["checks"]))

    def test_combined_repair_preserves_source_order_ids_and_cents(self):
        run = self.create("custom",
                          orders="order_id,customer_id,total_cents\n0001, A ,101\n0002,B,203\n",
                          customers="customer_id,region\nA,East\nA,East\nB,West\n")
        self.assertEqual(run["status"], "open")
        path = f"/api/runs/{run['id']}"
        self.request(path + "/approve", {"version": run["version"]})
        output = self.request(path + "/export")
        self.assertEqual(list(csv.DictReader(io.StringIO(output))), [
            dict(order_id="0001", customer_id="A", amount_cents="101", region="East"),
            dict(order_id="0002", customer_id="B", amount_cents="203", region="West"),
        ])

    def test_invalid_csv_and_duplicate_orders(self):
        customers = "customer_id,region\nA,West\n"
        header = "order_id,customer_id,amount_cents\n"
        for data in ["A1,A,abc", "A1,A,-1", "A1,A,1,extra", "=SUM(1),A,100"]:
            with self.subTest(data=data):
                self.request("/api/runs", dict(scenario="custom", orders=header + data,
                                               customers=customers), denied=True)
        duplicate = self.create("custom", orders=header + "A1,A,100\nA1,A,100",
                                customers=customers)
        self.assertEqual(duplicate["status"], "blocked")

    def test_bad_input_does_not_create_run(self):
        first = self.request("/api/state")["runs"]
        self.request("/api/runs", {"scenario": "invalid"}, denied=True)
        self.request("/api/runs", {"scenario": "custom", "orders": "", "customers": ""},
                     denied=True)
        self.assertEqual(first, self.request("/api/state")["runs"])


if __name__ == "__main__":
    unittest.main()
