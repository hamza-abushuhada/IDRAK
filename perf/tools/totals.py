"""The figures an import must end with, whatever was made faster."""
import asyncio

import asyncpg

import common as C

FACTS = {
    "sales": "select count(*) from sales where status='completed' and total>=0",
    "by status": "select string_agg(status||'='||n, ' ' order by status) from (select status, count(*) n from sales group by 1) s",
    "customers": "select count(*) from customers", "products": "select count(*) from products", "suppliers": "select count(*) from suppliers",
    "employees": "select count(*) from employees", "branches": "select count(*) from branches",
    "purchases": "select count(*)||' / '||sum(total) from purchases", "lines": "select count(*)||' / '||sum(quantity) from sale_items",
    "net": "select sum(case status when 'completed' then total when 'returned' then -total else 0 end) from sales",
    "net by year": "select string_agg(y||'='||n, '  ' order by y) from (select extract(year from amman_date(sold_at)) y, sum(case status when 'completed' then total when 'returned' then -total else 0 end) n from sales group by 1) s",
}
TABLES = ("sales", "sale_items", "customers", "products", "suppliers", "employees", "branches", "purchases", "purchase_items",
          "inventory_levels", "inventory_batches", "cleaning_changes", "product_aliases", "categories")

# Ids differ from one import to the next, so links are compared by what they point at.
LINKED = {
    "sale lines": """s.invoice_number, p.sku, p.name, si.quantity, si.unit_price, si.unit_cost, si.line_total, cu.phone, cu.full_name, b.name, e.full_name, s.sold_at::text
        | sale_items si join sales s on s.id=si.sale_id left join products p on p.id=si.product_id left join customers cu on cu.id=s.customer_id
          left join branches b on b.id=s.branch_id left join employees e on e.id=s.employee_id""",
    "purchase lines": """pu.po_number, su.name, b.name, p.sku, i.quantity, i.unit_cost
        | purchase_items i join purchases pu on pu.id=i.purchase_id left join products p on p.id=i.product_id
          left join suppliers su on su.id=pu.supplier_id left join branches b on b.id=pu.branch_id""",
    "stock": "p.sku, b.name, l.quantity | inventory_levels l join products p on p.id=l.product_id join branches b on b.id=l.branch_id",
}


async def main():
    c = await asyncpg.connect(C.SERVER + C.DB)
    for k, q in FACTS.items():
        try:
            print(f"{k:12}", await c.fetchval(q))
        except asyncpg.PostgresError as e:
            print(f"{k:12} ({e})")
    for t in TABLES:
        cols = [r["column_name"] for r in await c.fetch(
            "select column_name from information_schema.columns where table_schema='public' and table_name=$1 and data_type not in ('uuid','timestamp with time zone') "
            "order by ordinal_position", t)]
        if t == "sales":
            cols.append("sold_at")
        mark = await c.fetchval(f"select md5(string_agg(h, '' order by h)) from (select md5(concat_ws('|', {', '.join(f'coalesce({x}::text, chr(0x2205))' for x in cols)})) h from {t}) s")
        print(f"print {t:18}{await c.fetchval(f'select count(*) from {t}'):>9}  {mark}")
    for name, q in LINKED.items():
        cols, source = (x.strip() for x in q.split("|", 1))
        r = await c.fetchrow(f"select count(*) n, md5(string_agg(h, '' order by h)) mark from (select md5(concat_ws('|', {cols})) h from {source}) x")
        print(f"links {name:18}{r['n']:>9}  {r['mark']}")
    await c.close()


asyncio.run(main())
