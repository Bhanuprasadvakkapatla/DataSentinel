import os,sqlite3,json,unittest,tempfile
from unittest.mock import patch
from pathlib import Path
import app, engine, watch

class Reference(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.path=self.folder/'test.db'
        app.initialize(self.path,False)
        self.db=sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.orders,self.dims=engine.demo('clean')
        self.base=dict(scenario='custom',orders=self.orders,customers=self.dims,
                       reference_orders=self.orders,reference_customers=self.dims)
    def test_compensating_amounts(self):
        changed=self.orders.replace('100000000','99999999',1).replace('100000000','100000001',1)
        app.ingest(self.db,dict(self.base,orders=changed))
        result=app.state(self.db)['runs'][0]
        self.assertEqual(result['status'],'blocked')
        self.assertEqual(result['quarantine_count'],2)
        self.assertEqual(result['before']['source_cents'],1200000000)
    def test_strict(self):
        with patch.dict(os.environ,DS_REQUIRE_REFERENCE='1'),self.assertRaises(ValueError):
            app.ingest(self.db,dict(scenario='custom',orders=self.orders,customers=self.dims))
    def test_same_content(self):
        self.assertEqual(app.submit(self.db,self.base),(1,False))
        self.assertEqual(app.submit(self.db,self.base),(1,True))
    def test_watcher_reference(self):
        incoming=self.folder/'batch'
        incoming.mkdir()
        for name,text in self.base.items():
            if name!='scenario':(incoming/(name+'.csv')).write_text(text)
        (incoming/'batch.json').write_text(json.dumps(dict(currency='GBP',reference_currency='EUR')))
        (incoming/'READY').touch()
        watch.scan(self.folder,self.path)
        result=app.state(self.db)['runs'][0]
        self.assertEqual(result['status'],'blocked')
        self.assertEqual(result['currency'],'GBP')
    def test_preview_reference_conflict(self):
        candidate,_=engine.demo('whitespace')
        app.ingest(self.db,dict(self.base,orders=candidate))
        self.db.execute('UPDATE runs SET ref_orders=?',(self.orders.replace('C001','C002',1),))
        with self.assertRaises(app.Conflict):
            app.decide(self.db,1,'approve',1)
    def test_bad_reference(self):
        with self.assertRaises(ValueError):
            app.ingest(self.db,dict(self.base,reference_customers=self.dims+'C001,Other\n'))
