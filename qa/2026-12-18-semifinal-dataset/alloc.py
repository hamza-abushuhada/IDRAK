import csv, sys, os
from collections import defaultdict
from decimal import Decimal as D, ROUND_HALF_UP
sys.stdout.reconfigure(encoding='utf-8')
Q=lambda x: x.quantize(D("0.001"), rounding=ROUND_HALF_UP)
base=sys.argv[1]
inv=defaultdict(list)
for fn in sorted(os.listdir(base)):
    if fn.startswith(("03_","04_","05_","06_","07_","08_","09_","10_")) and fn.endswith(".csv"):
        with open(os.path.join(base,fn), encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                q=D(r["quantity"].strip())
                if q<=0: continue
                lt=Q(q*D(r["unit_price"].strip()))
                d=r["discount"].strip()
                dd=Q(lt*D(d[:-1])/D(100)) if d.endswith("%") else (D(d) if d else D(0))
                inv[r["invoice_number"].strip()].append((r["sku"].strip(), lt, dd, d))

mixed=0; discounted=0
per_sku_true=defaultdict(D); per_sku_alloc=defaultdict(D)
for num, lines in inv.items():
    tot_lt=sum(l[1] for l in lines); tot_d=sum(l[2] for l in lines)
    if tot_d: discounted+=1
    rates={l[3] for l in lines if l[2]}
    if len(rates)>1: mixed+=1
    for sku, lt, dd, _ in lines:
        per_sku_true[sku]  += lt-dd
        per_sku_alloc[sku] += lt*(tot_lt-tot_d)/tot_lt if tot_lt else D(0)

print(f"invoices with a discount: {discounted}")
print(f"  of those, invoices where the discount rate VARIES across lines: {mixed}")
diffs={k: per_sku_alloc[k]-per_sku_true[k] for k in per_sku_true}
nz={k:v for k,v in diffs.items() if abs(v)>D("0.0005")}
print(f"\nSKUs whose net revenue differs between per-line and pro-rata: {len(nz)} of {len(diffs)}")
if nz:
    for k,v in sorted(nz.items(), key=lambda x:-abs(x[1]))[:10]: print(f"   {k} {v:+.3f}")
print(f"total abs difference = {sum(abs(v) for v in diffs.values()):.3f}")
print(f"total net (per-line) = {sum(per_sku_true.values()):.3f}")
print(f"total net (pro-rata) = {sum(per_sku_alloc.values()):.3f}")
