"""Reproducible local benchmark of engine.investigate, including CSV parse and preview."""
from time import perf_counter
from statistics import median
import json
from engine import investigate


def benchmark():
    dims = 'customer_id,region\n' + ''.join(f'C{i},West\n' for i in range(1000))
    clean = ''.join(f'{i},C{i%1000},10000\n' for i in range(1,20000))
    timings = []
    counts = dict(tp=0,fp=0,tn=0,fn=0)
    previews = 0
    for i in range(250):
        incident = i % 5 == 0
        mode = (i // 5) % 5 if incident else -1
        header = 'total_cents' if mode == 0 else 'amount_cents'
        key = {1:'C0 ', 2:'UNKNOWN'}.get(mode,'C0')
        amount = 300000000 if mode == 3 else 10000
        orders = f'order_id,customer_id,{header}\n{20000+i},{key},{amount}\n'+clean
        customers = dims + ('C1,West\n' if mode == 4 else '')
        start = perf_counter()
        result = investigate(orders,customers)
        timings.append(perf_counter()-start)
        failed = any(not c['passed'] for c in result['before']['checks'])
        counts[('t' if failed == incident else 'f')+('p' if failed else 'n')] += 1
        previews += int(result['preview'] is not None)
    return dict(batches=250, orders_per_batch=20000, seeded_incidents=50,
                preview_count=previews, **counts, seconds=round(sum(timings),3),
                median_ms=round(1000*median(timings),2),p95_ms=round(1000*sorted(timings)[237],2))


if __name__ == '__main__':
    print(json.dumps(benchmark(),indent=2))
