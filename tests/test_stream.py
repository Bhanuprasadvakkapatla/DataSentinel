import json
import unittest
from unittest.mock import Mock, patch

from streaming import bridge


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.envelope = next(bridge.demo())
        self.consumer = Mock()
        self.consumer.commit.return_value = [Mock(error=None)]
        self.message = Mock()
        self.message.topic.return_value = "audit"
        self.message.partition.return_value = 2
        self.message.offset.return_value = 15
        self.message.value.return_value = json.dumps(self.envelope).encode()

    def test_bounded_envelope(self):
        def check(envelope):
            return bridge.payload(json.dumps(envelope).encode(), "local", "audit", 0, 1)
        for change in ({"orders": "A\n" * 5002}, {"reference_orders": None},
                       {"currency": "UNKNOWN"}, {"orders": "A" * 851000}, {"batch_id": "spoof"}):
            with self.assertRaises(ValueError):
                check(dict(self.envelope, **change))
        for key in bridge.KEYS:
            with self.assertRaises(ValueError):
                check({k:v for k,v in self.envelope.items() if k!=key})

    @patch("streaming.bridge.send")
    def test_stable_offset_and_commit_order(self, send):
        def ack(data, port):
            self.consumer.commit.assert_not_called()
            self.assertEqual(data["batch_id"], "kafka-local-audit-2-15")
            return "blocked"
        send.side_effect = ack
        for _ in range(2):
            self.consumer.reset_mock()
            self.assertEqual(bridge.process(self.consumer, self.message, "local", 8000),
                             ("kafka-local-audit-2-15", "blocked"))
            self.consumer.commit.assert_called_once_with(message=self.message, asynchronous=False)

    @patch("streaming.bridge.send", side_effect=ConnectionError())
    def test_no_commit_after_failed_send(self, _):
        with self.assertRaises(ConnectionError):
            bridge.process(self.consumer, self.message, "local", 8000)
        self.consumer.commit.assert_not_called()

    @patch("streaming.bridge.send", return_value="passed")
    def test_commit_error_stops_processing(self, _):
        self.consumer.commit.return_value = [Mock(error="rebalanced")]
        with self.assertRaises(RuntimeError):
            bridge.process(self.consumer, self.message, "local", 8000)
