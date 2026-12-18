import csv, sys, os, json
from decimal import Decimal, ROUND_HALF_UP
sys.stdout.reconfigure(encoding='utf-8')
D=Decimal; Z=D("0")
Q=lambda x: x.quantize(D("0.001"), rounding=ROUND_HALF_UP)
base=sys.argv[1]
def rows(fn):
    with open(os.path.join(base,fn), encoding="utf-8-sig") as f:
        yield from csv.DictReader(f)

# master costs from 02_products_stock.csv, keyed by product name (importer matches on name/barcode)
master={}; mprice={}
for r in rows("02_products_stock.csv"):
    nm=r["product"].strip()
    if nm not in master:
        master[nm]=D(r["cost"].strip()); mprice[nm]=D(r["unit_price"].strip())
print("master products:", len(master))

sales=[f for f in sorted(os.listdir(base)) if f.startswith(("03_","04_","05_","06_","07_","08_","09_","10_")) and f.endswith(".csv")]
print("sales files:", sales)

gross=Z; disc=Z; cogs_hist=Z; cogs_master=Z; tax=Z; lines=0; missing=set()
per_sku_delta={}
for fn in sales:
    for r in rows(fn):
        q=D(r["quantity"].strip()); 
        if q<=0: continue
        price=D(r["unit_price"].strip()); nm=r["product"].strip()
        lt=Q(q*price)
        gross+=lt; lines+=1
        d=r["discount"].strip()
        if d.endswith("%"):
            disc+=Q(lt*D(d[:-1])/D(100))
        elif d:
            disc+=D(d)
        ch=q*D(r["cost"].strip()); cogs_hist+=ch
        if nm in master:
            cm=q*master[nm]; cogs_master+=cm
            if cm!=ch:
                k=r["sku"].strip()
                per_sku_delta[k]=per_sku_delta.get(k,Z)+(cm-ch)
        else:
            missing.add(nm); cogs_master+=ch
        t=r["tax"].strip()
        if t: tax+=D(t)

# returns
rgross=Z; rcogs_hist=Z; rcogs_master=Z; rlines=0
for r in rows("11_returns.csv"):
    q=D(r["quantity"].strip())
    if q>=0: continue
    rq=-q; price=abs(D(r["unit_price"].strip())); nm=r["product"].strip()
    lt=Q(rq*price); rgross+=lt; rlines+=1
    rcogs_hist+=rq*abs(D(r["cost"].strip()))
    rcogs_master+= rq*master[nm] if nm in master else rq*abs(D(r["cost"].strip()))

print(f"\nsale lines={lines}  return lines={rlines}  products not in master={len(missing)}")
print(f"gross (sum qty*price)      = {gross}")
print(f"discounts                  = {disc}")
print(f"net sales (gross-disc)     = {gross-disc}")
print(f"tax in file                = {tax}")
print(f"COGS historical (line cost)= {cogs_hist}")
print(f"COGS at master/catalog cost= {cogs_master}")
print(f"  delta master-historical  = {cogs_master-cogs_hist}")
print(f"returns value              = {rgross}")
print(f"returns COGS historical    = {rcogs_hist}")
print(f"returns COGS at master     = {rcogs_master}")

print("\n--- CORRECT (independent) ---")
gp_corr_before = (gross-disc)-cogs_hist
gp_corr_net    = gp_corr_before - (rgross - rcogs_hist)
print(f"GP before returns = {gp_corr_before}")
print(f"GP net of returns = {gp_corr_net}")

print("\n--- IDRAK MODEL: line_total = qty*price (NO discount), unit_cost = master ---")
gp_idrak_before = gross - cogs_master
gp_idrak_net    = gp_idrak_before - (rgross - rcogs_master)
print(f"GP before returns = {gp_idrak_before}   (UI showed 118,200)")
print(f"GP net of returns = {gp_idrak_net}   (UI showed 116,910)")
print(f"\ndiff before = {gp_idrak_before-gp_corr_before}")
print(f"diff net    = {gp_idrak_net-gp_corr_net}")
print(f"  of which  +discount ignored = {disc}")
print(f"            -cost overstated  = {-(cogs_master-cogs_hist)}")
print(f"            +returns cost diff= {rcogs_master-rcogs_hist}")

print(f"\nSKUs with cost delta: {len(per_sku_delta)}")
for k,v in sorted(per_sku_delta.items(), key=lambda x:-abs(x[1]))[:25]:
    print(f"  {k}  {v:+}")
