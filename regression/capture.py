"""Regenerate projected public snapshots, writing fresh files to data/."""
import csv,io,json,urllib.request
from pathlib import Path
from decimal import Decimal,ROUND_HALF_UP
from datetime import datetime,timezone
data=Path('data')
def fetch(url,cache):
    if cache.exists():return cache.read_bytes()
    return urllib.request.urlopen(url,timeout=35).read()
pairs=['ADAUSD','ETHUSD','SOLUSD','XBTUSD','XRPUSD']
with (data/'trades.csv').open('w',newline='') as handle:
    w=csv.writer(handle)
    w.writerow(['trade_id','pair','usd_cents','time_utc'])
    for pair in pairs:
        result=json.loads(fetch('https://api.kraken.com/0/public/Trades?pair='+pair,data/(pair+'.json')))['result']
        for price,qty,stamp,side,kind,misc,key in next(v for k,v in result.items() if k!='last'):
            value=int((Decimal(price)*Decimal(qty)*100).quantize(Decimal(1),rounding=ROUND_HALF_UP))
            w.writerow([pair+'-'+str(key),pair,value,datetime.fromtimestamp(stamp,timezone.utc).isoformat()])
raw=fetch('https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_month.csv',data/'month.csv')
with (data/'seismic.csv').open('w',newline='') as handle:
    w=csv.writer(handle)
    w.writerow(['id','net','time'])
    for r in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        w.writerow([r['id'],r['net'],r['time']])
