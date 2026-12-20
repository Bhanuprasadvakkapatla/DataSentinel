"""Offline checks. Never contact a real webhook or model."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch
import engine
import insights


def fixture(scenario="clean", **overrides):
    batch = engine.investigate(*engine.demo(scenario))
    batch.update(status="passed", currency="USD", dataset="retail", id=42)
    batch.update(overrides)
    return batch


@patch.dict(os.environ, {}, clear=True)
class InsightsTests(unittest.TestCase):
    def setUp(self):
        self.run = fixture()
        self.history = [fixture(id=i) for i in range(5)]

    def test_stable_and_outlier(self):
        self.assertFalse(insights.detect(self.run, self.history))
        self.history[0]["before"]["source_cents"] *= 100
        self.run["before"]["source_cents"] //= 2
        flags = insights.detect(self.run, self.history)
        self.assertEqual([a["name"] for a in flags], ["Total value", "Mean order value"])
        self.assertEqual(flags[0]["severity"], "high")

    def test_cold_start_and_mixed_history(self):
        self.run["before"]["source_rows"] = 100
        extra = [fixture(id=7, currency="EUR"), fixture(id=8, status="open"),
                 fixture(id=9, dataset="different"), self.run]
        self.assertFalse(insights.detect(self.run, self.history[:4] + extra))
        self.assertIn("Order count", [a["name"] for a in insights.detect(
            self.run, self.history + extra)])

    def test_resolved_uses_verified_output(self):
        for record in self.history:
            record["status"] = "resolved"
            record["after"] = deepcopy(record["before"])
            record["before"]["source_rows"] = 1
        self.assertFalse(insights.detect(self.run, self.history))

    def test_zero_baseline(self):
        for record in self.history:
            record["before"]["source_cents"] = 0
        self.assertEqual(len(insights.detect(self.run, self.history)), 2)

    def test_offline_investigation(self):
        run = fixture("whitespace", status="open", currency="GBP")
        result = insights.analyze(run)
        self.assertIn("GBP 4,000,000.00 below", result["summary"])
        self.assertIn("independent", result["summary"])
        self.assertIn("spaces", result["summary"])
        self.assertNotIn("ORD-", result["summary"])

    def test_source_gap_with_balanced_join(self):
        run = fixture(status="blocked", control=dict(provided=True, verified=False,
                      checks=[dict(name="Total in minor units", expected="1200000488",
                                   actual="1200000000", passed=False)]))
        result = insights.analyze(run)
        self.assertIn("4.88 below the reference", result["summary"])
        run["control"]["checks"].append(dict(name="Currency", passed=False))
        result = insights.analyze(run)
        self.assertNotIn("4.88", result["summary"])
        self.assertIn("Separate currencies", result["summary"])

    def test_ollama_evidence_only(self):
        os.environ["DS_OLLAMA_MODEL"] = "local-test"
        run = fixture("whitespace", status="blocked",
                      control=dict(provided=True, verified=False,
                                   issues=["PRIVATE"], checks=[{"name": "Mapping",
                                   "actual": "PRIVATE", "passed": False}]))
        original = deepcopy(run)
        with patch("insights.http.HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"response":"Read the report."}'
            result = insights.analyze(run)
            self.assertIn("Read the report.", result["summary"])
            self.assertIn("Mapping", result["summary"])
            data = conn.return_value.request.call_args.args[2]
            for sensitive in ("ORD-", "C003", "PRIVATE", "retail", "SELECT"):
                self.assertNotIn(sensitive, data)
            self.assertEqual(run, original)
            response.read.return_value = b'no valid response'
            self.assertIn("unavailable", insights.analyze(run)["model"])

    def test_webhook_formats_and_suppression(self):
        os.environ.update(DS_SLACK_WEBHOOK="https://hooks.slack.com/test",
                          DS_TEAMS_WEBHOOK="https://test.logic.azure.com/send?fake=1")
        with patch("insights.http.HTTPSConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 202
            insights.notify(self.run)
            conn.assert_not_called()
            insights.notify(fixture("missing", status="blocked"))
            calls = conn.return_value.request.call_args_list
            self.assertEqual(len(calls), 2)
            self.assertIn("text", json.loads(calls[0].args[2]))
            self.assertIn("attachments", json.loads(calls[1].args[2]))
            self.assertEqual(calls[1].args[1], "/send?fake=1")
            self.assertNotIn("ORD-", str(calls))

    def test_invalid_host_and_failed_delivery(self):
        os.environ.update(DS_SLACK_WEBHOOK="https://hooks.slack.com.example.com/PRIVATE",
                          DS_TEAMS_WEBHOOK="https://test.logic.azure.com/PRIVATE")
        with patch("insights.http.HTTPSConnection") as conn, self.assertLogs("insights") as log:
            conn.side_effect = TimeoutError("PRIVATE")
            insights.notify(fixture(status="blocked"))
            conn.assert_called_once()
            self.assertEqual(len(log.output), 2)
            self.assertNotIn("PRIVATE", str(log.output))
