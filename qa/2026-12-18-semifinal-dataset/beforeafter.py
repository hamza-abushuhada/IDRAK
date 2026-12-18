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
print(f"{'':44s}{'before fix':>14s}{'after A1':>14s}{'truth':>14s}")
rowf=lambda lbl,b,a,t: print(f"{lbl:44s}{b:>14,.3f}{a:>14,.3f}{t:>14,.3f}")
rowf("Net sales (unchanged, already from s.total)", net-rg, net-rg, net-rg)
rowf("Discounts (unchanged)", disc, disc, disc)
rowf("Gross profit, before returns", g-cm, net-cm, net-ch)
rowf("Gross profit, net of returns", (g-cm)-(rg-rcm), (net-cm)-(rg-rcm), (net-ch)-(rg-rch))
rowf("Product/category revenue (line-scoped)", g-rg, net-rg, net-rg)
print()
print(f"A1 moves gross profit by          {(net-cm)-(g-cm):+,.3f} JOD  (= -discounts)")
print(f"Remaining gap after A1 (= A2 only) {(net-cm)-(net-ch):+,.3f} JOD")
print(f"Gap before the fix                 {(g-cm)-(net-ch):+,.3f} JOD")
print(f"Margin: before {100*((g-cm)-(rg-rcm))/(net-rg):.2f}%  after {100*((net-cm)-(rg-rcm))/(net-rg):.2f}%  truth {100*((net-ch)-(rg-rch))/(net-rg):.2f}%")
