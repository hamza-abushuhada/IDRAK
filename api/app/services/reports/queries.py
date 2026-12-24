"""The aggregates the reports share, written once over the money contract.

Nothing here invents a formula. Every sum goes through `services.salesnet`:
`SIGN` to make a return document subtract, `COUNTED` to keep voids out,
`NET_LINE` / `LINE_PROFIT` to allocate a sale's net revenue across its lines
exactly once whichever writer produced them, `SALE_MONEY` with `GROUP_PROFIT`
where the query walks sales. Read services/salesnet.py before changing a line of this file.

Every function takes the organisation first and splices nothing but whitelisted
fragments into SQL; ids and dates are always bound parameters.
"""

from __future__ import annotations

import datetime as dt

from ... import db
from .. import salesnet as N

# `branch` is bound, never spliced; the fragment only names the placeholder.
def _bf(branch_id: str | None, idx: int) -> tuple[str, list]:
    return (f" and s.branch_id = ${idx}", [branch_id]) if branch_id else ("", [])


async def daily_series(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> list[dict]:
    bf, ba = _bf(branch_id, 4)
    return await db.fetch(f"""
        select amman_date(s.sold_at) d,
               sum({N.NET_SALE}*{N.SIGN}) revenue,
               count(*) filter (where s.status='completed') tx,
               {N.GROUP_PROFIT} profit,
               coalesce(sum({N.NET_SALE}) filter (where s.status='returned'),0) returns_value,
               coalesce(sum(sm.discount) filter (where s.status='completed'),0) discounts
        from sales s cross join lateral {N.SALE_MONEY}
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1 order by 1""", org_id, start, end, *ba)


async def monthly_series(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> list[dict]:
    """Daily points stop being readable past a quarter; months carry a year."""
    bf, ba = _bf(branch_id, 4)
    return await db.fetch(f"""
        select to_char(date_trunc('month', amman_date(s.sold_at)), 'YYYY-MM') d,
               sum({N.NET_SALE}*{N.SIGN}) revenue,
               count(*) filter (where s.status='completed') tx,
               {N.GROUP_PROFIT} profit,
               coalesce(sum({N.NET_SALE}) filter (where s.status='returned'),0) returns_value,
               coalesce(sum(sm.discount) filter (where s.status='completed'),0) discounts
        from sales s cross join lateral {N.SALE_MONEY}
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1 order by 1""", org_id, start, end, *ba)


async def products(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None,
                   limit: int = 100, offset: int = 0, order: str = "revenue") -> list[dict]:
    """Per-product money for the window. `order` is whitelisted, never user text."""
    col = {"revenue": "revenue desc", "profit": "profit desc nulls last", "qty": "qty desc",
           "margin": "margin asc nulls last", "name": "name asc"}[order]
    bf, ba = _bf(branch_id, 4)
    n = 4 + len(ba)
    return await db.fetch(f"""
        select p.id, p.name, p.name_ar, c.name category, c.name_ar category_ar,
               t.qty, t.revenue, t.cogs, t.profit, t.margin, t.below_cost_lines
        from (select si.product_id,
                     sum(si.quantity*{N.SIGN}) qty,
                     sum({N.NET_LINE}*{N.SIGN}) revenue,
                     sum(si.unit_cost*si.quantity*{N.SIGN}) filter (where {N.KNOWN_COST}) cogs,
                     sum({N.LINE_PROFIT}*{N.SIGN}) profit,
                     {N.LINE_MARGIN} margin,
                     count(*) filter (where {N.SOLD_BELOW_COST} and s.status='completed') below_cost_lines
              from sale_items si
              join sales s on s.id=si.sale_id
              join {N.line_gross()} lg on lg.sale_id=si.sale_id
              where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
              group by 1) t
        join products p on p.id=t.product_id
        left join categories c on c.id=p.category_id
        order by {col} limit ${n} offset ${n + 1}""",
        org_id, start, end, *ba, limit, offset)


async def products_count(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> int:
    bf, ba = _bf(branch_id, 4)
    return await db.fetchval(f"""
        select count(distinct si.product_id) from sale_items si join sales s on s.id=si.sale_id
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}""",
        org_id, start, end, *ba) or 0


async def categories(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> list[dict]:
    bf, ba = _bf(branch_id, 4)
    return await db.fetch(f"""
        select coalesce(c.name,'(uncategorised)') name, c.name_ar,
               sum(si.quantity*{N.SIGN}) qty,
               sum({N.NET_LINE}*{N.SIGN}) revenue,
               sum(si.unit_cost*si.quantity*{N.SIGN}) filter (where {N.KNOWN_COST}) cogs,
               sum({N.LINE_PROFIT}*{N.SIGN}) profit,
               {N.LINE_MARGIN} margin
        from sale_items si join sales s on s.id=si.sale_id join products p on p.id=si.product_id
        left join categories c on c.id=p.category_id
        join {N.line_gross()} lg on lg.sale_id=si.sale_id
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1,2
        union all
        -- a refund given as an amount names no product: its own line, so the
        -- categories still add up to net sales
        select 'Refunds without a product', 'مرتجعات بمبلغ بلا صنف', null, sum({N.NET_SALE}*{N.SIGN}), null, null, null
        from sales s where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
          and not exists (select 1 from sale_items si where si.sale_id=s.id) having sum({N.NET_SALE}*{N.SIGN}) <> 0
        order by revenue desc""", org_id, start, end, *ba)


async def branches(org_id: str, start: dt.date, end: dt.date) -> list[dict]:
    """Every branch of the business, including one that sold nothing."""
    return await db.fetch(f"""
        select b.id, b.name, b.name_ar, b.city,
               coalesce(sum({N.NET_SALE}*{N.SIGN}),0) revenue,
               {N.GROUP_PROFIT} profit,
               {N.GROUP_COSTED} costed,
               count(*) filter (where s.status='completed') tx,
               coalesce(sum({N.NET_SALE}) filter (where s.status='returned'),0) returns_value,
               count(*) filter (where s.status='returned') returns,
               coalesce(sum(sm.discount) filter (where s.status='completed'),0) discounts,
               coalesce(sum({N.NET_SALE}) filter (where s.status='completed'),0) gross_sales
        from branches b
        left join sales s on s.branch_id=b.id and s.org_id=b.org_id and {N.COUNTED}
              and amman_date(s.sold_at) between $2 and $3
        left join lateral {N.SALE_MONEY} on s.id is not null
        where b.org_id=$1 group by 1,2,3,4 order by revenue desc""", org_id, start, end)


async def employees(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> list[dict]:
    """Sales attached to a named employee. Sales with no employee are reported
    separately by the builder — they are not spread over the named ones."""
    bf, ba = _bf(branch_id, 4)
    return await db.fetch(f"""
        select e.id, e.full_name name, e.full_name_ar name_ar, e.job_title,
               b.name branch, b.name_ar branch_ar,
               count(*) filter (where s.status='completed') tx,
               coalesce(sum({N.NET_SALE}*{N.SIGN}),0) revenue,
               coalesce(sum({N.NET_SALE}) filter (where s.status='completed'),0) gross_sales,
               coalesce(sum({N.SALE_DISCOUNT}) filter (where s.status='completed'),0) discounts,
               count(*) filter (where s.status='returned') returns,
               coalesce(sum({N.NET_SALE}) filter (where s.status='returned'),0) returns_value,
               count(*) filter (where s.status='void') voids
        from sales s join employees e on e.id=s.employee_id
        left join branches b on b.id=e.branch_id
        where s.org_id=$1 and s.status in ('completed','returned','void')
          and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1,2,3,4,5,6 order by revenue desc""", org_id, start, end, *ba)


async def unattributed_sales(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> dict:
    bf, ba = _bf(branch_id, 4)
    return await db.fetchrow(f"""
        select count(*) filter (where s.status='completed') tx,
               coalesce(sum({N.NET_SALE}*{N.SIGN}),0) revenue
        from sales s where s.org_id=$1 and {N.COUNTED}
          and amman_date(s.sold_at) between $2 and $3 and s.employee_id is null {bf}""",
        org_id, start, end, *ba)


async def customers(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None,
                    limit: int = 50) -> list[dict]:
    bf, ba = _bf(branch_id, 4)
    n = 4 + len(ba)
    return await db.fetch(f"""
        select c.id, c.full_name name, c.full_name_ar name_ar, c.city, c.first_seen,
               count(*) filter (where s.status='completed') orders,
               coalesce(sum({N.NET_SALE}*{N.SIGN}),0) spend,
               {N.GROUP_PROFIT} profit,
               {N.GROUP_COSTED} costed,
               min(amman_date(s.sold_at)) first_in_period,
               max(amman_date(s.sold_at)) last_in_period
        from sales s join customers c on c.id=s.customer_id
        cross join lateral {N.SALE_MONEY}
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1,2,3,4,5 order by spend desc limit ${n}""", org_id, start, end, *ba, limit)


async def customer_totals(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> dict:
    """Known customers against anonymous sales — never mixed into one count."""
    bf, ba = _bf(branch_id, 4)
    return await db.fetchrow(f"""
        with s as (select s.* , {N.SIGN} sg from sales s
                   where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf})
        select (select count(distinct customer_id) from s where customer_id is not null and status='completed') known,
               (select count(*) from s where customer_id is not null and status='completed') known_tx,
               (select coalesce(sum((total-tax)*sg),0) from s where customer_id is not null) known_revenue,
               (select count(*) from s where customer_id is null and status='completed') anon_tx,
               (select coalesce(sum((total-tax)*sg),0) from s where customer_id is null) anon_revenue,
               -- By first purchase in any branch. An import writes its own day in
               -- customers.first_seen, which made a whole year's customers new today.
               (select count(*) from (select distinct customer_id from s
                                       where customer_id is not null and status='completed') k
                 where not exists (select 1 from sales p where p.org_id=$1 and p.customer_id=k.customer_id
                                      and p.status='completed' and amman_date(p.sold_at) < $2)) new_customers,
               (select count(*) from (select customer_id from s where customer_id is not null
                   and status='completed' group by 1 having count(*) > 1) r) repeat_customers
        """, org_id, start, end, *ba)


async def suppliers_purchases(org_id: str, start: dt.date, end: dt.date,
                              branch_id: str | None = None) -> list[dict]:
    """Purchases by supplier, from `purchases` — the only record of what was
    bought. Nothing here is an amount owed: the schema stores no payments."""
    bf = " and pu.branch_id = $4" if branch_id else ""
    ba = [branch_id] if branch_id else []
    return await db.fetch(f"""
        select su.id, su.name, su.name_ar, su.category, su.payment_terms_days,
               count(distinct pu.id) orders,
               coalesce(sum(pi.line_total),0) spend,
               coalesce(sum(pi.quantity),0) units,
               count(distinct pi.product_id) products,
               min(amman_date(pu.ordered_at)) first_order,
               max(amman_date(pu.ordered_at)) last_order
        from purchases pu
        join purchase_items pi on pi.purchase_id=pu.id
        join suppliers su on su.id=pu.supplier_id
        where pu.org_id=$1 and pu.status in ('received','sent')
          and amman_date(pu.ordered_at) between $2 and $3 {bf}
        group by 1,2,3,4,5 order by spend desc""", org_id, start, end, *ba)


async def supplier_cost_trend(org_id: str, start: dt.date, end: dt.date) -> list[dict]:
    return await db.fetch("""
        select to_char(date_trunc('month', amman_date(pu.ordered_at)),'YYYY-MM') d,
               coalesce(sum(pi.line_total),0) spend,
               count(distinct pu.id) orders
        from purchases pu join purchase_items pi on pi.purchase_id=pu.id
        where pu.org_id=$1 and pu.status in ('received','sent')
          and amman_date(pu.ordered_at) between $2 and $3
        group by 1 order by 1""", org_id, start, end)


async def channels(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> list[dict]:
    """One completed sale sits in exactly one channel, so the rows add up to
    the total with no double counting. `direct` means the sale arrived without
    a channel recorded — it is NOT a sales channel of its own."""
    bf, ba = _bf(branch_id, 4)
    return await db.fetch(f"""
        select coalesce(s.channel,'unknown') channel,
               count(*) filter (where s.status='completed') tx,
               coalesce(sum({N.NET_SALE}*{N.SIGN}),0) revenue,
               {N.GROUP_PROFIT} profit,
               {N.GROUP_COSTED} costed,
               count(*) filter (where s.status='returned') returns
        from sales s cross join lateral {N.SALE_MONEY} where s.org_id=$1 and {N.COUNTED}
          and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1 order by revenue desc""", org_id, start, end, *ba)


async def sources(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> list[dict]:
    """How the sale REACHED IDRAK — a file import, a POS connection, or neither.
    This is provenance, not a sales channel, and the report says so."""
    bf, ba = _bf(branch_id, 4)
    return await db.fetch(f"""
        select case when s.pos_connection_id is not null then 'pos'
                    when s.upload_id is not null then 'import'
                    else 'manual' end source,
               coalesce(pc.provider_code, '') provider,
               count(*) filter (where s.status='completed') tx,
               coalesce(sum({N.NET_SALE}*{N.SIGN}),0) revenue,
               {N.GROUP_PROFIT} profit,
               {N.GROUP_COSTED} costed
        from sales s
        left join pos_connections pc on pc.id=s.pos_connection_id
        cross join lateral {N.SALE_MONEY}
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1,2 order by revenue desc""", org_id, start, end, *ba)


async def payment_methods(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> list[dict]:
    bf, ba = _bf(branch_id, 4)
    return await db.fetch(f"""
        select coalesce(s.payment_method,'other') method,
               count(*) filter (where s.status='completed') tx,
               coalesce(sum({N.NET_SALE}*{N.SIGN}),0) revenue
        from sales s where s.org_id=$1 and {N.COUNTED}
          and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1 order by revenue desc""", org_id, start, end, *ba)


async def returns_by_product(org_id: str, start: dt.date, end: dt.date,
                             branch_id: str | None = None, limit: int = 25) -> list[dict]:
    bf, ba = _bf(branch_id, 4)
    n = 4 + len(ba)
    return await db.fetch(f"""
        select p.id, p.name, p.name_ar,
               sum(si.quantity) qty,
               sum({N.NET_LINE}) value
        from sale_items si join sales s on s.id=si.sale_id join products p on p.id=si.product_id
        join {N.line_gross()} lg on lg.sale_id=si.sale_id
        where s.org_id=$1 and s.status='returned' and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1,2,3 order by value desc limit ${n}""", org_id, start, end, *ba, limit)


async def below_cost(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None,
                     limit: int = 50) -> list[dict]:
    """Lines sold under the cost recorded ON THAT LINE — the historical cost,
    never today's catalogue cost."""
    bf, ba = _bf(branch_id, 4)
    n = 4 + len(ba)
    return await db.fetch(f"""
        select p.id, p.name, p.name_ar,
               sum(si.quantity) qty,
               avg({N.UNIT_NET}) avg_price,
               avg(si.unit_cost) avg_cost,
               sum((si.unit_cost - {N.UNIT_NET})*si.quantity) loss
        from sale_items si join sales s on s.id=si.sale_id join products p on p.id=si.product_id
        where s.org_id=$1 and s.status='completed' and {N.SOLD_BELOW_COST}
          and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1,2,3 order by loss desc limit ${n}""", org_id, start, end, *ba, limit)


async def missing_cost(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> dict:
    """Lines carrying no cost at all. Their profit is overstated by exactly the
    cost nobody recorded, and the report has to say so rather than imply zero.

    Two ways a line has no cost: it carries none (`unit_cost = 0`, how a file
    import with no cost column has always looked), or its source states that it
    keeps no cost at all (`cost_known = false`, which is what a WooCommerce sale
    says about itself). Both belong in the same count, because to the owner they
    are the same fact. This is a coverage statistic, not a total: no money
    anywhere is computed from it."""
    bf, ba = _bf(branch_id, 4)
    return await db.fetchrow(f"""
        select count(*) filter (where not {N.KNOWN_COST}) lines_without_cost,
               count(*) total_lines,
               coalesce(sum({N.NET_LINE}) filter (where not {N.KNOWN_COST}),0) revenue_without_cost
        from sale_items si join sales s on s.id=si.sale_id
        join {N.line_gross()} lg on lg.sale_id=si.sale_id
        where s.org_id=$1 and s.status='completed'
          and amman_date(s.sold_at) between $2 and $3 {bf}""", org_id, start, end, *ba)


# ── inventory: a single undated balance, so it is "now", never "then" ────────

async def inventory_summary(org_id: str, branch_id: str | None = None) -> dict:
    bf = " and il.branch_id = $2" if branch_id else ""
    ba = [branch_id] if branch_id else []
    return await db.fetchrow(f"""
        select coalesce(sum(il.quantity),0) units,
               coalesce(sum(il.quantity*p.cost),0) value,
               coalesce(sum(il.quantity) filter (where il.quantity > 0 and coalesce(p.cost,0) = 0),0) uncosted_units,
               count(*) filter (where il.quantity > 0) lines_in_stock,
               count(*) filter (where il.quantity <= 0) lines_out,
               count(distinct il.product_id) filter (where il.quantity > 0 and {N.AT_REORDER_LEVEL}) lines_low,
               count(distinct il.product_id) products
        from inventory_levels il join products p on p.id=il.product_id
        where il.org_id=$1 and p.is_active {bf}""", org_id, *ba)


async def inventory_lines(org_id: str, branch_id: str | None = None, kind: str = "all",
                          limit: int = 100, offset: int = 0) -> list[dict]:
    where = {
        "all": "il.quantity <> 0",
        "out": "il.quantity <= 0",
        "low": f"il.quantity > 0 and {N.AT_REORDER_LEVEL}",
        "value": "il.quantity > 0",
    }[kind]
    bf = " and il.branch_id = $2" if branch_id else ""
    ba = [branch_id] if branch_id else []
    n = 2 + len(ba)
    return await db.fetch(f"""
        select p.id, p.name, p.name_ar, p.sku, c.name category, c.name_ar category_ar,
               b.name branch, b.name_ar branch_ar,
               il.quantity, nullif(p.cost,0) cost, p.price, p.reorder_level,
               il.quantity*nullif(p.cost,0) value
        from inventory_levels il
        join products p on p.id=il.product_id
        join branches b on b.id=il.branch_id
        left join categories c on c.id=p.category_id
        where il.org_id=$1 and p.is_active and {where} {bf}
        order by value desc nulls last, p.name limit ${n} offset ${n + 1}""",
        org_id, *ba, limit, offset)


async def inventory_count(org_id: str, branch_id: str | None = None, kind: str = "all") -> int:
    where = {"all": "il.quantity <> 0", "out": "il.quantity <= 0",
             "low": f"il.quantity > 0 and {N.AT_REORDER_LEVEL}",
             "value": "il.quantity > 0"}[kind]
    bf = " and il.branch_id = $2" if branch_id else ""
    ba = [branch_id] if branch_id else []
    return await db.fetchval(f"""
        select count(*) from inventory_levels il join products p on p.id=il.product_id
        where il.org_id=$1 and p.is_active and {where} {bf}""", org_id, *ba) or 0


async def expiring_batches(org_id: str, anchor: dt.date, within_days: int = 30,
                           branch_id: str | None = None) -> list[dict]:
    bf = " and ib.branch_id = $4" if branch_id else ""
    ba = [branch_id] if branch_id else []
    return await db.fetch(f"""
        select p.name, p.name_ar, b.name branch, b.name_ar branch_ar,
               {N.BATCH_LEFT} quantity, ib.expiry_date, {N.BATCH_LEFT}*p.cost value
        from inventory_batches ib join products p on p.id=ib.product_id
        join branches b on b.id=ib.branch_id
        where ib.org_id=$1 and {N.BATCH_LEFT} > 0 and ib.expiry_date is not null
          and ib.expiry_date <= $2::date + $3::int {bf}
        order by ib.expiry_date limit 200""", org_id, anchor, within_days, *ba)


async def has_expiry_data(org_id: str) -> bool:
    return bool(await db.fetchval(
        "select 1 from inventory_batches where org_id=$1 and expiry_date is not null limit 1", org_id))


async def slow_movers(org_id: str, anchor: dt.date, branch_id: str | None = None,
                      days: int = 60) -> list[dict]:
    """Stock that barely moved — the same three conditions the leak detector
    uses, so the two screens cannot disagree about what "dead" means.

    Every slow item, dearest first. Taking the 50 dearest items and then looking for
    slow ones among them left the cheaper slow stock out of the total."""
    bf = " and il.branch_id = $4" if branch_id else ""
    ba = [branch_id] if branch_id else []
    rows = await db.fetch(f"""
        select p.id, p.name, p.name_ar, sum(il.quantity) stock,
               sum(il.quantity*p.cost) value,
               coalesce((select sum(si.quantity*{N.SIGN}) from sale_items si join sales s on s.id=si.sale_id
                         where si.product_id=p.id and {N.COUNTED}
                           and amman_date(s.sold_at) > $2::date - $3::int),0) sold
        from inventory_levels il join products p on p.id=il.product_id
        where il.org_id=$1 and il.quantity > 0 and {N.ON_SHELF_60_DAYS} {bf}
        group by 1,2,3 having sum(il.quantity*p.cost) > 5
        order by value desc""", org_id, anchor, days, *ba)
    return [r for r in rows if r["sold"] <= max(1, r["stock"] * 0.05) or r["sold"] <= 3]
