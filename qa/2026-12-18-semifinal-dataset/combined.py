import csv, sys, os
from decimal import Decimal as D, ROUND_HALF_UP
sys.stdout.reconfigure(encoding='utf-8')
Q=lambda x: x.quantize(D("0.001"), rounding=ROUND_HALF_UP)
base=sys.argv[1]
def rows(fn):
    with open(os.path.join(base,fn), encoding="utf-8-sig") as f:
        yield from csv.DictReader(f)
master={}
for r in rows("02_products_stock.csv"):
    master.setdefault(r["product"].strip(), D(r["cost"].strip()))
g=disc=ch=cm=D(0); rg=rch=rcm=D(0)
for fn in sorted(os.listdir(base)):
    if fn.startswith(("03_","04_","05_","06_","07_","08_","09_","10_")) and fn.endswith(".csv"):
        for r in rows(fn):
            q=D(r["quantity"].strip())
            if q<=0: continue
            lt=Q(q*D(r["unit_price"].strip())); g+=lt
            d=r["discount"].strip()
            if d.endswith("%"): disc+=Q(lt*D(d[:-1])/D(100))
            elif d: disc+=D(d)
            ch+=q*D(r["cost"].strip()); cm+=q*master[r["product"].strip()]
for r in rows("11_returns.csv"):
    q=D(r["quantity"].strip())
    if q>=0: continue
    rq=-q; rg+=Q(rq*abs(D(r["unit_price"].strip())))
    rch+=rq*abs(D(r["cost"].strip())); rcm+=rq*master[r["product"].strip()]
net=g-disc
states={
 "today (neither fix)": (g,    cm, rcm),
 "A1 only":             (net,  cm, rcm),
 "A1 + A2 (this branch)":(net, ch, rch),
}
truth_before=net-ch; truth_net=(net-ch)-(rg-rch)
print(f"{'state':26s}{'GP before returns':>20s}{'GP net':>14s}{'gap vs truth':>15s}{'margin':>9s}")
for k,(rev,c,rc) in states.items():
    b=rev-c; n=b-(rg-rc)
    print(f"{k:26s}{b:>20,.3f}{n:>14,.3f}{n-truth_net:>15,.3f}{100*n/(net-rg):>8.2f}%")
print(f"{'TRUTH':26s}{truth_before:>20,.3f}{truth_net:>14,.3f}{D(0):>15,.3f}{100*truth_net/(net-rg):>8.2f}%")
print(f"\nCOGS historical {ch:,.3f}   at catalogue {cm:,.3f}   difference {cm-ch:,.3f}")
print(f"Returns COGS historical {rch:,.3f}   at catalogue {rcm:,.3f}")
