"""Whole-shop figures are read in one pass. They must equal the figures worked out line by line, on awkward receipts too."""
import datetime as dt

from app import db
from app.routers import workspace as W
from app.services import insights as I
from app.services import salesnet as N
from app.services.reports import queries as Q
from app.services.test_money_truth_pg import MoneyCase

PERIOD = f"s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3"
LINES = f"from sale_items si join sales s on s.id=si.sale_id cross join lateral {N.SALE_GROSS} lg"
LINE_SUMS = f"""sum(si.quantity*{N.SIGN}) qty, sum({N.NET_LINE}*{N.SIGN}) revenue, sum({N.LINE_PROFIT}*{N.SIGN}) profit, {N.LINE_MARGIN} margin"""
COGS = f"sum(si.unit_cost*si.quantity*{N.SIGN}) filter (where {N.KNOWN_COST}) cogs"
SALES = f"from sales s cross join lateral {N.SALE_MONEY} where {PERIOD}"
SALE_SUMS = f"sum({N.NET_SALE}*{N.SIGN}) revenue, {N.GROUP_PROFIT} profit, {N.GROUP_COSTED} costed, count(*) filter (where s.status='completed') tx"


class OnePass(MoneyCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.other = await self.pool.fetchval("insert into branches(org_id,name) values($1,'Second') returning id", self.org)
        self.cat = await self.pool.fetchval("insert into categories(org_id,name,name_ar) values($1,'Shirts','قمصان') returning id", self.org)
        a, b, c, d = [await self.product(n, cost, price) for n, cost, price in
                      (("A", "4", "10"), ("B", "0", "7"), ("C", "12", "10"), ("D", "3", "10"))]
        await self.pool.execute("update products set category_id=$1 where id = any($2::uuid[])", self.cat, [a, b])
        self.a = a
        await self.sale("mixed", [(a, 3, "10", "4"), (b, 1, "7", None), (c, 2, "9.333", "12")], discount="5.555", days_ago=1)
        await self.sale("third", [(a, 1, "10", "4"), (d, 2, "10", "3")], discount="10", days_ago=2)
        await self.sale("no product", [(None, 2, "6", None), (a, 1, "10", "4")], days_ago=2)
        await self.sale("only no product", [(None, 1, "5", "1")], days_ago=3)
        await self.sale("free", [(a, 1, "0", "4"), (b, 1, "0", None)], days_ago=3)
        await self.sale("same line twice", [(a, 1, "10", "4"), (a, 1, "10", "4", "2")], discount="1", days_ago=4)
        await self.sale("back", [(a, 1, "10", "4"), (c, 1, "10", "12")], status="returned", days_ago=4)
        await self.sale("money back", [], amount="8", status="returned", days_ago=5)
        await self.sale("cancelled", [(a, 9, "10", "4")], status="void", days_ago=6)
        await self.sale("web", [(b, 2, "7", "3"), (d, 1, "10", "3", "1.5")], connected=True, shipping="3", fees="0.5", added="1.2", days_ago=7)
        await self.sale("web back", [(d, 1, "10", "3")], connected=True, status="returned", days_ago=8)
        await self.sale("tie 1", [(d, 1, "10", None)], days_ago=40)
        await self.pool.execute("update sales set branch_id=$1 where org_id=$2 and invoice_number in ('third','back','web')", self.other, self.org)
        await self.pool.execute("update sales set channel='web' where org_id=$1 and invoice_number like 'web%'", self.org)
        customer = await self.pool.fetchval("insert into customers(org_id,full_name) values($1,'Sara') returning id", self.org)
        await self.pool.execute("update sales set customer_id=$1 where org_id=$2 and invoice_number in ('mixed','third','cancelled')", customer, self.org)
        db.cache_clear()

    async def _both(self, days, branch):
        start, end = self.today - dt.timedelta(days=days - 1), self.today
        bf = " and s.branch_id=$4" if branch else ""
        args = (str(self.org), start, end, *([branch] if branch else []))
        return start, end, bf, args

    def _same(self, new, old, *keys):
        def rows(rs):
            return sorted(repr([(k, r[k]) for k in keys]) for r in rs)
        self.assertEqual(rows(new), rows(old))
        self.assertTrue(old)

    async def test_the_dashboard(self):
        for days in (9, 60):
            for branch in (None, str(self.branch), str(self.other)):
                with self.subTest(days=days, branch=branch):
                    start, end, bf, args = await self._both(days, branch)
                    db.cache_clear()
                    d = await I.dashboard(str(self.org), days, branch, start, end)
                    self._same(d["top_products"], await db.fetch(
                        f"select p.id, p.name, p.name_ar, {LINE_SUMS} {LINES} join products p on p.id=si.product_id where {PERIOD}{bf} group by p.id", *args),
                        "id", "name", "name_ar", "qty", "revenue", "profit", "margin")
                    self._same([c for c in d["categories"] if c["name"] != "Refunds without a product"], await db.fetch(
                        f"""select coalesce(c.name,'Uncategorised') name, case when c.id is null then 'بلا فئة' else c.name_ar end name_ar, {LINE_SUMS}
                            {LINES} join products p on p.id=si.product_id left join categories c on c.id=p.category_id
                            where {PERIOD}{bf} group by 1,2""", *args), "name", "name_ar", "revenue", "profit", "margin")
                    self._same(d["series"], await db.fetch(f"select amman_date(s.sold_at) d, {SALE_SUMS} {SALES}{bf} group by 1", *args),
                               "d", "revenue", "tx", "profit", "costed")
                    self._same(d["channels"], await db.fetch(f"select coalesce(s.channel,'direct') channel, {SALE_SUMS} {SALES}{bf} group by 1", *args),
                               "channel", "revenue", "tx", "profit", "costed")
                    self.assertEqual(d["kpis"], {k: I._r(v) for k, v in (await I.headline(str(self.org), start, end, branch)).items()})
                    self.assertEqual([s["d"] for s in d["series"]], sorted(s["d"] for s in d["series"]))
                    for part in ("channels", "categories", "top_products"):
                        got = [r["revenue"] for r in d[part] if r["revenue"] is not None]
                        self.assertEqual(got, sorted(got, reverse=True))
                    refund = [c["revenue"] for c in d["categories"] if c["name"] == "Refunds without a product"]
                    self.assertEqual(refund, [-8.0] if branch in (None, str(self.branch)) else [])

    async def test_an_empty_period(self):
        day = self.today - dt.timedelta(days=300)
        d = await I.dashboard(str(self.org), 1, None, day, day)
        self.assertEqual((d["series"], d["channels"], d["top_products"], d["categories"]), ([], [], [], []))
        self.assertEqual(d["kpis"], {k: I._r(v) for k, v in (await I.headline(str(self.org), day, day)).items()})
        self.assertEqual(d["kpis"]["revenue"], 0)

    async def test_the_reports(self):
        for branch in (None, str(self.other)):
            start, end, bf, args = await self._both(60, branch)
            below = f"count(*) filter (where {N.SOLD_BELOW_COST} and s.status='completed') below_cost_lines"
            self._same(await Q.products(str(self.org), start, end, branch), await db.fetch(
                f"select p.id, {LINE_SUMS}, {COGS}, {below} {LINES} join products p on p.id=si.product_id where {PERIOD}{bf} group by p.id", *args),
                "id", "qty", "revenue", "cogs", "profit", "margin", "below_cost_lines")
            self._same([c for c in await Q.categories(str(self.org), start, end, branch) if c["name"] != "Refunds without a product"], await db.fetch(
                f"""select coalesce(c.name,'(uncategorised)') name, c.name_ar, {LINE_SUMS}, {COGS}
                    {LINES} join products p on p.id=si.product_id left join categories c on c.id=p.category_id
                    where {PERIOD}{bf} group by 1,2""", *args), "name", "name_ar", "qty", "revenue", "cogs", "profit", "margin")

    async def test_the_forecast_reads_the_same_days(self):
        org = str(self.org)
        for product, category, branch in ((None, None, None), (None, str(self.cat), None), (None, None, str(self.other)),
                                          (None, str(self.cat), str(self.other)), (str(self.a), None, None), (str(self.a), str(self.cat), str(self.branch))):
            with self.subTest(product=product, category=category, branch=branch):
                args, more = [org, self.today - dt.timedelta(days=400), self.today], ""
                for value, column in ((product, "si.product_id"), (category, "p.category_id"), (branch, "s.branch_id")):
                    if value:
                        args.append(value)
                        more += f" and {column}=${len(args)}"
                old = await db.fetch(f"select amman_date(s.sold_at) d, {LINE_SUMS} {LINES} join products p on p.id=si.product_id where {PERIOD}{more} group by 1", *args)
                got = await I.forecast(org, product, category, 90, branch)
                sold = {r["d"]: r["qty"] for r in old}
                self.assertEqual({a["d"]: a["q"] for a in got["actual"] if a["q"]}, {k: v for k, v in sold.items() if v})
                units = sum(sold.values())
                self.assertEqual(got["unit_price"], round(sum(r["revenue"] or 0 for r in old) / units, 3) or None)

    async def test_the_margin_of_each_branch(self):
        rows = {r["id"]: r["margin"] for r in (await W.branches(self.ctx))["items"]}
        old = await db.fetch(f"select s.branch_id, {N.LINE_MARGIN} margin {LINES} where {PERIOD} group by 1",
                             str(self.org), self.today - dt.timedelta(days=29), self.today)
        self.assertEqual({r["branch_id"]: round(r["margin"], 1) for r in old}, {k: m for k, m in rows.items() if m is not None})
        self.assertEqual(len(old), 2)
