"""Isolated local load check. Allow several hundred MB of RAM and free disk."""
from pathlib import Path
from tempfile import TemporaryDirectory
from http.client import HTTPConnection
from threading import Thread
from time import perf_counter
import json
import os
import app

def run():
    for name in ('DS_SLACK_WEBHOOK','DS_TEAMS_WEBHOOK'):
        os.environ.pop(name,None)
    with TemporaryDirectory() as tmp, app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler) as server:
        server.db_path=Path(tmp)/'isolated.sqlite3'
        app.initialize(server.db_path,False)
        Thread(target=server.serve_forever,daemon=True).start()
        facts='order_id,customer_id,amount_cents\n'+''.join(f'T{i:06},A,100\n' for i in range(1000000))
        dims='customer_id,region\nA,North\n'
        payload=json.dumps(dict(scenario='custom',orders=facts,customers=dims,reference_orders=facts,
                            reference_customers=dims,batch_id='benchmark-01',dataset='synthetic'))
        with_client=lambda: HTTPConnection('127.0.0.1',server.server_port,timeout=240)
        start=perf_counter()
        c=with_client()
        c.request('POST','/api/runs',payload,{'Content-Type':'application/json'})
        run=json.loads(c.getresponse().read())['runs'][0]
        elapsed=perf_counter()-start
        assert run['status']=='passed' and run['control']['verified']
        assert run['before']['joined_cents']==100000000
        c.close()
        c=with_client()
        c.request('GET',f"/api/runs/{run['id']}/export")
        output=c.getresponse().read()
        assert output.count(b'\n')==1000001 and output.endswith(b'T999999,A,100,North\n')
        c.close()
        server.shutdown()
        print(json.dumps(dict(orders=1000000,reference_orders=1000000,source_bytes=len(facts),
              export_bytes=len(output),post_seconds=round(elapsed,3),status=run['status'],
              verified=run['control']['verified']),indent=2))

if __name__=='__main__':
    run()
