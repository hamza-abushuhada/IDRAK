"""A shop that has just imported its sales, before the database has counted the new rows."""
import asyncpg
from unittest import mock

from app import db
from app.routers import workspace as W
from app.services import insights as I
from app.services.reports import builders as B
from app.services.reports import filters as F
from app.services.test_money_truth_pg import MoneyCase

SALES = 50_000
LONGEST_QUERY = 10


class AShopImportedAMinuteAgo(MoneyCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        async with self.pool.acquire() as c:
            for table in ("sales", "sale_items", "products", "customers"):
                await c.execute(f"alter table {table} set (autovacuum_enabled=false)")
            await c.execute("insert into products(org_id,name,cost,price) select $1,'P'||g,5,9 from generate_series(1,300) g", self.org)
            await c.execute("insert into customers(org_id,full_name) select $1,'C'||g from generate_series(1,300) g", self.org)
            await c.execute("""
                with k as (select array_agg(id) a from customers where org_id=$1)
                insert into sales(org_id,branch_id,customer_id,invoice_number,sold_at,subtotal,total,status)
                select $1,$2,k.a[1+g%300],'I'||g,now()-g%100*interval '1 day',27,27,
                       case when g%12=0 then 'returned' else 'completed' end
                from generate_series(1,$3::int) g, k""", self.org, self.branch, SALES)
            await c.execute("""
                with p as (select array_agg(id) a from products where org_id=$1)
                insert into sale_items(org_id,sale_id,product_id,quantity,unit_price,unit_cost,cost_known,line_total)
                select $1,s.id,p.a[1+(right(s.invoice_number,-1)::int*k)%300],1,9,5,true,9
                from sales s cross join generate_series(1,3) k cross join p where s.org_id=$1""", self.org)
        self.quick = await asyncpg.create_pool(self.url, min_size=1, max_size=4, init=db._init_conn,
                                               command_timeout=LONGEST_QUERY)
        self.quick_patch = mock.patch.object(db, "_pool", self.quick)
        self.quick_patch.start()
        db.cache_clear()

    async def asyncTearDown(self):
        self.quick_patch.stop()
        await self.quick.close()
        await super().asyncTearDown()

    async def test_no_page_waits_on_a_query_that_never_ends(self):
        org = str(self.org)
        f = await F.resolve(org, preset="last_30")
        pages = {
            "money leaks": lambda: I.leaks(org),
            "dashboard": lambda: I.dashboard(org, 90, None, None, None),
            "dashboard, a year": lambda: I.dashboard(org, 365, None, None, None),
            "forecast": lambda: I.forecast(org),
            "customers": lambda: I.rfm(org),
            "reorder": lambda: I.reorder(org, 14, None),
            "products": lambda: W.product_rows(org),
            "branches": lambda: W.branches(self.ctx),
            **{f"report {k}": lambda k=k: B.BUILDERS[k](org, f, page=1, granularity="day", stock_view="all")
               for k in B.BUILDERS},
        }
        for name, load in pages.items():
            with self.subTest(name):
                db.cache_clear()
                await load()
