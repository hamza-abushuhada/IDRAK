"""Independent recomputation of IDRAK synthetic dataset financials.

Reads the QA CSVs with stdlib csv + Decimal only. No IDRAK code involved.
Usage: python -I compute_expected.py <dataset_dir> <out_json>
"""
import csv
import json
import sys
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

D0 = Decimal("0")


def dec(s):
    s = (s or "").strip()
    if not s:
        return D0
    if s.endswith("%"):
        return Decimal(s[:-1].strip())
    return Decimal(s)


def is_pct(s):
    return (s or "").strip().endswith("%")


def q3(x):
    return x.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


SALES_FILES = [
    "03_sales_part_01.csv", "04_sales_part_02.csv", "05_sales_part_03.csv",
    "06_sales_part_04.csv", "07_sales_part_05.csv", "08_sales_part_06.csv",
    "09_sales_part_07.csv", "10_sales_part_08.csv",
]


def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            yield row


def main(base, out_path):
    agg = {
        "files": {},
        "sales": {},
        "returns": {},
        "purchases": {},
        "by_branch": {},
        "by_cashier": {},
        "by_product": {},
        "by_category": {},
        "by_month": {},
        "by_payment": {},
        "by_customer": {},
    }

    # ---------- sales ----------
    invoices = set()
    lines = 0
    gross = D0           # qty * unit_price
    disc_total = D0      # resolved discount amount
    tax_total = D0
    cost_total = D0      # historical cost on the sale line
    total_col = D0       # the file's own `total` column
    pct_disc_lines = 0
    abs_disc_lines = 0
    branch = defaultdict(lambda: {"gross": D0, "disc": D0, "tax": D0, "cost": D0,
                                  "lines": 0, "invoices": set()})
    cashier = defaultdict(lambda: {"gross": D0, "disc": D0, "lines": 0,
                                   "invoices": set(), "disc_lines": 0})
    product = defaultdict(lambda: {"qty": D0, "gross": D0, "disc": D0, "cost": D0,
                                   "lines": 0, "name": ""})
    category = defaultdict(lambda: {"gross": D0, "qty": D0, "cost": D0})
    month = defaultdict(lambda: {"gross": D0, "disc": D0, "tax": D0, "cost": D0,
                                 "invoices": set(), "lines": 0})
    payment = defaultdict(lambda: {"gross": D0, "invoices": set()})
    customer = defaultdict(lambda: {"gross": D0, "invoices": set(),
                                    "first": None, "last": None})
    cost_by_sku_date = defaultdict(set)
    per_file = {}

    for fname in SALES_FILES:
        f_inv, f_lines, f_gross = set(), 0, D0
        for r in read_rows(f"{base}/{fname}"):
            inv = r["invoice_number"]
            qty = dec(r["quantity"])
            up = dec(r["unit_price"])
            cost = dec(r["cost"])
            tax = dec(r["tax"])
            line_gross = qty * up
            raw_disc = (r.get("discount") or "").strip()
            if raw_disc:
                if is_pct(raw_disc):
                    d = line_gross * dec(raw_disc) / Decimal(100)
                    pct_disc_lines += 1
                else:
                    d = dec(raw_disc)
                    abs_disc_lines += 1
            else:
                d = D0

            invoices.add(inv)
            f_inv.add(inv)
            lines += 1
            f_lines += 1
            gross += line_gross
            f_gross += line_gross
            disc_total += d
            tax_total += tax
            cost_total += qty * cost
            total_col += dec(r["total"])

            b = r["branch"]
            branch[b]["gross"] += line_gross
            branch[b]["disc"] += d
            branch[b]["tax"] += tax
            branch[b]["cost"] += qty * cost
            branch[b]["lines"] += 1
            branch[b]["invoices"].add(inv)

            c = r["cashier"]
            cashier[c]["gross"] += line_gross
            cashier[c]["disc"] += d
            cashier[c]["lines"] += 1
            cashier[c]["invoices"].add(inv)
            if d > 0:
                cashier[c]["disc_lines"] += 1

            sku = r["sku"]
            product[sku]["qty"] += qty
            product[sku]["gross"] += line_gross
            product[sku]["disc"] += d
            product[sku]["cost"] += qty * cost
            product[sku]["lines"] += 1
            product[sku]["name"] = r["product"]
            cost_by_sku_date[sku].add(str(cost))

            cat = r["category"]
            category[cat]["gross"] += line_gross
            category[cat]["qty"] += qty
            category[cat]["cost"] += qty * cost

            m = r["date"][:7]
            month[m]["gross"] += line_gross
            month[m]["disc"] += d
            month[m]["tax"] += tax
            month[m]["cost"] += qty * cost
            month[m]["lines"] += 1
            month[m]["invoices"].add(inv)

            p = r["payment_method"]
            payment[p]["gross"] += line_gross
            payment[p]["invoices"].add(inv)

            cn = (r.get("customer_name") or "").strip()
            if cn:
                customer[cn]["gross"] += line_gross
                customer[cn]["invoices"].add(inv)
                dt = r["date"]
                if customer[cn]["first"] is None or dt < customer[cn]["first"]:
                    customer[cn]["first"] = dt
                if customer[cn]["last"] is None or dt > customer[cn]["last"]:
                    customer[cn]["last"] = dt
        per_file[fname] = {"lines": f_lines, "invoices": len(f_inv),
                           "gross": str(q3(f_gross))}

    agg["files"]["sales"] = per_file
    agg["sales"] = {
        "invoices": len(invoices),
        "lines": lines,
        "gross_before_discount_ex_tax": str(q3(gross)),
        "discounts": str(q3(disc_total)),
        "net_after_discount_ex_tax": str(q3(gross - disc_total)),
        "tax": str(q3(tax_total)),
        "historical_cost_of_sold": str(q3(cost_total)),
        "margin_before_returns_ex_tax": str(q3(gross - disc_total - cost_total)),
        "total_column_sum": str(q3(total_col)),
        "pct_discount_lines": pct_disc_lines,
        "abs_discount_lines": abs_disc_lines,
        "gross_incl_tax": str(q3(gross - disc_total + tax_total)),
    }

    # ---------- returns ----------
    r_inv, r_lines, r_val, r_cost, r_tax = set(), 0, D0, D0, D0
    r_by_branch = defaultdict(lambda: D0)
    r_by_month = defaultdict(lambda: D0)
    for r in read_rows(f"{base}/11_returns.csv"):
        qty = dec(r["quantity"])          # negative
        up = dec(r["unit_price"])
        r_inv.add(r["invoice_number"])
        r_lines += 1
        r_val += -(qty * up)              # positive magnitude
        r_cost += -(qty * dec(r["cost"]))
        r_tax += dec(r["tax"])
        r_by_branch[r["branch"]] += -(qty * up)
        r_by_month[r["date"][:7]] += -(qty * up)
    agg["returns"] = {
        "documents": len(r_inv),
        "lines": r_lines,
        "value_ex_tax": str(q3(r_val)),
        "cost_of_returned": str(q3(r_cost)),
        "tax": str(q3(r_tax)),
        "by_branch": {k: str(q3(v)) for k, v in sorted(r_by_branch.items())},
        "by_month": {k: str(q3(v)) for k, v in sorted(r_by_month.items())},
    }
    agg["sales"]["net_after_discount_and_returns_ex_tax"] = str(
        q3(gross - disc_total - r_val))

    # ---------- purchases ----------
    p_inv, p_lines, p_val = set(), 0, D0
    p_by_supplier = defaultdict(lambda: {"value": D0, "invoices": set(), "lines": 0})
    p_by_branch = defaultdict(lambda: D0)
    for r in read_rows(f"{base}/12_purchases.csv"):
        p_inv.add(r["invoice_number"])
        p_lines += 1
        v = dec(r["quantity"]) * dec(r["unit_price"])
        p_val += v
        s = r["supplier"]
        p_by_supplier[s]["value"] += v
        p_by_supplier[s]["invoices"].add(r["invoice_number"])
        p_by_supplier[s]["lines"] += 1
        p_by_branch[r["branch"]] += v
    agg["purchases"] = {
        "invoices": len(p_inv),
        "lines": p_lines,
        "value": str(q3(p_val)),
        "suppliers": len(p_by_supplier),
        "by_supplier": {k: {"value": str(q3(v["value"])),
                            "invoices": len(v["invoices"]),
                            "lines": v["lines"]}
                        for k, v in sorted(p_by_supplier.items())},
        "by_branch": {k: str(q3(v)) for k, v in sorted(p_by_branch.items())},
    }

    # ---------- breakdowns ----------
    agg["by_branch"] = {
        k: {"gross": str(q3(v["gross"])), "discounts": str(q3(v["disc"])),
            "net": str(q3(v["gross"] - v["disc"])), "tax": str(q3(v["tax"])),
            "cost": str(q3(v["cost"])),
            "margin": str(q3(v["gross"] - v["disc"] - v["cost"])),
            "lines": v["lines"], "invoices": len(v["invoices"])}
        for k, v in sorted(branch.items())
    }
    agg["by_cashier"] = {
        k: {"gross": str(q3(v["gross"])), "discounts": str(q3(v["disc"])),
            "discount_rate_pct": str((v["disc"] / v["gross"] * 100).quantize(
                Decimal("0.001"), rounding=ROUND_HALF_UP)) if v["gross"] else "0",
            "lines": v["lines"], "discount_lines": v["disc_lines"],
            "invoices": len(v["invoices"])}
        for k, v in sorted(cashier.items())
    }
    agg["by_category"] = {
        k: {"gross": str(q3(v["gross"])), "qty": str(v["qty"]),
            "cost": str(q3(v["cost"])), "margin": str(q3(v["gross"] - v["cost"]))}
        for k, v in sorted(category.items())
    }
    agg["by_month"] = {
        k: {"gross": str(q3(v["gross"])), "discounts": str(q3(v["disc"])),
            "net": str(q3(v["gross"] - v["disc"])), "tax": str(q3(v["tax"])),
            "cost": str(q3(v["cost"])),
            "margin": str(q3(v["gross"] - v["disc"] - v["cost"])),
            "invoices": len(v["invoices"]), "lines": v["lines"],
            "returns": str(q3(r_by_month.get(k, D0)))}
        for k, v in sorted(month.items())
    }
    agg["by_payment"] = {
        k: {"gross": str(q3(v["gross"])), "invoices": len(v["invoices"])}
        for k, v in sorted(payment.items())
    }

    # products: loss-makers, top sellers, multi-cost SKUs
    prod_out = {}
    for sku, v in product.items():
        net = v["gross"] - v["disc"]
        prod_out[sku] = {
            "name": v["name"], "qty": str(v["qty"]),
            "gross": str(q3(v["gross"])), "net": str(q3(net)),
            "cost": str(q3(v["cost"])), "margin": str(q3(net - v["cost"])),
            "lines": v["lines"], "distinct_costs": len(cost_by_sku_date[sku]),
        }
    agg["by_product"] = prod_out
    agg["loss_making_skus"] = sorted(
        [(k, v["margin"]) for k, v in prod_out.items() if Decimal(v["margin"]) < 0],
        key=lambda t: Decimal(t[1]))
    agg["multi_cost_skus"] = sorted(
        [k for k, v in prod_out.items() if v["distinct_costs"] > 1])
    agg["top_products_by_net"] = sorted(
        prod_out.items(), key=lambda t: Decimal(t[1]["net"]), reverse=True)[:15]

    # customers: loyal / dormant
    cust_out = {k: {"gross": str(q3(v["gross"])), "invoices": len(v["invoices"]),
                    "first": v["first"], "last": v["last"]}
                for k, v in customer.items()}
    agg["by_customer_count"] = len(cust_out)
    agg["top_customers"] = sorted(
        cust_out.items(), key=lambda t: Decimal(t[1]["gross"]), reverse=True)[:15]
    agg["most_frequent_customers"] = sorted(
        cust_out.items(), key=lambda t: t[1]["invoices"], reverse=True)[:15]
    agg["dormant_customers_sample"] = sorted(
        [(k, v) for k, v in cust_out.items() if v["last"] < "2026-06-01"],
        key=lambda t: t[1]["last"])[:20]

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(agg, fh, ensure_ascii=False, indent=1, default=str)
    print(json.dumps({"sales": agg["sales"], "returns": {
        k: v for k, v in agg["returns"].items() if k not in ("by_branch", "by_month")},
        "purchases": {k: v for k, v in agg["purchases"].items()
                      if k not in ("by_supplier", "by_branch")}},
        ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
