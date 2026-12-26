import datetime as dt
from decimal import Decimal

from app.services import insights as I
from app.services.pos import coverage, model, pipeline
from app.services.reports.registry import SPECS

from .test_reports_integration import ANCHOR, ReportsOnRealData

Fixture = type('Fixture', (ReportsOnRealData,),
               {name: None for name in dir(ReportsOnRealData) if name.startswith('test_')})
del ReportsOnRealData


CONNECT_DAY = ANCHOR
EARLIER = ANCHOR - dt.timedelta(days=9)


class EngineParity(Fixture):
    async def _connection(self, provider='woocommerce', *, store='https://shop.example.test',
                          channel='online'):
        org = self.shop['org']
        branch = self.shop['main']
        conn = await self.pool.fetchval(
            """insert into pos_connections(org_id, provider_code, account_ref, display_name,
                                           status, config)
               values($1,$2,$3,'Online store','connected',$4) returning id""",
            org, provider, store,
            {'channel': channel, 'branch_map': {store: str(branch)},
             'store_names': {store: 'Main'}})
        return dict(await self.pool.fetchrow('select * from pos_connections where id=$1', conn))

    def _order(self, external_id='woo-1', *, sku, price='3.000', qty='2', cost_known=False,
               when=None, store='https://shop.example.test'):
        line = model.SaleLine(product=model.ProductRef(name='Online item', sku=sku),
                              quantity=Decimal(qty), unit_price=Decimal(price),
                              unit_cost=Decimal('0'), cost_known=cost_known)
        sale = model.Sale(external_id=external_id, invoice_number=external_id,
                          occurred_at=dt.datetime.combine(when or CONNECT_DAY, dt.time(14, 0),
                                                          dt.timezone.utc),
                          lines=[line], store_id=store,
                          customer_email='online@example.com')
        return model.Event(type=model.EVENT_SALE, external_id=external_id,
                           occurred_at=sale.occurred_at, payload=sale)

    async def _sku_of(self, index=0):
        return await self.pool.fetchval('select sku from products where id=$1',
                                        self.shop['products'][index])

    async def _period_figures(self, **kw):
        out = {}
        for spec in SPECS:
            if not spec.period_scoped:
                continue
            doc = await self.view(spec.id, **kw)
            for k in doc['kpis']:
                out[f'{spec.id}.{k["key"]}'] = (k['value'], k['unavailable'])
        return out

    async def _every_figure(self, *, org=None, **kw):
        out = {}
        for spec in SPECS:
            doc = await self.view(spec.id, **kw)
            for k in doc['kpis']:
                out[f'{spec.id}.{k["key"]}'] = (k['value'], k['unavailable'])
        head = await I.headline(str(org or self.shop['org']),
                                ANCHOR - dt.timedelta(days=29), ANCHOR)
        for key in ('gross_sales', 'revenue', 'returns_value', 'tx', 'discounts', 'gross_profit',
                    'profit', 'units', 'margin', 'basket'):
            out[f'dashboard.{key}'] = head[key]
        return out

    async def test_connect_data_changes_no_figure_in_a_window_it_does_not_touch(self):
        early_from = EARLIER - dt.timedelta(days=2)
        before = await self._period_figures(period='custom', start=early_from, end=EARLIER)
        conn = await self._connection()
        await pipeline.apply_events(str(self.shop['org']), conn,
                                    [self._order(sku=await self._sku_of(0))], audit='pos.test')
        after = await self._period_figures(period='custom', start=early_from, end=EARLIER)
        self.assertEqual(before, after)
        self.assertTrue(before, 'the comparison must actually have read some figures')

    async def test_an_online_sale_is_counted_exactly_once_in_the_window_it_belongs_to(self):
        before = await self._every_figure()
        conn = await self._connection()
        await pipeline.apply_events(str(self.shop['org']), conn,
                                    [self._order(sku=await self._sku_of(0), price='3.000', qty='2')],
                                    audit='pos.test')
        after = await self._every_figure()
        gross_before, gross_after = before['dashboard.gross_sales'], after['dashboard.gross_sales']
        self.assertEqual(Decimal(str(gross_after)) - Decimal(str(gross_before)), Decimal('6.000'))
        self.assertEqual(after['dashboard.tx'] - before['dashboard.tx'], 1)

    async def test_replaying_the_same_order_moves_nothing(self):
        conn = await self._connection()
        ev = self._order(sku=await self._sku_of(0))
        await pipeline.apply_events(str(self.shop['org']), conn, [ev], audit='pos.test')
        once = await self._every_figure()
        for _ in range(2):
            await pipeline.apply_events(str(self.shop['org']), conn, [ev], audit='pos.test')
        self.assertEqual(once, await self._every_figure())

    async def test_every_report_still_renders_with_connect_data_present(self):
        conn = await self._connection()
        await pipeline.apply_events(str(self.shop['org']), conn,
                                    [self._order(sku=await self._sku_of(0))], audit='pos.test')
        for spec in SPECS:
            with self.subTest(spec.id):
                doc = await self.view(spec.id)
                self.assertTrue(doc['kpis'] or doc['sections'])

    async def test_an_unknown_cost_is_reported_as_missing_not_as_pure_margin(self):
        conn = await self._connection()
        await pipeline.apply_events(str(self.shop['org']), conn,
                                    [self._order(sku=await self._sku_of(0), price='3.000', qty='2')],
                                    audit='pos.test')
        head = await I.headline(str(self.shop['org']), ANCHOR - dt.timedelta(days=29), ANCHOR)
        self.assertTrue(head['profit_incomplete'])
        self.assertLess(head['cost_coverage_pct'], 100)

    async def test_a_shop_with_every_cost_recorded_is_never_called_incomplete(self):
        head = await I.headline(str(self.shop['org']), ANCHOR - dt.timedelta(days=29), ANCHOR)
        self.assertFalse(head['profit_incomplete'])
        self.assertEqual(head['cost_coverage_pct'], 100.0)

    async def test_the_profitability_report_still_computes_from_the_cost_it_was_sold_at(self):
        conn = await self._connection()
        await pipeline.apply_events(str(self.shop['org']), conn,
                                    [self._order(sku=await self._sku_of(0), price='3.000', qty='2')],
                                    audit='pos.test')
        row = await self.pool.fetchrow(
            """select si.unit_cost, si.cost_known, si.line_total
               from sale_items si join sales s on s.id=si.sale_id
               where s.org_id=$1 and s.pos_connection_id is not null""", self.shop['org'])
        self.assertFalse(row['cost_known'])
        self.assertEqual(row['unit_cost'], Decimal('0.000'))
        self.assertEqual(await self.pool.fetchval(
            'select cost from products where id=$1', self.shop['products'][0]), Decimal('0.900'))

    async def test_excel_owned_history_is_untouched_by_a_connect_sync(self):
        before = await self.pool.fetch(
            """select s.id, s.total, si.unit_cost from sales s join sale_items si on si.sale_id=s.id
               where s.org_id=$1 and s.pos_connection_id is null order by s.id, si.id""",
            self.shop['org'])
        conn = await self._connection()
        await pipeline.apply_events(str(self.shop['org']), conn,
                                    [self._order(sku=await self._sku_of(0))], audit='pos.test')
        after = await self.pool.fetch(
            """select s.id, s.total, si.unit_cost from sales s join sale_items si on si.sale_id=s.id
               where s.org_id=$1 and s.pos_connection_id is null order by s.id, si.id""",
            self.shop['org'])
        self.assertEqual([dict(r) for r in before], [dict(r) for r in after])

    async def test_cross_source_duplicate_matching_is_off_for_a_shop_that_never_asked(self):
        conn = await self._connection()
        till = await self._connection(provider='loyverse', store='store-1', channel='in_store')
        ev = self._order(sku=await self._sku_of(0))
        await pipeline.apply_events(str(self.shop['org']), conn, [ev], audit='pos.test')
        same = self._order('till-1', sku=await self._sku_of(0), store='store-1')
        await pipeline.apply_events(str(self.shop['org']), till, [same], audit='pos.test')
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from sales where org_id=$1 and pos_connection_id is not null',
            self.shop['org']), 2)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_sale_identity where org_id=$1', self.shop['org']), 0)

    async def test_only_the_branch_authority_writes_the_stock_of_record(self):
        conn = await self._connection()
        till = await self._connection(provider='loyverse', store='store-1', channel='in_store')
        await self.pool.execute(
            """insert into pos_inventory_authority(org_id, branch_id, connection_id)
               values($1,$2,$3)""", self.shop['org'], self.shop['main'], till['id'])
        product = self.shop['products'][0]
        before = await self.pool.fetchval(
            'select quantity from inventory_levels where branch_id=$1 and product_id=$2',
            self.shop['main'], product)
        mv = model.InventoryMovement(
            external_id='bal-1',
            product=model.ProductRef(name='Milk 1L', sku=await self._sku_of(0)),
            branch='Main', delta=Decimal('3'), occurred_at=dt.datetime.combine(
                CONNECT_DAY, dt.time(15, 0), dt.timezone.utc),
            absolute=True, store_id='https://shop.example.test')
        await pipeline.apply_events(
            str(self.shop['org']), conn,
            [model.Event(type=model.EVENT_INVENTORY, external_id='bal-1',
                         occurred_at=mv.occurred_at, payload=mv)], audit='pos.test')
        self.assertEqual(await self.pool.fetchval(
            'select quantity from inventory_levels where branch_id=$1 and product_id=$2',
            self.shop['main'], product), before)
        self.assertEqual(await self.pool.fetchval(
            'select quantity from pos_inventory_observed where org_id=$1 and product_id=$2',
            self.shop['org'], product), Decimal('3.000'))

    async def test_another_business_is_unaffected_by_all_of_it(self):
        other = self.other['org']
        before = await self._every_figure(org=other, ctx=self._ctx(other))
        conn = await self._connection()
        await pipeline.apply_events(str(self.shop['org']), conn,
                                    [self._order(sku=await self._sku_of(0))], audit='pos.test')
        self.assertEqual(before, await self._every_figure(org=other, ctx=self._ctx(other)))

    async def _notes(self, report_id, **kw):
        doc = await self.view(report_id, **kw)
        return ' '.join(n.get('en', '') for n in doc['notes'])

    async def test_every_report_that_shows_profit_says_when_the_cost_is_incomplete(self):
        conn = await self._connection()
        await pipeline.apply_events(str(self.shop['org']), conn,
                                    [self._order(sku=await self._sku_of(0))], audit='pos.test')
        for report_id in ('business_overview', 'profitability', 'branch_performance'):
            with self.subTest(report_id):
                notes = await self._notes(report_id)
                self.assertRegex(notes, r'(?i)incomplete|no (recorded )?cost',
                                 f'{report_id} shows profit without saying the cost is incomplete')

    async def test_a_shop_with_every_cost_recorded_is_warned_about_nothing(self):
        for report_id in ('business_overview', 'profitability', 'branch_performance'):
            with self.subTest(report_id):
                self.assertNotRegex(await self._notes(report_id), r'(?i)profit here is incomplete')

    async def test_the_dashboard_hands_the_screen_the_same_answer(self):
        conn = await self._connection()
        await pipeline.apply_events(str(self.shop['org']), conn,
                                    [self._order(sku=await self._sku_of(0))], audit='pos.test')
        head = await I.headline(str(self.shop['org']), ANCHOR - dt.timedelta(days=29), ANCHOR)
        self.assertTrue(head['profit_incomplete'])
        self.assertIsNotNone(head['cost_coverage_pct'])
        self.assertLess(head['cost_coverage_pct'], 100)

class CoverageDerivation(Fixture):
    async def test_a_woocommerce_link_reports_partial_cost_and_partial_stock(self):
        cov = coverage.data_coverage({'provider_code': 'woocommerce'})
        self.assertEqual(cov['cost'], coverage.PARTIAL)
        self.assertEqual(cov['employees'], coverage.NO)
        self.assertEqual(cov['inventory'], coverage.PARTIAL)
        self.assertEqual(cov['sales'], coverage.YES)
        self.assertEqual(cov['expenses'], coverage.NO)

    async def test_a_loyverse_link_reports_only_what_its_consent_granted(self):
        core = coverage.data_coverage({'provider_code': 'loyverse'},
                                      {'capabilities': {'sales': True, 'catalog': False,
                                                        'inventory': False, 'employees': False}})
        self.assertEqual(core['inventory'], coverage.NO)
        self.assertEqual(core['cost'], coverage.NO)
        full = coverage.data_coverage({'provider_code': 'loyverse'},
                                      {'capabilities': {'sales': True, 'catalog': True,
                                                        'inventory': True, 'employees': True}})
        self.assertEqual(full['inventory'], coverage.YES)
        self.assertEqual(full['cost'], coverage.YES)

    async def test_no_engine_reads_an_unavailable_kind_as_a_zero(self):
        summary = coverage.summary({'provider_code': 'woocommerce', 'status': 'connected',
                                    'last_success_at': dt.datetime.now(dt.timezone.utc),
                                    'config': {'auto_sync': True}})
        self.assertIn('employees', summary['unavailable'])
        self.assertIn('cost', summary['partial'])
        self.assertIn('inventory', summary['partial'])
        self.assertNotIn('percent', str(summary))
        self.assertEqual(summary['updates_by'], 'polling')
