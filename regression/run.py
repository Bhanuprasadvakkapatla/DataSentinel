"""Reproduce the v2 release checks against frozen observations and an ephemeral store."""
import csv
import io
import json
import os
import sqlite3
import sys
import tempfile
from collections import Counter
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from time import perf_counter

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
RESULTS.mkdir(exist_ok=True)
sys.path.insert(0, str(HERE.parent))
# The suite is offline even when service credentials are configured.
os.environ.pop('DS_REQUIRE_REFERENCE', None)  # Includes legacy batches without a second source.
for name in list(os.environ):
    if any(word in name.upper() for word in ("SLACK", "TEAMS", "WEBHOOK", "OPENAI", "OLLAMA")):
        del os.environ[name]
import app
import engine
import edge_bench


def dataset(name):
    with (HERE / 'data' / (name + '.csv')).open(newline='', encoding='utf8') as f:
        return list(csv.reader(f))[1:]


def store(name, value):
    (RESULTS / name).write_text(json.dumps(value, indent=2) + '\n', encoding='utf8')


def payload(facts, dims, batch_id, currency='USD', original=None, alias=False):
    data = dict(scenario='custom', batch_id=batch_id,
                orders=engine._csv(engine.ALIAS if alias else engine.ORDERS, facts),
                customers=engine._csv(engine.CUSTOMERS, dims), currency=currency)
    if original:
        data.update(reference_orders=engine._csv(engine.ORDERS, original[0]),
                    reference_customers=engine._csv(engine.CUSTOMERS, original[1]),
                    reference_currency=currency)
    return data


def inspect(db, records, label, batch, case, facts, dims, expected, original=None):
    start = perf_counter()
    batch_id = f'{label}-{batch}-{case.replace(" ", "-")}'
    currency = 'GBP' if label == 'UCI' else 'USD'
    data = payload(facts, dims, batch_id, currency, original, case == 'alias')
    if case == 'wrong currency':
        data['currency'] = 'EUR'
    counts = Counter(k for k, _ in dims)
    source = sum(x[2] for x in facts)
    joined = sum(x[2] * counts[x[1]] for x in facts)
    cardinality = sum(counts[x[1]] for x in facts)
    problems = []
    replayed = False
    verified = None
    # Each direct test is isolated from historical baselines and previous approvals.
    db.execute('BEGIN IMMEDIATE')
    try:
        key = app.ingest(db, data)
        body, output = db.execute('SELECT body,output FROM runs WHERE id=?', (key,)).fetchone()
        report = json.loads(body)
        status = report['status']
        b = report['before']
        if (source, joined, len(facts), cardinality) != (b['source_cents'], b['joined_cents'],
                                                         b['source_rows'], b['joined_rows']):
            problems.append('aggregate mismatch')
        note = report['cause']
        if report['currency'] != data['currency']:
            problems.append('wrong currency in report')
        if original:
            verified = report['control']['verified']
            if not report['control']['provided']:
                problems.append('missing reference evidence')
            if case in SOURCE_CASES and verified:
                problems.append('false reference verification')
        if status != 'passed' and output is not None:
            problems.append('premature output')
        if status == 'open':
            app.decide(db, key, 'approve', 1)
            body, output = db.execute('SELECT body,output FROM runs WHERE id=?', (key,)).fetchone()
            replayed = json.loads(body)['status'] == 'resolved'
            if not replayed:
                problems.append('not resolved')
        if status in ('passed', 'open'):
            if original and not verified:
                problems.append('released without matching reference')
            truth, lookup = original or (facts, dims)
            master = dict(lookup)
            target = sorted((oid, cid, str(c), master.get(cid)) for oid, cid, c in truth)
            observed = sorted(map(tuple, list(csv.reader(io.StringIO(output)))[1:]))
            if observed != target:
                problems.append('row mismatch')
    except ValueError as exc:
        status = 'rejected'
        note = str(exc)
    finally:
        db.rollback()
    if status != expected:
        problems.append('status mismatch')
    records.append(dict(dataset=label, batch=batch, case=case, rows=len(facts),
                        units='events' if label == 'USGS' else currency, source_units=source, joined_units=joined,
                        expected=expected, observed=status, reference_verified=verified, replayed=int(replayed),
                        issues=' | '.join(problems), detail=note, ms=round(1000*(perf_counter()-start), 2)))


SOURCE_CASES = {'drop source', 'amount change', 'replace order id', 'wrong mapping', 'wrong currency'}


def suite(run, label, rows, mapping):
    for i in range(0, len(rows), 200):
        fs = rows[i:i+200]
        ds = sorted({(k, mapping[k]) for _, k, _ in fs})
        oid, k, n = fs[0]

        def go(case, result='blocked', f=fs, d=ds):
            run(label, i//200 + 1, case, f, d, result, (fs, ds))

        go('control', 'passed')
        go('padding', 'open', [(oid, k+' ', n)] + fs[1:])
        go('exact duplicate', 'open', d=ds + [ds[0]])
        go('alias', 'open')
        go('unmapped', f=[(oid, 'not-found', n)] + fs[1:])
        go('conflict', d=ds + [(k, 'alternative')])
        go('order duplicate', f=fs + [fs[0]])
        go('ceiling', f=[(oid, k, 200000001)] + fs[1:])
        go('blank key', f=[(oid, '', n)] + fs[1:])
        go('drop source', f=fs[1:])
        go('amount change', f=[(oid, k, n+1)] + fs[1:])
        go('replace order id', f=[('different-id', k, n)] + fs[1:])
        go('wrong mapping', d=[(ds[0][0], 'different')] + ds[1:])
        go('wrong currency')


def data_suite(db):
    records = []

    def run(*args):
        inspect(db, records, *args)

    raw = dataset('invoices')
    sales = [(o, k, int(p)) for o, k, r, t, p in raw if int(p) >= 0 and not o.startswith('C')]
    dims = sorted({(k, r) for o, k, r, t, p in raw if k and int(p) >= 0 and not o.startswith('C')})
    counts = Counter(k for k, r in dims)
    for i in range(0, len(sales), 12000):
        run('UCI', i//12000+1, 'as mapped', sales[i:i+12000], dims, 'blocked')
    run('UCI', 1, 'full batch', sales, dims, 'blocked')
    negative = [(o, k, int(p)) for o, k, r, t, p in raw if int(p) < 0]
    run('UCI', 1, 'negative only', negative, dims, 'rejected')
    suite(run, 'UCI', [row for row in sales if counts[row[1]] == 1], dict(dims))
    trades = dataset('trades')
    suite(run, 'Kraken', [(o, k, int(p)) for o, k, p, t in trades], {k:'USD' for o,k,p,t in trades})
    events = dataset('seismic')
    suite(run, 'USGS', [(o,k,1) for o,k,t in events], {k:k for o,k,t in events})
    previous = set()
    stream = []
    for day in sorted(set(t[:10] for _, _, t in events)):
        sub = [(o, k, 1) for o, k, t in events if t[:10] == day]
        observed = {k for _, k, _ in sub}
        if previous:
            unseen = observed-previous
            run('USGS', day, 'prior network lookup', sub, sorted((k,k) for k in previous),
                'blocked' if unseen else 'passed')
            if unseen:
                stream.append((day, sorted(unseen), sum(k in unseen for _, k, _ in sub)))
        previous.update(observed)
    with (RESULTS/'cases.csv').open('w', newline='', encoding='utf8') as f:
        w = csv.DictWriter(f, fieldnames=records[0])
        w.writeheader()
        w.writerows(records)
    return dict(cases=len(records), observed=Counter(r['observed'] for r in records),
                discrepancies=sum(bool(r['issues']) for r in records), replays=sum(r['replayed'] for r in records),
                reference_mutations=Counter(r['observed'] for r in records if r['case'] in SOURCE_CASES),
                controls=Counter(r['dataset'] for r in records if r['case']=='control'),
                missing_pence=sum(p for o,k,p in sales if not k),
                extra_pence=sum((counts[k]-1)*p for o,k,p in sales if counts[k]>1),
                new_networks=stream, trades_time=[min(t for _,_,_,t in trades), max(t for _,_,_,t in trades)],
                feeds=[len(trades), len(events)])


def http_suite(server):
    rows = dataset('trades')
    facts = [(o, k, int(p)) for o, k, p, t in rows]
    dims = sorted({(k, 'USD') for _, k, _ in facts})
    original = sum(p for o, k, p in facts)
    first, key, amount = facts[0]
    cases = []

    def exchange(method, path, data=None):
        with closing(HTTPConnection('127.0.0.1', server.server_port, timeout=30)) as client:
            client.request(method, path, json.dumps(data) if data else None, {'Content-Type': 'application/json'})
            response = client.getresponse()
            return response.status, response.read()

    def probe(case, expected, fs=facts, ds=dims, batch_id=None, currency='USD'):
        submission = payload(fs, ds, batch_id or ('trade-' + str(len(cases))), original=(facts, dims))
        submission['currency'] = currency
        status, raw = exchange('POST', '/api/runs', submission)
        result = json.loads(raw)
        if expected == 'conflict':
            assert status == 409, result
            cases.append(dict(case=case, expected=expected, observed='conflict', http=status))
            return
        assert status == 200, result
        run = next(r for r in result['runs'] if r['id'] == result['run_id'])
        observed = 'reused' if result['reused'] else run['status']
        assert observed == expected, (case, observed, run)
        if expected == 'reused':
            assert run['id'] == cases[0]['run'] and len(result['runs']) == 1
        if expected == 'blocked':
            assert not run['control']['verified'] and run['quarantine_count'] > 0
            assert exchange('GET', f"/api/runs/{run['id']}/export")[0] == 409
            code, rows = exchange('GET', f"/api/runs/{run['id']}/quarantine")
            assert code == 200 and len(rows.splitlines()) >= 2
        else:
            assert run['control']['verified']
        cases.append(dict(case=case, expected=expected, observed=observed, run=run['id'], http=status,
                          delta_cents=run['before']['source_cents'] - original, rows=len(fs),
                          failed_checks=[c['name'] for c in run['control']['checks'] if not c['passed']]))

    probe('baseline', 'passed', batch_id='original')
    probe('retry with same key', 'reused', batch_id='original')
    probe('drop one trade', 'blocked', facts[1:])
    probe('increase trade by USD 100', 'blocked', [(first, key, amount+10000)] + facts[1:])
    other = next(k for k, _ in dims if k != key)
    probe('replace with different valid pair', 'blocked', [(first, other, amount)] + facts[1:])
    probe('mislabel quote', 'blocked', ds=[(k, 'EUR' if k == key else quote) for k, quote in dims])
    probe('currency mismatch', 'blocked', currency='EUR')
    probe('reuse key with different batch', 'conflict', facts[1:], batch_id='original')
    store('http.json', cases)
    return len(cases)


def synthetic():
    diff = edge_bench.differential()
    edge = edge_bench.edge()
    store('edge_results.json', dict(synthetic_differential=diff, synthetic_edge_probes=edge))
    assert not diff['mismatch_seeds'], diff
    expected = dict(nonbreaking_space_customer_id='rejected', tab_in_region='rejected',
                    negative_return='rejected', fanout_cents_unsafe='rejected',
                    zero_total='passed', fanout_400m='preview')
    for name, record in edge.items():
        assert record['outcome'] == expected.get(name, 'blocked'), (name, record)
    assert edge['conflicting_unused_dimension']['samples'] > 0
    assert edge['fanout_400m']['rows'] == 400_000_000
    assert 'negative' in edge['negative_return']['reason'].lower()
    return diff['cases'], len(edge)


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Use standard Python without -O. The suite relies on assertions.')
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'isolated.db'
        app.initialize(path, seed=False)
        with app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler) as server:
            server.db_path = path
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                probes = http_suite(server)
            finally:
                server.shutdown()
        differential, edge_count = synthetic()
        path = Path(tmp) / 'records.db'
        app.initialize(path, seed=False)
        with closing(sqlite3.connect(path)) as db:
            summary = data_suite(db)
    summary.update(http=probes, differential=differential, edge_cases=edge_count,
                   total=summary['cases'] + probes + differential + edge_count)
    store('summary.json', summary)
    print(json.dumps(summary, indent=2))
    assert summary['discrepancies'] == 0, 'Inspect the issues column of results/cases.csv'
