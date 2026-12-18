import csv, sys, os
from collections import defaultdict
from decimal import Decimal as D
sys.stdout.reconfigure(encoding='utf-8')
base=sys.argv[1]
def rows(fn):
    with open(os.path.join(base,fn), encoding="utf-8-sig") as f:
        yield from csv.DictReader(f)

opening=defaultdict(D); cost_cat={}; last_purchase_cost={}
for r in rows("02_products_stock.csv"):
    nm=r["product"].strip(); b=r["branch"].strip()
    opening[(b,nm)] += D(r["stock"].strip())
    cost_cat.setdefault(nm, D(r["cost"].strip()))

recv=defaultdict(D)
for r in rows("12_purchases.csv"):
    nm=r["product"].strip(); b=r["branch"].strip()
    q=D(r["quantity"].strip()); recv[(b,nm)]+=q
    # importer: piece price = total/qty updates products.cost each time
    per=(D(r["total"].strip())/q).quantize(D("0.001"))
    last_purchase_cost[nm]=per

sold=defaultdict(D)
for fn in sorted(os.listdir(base)):
    if fn.startswith(("03_","04_","05_","06_","07_","08_","09_","10_")) and fn.endswith(".csv"):
        for r in rows(fn):
            q=D(r["quantity"].strip())
            if q>0: sold[(r["branch"].strip(), r["product"].strip())]+=q
for r in rows("11_returns.csv"):
    q=D(r["quantity"].strip())
    if q<0: sold[(r["branch"].strip(), r["product"].strip())]+=q   # SIGN=-1 -> subtracts

# IDRAK: expected = recv - sold ; actual = opening ; loss = (expected-actual)*p.cost ; only where diff>=2
for label, costmap in (("post-purchase cost (products.cost after file 12)", last_purchase_cost),
                       ("catalogue cost (file 02)", cost_cat)):
    per_branch=defaultdict(D); n=0
    for key, rq in recv.items():
        b,nm = key
        exp = rq - sold.get(key, D(0))
        act = opening.get(key, D(0))
        diff = exp - act
        if diff >= 2:
            per_branch[b] += diff * costmap.get(nm, cost_cat[nm]); n+=1
    tot=sum(per_branch.values())
    print(f"\n=== IDRAK formula, {label} ===  rows flagged: {n}")
    for b,v in sorted(per_branch.items(), key=lambda x:-x[1]):
        print(f"  {b:28s} loss={v:12,.0f}   /12 = {v/12:10,.0f} per month")
    print(f"  TOTAL loss = {tot:,.0f}   monthly = {tot/12:,.0f}   'per year' = {tot:,.0f}")

# correct: opening + recv - sold = expected closing ; actual unknown (never counted again)
tr=sum(recv.values()); ts=sum(sold.values()); to=sum(opening.values())
print(f"\ntotal opening units={to}  received={tr}  sold(net)={ts}")
print(f"expected closing units = opening+recv-sold = {to+tr-ts}")
print(f"IDRAK's 'expected'     = recv-sold         = {tr-ts}   (opening {to} silently dropped)")
