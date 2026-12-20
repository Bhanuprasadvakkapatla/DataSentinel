"""UCI Online Retail. Requires openpyxl. Run in an empty scratch directory."""
from collections import defaultdict, Counter
from decimal import Decimal, ROUND_HALF_UP
import json, csv, hashlib, io, zipfile, urllib.request, pathlib
from openpyxl import load_workbook
z=pathlib.Path('retail.zip')
if not z.exists():
    urllib.request.urlretrieve('https://archive.ics.uci.edu/static/public/352/online+retail.zip', z)
assert hashlib.sha256(z.read_bytes()).hexdigest()=='f5385cbb54bbebf7196389109c6b0621faab0c304e3702548165e71c84aede8b'
wb=load_workbook(io.BytesIO(zipfile.ZipFile(z).read('Online Retail.xlsx')),read_only=True,data_only=True)
raw=defaultdict(Decimal)
stats=Counter()
for inv,sku,desc,n,t,p,cid,country in wb.active.iter_rows(min_row=2,values_only=True):
    stats['lines']+=1
    stats['negative_qty_lines']+=n<0
    stats['missing_customer_lines']+=cid is None
    raw[str(inv),str(cid or ''),country,t.date().isoformat()]+=n*Decimal(str(p))
assert stats['lines']==541909
records=[(inv,cid,region,date,int((amt*100).quantize(Decimal(1),rounding=ROUND_HALF_UP))) for (inv,cid,region,date),amt in raw.items()]
stats['invoice_groups']=len(records)
stats['unique_invoices']=len(set(x[0] for x in records))
stats['negative_invoice_groups']=sum(x[-1]<0 for x in records)
stats['cancelled_invoice_groups']=sum(x[0].startswith('C') for x in records)
def write(path,fields,rows):
    with open(path,'w',newline='',encoding='utf8') as f:
        w=csv.writer(f,lineterminator='\n');w.writerow(fields);w.writerows(rows)
write('invoices.csv',['order_id','customer_id','region','date','pence'],records)
sales=[x for x in records if x[-1]>=0 and not x[0].startswith('C')]
pairs=sorted(set((x[1],x[2]) for x in sales if x[1]))
known=Counter(cid for cid,_ in pairs)
stats['sales']=len(sales)
stats['missing_customer_sales']=sum(not x[1] for x in sales)
stats['multiple_region_customer_ids']=sum(n>1 for n in known.values())
stats['multiple_region_sales']=sum(known[x[1]]>1 for x in sales)
stats['sales_unique_orders']=len(set(x[0] for x in sales))
stats['sales_unknown_or_ambiguous']=sum(known[x[1]]!=1 for x in sales)
stats['sales_total_pence']=sum(x[-1] for x in sales)
write('orders.csv',['order_id','customer_id','amount_cents'],[(x[0],x[1],x[-1]) for x in sales])
write('customers.csv',['customer_id','region'],pairs)
write('clean_orders.csv',['order_id','customer_id','amount_cents'],[(x[0],x[1],x[-1]) for x in sales if known[x[1]]==1])
write('clean_customers.csv',['customer_id','region'],[(k,v) for k,v in pairs if known[k]==1])
print(json.dumps(stats,indent=2))
pathlib.Path('profile.json').write_text(json.dumps(stats,indent=2))
