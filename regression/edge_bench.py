"""Run from project root. Synthetic test data only; no live dataset claims."""
from collections import Counter
from io import StringIO
import csv
import json
from pathlib import Path
from random import Random
import sys
from time import perf_counter

here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parent))
import engine

def write(header,rows):
    fp=StringIO(newline='')
    w=csv.writer(fp,lineterminator='\n')
    w.writerow(header)
    w.writerows(rows)
    return fp.getvalue()

def inspect(facts,dims):
    orders=write(('order_id','customer_id','amount_cents'),facts)
    customers=write(('customer_id','region'),dims)
    try:
        r=engine.investigate(orders,customers)
    except ValueError as e:
        return 'rejected',None,str(e)
    b=r['before']
    if all(c['passed'] for c in b['checks']):
        return 'passed',b,r['cause']
    return 'preview' if r['preview'] else 'blocked',b,r['cause']

def differential():
    # Independent dictionary-based oracle using the documented v1.0 ASCII contract.
    rng=Random(712)
    counts=Counter()
    errors=[]
    for i in range(1000):
        dims=[(str(j),'X') for j in range(1,rng.randint(2,13))]
        facts=[(str(j),rng.choice(dims)[0],rng.randint(0,200000000)) for j in range(rng.randint(1,20))]
        for _ in range(rng.randint(0,5)):
            k=rng.randrange(7)
            idx=rng.randrange(len(facts))
            oid,c,amt=facts[idx]
            if k==0: facts[idx]=(oid,c+' ',amt)
            if k==1: dims.append(rng.choice(dims))
            if k==2: dims.append((rng.choice(dims)[0],'Y'))
            if k==3: facts[idx]=(oid,'unknown',amt)
            if k==4: facts.append(facts[idx])
            if k==5: facts[idx]=(oid,c,200000001)
            if k==6: facts[idx]=('',c,amt)
        def valid(fs,ds):
            ids=[r[0] for r in fs]
            dkeys=[r[0] for r in ds]
            return all(ids) and len(ids)==len(set(ids)) and len(dkeys)==len(set(dkeys)) and all(c in dkeys and a<=200000000 for _,c,a in fs)
        oracle='passed' if valid(facts,dims) else 'preview' if valid([(o,c.strip(),a) for o,c,a in facts],set(dims)) else 'blocked'
        outcome,b,_=inspect(facts,dims)
        counts[outcome]+=1
        amounts=[a for _,c,a in facts for d,_ in dims if c==d]
        if outcome!=oracle or b['joined_cents']!=sum(amounts) or b['joined_rows']!=len(amounts):
            errors.append(i)
    return {'cases':1000,'status':dict(counts),'mismatch_seeds':errors}

def edge():
    d=[('A','East')]
    f=[('1','A',100)]
    cases=[
        ('trailing_order_id',f+[('1 ','A',100)],d),
        ('padded_region',f+[('2','B',100)],d+[('B','East ')]),
        ('unicode_equivalent_order_id',[('é','A',100),('e\u0301','A',100)],d),
        ('unicode_equivalent_customer_id',[('1','é',100)],[('e\u0301','East')]),
        ('nonbreaking_space_customer_id',[('1','A\u00a0',100)],d),
        ('conflicting_unused_dimension',f,d+[('C','East'),('C','West')]),
        ('balanced_cancellation',f+[('2','Unknown',100)],d+d),
        ('duplicate_order',f+f,d),
        ('tab_in_region',f,[('A','New\tYork')]),
        ('negative_return',[('1','A',-90)],d),
        ('zero_total',[('1','A',0)],d),
        ('null_sentinel',[('NULL','NULL',100)],[('NULL','NULL')]),
        ('fanout_400m',[(str(i),'A',100) for i in range(20000)],d*20000),
        ('fanout_cents_unsafe',[(str(i),'A',200000000) for i in range(20000)],d*20000),
    ]
    result={}
    for name,fs,ds in cases:
        t=perf_counter()
        mode,b,cause=inspect(fs,ds)
        result[name]=dict(outcome=mode,rows=b['joined_rows'] if b else None,samples=len(b['samples']) if b else 0,reason=cause,ms=round((perf_counter()-t)*1000,2))
    return result

if __name__=='__main__':
    print(json.dumps({'synthetic_differential':differential(),'synthetic_edge_probes':edge()},indent=2))
