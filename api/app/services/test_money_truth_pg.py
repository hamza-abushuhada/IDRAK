"""What a merchant is told they earned, against a real PostgreSQL.

Production showed a shop JD 28.250 of "net sales" that included JD 3.573 of sales
tax, a 100% margin on goods nobody had recorded a cost for, 14 and 12 units sold
of one product in the same 30 days, and a forecast of 360 units on the strength
of two busy afternoons. Each of those is a sentence about somebody's money, so
each is pinned here with sales whose answer is worked out by hand.
"""

import datetime as dt
from decimal import Decimal as D

from app import db
from app.routers import workspace as W
from app.services import insights as I
from app.services.pos.test_woocommerce_pg import SyncCase
from app.services.reports import builders as B
from app.services.reports import filters as F
from app.services.reports import queries as Q


class MoneyCase(SyncCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        db.cache_clear()
        self.today = I.today()
        self.branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Till') returning id", self.org)
        self.conn = await self.pool.fetchval(
            "select id from pos_connections where org_id=$1 limit 1", self.org)

    async def product(self, name, cost='0', price='10'):
        return await self.pool.fetchval(
            "insert into products(org_id,name,cost,price) values($1,$2,$3,$4) returning id",
            self.org, name, D(cost), D(price))

    async def sale(self, no, lines, *, tax='0', inside=False, days_ago=0, status='completed', connected=False,
                   shipping='0', charges_tax='0', discount='0', amount=None):
        """lines: (product, quantity, price before tax, cost or None[, line discount])."""
        goods = sum((D(l[1]) * D(l[2]) - D(l[4] if len(l) > 4 else 0) for l in lines), D(0)) if lines else D(amount)
        subtotal = goods + (D(tax) if inside else 0)
        total = subtotal - D(discount) + (0 if inside else D(tax))
        when = dt.datetime.combine(self.today - dt.timedelta(days=days_ago), dt.time(0, 5),
                                   dt.timezone(dt.timedelta(hours=3)))
        sid = await self.pool.fetchval(
            """insert into sales(org_id,branch_id,invoice_number,sold_at,subtotal,discount,tax,total,status,
                                 pos_connection_id,shipping,charges_tax)
               values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) returning id""",
            self.org, self.branch, no, when, subtotal, D(discount), D(tax), total, status,
            self.conn if connected else None, D(shipping), D(charges_tax))
        for l in lines:
            off = D(l[4]) if len(l) > 4 else D(0)
            gross = D(l[1]) * D(l[2]) - off
            await self.pool.execute(
                """insert into sale_items(org_id,sale_id,product_id,quantity,unit_price,unit_cost,cost_known,
                                          discount,line_total) values($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                self.org, sid, l[0], D(l[1]), D(l[2]), D(l[3] or 0), l[3] is not None, off,
                gross + (D(tax) * gross / goods if inside else 0))
        db.cache_clear()
        return sid

    async def head(self, days=30):
        return await I.headline(str(self.org), self.today - dt.timedelta(days=days - 1), self.today)

    def money(self, a, b):
        self.assertEqual(round(D(str(a)), 3), D(b))


class SalesAreStatedBeforeTax(MoneyCase):
    async def test_the_order_the_merchant_checked_by_hand(self):
        """Order 44: 21.552 before tax, 3.448 tax, 25.000 paid."""
        p = await self.product('Arabica beans 1kg')
        sid = await self.sale('44', [(p, '2', '10.776', None)], tax='3.448', connected=True)
        h = await self.head()
        self.money(h['net_sales'], '21.552')
        self.money(h['tax'], '3.448')
        self.money(h['collected'], '25.000')
        one = await W.sale(str(sid), self.ctx)
        self.money(one['net'], '21.552')
        self.money(one['collected'], '25.000')

    async def test_tax_kept_inside_the_price_and_tax_kept_beside_it_say_the_same(self):
        p = await self.product('Tea', cost='6')
        await self.sale('in', [(p, '1', '10', '6')], tax='1.600', inside=True)
        a = await self.head()
        await self.pool.execute('delete from sales where org_id=$1', self.org)
        await self.sale('beside', [(p, '1', '10', '6')], tax='1.600')
        b = await self.head()
        for k in ('net_sales', 'tax', 'collected', 'profit', 'margin', 'basket'):
            self.assertAlmostEqual(float(a[k]), float(b[k]), 6, k)
        self.money(b['net_sales'], '10.000')
        self.money(b['profit'], '4.000')

    async def test_delivery_is_collected_but_is_not_sales(self):
        p = await self.product('Mug', cost='1')
        await self.sale('d', [(p, '1', '10', '1')], tax='1.6', shipping='3', charges_tax='0.480', connected=True)
        h = await self.head()
        self.money(h['net_sales'], '10.000')
        self.money(h['shipping'], '3.000')
        self.money(h['tax'], '2.080')
        self.money(h['collected'], '15.080')

    async def test_a_discount_given_on_the_lines_is_a_discount(self):
        p = await self.product('Mug', cost='1')
        await self.sale('x', [(p, '2', '10', '1', '5')], connected=True)
        self.money((await self.head())['discounts'], '5.000')
        # A file repeats the invoice's discount on its lines: it is one discount.
        await self.sale('f', [(p, '1', '10', '1')], discount='2')
        await self.pool.execute("update sale_items set discount=2 where sale_id=(select id from sales where invoice_number='f')")
        db.cache_clear()
        self.money((await self.head())['discounts'], '7.000')

    async def test_a_refund_takes_back_its_tax_too(self):
        p = await self.product('Mug', cost='4')
        await self.sale('s', [(p, '2', '10', '4')], tax='3.2')
        await self.sale('r', [(p, '1', '10', '4')], tax='1.6', status='returned')
        h = await self.head()
        self.money(h['net_sales'], '10.000')
        self.money(h['tax'], '1.600')
        self.money(h['profit'], '6.000')


class ARefundWithNoItems(MoneyCase):
    async def test_the_categories_still_add_up_to_net_sales(self):
        p = await self.product('Mug', cost='1')
        await self.sale('s', [(p, '3', '10', '1')])
        await self.sale('r', [], status='returned', connected=True, amount='4.500')
        d = await I.dashboard(str(self.org), 30, None)
        self.money(d['kpis']['net_sales'] if 'net_sales' in d['kpis'] else d['kpis']['revenue'], '25.500')
        self.money(sum(D(str(c['revenue'])) for c in d['categories']), '25.500')
        loose = next(c for c in d['categories'] if c['name'] == 'Refunds without a product')
        self.assertIsNone(loose['margin'])


class ProfitNeedsACost(MoneyCase):
    async def test_nothing_costed_means_no_profit_and_no_margin_anywhere(self):
        p = await self.product('Beans')
        await self.sale('1', [(p, '2', '10', None)], connected=True)
        await self.sale('1-R', [], amount='5', status='returned', connected=True)
        h = await self.head()
        self.assertIsNone(h['profit'])
        self.assertIsNone(h['margin'])
        self.assertTrue(h['profit_incomplete'])
        d = await I.dashboard(str(self.org), 30)
        for part in ('series', 'top_products', 'channels'):
            self.assertIsNone(d[part][0]['profit'], part)
        self.assertIsNone(d['top_products'][0]['margin'])
        self.assertIsNone(d['categories'][0]['margin'])
        row = (await W.products(ctx=self.ctx))['items'][0]
        self.assertEqual((row['margin'], row['profit30'], row['cost_known']), (None, None, False))
        one = await W.product(str(p), self.ctx)
        self.assertEqual((one['margin30'], one['profit30'], one['cost_known']), (None, None, False))

    async def test_the_margin_covers_only_what_can_be_costed(self):
        known, unknown = await self.product('Known', cost='6'), await self.product('Unknown')
        await self.sale('1', [(known, '1', '10', '6'), (unknown, '1', '30', None)], tax='6.4')
        h = await self.head()
        self.money(h['net_sales'], '40.000')
        self.money(h['profit'], '4.000')
        self.money(h['margin'], '40.000')
        self.money(h['revenue_without_cost'], '30.000')
        self.assertEqual(h['cost_coverage_pct'], 50.0)

    async def test_goods_given_away_below_cost_still_show_as_a_loss(self):
        p = await self.product('Milk', cost='12')
        await self.sale('1', [(p, '1', '10', '12')])
        h = await self.head()
        self.money(h['profit'], '-2.000')
        self.money(h['margin'], '-20.000')

    async def test_a_window_with_no_sales_is_a_plain_zero(self):
        h = await self.head()
        self.assertEqual((h['profit'], h['profit_incomplete']), (0, False))


class EveryPageSaysTheSame(MoneyCase):
    async def stock_up(self):
        a, b = await self.product('Beans', cost='6'), await self.product('Cups')
        await self.sale('t', [(a, '2', '10', '6')], tax='3.2')                          # today
        await self.sale('y', [(a, '12', '10', '6'), (b, '3', '4', None)], days_ago=1, tax='21.12', inside=True)
        await self.sale('o', [(a, '5', '10', '6')], days_ago=30)                        # one day too old
        await self.sale('r', [(b, '1', '4', None)], days_ago=2, status='returned', connected=True)
        return a, b

    async def test_the_list_and_the_product_page_count_the_same_units(self):
        a, _ = await self.stock_up()
        row = next(r for r in (await W.products(ctx=self.ctx))['items'] if str(r['id']) == str(a))
        one = await W.product(str(a), self.ctx)
        self.assertEqual((D(str(row['sold30'])), D(str(one['sold30']))), (D(14), D(14)))
        self.money(row['revenue30'], '140.000')
        self.money(one['revenue30'], '140.000')
        self.assertEqual(float(row['margin']), 40.0)
        self.assertEqual(one['window']['end'], self.today.isoformat())

    async def test_dashboard_products_branches_and_reports_add_up_to_one_figure(self):
        await self.stock_up()
        want = D('148.000')                                 # 20 + 120 + 12 - 4
        d = await I.dashboard(str(self.org), 30)
        self.money(d['kpis']['net_sales'], want)
        for part in ('series', 'top_products', 'categories', 'channels', 'branches', 'payments'):
            self.money(sum(D(str(r['revenue'])) for r in d[part]), want)
        self.money(sum(D(str(r['revenue30'])) for r in (await W.products(ctx=self.ctx))['items']), want)
        self.money(sum(D(str(r['revenue30'])) for r in (await W.branches(ctx=self.ctx))['items']), want)
        f = await self.filters()
        for rid, key in (('business_overview', 'net_sales'), ('sales_performance', 'net_sales'),
                         ('profitability', 'revenue'), ('branch_performance', 'net_sales'),
                         ('sales_channels', 'net_sales'), ('employee_performance', 'revenue')):
            doc = await B.BUILDERS[rid](str(self.org), f)
            self.money(next(k.value for k in doc.kpis if k.key == key), want)

    async def filters(self):
        return await F.resolve(self.ctx.org_id, preset="last_30", compare="none")

    async def test_every_report_opens_for_a_shop_with_no_costs(self):
        p = await self.product('Beans')
        await self.sale('1', [(p, '2', '10', None)], tax='3.2', connected=True)
        for rid, build in B.BUILDERS.items():
            with self.subTest(rid):
                doc = (await build(str(self.org), await self.filters()))
                self.assertTrue(doc.summary)
                for k in doc.kpis:
                    if k.key in ('gross_profit', 'margin', 'cogs'):
                        self.assertIsNone(k.value, k.key)


class AForecastNeedsAHistory(MoneyCase):
    async def test_a_few_busy_days_are_not_a_forecast(self):
        p = await self.product('Beans')
        for n in range(3):
            await self.sale(f's{n}', [(p, '8', '10', None)], days_ago=n + 1)
        f = await I.forecast(str(self.org), product_id=str(p))
        self.assertFalse(f['sufficient'])
        self.assertIsNone(f['next30_qty'])
        self.assertEqual(f['forecast'], [])
        self.assertEqual((f['basis']['selling_days'], f['basis']['history_days']), (3, 3))
        self.assertEqual(sum(D(str(x['q'])) for x in f['actual']), D(24))

    async def test_a_steady_month_is(self):
        p = await self.product('Beans', cost='6')
        for n in range(35):
            await self.sale(f's{n}', [(p, '2', '10', '6')], days_ago=n + 1)
        f = await I.forecast(str(self.org), product_id=str(p))
        self.assertTrue(f['sufficient'])
        self.assertGreater(f['next30_qty'], 0)
        self.assertEqual(len([x for x in f['forecast'] if x['d'] > f['today']]), 90)

    async def test_the_reorder_plan_says_how_much_it_rests_on(self):
        p = await self.product('Beans')
        await self.pool.execute("insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,1)",
                                self.org, self.branch, p)
        await self.sale('1', [(p, '20', '10', None)], days_ago=3)
        plan = await I.reorder(str(self.org))
        self.assertEqual((plan['sufficient'], plan['history_days'], plan['lines_without_cost']), (False, 1, 1))


class AReorderLevelIsTheWholeShops(MoneyCase):
    """Three branches once each ordered the full level, three times what was needed."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.item = await self.product('Phone', cost='100', price='150')
        await self.pool.execute('update products set reorder_level=30 where id=$1', self.item)
        self.first = self.branch
        self.second = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Second') returning id", self.org)
        # 28 units each over the 28 days the plan reads: one a day per branch.
        for n, branch in enumerate((self.first, self.second)):
            self.branch = branch
            for week in range(4):
                await self.sale(f'P{n}{week}', [(self.item, '7', '150', '100')], days_ago=week * 7)

    async def stock(self, first, second):
        await self.pool.execute('delete from inventory_levels where product_id=$1', self.item)
        for branch, q in ((self.first, first), (self.second, second)):
            await self.pool.execute('insert into inventory_levels(org_id,branch_id,product_id,quantity) '
                                    'values($1,$2,$3,$4)', self.org, branch, self.item, D(q))
        db.cache_clear()

    async def test_each_branch_orders_its_share_and_the_shop_orders_it_once(self):
        await self.stock('10', '10')
        plan = await I.reorder(str(self.org))
        lines = plan['groups'][0]['lines']
        # Up to one and a half times the level, 45 for the shop, 20 already here:
        # 13 for each branch once rounded up, never 35 for each.
        self.assertEqual([l['suggested_qty'] for l in lines], [13, 13])

    async def test_low_stock_is_one_product_in_the_report_and_in_the_alert(self):
        from app.routers.insights import _evaluate
        from app.services.reports import queries as Q
        rule = {'metric': 'stock_below_reorder', 'operator': '>', 'threshold': 0}
        for stock, low in ((('20', '20'), 0), (('15', '15'), 1)):
            await self.stock(*stock)
            self.assertEqual((await Q.inventory_summary(str(self.org)))['lines_low'], low)
            self.assertEqual(await Q.inventory_count(str(self.org), kind='low'), low * 2)
            self.assertEqual((await _evaluate(str(self.org), rule))['current'], low)


class TheDiscountAlertSeesEveryDiscount(MoneyCase):
    async def test_a_till_that_discounts_its_lines_is_counted(self):
        from app.routers.insights import _evaluate
        p = await self.product('Tea', cost='1')
        await self.sale('D1', [(p, '1', '10', '1', '2')], connected=True)
        r = await _evaluate(str(self.org), {'metric': 'discount_rate_pct', 'operator': '>', 'threshold': 5})
        self.assertEqual(float(r['current']), 20.0)

    async def test_the_arabic_finding_names_a_cashier_with_only_an_english_name(self):
        when = dt.datetime.combine(self.today, dt.time(0, 5), dt.timezone(dt.timedelta(hours=3)))
        for name, discount in (('Issam', 1), ('Rawan', 0), ('Ghada', 0)):
            eid = await self.pool.fetchval(
                "insert into employees(org_id,branch_id,full_name) values($1,$2,$3) returning id", self.org, self.branch, name)
            await self.pool.execute(
                """insert into sales(org_id,branch_id,employee_id,invoice_number,sold_at,subtotal,discount,total)
                   select $1,$2,$3,$4||n,$5,10,$6::numeric,10-$6::numeric from generate_series(1,60) n""",
                self.org, self.branch, eid, name, when, D(discount))
        db.cache_clear()
        found = [x for x in (await I.leaks(str(self.org))) if x['kind'] == 'cashier_anomaly']
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0]['title_ar'].startswith('Issam ('), found[0]['title_ar'])


class APriceIsComparedWithItsCostBeforeTax(MoneyCase):
    """A phone at 339 with tax that cost 315 lost 23 on every sale, and nothing said so."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.phone = await self.product('Phone', cost='315', price='339')
        self.case = await self.product('Case', cost='2', price='5.8')
        self.free = await self.product('Gift', cost='0', price='5')
        await self.pool.execute('update products set tax_rate=16')
        # The tax is inside the price: 339 paid, 46.759 of it the state's.
        for n, (p, price, cost) in enumerate(((self.phone, '339', '315'), (self.case, '5.8', '2'), (self.free, '5', '0'))):
            s = await self.sale(f'T{n}', [(p, '1', price, cost)])
            await self.pool.execute('update sales set tax=round(total - total/1.16, 3), subtotal=total, discount=0 where id=$1', s)
        db.cache_clear()

    async def test_every_page_warns_about_the_same_product(self):
        import datetime as dt
        from types import SimpleNamespace
        from app.routers import workspace as W
        from app.services.reports import queries as Q
        org = str(self.org)
        leak = next(l for l in await I.leaks(org) if l['kind'] == 'below_cost')
        self.assertEqual([i['name'] for i in leak['items']], ['Phone'])
        self.assertAlmostEqual(float(leak['items'][0]['loss_90d']), 22.76, places=2)
        today = dt.date.today()
        rows = await Q.below_cost(org, today - dt.timedelta(days=5), today + dt.timedelta(days=1))
        self.assertEqual([(r['name'], round(float(r['avg_price']), 1)) for r in rows], [('Phone', 292.2)])
        listed = await W.products(None, None, 'below_cost', SimpleNamespace(org_id=org))
        self.assertEqual([r['name'] for r in listed['items']], ['Phone'])

    async def test_a_list_margin_leaves_the_tax_out_and_needs_a_cost(self):
        from types import SimpleNamespace
        from app.routers import workspace as W
        await self.pool.execute('delete from sales where org_id=$1', self.org)
        db.cache_clear()
        got = {r['name']: r['margin'] for r in (await W.products(None, None, None, SimpleNamespace(org_id=str(self.org))))['items']}
        self.assertEqual({k: None if v is None else float(v) for k, v in got.items()}, {'Phone': -7.8, 'Case': 60.0, 'Gift': None})

    async def test_a_till_that_keeps_tax_beside_the_price_is_not_taxed_twice(self):
        tea = await self.product('Tea', cost='9.5', price='10')
        s = await self.sale('B1', [(tea, '1', '10', '9.5')], connected=True)
        await self.pool.execute('update sales set subtotal=10, discount=0, tax=1.6, total=11.6 where id=$1', s)
        db.cache_clear()
        leak = next(l for l in await I.leaks(str(self.org)) if l['kind'] == 'below_cost')
        self.assertEqual([i['name'] for i in leak['items']], ['Phone'])


class ProductTotalsCase(MoneyCase):
    """Best sellers and the product report add up by product before naming it."""

    async def test_best_sellers_and_the_report_agree_with_the_hand_count(self):
        from app.services.reports import queries as Q
        org = str(self.org)
        rice, soap = await self.product('Rice', cost='6'), await self.product('Soap')
        category = await self.pool.fetchval("insert into categories(org_id,name) values($1,'Grains') returning id", self.org)
        await self.pool.execute('update products set category_id=$2 where id=$1', rice, category)
        await self.sale('P1', [(rice, '2', '10', '6'), (soap, '4', '5', None)], discount='4')
        await self.sale('P2', [(rice, '1', '10', '6')], status='returned')
        await self.sale('P3', [(rice, '3', '10', '6')], status='void')
        # A line whose product was deleted keeps its money but has no name to list.
        gone = await self.sale('P4', [(soap, '1', '7', None)])
        await self.pool.execute('update sale_items set product_id=null where sale_id=$1', gone)
        db.cache_clear()
        # P1: 40 of goods less 4, so each product keeps 18. One rice came back at 10.
        want = {'Rice': (1, 8, 2), 'Soap': (4, 18, None)}
        day = self.today
        top = (await I.dashboard(org, 7, None, day, day))['top_products']
        report = await Q.products(org, day, day)
        for rows in (top, report):
            got = {r['name']: tuple(None if r[k] is None else round(float(r[k]), 3) for k in ('qty', 'revenue', 'profit'))
                   for r in rows}
            self.assertEqual(got, want)
            self.assertEqual([r['name'] for r in rows], ['Soap', 'Rice'])
        self.assertEqual({r['name']: r['category'] for r in report}, {'Rice': 'Grains', 'Soap': None})
        self.assertEqual([r['name'] for r in await Q.products(org, day, day, order='name')], ['Rice', 'Soap'])

    async def test_products_are_named_only_after_the_lines_are_added_up(self):
        from unittest import mock
        from app.services.reports import queries as Q
        seen, real = [], db.fetch

        async def watch(sql, *args):
            seen.append(' '.join(sql.split()))
            return await real(sql, *args)

        with mock.patch.object(db, 'fetch', watch):
            await I.dashboard(str(self.org), 7)
            await Q.products(str(self.org), self.today, self.today)
        named = [q for q in seen if q.startswith('select p.id, p.name, p.name_ar') and 'from sale_items' in q]
        self.assertEqual(len(named), 2)
        for q in named:
            self.assertLess(q.index('group by 1)'), q.index('join products'))


class BoughtTogetherCase(MoneyCase):
    """25 shared receipts are enough at any size of shop, which is what the page says."""

    async def test_a_busy_shop_still_sees_its_pairs(self):
        a, b, c, d = [await self.product(n) for n in ('Pasta', 'Sauce', 'Milk', 'Bread')]
        when = dt.datetime.combine(self.today, dt.time(0, 5), dt.timezone(dt.timedelta(hours=3)))
        baskets = [(a, b)] * 30 + [(c, d)] * 30 + [(c,)] * 1500 + [(d,)] * 1500
        ids = [r['id'] for r in await self.pool.fetch(
            """insert into sales(org_id,branch_id,invoice_number,sold_at,subtotal,total)
               select $1,$2,'M'||n,$3,1,1 from generate_series(1,$4::int) n returning id""",
            self.org, self.branch, when, len(baskets))]
        await self.pool.executemany(
            """insert into sale_items(org_id,sale_id,product_id,quantity,unit_price,unit_cost,line_total)
               values($1,$2,$3,1,1,0,1)""",
            [(self.org, sid, p) for sid, basket in zip(ids, baskets) for p in basket])
        db.cache_clear()
        found = await I.basket(str(self.org), 60)
        self.assertEqual(found['coverage']['threshold'], 25)
        # Milk and bread share as many receipts, but no more than chance would give.
        self.assertEqual([{p['a_name'], p['b_name']} for p in found['pairs']], [{'Pasta', 'Sauce'}])


class NewCustomersCase(MoneyCase):
    """New means a first purchase in the last 30 days, however recently the file was imported."""

    async def test_an_imported_history_does_not_make_everyone_new(self):
        async def customer(name, *days_ago):
            cid = await self.pool.fetchval("insert into customers(org_id,full_name) values($1,$2) returning id", self.org, name)
            for n in days_ago:
                when = dt.datetime.combine(self.today - dt.timedelta(n), dt.time(0, 5), dt.timezone(dt.timedelta(hours=3)))
                await self.pool.execute(
                    """insert into sales(org_id,branch_id,customer_id,invoice_number,sold_at,subtotal,total)
                       values($1,$2,$3,$4,$5,1,1)""", self.org, self.branch, cid, f"{name}-{n}", when)
        await customer('Old', 80, 5)
        await customer('First', 5, 0)
        await customer('Never')
        db.cache_clear()
        found = await I.rfm(str(self.org))
        self.assertEqual({c['full_name']: c['segment'] for c in found['customers']},
                         {'Old': 'regular', 'First': 'new', 'Never': 'awaiting'})
        # The customer report counts the same way: Old bought before the last 30 days.
        month = await Q.customer_totals(str(self.org), self.today - dt.timedelta(29), self.today)
        self.assertEqual((month['known'], month['new_customers']), (2, 1))


class StockAgeCase(MoneyCase):
    """How long stock has sat is read from what happened to it, not from the day its file was imported."""

    async def found(self, kind):
        db.cache_clear()
        return [f for f in await I.leaks(str(self.org)) if f['kind'] == kind]

    async def test_old_stock_from_a_file_uploaded_today_is_dead_stock(self):
        old, bought, fresh = await self.product('Old', cost='3'), await self.product('Bought', cost='4'), await self.product('Fresh', cost='5')
        await self.sale('o', [(old, '1', '5', '3')], days_ago=90)
        await self.sale('f', [(fresh, '1', '8', '5')], days_ago=10)
        await self.purchase('Dairy', bought, '4', days_ago=90)
        for p in (old, bought, fresh):
            await self.pool.execute("insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,20)", self.org, self.branch, p)
        f, = await self.found('dead_stock')
        self.assertEqual(sorted(i['name'] for i in f['items']), ['Bought', 'Old'])
        self.assertEqual(f['amount_jod'], 140.0)
        rows = await Q.slow_movers(str(self.org), await I.data_end(str(self.org)))
        self.assertEqual(sorted(r['name'] for r in rows), ['Bought', 'Old'])     # the report agrees

    async def test_slow_stock_is_found_behind_fifty_dearer_items_that_sell(self):
        slow = await self.product('Slow', cost='1')
        await self.sale('s', [(slow, '1', '5', '1')], days_ago=90)
        await self.pool.execute("insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,20)", self.org, self.branch, slow)
        for i in range(55):
            p = await self.product(f'Dear {i}', cost='9')
            await self.sale(f'o{i}', [(p, '1', '15', '9')], days_ago=90)
            await self.sale(f'n{i}', [(p, '10', '15', '9')], days_ago=5)
            await self.pool.execute("insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,20)", self.org, self.branch, p)
        rows = await Q.slow_movers(str(self.org), await I.data_end(str(self.org)))
        self.assertEqual([(r['name'], r['value']) for r in rows], [('Slow', 20.0)])

    async def purchase(self, supplier, product, cost, *, days_ago, end=None):
        sup = await self.pool.fetchval("select id from suppliers where org_id=$1 and name=$2", self.org, supplier) or await self.pool.fetchval(
            "insert into suppliers(org_id,name) values($1,$2) returning id", self.org, supplier)
        when = dt.datetime.combine((end or self.today) - dt.timedelta(days_ago), dt.time(0, 0), dt.timezone(dt.timedelta(hours=3)))
        pid = await self.pool.fetchval("insert into purchases(org_id,supplier_id,ordered_at) values($1,$2,$3) returning id", self.org, sup, when)
        await self.pool.execute("insert into purchase_items(org_id,purchase_id,product_id,quantity,unit_cost,line_total) values($1,$2,$3,10,$4::numeric,$4::numeric*10)",
                                self.org, pid, product, D(cost))

    async def test_a_dear_order_on_the_first_day_of_the_window_counts(self):
        """Midnight in Amman is still yesterday in UTC, which dropped that day's orders."""
        p = await self.product('Milk', cost='1')
        await self.sale('s', [(p, '1', '2', '1')], days_ago=1)
        end = await I.data_end(str(self.org))
        await self.purchase('Dairy', p, '1.0', days_ago=100, end=end)
        await self.purchase('Dairy', p, '1.5', days_ago=45, end=end)
        f, = await self.found('supplier_price')
        self.assertEqual(f['items'][0]['extra_45d'], 5.0)      # 10 units, half a dinar more each


    async def test_expiry_is_counted_from_today_even_when_sales_have_paused(self):
        from app.routers.insights import _evaluate
        p = await self.product('Milk', cost='2')
        await self.sale('s', [(p, '1', '3', '2')], days_ago=10)
        for days in (7, 14, 15):
            await self.pool.execute("insert into inventory_batches(org_id,branch_id,product_id,quantity,expiry_date) values($1,$2,$3,5,$4)",
                                    self.org, self.branch, p, self.today + dt.timedelta(days))
        r = await _evaluate(str(self.org), {'metric': 'expiring_items', 'operator': '>', 'threshold': 0})
        self.assertEqual((r['current'], r['triggered']), (1, True))
        f, = await self.found('expiring')
        self.assertEqual(f['amount_jod'], 20.0)


class BasketsAndGoalsCase(MoneyCase):
    async def test_a_branch_basket_is_the_average_ticket_like_the_shops(self):
        p = await self.product('Tea', cost='1')
        await self.sale('a', [(p, '1', '10', '1')])
        await self.sale('b', [(p, '1', '20', '1')])
        await self.sale('r', [(p, '1', '10', '1')], status='returned', connected=True)
        d = await I.dashboard(str(self.org), 30)
        card = next(b for b in d['branches'] if str(b['id']) == str(self.branch))
        page = next(b for b in (await W.branches(ctx=self.ctx))['items'] if str(b['id']) == str(self.branch))
        self.assertEqual((float(d['kpis']['basket']), float(card['basket']), float(page['basket'])), (15.0, 15.0, 15.0))

    async def test_the_dashboard_and_the_goals_screen_expect_the_same_month(self):
        from app.routers import insights as R
        p = await self.product('Tea', cost='1')
        await self.sale('a', [(p, '1', '10', '1')])
        if self.today.day > 1:
            await self.sale('y', [(p, '1', '90', '1')], days_ago=1)
        await self.pool.execute("insert into goals(org_id,branch_id,period_month,target) values($1,$2,$3,500)",
                                self.org, self.branch, self.today.replace(day=1))
        db.cache_clear()
        home, = (await I.dashboard(str(self.org), 30))['goals']
        page, = await R.goals(ctx=self.ctx)
        self.assertEqual(float(home['pace']), float(page['pace']))
        self.assertNotIn('today_so_far', home)


class CustomerPageCase(MoneyCase):
    async def test_a_customer_goes_back_to_the_first_purchase_not_to_the_import(self):
        p = await self.product('Tea', cost='1')
        cid = await self.pool.fetchval("insert into customers(org_id,full_name,first_seen) values($1,'Dana',$2) returning id", self.org, self.today)
        await self.sale('a', [(p, '1', '10', '1')], days_ago=200)
        await self.sale('b', [(p, '1', '10', '1')])
        await self.pool.execute("update sales set customer_id=$2 where org_id=$1", self.org, cid)
        c = await W.customer(str(cid), self.ctx)
        self.assertEqual(str(c['first_visit']), (self.today - dt.timedelta(200)).isoformat())


class AnotherServerCopySeesTheChange(MoneyCase):
    """Production, Dec 2026: right after an import the dashboard showed the day's figures from before it."""
    async def test_a_change_made_elsewhere_ends_the_cached_figures(self):
        rice = await self.product('Rice', '5')
        await self.sale('A-1', [(rice, 1, 10, 5)])
        self.assertEqual((await I.dashboard(self.org, 30))["kpis"]["revenue"], 10)
        # Another copy imports: this one's cache_clear() is never called (sale() calls it, so put it back).
        kept = dict(db._cache), dict(db._versions)
        await self.sale('A-2', [(rice, 2, 10, 5)])
        db._cache.update(kept[0]), db._versions.update(kept[1])
        self.assertEqual((await I.dashboard(self.org, 30))["kpis"]["revenue"], 10)
        await db.audit(self.org, None, "cleaning.applied", "upload", "x", {})
        db._versions.clear()  # the two seconds a version is remembered for
        self.assertEqual((await I.dashboard(self.org, 30))["kpis"]["revenue"], 30)

    async def test_another_shops_change_leaves_these_figures_cached(self):
        rice = await self.product('Rice', '5')
        await self.sale('A-1', [(rice, 1, 10, 5)])
        first = await I.dashboard(self.org, 30)
        other = await self.pool.fetchval("insert into organizations(name,slug) values('Other','other-'||gen_random_uuid()) returning id")
        await db.audit(other, None, "cleaning.applied", "upload", "x", {})
        db._versions.clear()
        self.assertIs(await I.dashboard(self.org, 30), first)


class WhatIsStillOnTheShelf(MoneyCase):
    """A connected till lowers the stock, not the delivery the expiry date came with."""

    async def stocked(self, name, delivered, on_shelf, days=5):
        p = await self.product(name, cost='2')
        await self.pool.execute(
            "insert into inventory_batches(org_id,branch_id,product_id,quantity,expiry_date) values($1,$2,$3,$4,$5)",
            self.org, self.branch, p, D(delivered), self.today + dt.timedelta(days=days))
        if on_shelf is not None:
            await self.pool.execute(
                "insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,$4)",
                self.org, self.branch, p, D(on_shelf))
        db.cache_clear()
        return p

    async def expiring(self):
        return {x['name']: x for x in await Q.expiring_batches(str(self.org), self.today, 30)}

    async def test_units_already_sold_are_not_about_to_expire(self):
        from app.routers.insights import _evaluate
        some = await self.stocked('Labneh', '18', '17')
        gone = await self.stocked('Sold out', '6', '0')
        await self.stocked('Never counted', '4', None)
        more = await self.stocked('Topped up', '5', '9')
        report = await self.expiring()
        self.assertEqual({k: float(v['quantity']) for k, v in report.items()},
                         {'Labneh': 17, 'Never counted': 4, 'Topped up': 5})
        self.money(report['Labneh']['value'], '34')
        leaks = [f for f in await I.leaks(str(self.org)) if f['kind'] == 'expiring']
        self.assertEqual(sorted(float(i['quantity']) for i in leaks[0]['items']), [4, 5, 17])
        rule = await _evaluate(str(self.org), {'metric': 'expiring_items', 'operator': '>', 'threshold': 0})
        self.assertEqual(rule['current'], 3)
        listed = {str(r['id']): r['next_expiry'] for r in (await W.products(ctx=self.ctx))['items']}
        self.assertIsNone(listed[str(gone)])
        self.assertIsNotNone(listed[str(some)])
        self.assertEqual([float(b['quantity']) for b in (await W.product(str(some), self.ctx))['batches']], [17])
        self.assertEqual((await W.product(str(gone), self.ctx))['batches'], [])
        self.assertEqual([float(b['quantity']) for b in (await W.product(str(more), self.ctx))['batches']], [5])


class ASplitPaymentShowsItsParts(MoneyCase):
    async def paid(self, no, method, parts):
        p = await self.product(no, cost='1')
        sid = await self.sale(no, [(p, '1', '12.050', '1')], connected=True)
        await self.pool.execute("update sales set payment_method=$2 where id=$1", sid, method)
        for i, (m, a) in enumerate(parts):
            await self.pool.execute(
                """insert into pos_sale_payments(org_id,connection_id,sale_id,seq,source_type,method,amount)
                   values($1,$2,$3,$4,$5,$6,$7)""", self.org, self.conn, sid, i, 'X', m, D(a))
        return (await W.sale(str(sid), self.ctx))['payments']

    async def test_cash_and_card_on_one_receipt(self):
        parts = await self.paid('split', 'mixed', [('cash', '5'), ('card', '7.050')])
        self.assertEqual([(x['method'], float(x['amount'])) for x in parts], [('card', 7.05), ('cash', 5.0)])

    async def test_one_method_needs_no_parts(self):
        self.assertEqual(await self.paid('one', 'card', [('card', '7'), ('card', '5.050')]), [])

    async def test_every_method_a_source_can_state_has_a_name(self):
        from app.services.pos import model
        self.assertEqual(sorted(model.VALID_PAYMENTS - set(B.PAYMENT_LABELS)), [])


class ABranchGrowsByTheSameAmountOnEveryPage(MoneyCase):
    """Thirty days against the thirty before them: no day in both, none in neither."""

    async def grown(self, **days_ago):
        p = await self.product('Tea', cost='1')
        for no, (ago, price) in days_ago.items():
            await self.sale(no, [(p, '1', price, '1')], days_ago=ago)
        page = {b['name']: b['growth'] for b in (await W.branches(ctx=self.ctx))['items']}
        dash = {b['name']: b['growth'] for b in (await I.dashboard(str(self.org), 30))['branches']}
        self.assertEqual(page['Till'], dash['Till'])
        return page['Till']

    async def test_the_day_before_the_window_is_in_the_comparison(self):
        self.assertEqual(await self.grown(now=(0, '100'), eve=(30, '80')), 25.0)

    async def test_both_ends_of_both_windows(self):
        self.assertEqual(await self.grown(now=(0, '60'), first=(29, '60'), eve=(30, '50'), last=(59, '50'),
                                          older=(60, '900')), 20.0)

    async def test_nothing_to_compare_with_is_not_a_percentage(self):
        self.assertIsNone(await self.grown(now=(0, '100')))
