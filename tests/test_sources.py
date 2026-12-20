"""Exercise native SQLite and a disposable local review service."""
import json
import os
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import app
import sources


def seed(db):
    db.execute("CREATE TABLE orders(order_id TEXT, customer_id TEXT, amount_cents INTEGER)")
    db.execute("CREATE TABLE customers(customer_id TEXT, region TEXT)")
    db.execute("INSERT INTO orders VALUES ('o2','c1',120),('o1','c1',100)")
    db.execute("INSERT INTO customers VALUES ('c1','West')")
    db.commit()


@contextmanager
def local_service(root):
    database = Path(root) / "service.db"
    app.initialize(database, seed=False)
    with app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler) as server:
        server.db_path = database
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


class Sources(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = json.loads((Path(__file__).resolve().parents[1] / 'examples' / 'sources.json').read_text())
        paths = {"DS_SOURCE_PATH": str(self.root / 'candidate.db'),
                 "DS_REFERENCE_PATH": str(self.root / 'master.db')}
        for path in paths.values():
            with closing(sqlite3.connect(path)) as db:
                seed(db)
        env = patch.dict(os.environ, paths)
        env.start()
        self.addCleanup(env.stop)

    def test_snapshot_and_reconciliation(self):
        with local_service(self.root) as port:
            payload = sources.snapshot(self.config)
            self.assertEqual(payload["orders"].splitlines()[1], "o1,c1,100")
            first = sources.submit(payload, port)
            self.assertEqual(first["status"], "passed")
            self.assertTrue(first["control"]["verified"])
            self.assertEqual(sources.submit(payload, port)["id"], first["id"])
            with closing(sqlite3.connect(os.environ["DS_SOURCE_PATH"])) as db:
                db.execute("DELETE FROM orders WHERE order_id='o2'")
                db.commit()
            with self.assertRaisesRegex(ValueError, "409"):
                sources.submit(sources.snapshot(self.config), port)
            self.config["batch_id"] = "sales-20261219-r2"
            second = sources.submit(sources.snapshot(self.config), port)
            self.assertEqual(second["status"], "blocked")
            self.assertFalse(second["control"]["verified"])

    def test_read_only(self):
        with closing(sources.connect("sqlite", "SOURCE")) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM customers")

    def test_invalid_view_rejected(self):
        self.config["source"]["orders"] = "orders; DROP TABLE customers"
        with self.assertRaisesRegex(ValueError, "identifier"):
            sources.snapshot(self.config)

    def test_snapshot_limits(self):
        with patch.object(sources, "LIMIT", 1), self.assertRaisesRegex(ValueError, "Too many"):
            sources.snapshot(self.config)

    def test_quote_currency(self):
        self.config["reference"]["currency"] = "EUR"
        self.assertEqual(sources.snapshot(self.config)["reference_currency"], "EUR")
