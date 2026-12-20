"""Optional read-only local Ollama analyst. Sends aggregate evidence only."""
import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import sqlite3
from contextlib import closing


def evidence(run):
    fields = ('source_cents','joined_cents','source_rows','joined_rows')
    report = run['before']
    return {**{key:report[key] for key in fields},
            'failed_checks':[c['name'] for c in report['checks'] if not c['passed']],
            'status':run['status'], 'verified_preview_available':bool(run['preview'])}


def summarize(run, model):
    instruction = ('Explain this order-to-customer join in 100 words or less. '
                   'Quote revenue impact in dollars, distinguish observed evidence from hypotheses, '
                   'and recommend one manual verification. Do not provide code or imply approval. ')
    payload = dict(model=model,stream=False,prompt=instruction+json.dumps(evidence(run)),
                   options=dict(temperature=0,num_predict=350))
    with closing(HTTPConnection('127.0.0.1',11434,timeout=90)) as conn:
        conn.request('POST','/api/generate',json.dumps(payload),{'Content-Type':'application/json'})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f'Ollama returned {response.status}. Check the installed model name.')
        return json.loads(response.read())['response']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id',type=int)
    parser.add_argument('--model',required=True)
    parser.add_argument('--db',type=Path,default=Path(__file__).with_name('sentinel.sqlite3'))
    config = parser.parse_args()
    try:
        with closing(sqlite3.connect(config.db.resolve().as_uri()+'?mode=ro', uri=True)) as db:
            row = db.execute('SELECT body FROM runs WHERE id=?',(config.run_id,)).fetchone()
        if row is None:
            raise SystemExit('Unknown run')
        print('AI draft · verify against the original report')
        print(summarize(json.loads(row[0]),config.model))
    except (OSError,sqlite3.Error,ValueError,KeyError) as exc:
        raise SystemExit(f'No summary generated: {exc}')
