"""Recompute the dry run's repair set and totals from the source CSVs.

Usage: python -I dryrun_check.py <dataset folder>
Independent of IDRAK and of the database: it answers "what should the SQL find".
"""
import csv, io, sys, glob
from decimal import Decimal, ROUND_HALF_UP
sys.stdout.reconfigure(encoding="utf-8")
D = sys.argv[1]
rd = lambda p: list(csv.DictReader(io.open(p, encoding="utf-8-sig", newline="")))
q3 = lambda x: x.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)

cat = {}
for r in rd(f"{D}/02_products_stock.csv"):
    cat.setdefault(r["sku"], Decimal(r["cost"]))

def scan(paths, qty_abs):
    n = diff = dup = 0
    seen, delta = {}, Decimal(0)
    for f in paths:
        for r in rd(f):
            n += 1
            key = (f, r["invoice_number"])
            if r["sku"] in seen.setdefault(key, set()):
                dup += 1
            seen[key].add(r["sku"])
            fc, cc = Decimal(r["cost"]), cat[r["sku"]]
            qn = Decimal(r["quantity"])
            if qty_abs:
                qn = abs(qn)
            if fc != cc:
                diff += 1
                delta += q3(qn * cc) - q3(qn * fc)
    return n, diff, dup, delta

sales = sorted(glob.glob(f"{D}/0[3-9]_sales_part_*.csv") + glob.glob(f"{D}/10_sales_part_*.csv"))
sn, sd, sdup, s_delta = scan(sales, False)
rn, rd_, rdup, r_delta = scan([f"{D}/11_returns.csv"], True)

print(f"sale lines   {sn:>7,}   to repair {sd:>5,}   sku repeated in an invoice {sdup}")
print(f"return lines {rn:>7,}   to repair {rd_:>5,}   sku repeated in an invoice {rdup}")
print(f"rows_to_repair          {sd + rd_}")
print(f"cogs_reduction          {s_delta}   (returned lines {r_delta})")
now_before, now_net = Decimal("116489.046"), Decimal("115198.819")
print(f"projected_gp_before_ret {now_before + s_delta}")
print(f"projected_gp_net        {now_net + s_delta - r_delta}")
print(f"projected_net_sales     483400.550   (unchanged — unit_cost is not revenue)")
