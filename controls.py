"""Evidence independent of the enrichment join. Never overwrite observed records."""
import csv
import io
from collections import Counter
import engine

CURRENCIES = ('USD', 'GBP', 'EUR')


def reconcile(orders, customers, ref_orders, ref_customers, currency, ref_currency, repair):
    result = dict(provided=ref_orders is not None, verified=False, checks=[], issues=[])
    if ref_orders is None and ref_customers is None:
        return result, []
    if not isinstance(ref_orders,str) or not isinstance(ref_customers,str):
        raise ValueError("Supply both reference CSV files.")
    expected = {}
    reference_total = 0
    for oid,cid,amount in engine._stream(ref_orders,engine.ORDERS)[0]:
        if oid in expected or not engine.valid_field(oid) or not engine.valid_field(cid):
            raise ValueError("Reference orders require unique, canonical order IDs and valid customer keys.")
        expected[oid] = (cid,amount)
        reference_total += amount
    master = {}
    for cid,region in engine._stream(ref_customers,engine.CUSTOMERS)[0]:
        if cid in master or not engine.valid_field(cid) or not engine.valid_field(region):
            raise ValueError("Reference customers require unique, canonical keys and valid regions.")
        master[cid] = region
    if any(cid not in master for cid,_ in expected.values()):
        raise ValueError("Reference orders contain an unknown customer.")
    count = len(expected)
    total = rows = 0
    reasons = []
    failed = Counter()
    for oid,cid,amount in engine._stream(orders,engine.ORDERS)[0]:
        rows += 1
        total += amount
        truth = expected.pop(oid,None)
        if repair:
            cid = cid.strip(' ')
        if truth is None:
            reasons.append((oid,cid,'Unexpected or repeated order'))
            failed['Unexpected IDs'] += 1
        else:
            if truth[0] != cid:
                reasons.append((oid,cid,'Customer assignment differs'))
                failed['Changed assignments'] += 1
            if truth[1] != amount:
                reasons.append((oid,cid,'Amount differs from reference'))
                failed['Changed amounts'] += 1
    for oid,(cid,_) in expected.items():
        reasons.append((oid,cid,'Order missing from input'))
    seen = set()
    for cid,region in engine._stream(customers,engine.CUSTOMERS)[0]:
        if (cid,region) in seen and repair:
            continue
        seen.add((cid,region))
        if master.pop(cid,None) != region:
            reasons.append(('',cid,'Customer mapping differs'))
            failed['Mapping differences'] += 1
    for cid in master:
        reasons.append(('',cid,'Missing customer mapping'))
        failed['Mapping differences'] += 1

    def check(name,actual,target):
        passed = actual==target
        result['checks'].append(dict(name=name,passed=passed,expected=str(target),actual=str(actual)))
        if not passed:
            result['issues'].append(f'{name}: expected {target}, observed {actual}.')
    check('Currency',currency,ref_currency)
    if currency!=ref_currency:
        reasons.append(('','','Currency mismatch'))
    check('Order count',rows,count)
    check('Total in minor units',total,reference_total)
    check('Missing IDs',len(expected),0)
    for name in ('Unexpected IDs','Changed assignments','Changed amounts','Mapping differences'):
        check(name,failed[name],0)
    result['verified']=not result['issues']
    return result,reasons


def exceptions(orders,customers,reasons):
    """Diagnostic entries, including records absent from the observed batch."""
    invalid=set()
    dims=Counter()
    for cid,region in engine._stream(customers,engine.CUSTOMERS)[0]:
        dims[cid]+=1
        if not engine.valid_field(cid) or not engine.valid_field(region):
            invalid.add(cid)
            reasons.append(('',cid,'Invalid customer field'))
    for cid,n in dims.items():
        if n>1:
            reasons.append(('',cid,'Repeated customer key'))
    seen=set()
    for oid,cid,amount in engine._stream(orders,engine.ORDERS)[0]:
        errors=[]
        if oid in seen: errors.append('Repeated order')
        if not engine.valid_field(oid) or not engine.valid_field(cid): errors.append('Invalid identifier')
        if dims[cid]!=1 or cid in invalid: errors.append('No unique valid customer')
        if amount>engine.MAX_CENTS: errors.append('Amount above ceiling')
        seen.add(oid)
        if errors:
            reasons.append((oid,cid,', '.join(errors)))
    if not reasons:
        reasons.append(('','','Inspect batch contract and schema'))
    return len(reasons),engine._csv(('order_id','customer_id','issue'),reasons)
