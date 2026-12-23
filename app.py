"""DataSentinel local, single-operator service."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit
import uuid
import engine, controls, insights, os, hashlib

ROOT = Path(__file__).resolve().parent
SCENARIOS = {"balanced", "tamper","deletion","currency","remap","clean", "duplicate", "missing", "whitespace", "schema", "spike"}


class Conflict(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def audit(db, key, action, detail):
    db.execute("INSERT INTO events VALUES (?,?,?,?)", (now(), key, action, detail))


def state(db):
    return dict(runs=[json.loads(row[0]) for row in db.execute(
        "SELECT body FROM runs ORDER BY id DESC")],
        events=[dict(zip(('at','run_id','action','detail'), row)) for row in
                db.execute("SELECT * FROM events ORDER BY rowid DESC")])


def ingest(db, request):
    return submit(db, request)[0]


def submit(db, request):
    scenario = request.get('scenario')
    currency=request.get('currency','USD')
    ref_currency=request.get('reference_currency',currency)
    if currency not in controls.CURRENCIES or ref_currency not in controls.CURRENCIES:
        raise ValueError('Choose USD, GBP or EUR.')
    ref_orders = ref_customers = None
    if scenario=='custom':
        orders,customers=request.get('orders'),request.get('customers')
        if not isinstance(orders,str) or not isinstance(customers,str):
            raise ValueError('Supply both CSV files.')
        ref_orders,ref_customers=request.get('reference_orders'),request.get('reference_customers')
        if ref_orders is None and ('reference_currency' in request or ref_customers is not None):
            raise ValueError('Supply reference orders and customers for independent checks.')
        if ref_orders is None and os.getenv('DS_REQUIRE_REFERENCE')=='1':
            raise ValueError('Independent references required for this installation.')
    elif isinstance(scenario,str) and scenario in SCENARIOS:
        ref_orders,ref_customers=engine.demo('clean')
        if scenario in ('deletion','tamper','remap','currency'):
            orders,customers=ref_orders,ref_customers
            if scenario=='deletion': orders='\n'.join(orders.splitlines()[:-1])+'\n'
            if scenario=='tamper': orders=orders.replace('100000000','100010000',1)
            if scenario=='remap': orders=orders.replace('C001','C002',1)
            if scenario=='currency': currency,ref_currency='EUR','USD'
        else:
            orders,customers=engine.demo(scenario)
    else:
        raise ValueError("Unknown scenario.")
    dataset = request.get('dataset','orders' if scenario=='custom' else 'demo')
    if not isinstance(dataset,str) or not dataset.strip() or len(dataset)>120 or not dataset.isprintable():
        raise ValueError("Provide a dataset name up to 120 characters.")
    digest=hashlib.sha256()
    for value in (scenario,orders,customers,ref_orders,ref_customers,currency,ref_currency,dataset):
        if value is not None and not isinstance(value,str): raise ValueError('Expected CSV text.')
        content=(value or '').encode()
        digest.update(len(content).to_bytes(8,'big'))
        digest.update(content)
    fingerprint=digest.hexdigest()
    batch=request.get('batch_id') or (fingerprint if scenario=='custom' else 'demo-'+uuid.uuid4().hex[:12])
    if not isinstance(batch,str) or len(batch)>256 or not batch.strip() or not batch.isprintable():
        raise ValueError('Invalid batch ID.')
    existing=db.execute('SELECT id,fingerprint FROM runs WHERE dataset=? AND batch_id=?',(dataset,batch)).fetchone()
    if existing:
        if existing[1]!=fingerprint:
            raise Conflict('Batch ID already used for different inputs. Use an explicit new revision.')
        return existing[0],True
    result,output=engine.inspect_batch(orders,customers,currency=currency)
    passed=all(c['passed'] for c in result['before']['checks'])
    status='passed' if passed else 'open' if result['preview'] else 'blocked'
    control,reasons=controls.reconcile(orders,customers,ref_orders,ref_customers,currency,ref_currency,status=='open')
    if control['issues']:
        status='blocked'
        output=None
        result.update(preview=None,plan='Publication held. Reconcile with the authoritative source.',
                      cause=('' if passed else result['cause']+' ')+' '.join(control['issues']))
    n,quarantine=controls.exceptions(orders,customers,reasons) if status=='blocked' else (0,None)
    history=[json.loads(row[0]) for row in db.execute("""SELECT body FROM runs WHERE dataset=? AND currency=?
        AND json_extract(body,'$.status') IN ('passed','resolved') ORDER BY id DESC LIMIT 30""",(dataset,currency))]
    key=db.execute("""INSERT INTO runs(orders,customers,output,dataset,batch_id,fingerprint,currency,
        ref_orders,ref_customers,ref_currency,quarantine) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (orders,customers,output,dataset,batch,fingerprint,currency,ref_orders,ref_customers,ref_currency,quarantine)).lastrowid
    result.update(id=key,created_at=now(),scenario=scenario,version=1,status=status,editable=status=='open',
                  replay_id=None,after=None,currency=currency,control=control,batch_id=batch,dataset=dataset,
                  quarantine_count=n,anomalies=[])
    result['anomalies']=insights.detect(result,history)
    db.execute("UPDATE runs SET body=? WHERE id=?", (json.dumps(result), key))
    audit(db,key,'Inspected',f"{scenario.capitalize()} batch · {result['before']['source_rows']} orders")
    audit(db,key,{'passed':'Published','open':'Awaiting approval','blocked':'Blocked'}[status],result['cause'])
    for signal in result['anomalies']:
        audit(db,key,'Anomaly',signal['detail'])
    return key,False


def decide(db, key, decision, version):
    row = db.execute("SELECT body,orders,customers,ref_orders,ref_customers,ref_currency FROM runs WHERE id=?", (key,)).fetchone()
    if not row:
        raise LookupError
    body, orders, customers, ro, rc, currency = row
    run = json.loads(body)
    if type(version) is not int or version != run['version'] or run['status'] != 'open':
        raise Conflict("This run is no longer pending at that version. Refresh and review.")
    output = None
    if decision == "approve":
        ccy=run.get('currency','USD')
        proposal = engine.investigate(orders, customers, ccy)
        check,_=controls.reconcile(orders,customers,ro,rc,ccy,currency,True)
        if check['issues'] or check!=run.get('control',check):
            raise Conflict('Reference evidence changed. Start a new run.')
        if any(run[k] != proposal[k] for k in ('before','preview','plan','sql')):
            raise Conflict("The proposed change has changed. Run a fresh inspection.")
        report, output = engine.replay(orders, customers, ccy)
        if not output or report != run['preview'] or not all(c['passed'] for c in report['checks']):
            raise Conflict("Replay did not match the verified preview. Nothing published.")
        replay_id = str(uuid.uuid4())
        run.update(status='resolved', after=report, replay_id=replay_id)
        audit(db, key, "Approved", run['plan'])
        audit(db, key, "Resolved", f"Replay {replay_id} passed all checks. CSV published.")
    else:
        run.update(status='rejected')
        audit(db, key, "Rejected", "Original inputs retained. No output published.")
    run.update(version=version+1, editable=False)
    db.execute("UPDATE runs SET body=?,output=? WHERE id=?", (json.dumps(run), output, key))


def initialize(path, seed=True):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS runs(
          id INTEGER PRIMARY KEY, body TEXT, orders TEXT NOT NULL, customers TEXT NOT NULL, output TEXT);
        CREATE TABLE IF NOT EXISTS events(
          at TEXT, run_id INTEGER REFERENCES runs(id), action TEXT, detail TEXT);
        """)
        db.execute("BEGIN IMMEDIATE")
        existing={row[1] for row in db.execute("PRAGMA table_info(runs)")}
        for column in ('dataset','batch_id','fingerprint','currency','ref_orders','ref_customers','ref_currency','quarantine'):
            if column not in existing:
                db.execute(f'ALTER TABLE runs ADD COLUMN {column} TEXT')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS submission ON runs(dataset,batch_id)')
        if seed and not db.execute("SELECT 1 FROM runs LIMIT 1").fetchone():
            for name in ('deletion','clean','whitespace'):
                ingest(db, {'scenario':name})


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, value, mime="application/json", attachment=None):
        if not isinstance(value, bytes):
            value = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(value)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.end_headers()
        self.wfile.write(value)

    def dispatch(self):
        host = self.headers.get('Host','')
        if host.partition(':')[0] not in ('localhost','127.0.0.1') or self.headers.get('Origin', 'http://'+host) != 'http://'+host:
            return self.respond(403, {"error":"Local requests only."})
        path = urlsplit(self.path).path
        if self.command == "GET":
            if path == '/':
                path = '/index.html'
            name = path.removeprefix('/static/').lstrip('/')
            if name in ('index.html','style.css','app.js'):
                return self.respond(200, (ROOT/'static'/name).read_bytes(),
                                    {'html':'text/html','css':'text/css','js':'text/javascript'}[name.split('.')[-1]])
            if path == '/health':
                return self.respond(200, {"ok":True})
        with closing(sqlite3.connect(self.server.db_path, timeout=90)) as db, db:
            if self.command == 'GET':
                db.execute("BEGIN")
                if path == '/api/state':
                    return self.respond(200, state(db))
                if m := re.fullmatch(r'/api/runs/([0-9]{1,18})/(quarantine|analysis)',path):
                    key=int(m[1])
                    row=db.execute("SELECT body,quarantine FROM runs WHERE id=?",(key,)).fetchone()
                    if not row: raise LookupError
                    if m[2]=='analysis':
                        db.commit()
                        return self.respond(200,insights.analyze(json.loads(row[0])))
                    if not row[1]: raise Conflict('No exception records available.')
                    return self.respond(200,row[1].encode(),'text/csv',f'quarantine-{key}.csv')
                if m := re.fullmatch(r'/api/runs/([0-9]{1,18})/export', path):
                    key = int(m[1])
                    row = db.execute("SELECT body,output FROM runs WHERE id=?", (key,)).fetchone()
                    if not row:
                        raise LookupError
                    if json.loads(row[0])['status'] not in ('passed','resolved') or not row[1]:
                        raise Conflict("Unverified output cannot be exported.")
                    return self.respond(200, row[1].encode(), 'text/csv', f'orders-{key}.csv')
                raise LookupError
            size = int(self.headers.get('Content-Length', 0))
            if not 0 < size <= 450*1024*1024 or self.headers.get_content_type() != 'application/json':
                raise ValueError("Expected a JSON request up to 450 MiB.")
            data = json.loads(self.rfile.read(size).decode('utf-8'))
            if not isinstance(data,dict):
                raise ValueError("Expected a JSON object.")
            db.execute("BEGIN IMMEDIATE")
            if path == '/api/runs':
                key,reused=submit(db, data)
            elif m := re.fullmatch(r'/api/runs/([0-9]{1,18})/(approve|reject)', path):
                decide(db, int(m[1]), m[2], data.get('version'))
            else:
                raise LookupError
            result = state(db)
            db.commit()
            if path=='/api/runs':
                result.update(run_id=key,reused=reused)
                if not reused:
                    insights.notify(result['runs'][0])
            self.respond(200, result)

    def do_GET(self):
        try:
            self.dispatch()
        except Conflict as e:
            self.respond(409, {"error":str(e)})
        except LookupError:
            self.respond(404, {"error":"Run or endpoint not found."})
        except (ValueError, RecursionError) as e:
            self.respond(400, {"error":str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            import traceback
            traceback.print_exc()
            self.respond(500, {"error":"Processing failed. Check the server log."})

    do_POST = do_GET


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default=str(ROOT/'sentinel.sqlite3'))
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--host', choices=('127.0.0.1','0.0.0.0'), default='127.0.0.1')
    parser.add_argument('--open',action='store_true',help='Open the dashboard in the default browser')
    parser.add_argument('--empty', action='store_true', help='Skip sample run creation')
    options = parser.parse_args()
    initialize(options.db, not options.empty)
    with ThreadingHTTPServer((options.host, options.port), Handler) as server:
        server.db_path = options.db
        print(f'DataSentinel at http://localhost:{server.server_port}', flush=True)
        if options.open:
            import webbrowser
            webbrowser.open(f'http://localhost:{server.server_port}')
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
