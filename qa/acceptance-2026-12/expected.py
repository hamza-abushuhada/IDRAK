"""Work out what each QA business SHOULD show, without asking IDRAK.

Everything here is computed from the raw rows — sales, sale_items, products,
inventory_levels — with the formulas written out again from the approved
contract in api/app/services/salesnet.py. None of IDRAK's own analytics code,
endpoints or SQL is imported or called, so when a screen disagrees with these
numbers the disagreement means something.

The contract, restated:

    a sale with status 'returned' is a RETURN DOCUMENT, not a cancelled sale
    gross        = completed
    refunds      = returned
    net          = gross - refunds
    void         never counts
    net revenue of a sale, before tax = subtotal - discount
    COGS of a sale                    = sum(unit_cost * quantity) of its lines
    gross profit                      = net revenue - COGS
    margin %                          = profit / revenue * 100, and NOTHING
                                        when revenue <= 0 (never zero)

The legacy Lab whole-order-refund exception does not arise here: these tenants
have no POS connection, so every row's sign is simply +1 or -1.

Writes expected.json next to this file.
"""

import asyncio
import json
import os
import sys
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "api"))

import asyncpg  # noqa: E402
from dotenv import dotenv_values  # noqa: E402

_env = dotenv_values(Path(os.environ.get("IDRAK_ENV_FILE", r"C:\Users\ayman\Downloads\env")))
for k, v in _env.items():
    if v is not None:
        os.environ.setdefault(k, v)
from app.config import settings  # noqa: E402

PROVISIONED = json.loads((HERE / "provisioned.json").read_text(encoding="utf-8"))
AMMAN = "Asia/Amman"


def q2(x):
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def margin_pct(profit, revenue):
    """None when there is no positive revenue. Unavailable is never a zero."""
    if revenue is None or Decimal(str(revenue)) <= 0:
        return None
    return float((Decimal(str(profit)) / Decimal(str(revenue)) * 100).quantize(Decimal("0.1"),
                                                                              rounding=ROUND_HALF_UP))


# Written from the contract, not copied from the product's queries.
SIGN = "(case when s.status='completed' then 1 when s.status='returned' then -1 else 0 end)"
NET_SALE = "(s.subtotal - s.discount)"
COGS = "(select coalesce(sum(si.unit_cost*si.quantity),0) from sale_items si where si.sale_id=s.id)"


async def one(conn, org_id, name):
    out = {"name": name, "org_id": org_id}

    # ---- document counts ---------------------------------------------------
    rows = await conn.fetch("select status, count(*) n from sales where org_id=$1 group by 1", org_id)
    out["documents"] = {r["status"]: r["n"] for r in rows}

    # ---- headline money ----------------------------------------------------
    r = await conn.fetchrow(f"""
        select
          coalesce(sum(case when s.status='completed' then s.total end),0)              gross_total,
          coalesce(sum(case when s.status='returned'  then s.total end),0)              refund_total,
          coalesce(sum(case when s.status='completed' then {NET_SALE} end),0)           gross_net_of_tax,
          coalesce(sum(case when s.status='returned'  then {NET_SALE} end),0)            refund_net_of_tax,
          coalesce(sum(case when s.status='completed' then s.discount end),0)           discounts,
          coalesce(sum(case when s.status='completed' then s.tax end),0)                tax,
          coalesce(sum({SIGN} * {NET_SALE}),0)                                          net_revenue,
          coalesce(sum({SIGN} * {COGS}),0)                                              cogs
        from sales s where s.org_id=$1 and s.status in ('completed','returned')""", org_id)
    net_rev = r["net_revenue"]
    cogs = r["cogs"]
    profit = net_rev - cogs
    out["money"] = {
        "gross_sales_incl_tax": q2(r["gross_total"]),
        "refunds_incl_tax": q2(r["refund_total"]),
        "net_sales_incl_tax": q2(r["gross_total"] - r["refund_total"]),
        "gross_sales_before_tax": q2(r["gross_net_of_tax"]),
        "refunds_before_tax": q2(r["refund_net_of_tax"]),
        "net_revenue_before_tax": q2(net_rev),
        "discounts_on_completed": q2(r["discounts"]),
        "tax_on_completed": q2(r["tax"]),
        "cogs": q2(cogs),
        "gross_profit": q2(profit),
        "margin_pct": margin_pct(profit, net_rev),
        "refund_rate_pct_of_gross": margin_pct(r["refund_net_of_tax"], r["gross_net_of_tax"]),
        "discount_rate_pct_of_gross": margin_pct(r["discounts"], r["gross_net_of_tax"]),
    }

    # ---- per branch --------------------------------------------------------
    rows = await conn.fetch(f"""
        select b.name, b.id,
               coalesce(sum({SIGN} * {NET_SALE}),0) revenue,
               coalesce(sum({SIGN} * ({NET_SALE} - {COGS})),0) profit,
               count(*) filter (where s.status='completed') tx
        from sales s join branches b on b.id=s.branch_id
        where s.org_id=$1 and s.status in ('completed','returned')
        group by 1,2 order by 3 desc""", org_id)
    out["branches"] = [{"branch": r["name"], "revenue": q2(r["revenue"]), "profit": q2(r["profit"]),
                        "transactions": r["tx"], "margin_pct": margin_pct(r["profit"], r["revenue"])}
                       for r in rows]

    # ---- monthly trend -----------------------------------------------------
    rows = await conn.fetch(f"""
        select to_char(date_trunc('month', s.sold_at at time zone '{AMMAN}'), 'YYYY-MM') m,
               coalesce(sum({SIGN} * {NET_SALE}),0) revenue,
               coalesce(sum({SIGN} * ({NET_SALE} - {COGS})),0) profit
        from sales s where s.org_id=$1 and s.status in ('completed','returned')
        group by 1 order by 1""", org_id)
    out["monthly"] = [{"month": r["m"], "revenue": q2(r["revenue"]), "profit": q2(r["profit"]),
                       "margin_pct": margin_pct(r["profit"], r["revenue"])} for r in rows]

    # ---- products, on the allocation the contract requires -----------------
    # A line's revenue is its share of its sale's net revenue, in proportion to
    # the stored line_total, so an invoice discount comes off exactly once.
    rows = await conn.fetch(f"""
        with lg as (select si2.sale_id, sum(si2.line_total) g from sale_items si2 where si2.org_id=$1 group by 1)
        select p.name,
               coalesce(sum({SIGN} * si.line_total * {NET_SALE} / nullif(lg.g,0)),0) revenue,
               coalesce(sum({SIGN} * (si.line_total * {NET_SALE} / nullif(lg.g,0) - si.unit_cost*si.quantity)),0) profit,
               coalesce(sum({SIGN} * si.quantity),0) units
        from sale_items si
          join sales s on s.id=si.sale_id
          join products p on p.id=si.product_id
          join lg on lg.sale_id=si.sale_id
        where si.org_id=$1 and s.status in ('completed','returned')
        group by 1""", org_id)
    prods = [{"product": r["name"], "revenue": q2(r["revenue"]), "profit": q2(r["profit"]),
              "units": float(r["units"]), "margin_pct": margin_pct(r["profit"], r["revenue"])} for r in rows]
    prods.sort(key=lambda x: -x["revenue"])
    out["top_products_by_revenue"] = prods[:10]
    out["loss_making_products"] = sorted([p for p in prods if p["profit"] < 0], key=lambda x: x["profit"])[:10]
    out["product_revenue_total"] = q2(sum(Decimal(str(p["revenue"])) for p in prods))

    # ---- inventory ---------------------------------------------------------
    r = await conn.fetchrow("""
        select count(*) rows, coalesce(sum(quantity),0) units,
               count(*) filter (where quantity <= 0) at_zero
        from inventory_levels where org_id=$1""", org_id)
    below = await conn.fetchval("""
        select count(*) from inventory_levels il join products p on p.id=il.product_id
        where il.org_id=$1 and il.quantity < p.reorder_level""", org_id)
    dead = await conn.fetchval("""
        select count(*) from products p
        where p.org_id=$1 and p.is_active
          and not exists (select 1 from sale_items si join sales s on s.id=si.sale_id
                          where si.product_id=p.id and s.status='completed'
                            and s.sold_at > now() - interval '90 days')""", org_id)
    out["inventory"] = {"level_rows": r["rows"], "units_on_hand": float(r["units"]),
                        "rows_at_or_below_zero": r["at_zero"], "rows_below_reorder_level": below,
                        "products_with_no_sale_in_90_days": dead}

    # ---- the planted problem: lines sold under what they cost ---------------
    r = await conn.fetchrow("""
        select count(*) lines, coalesce(sum((si.unit_cost - si.unit_price) * si.quantity),0) loss
        from sale_items si join sales s on s.id=si.sale_id
        where si.org_id=$1 and s.status='completed' and si.unit_cost > si.unit_price""", org_id)
    out["below_cost"] = {"lines": r["lines"], "loss": q2(r["loss"])}

    # ---- payment mix -------------------------------------------------------
    rows = await conn.fetch("""
        select payment_method, count(*) n, coalesce(sum(total),0) total
        from sales where org_id=$1 and status='completed' group by 1 order by 3 desc""", org_id)
    out["payment_methods"] = [{"method": r["payment_method"], "count": r["n"], "total": q2(r["total"])}
                              for r in rows]
    return out


async def main():
    conn = await asyncpg.connect(settings.database_url, statement_cache_size=0, command_timeout=600,
                                 server_settings={"default_transaction_read_only": "on",
                                                  "application_name": "idrak-expected"})
    try:
        out = {}
        for slug, info in PROVISIONED.items():
            print(f"computing {info['name']} …")
            out[slug] = await one(conn, info["org_id"], info["name"])
            m = out[slug]["money"]
            print(f"   net revenue {m['net_revenue_before_tax']:>12,.2f}   profit {m['gross_profit']:>11,.2f}"
                  f"   margin {m['margin_pct']}%   refunds {m['refund_rate_pct_of_gross']}%")
        (HERE / "expected.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nwritten: {HERE / 'expected.json'}")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
