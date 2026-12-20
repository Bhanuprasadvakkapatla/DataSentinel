import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from contextlib import closing
import engine
import app
import explain
import watch


class Operations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / 'test.db'
        app.initialize(self.db,seed=False)
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)

    def test_watch_requires_ready_and_imports_once(self):
        batch = self.root/'batch-1'
        batch.mkdir()
        for filename,data in zip(['orders.csv','customers.csv'],engine.demo('whitespace')):
            (batch/filename).write_text(data,encoding='utf8')
        watch.scan(self.root,self.db)
        self.assertFalse(app.state(self.conn)['runs'])
        (batch/'READY').touch()
        watch.scan(self.root,self.db)
        watch.scan(self.root,self.db)
        runs = app.state(self.conn)['runs']
        self.assertEqual(len(runs),1)
        self.assertEqual(runs[0]['status'],'open')

    def test_changed_plan_halts_replay(self):
        with self.conn:
            key = app.ingest(self.conn,{'scenario':'duplicate'})
        run = app.state(self.conn)['runs'][0]
        run['sql'] += ' -- changed'
        with self.conn:
            self.conn.execute('UPDATE runs SET body=?',(json.dumps(run),))
        with self.assertRaises(app.Conflict), self.conn:
            app.decide(self.conn,key,'approve',1)
        self.assertIsNone(self.conn.execute('SELECT output FROM runs').fetchone()[0])

    def test_failed_replay_rolls_back(self):
        with self.conn:
            key = app.ingest(self.conn,{'scenario':'schema'})
        initial = app.state(self.conn)
        with patch.object(engine,'replay',return_value=({},'bad')), self.assertRaises(app.Conflict), self.conn:
            app.decide(self.conn,key,'approve',1)
        self.assertEqual(initial,app.state(self.conn))

    def test_summary_does_not_share_samples(self):
        with self.conn:
            app.ingest(self.conn,{'scenario':'whitespace'})
        run = app.state(self.conn)['runs'][0]
        with patch('explain.HTTPConnection') as connection:
            client = connection.return_value
            response = client.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"response":"Draft summary"}'
            self.assertEqual(explain.summarize(run,'sample'),'Draft summary')
            payload = client.request.call_args.args[2]
            self.assertNotIn('ORD-',payload)
            self.assertNotIn('C003',payload)
            self.assertIn('800000000',payload)
