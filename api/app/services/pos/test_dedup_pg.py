"""Cross-source identity, inventory authority and the cost policy on real PostgreSQL.

Two connections in one business, the real pipeline, real transactions. What is
being proved here is not that the happy path works but that the dangerous paths
do not: that revenue is never counted twice, that a sale is never silently
merged on weak evidence, that a non-authoritative source cannot move the stock
of record, and that an unknown cost is recorded as unknown rather than as zero.
"""

import datetime as dt
import uuid
from decimal import Decimal

from app.services.pos import dedup, identity, jobs, model, pipeline
from app.services.pos.pg_support import ConnectPostgresCase

WHEN = dt.datetime(2026, 5, 4, 12, 0, tzinfo=dt.timezone.utc)
WOO_STORE = 'https://shop.example.test'
TILL_STORE = 'store-till-1'


def line(sku='SOAP-1', qty='2', price='9.000', cost='4.000', cost_known=True):
    return model.SaleLine(product=model.ProductRef(name='Olive soap', sku=sku),
                          quantity=Decimal(qty), unit_price=Decimal(price),
                          unit_cost=Decimal(cost), cost_known=cost_known)


def sale_event(external_id, *, store, when=WHEN, lines=None, invoice=None,
               phone='0790000000', email='dana@example.com', discount='0'):
    payload = model.Sale(external_id=external_id, invoice_number=invoice or external_id,
                         occurred_at=when, lines=lines or [line()], store_id=store,
                         customer_phone=phone, customer_email=email,
                         discount=Decimal(discount), branch=None)
    return model.Event(type=model.EVENT_SALE, external_id=external_id,
                       occurred_at=when, payload=payload)


class TwoSourceCase(ConnectPostgresCase):
    """One business, a till and an online store, both mapped to one branch."""

    shares_orders = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Main store') returning id", self.org)
        self.product = await self.pool.fetchval(
            """insert into products(org_id,name,sku,cost,price)
               values($1,'Olive soap','SOAP-1',4,9) returning id""", self.org)
        await self.pool.execute(
            "insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,100)",
            self.org, self.branch, self.product)
        self.till = self.connection_id
        await self.pool.execute('update pos_connections set config=$2 where id=$1', self.till,
                                self._config(TILL_STORE))
        self.online = await self.pool.fetchval(
            """insert into pos_connections(org_id, provider_code, account_ref, display_name,
                                           status, config)
               values($1,'woocommerce',$2,'Online store','connected',$3) returning id""",
            self.org, WOO_STORE, self._config(WOO_STORE, channel='online'))

    def _config(self, store, *, channel='in_store'):
        return {'channel': channel, 'branch_map': {store: str(self.branch)},
                'store_names': {store: 'Main store'},
                **({'shares_orders': True} if self.shares_orders else {})}

    async def row(self, connection_id):
        return dict(await self.pool.fetchrow(
            'select * from pos_connections where id=$1', connection_id))

    async def apply(self, connection_id, events):
        return await pipeline.apply_events(str(self.org), await self.row(connection_id), events,
                                           audit='pos.test')

    async def counts(self):
        return {t: await self.pool.fetchval(f'select count(*) from {t} where org_id=$1', self.org)
                for t in ('sales', 'sale_items', 'pos_sale_identity', 'pos_conflicts',
                          'pos_sync_errors')}

    async def revenue(self):
        return await self.pool.fetchval(
            "select coalesce(sum(total),0) from sales where org_id=$1 and status='completed'",
            self.org)

    async def stock(self):
        return await self.pool.fetchval(
            'select quantity from inventory_levels where branch_id=$1 and product_id=$2',
            self.branch, self.product)


class DuplicateTests(TwoSourceCase):
    async def test_the_same_order_from_both_systems_is_one_sale_and_one_link(self):
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        first = await self.revenue()
        result = await self.apply(self.till, [sale_event('till-1', store=TILL_STORE)])

        self.assertEqual(result['imported'], 0)
        self.assertEqual(result['skipped'], 1)
        counts = await self.counts()
        self.assertEqual(counts['sales'], 1)
        self.assertEqual(await self.revenue(), first)       # revenue not doubled
        link = await self.pool.fetchrow(
            """select reason, reference_id, status, details from pos_conflicts
               where org_id=$1 and reason='cross_source_duplicate_linked'""", self.org)
        self.assertIsNotNone(link)
        self.assertEqual(link['status'], 'resolved')
        sale_id = await self.pool.fetchval('select id from sales where org_id=$1', self.org)
        self.assertEqual(link['reference_id'], str(sale_id))
        # The duplicate is accounted for, pointing at the sale that does exist.
        self.assertEqual(str(await self.pool.fetchval(
            """select internal_id from pos_source_records
               where org_id=$1 and external_id='till-1'""", self.org)), str(sale_id))

    async def test_a_duplicate_moves_the_stock_only_once(self):
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        after_first = await self.stock()
        await self.apply(self.till, [sale_event('till-1', store=TILL_STORE)])
        self.assertEqual(await self.stock(), after_first)

    async def test_replaying_the_duplicate_adds_nothing_further(self):
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        for _ in range(3):
            await self.apply(self.till, [sale_event('till-1', store=TILL_STORE)])
        counts = await self.counts()
        self.assertEqual(counts['sales'], 1)
        self.assertEqual(counts['pos_sale_identity'], 2)    # one claim, two time buckets
        self.assertEqual(await self.pool.fetchval(
            """select count(*) from pos_conflicts where org_id=$1
               and reason='cross_source_duplicate_linked'""", self.org), 1)

    async def test_a_source_replaying_its_own_sale_is_not_a_duplicate_of_itself(self):
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        self.assertEqual((await self.counts())['sales'], 1)
        self.assertEqual(await self.pool.fetchval(
            """select count(*) from pos_conflicts where org_id=$1
               and reason='cross_source_duplicate_linked'""", self.org), 0)

    async def test_a_link_pointing_at_a_sale_that_is_gone_does_not_swallow_the_order(self):
        """If the first sale were removed, the second is a real sale, not a ghost."""
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        await self.pool.execute('delete from sale_items where org_id=$1', self.org)
        await self.pool.execute('delete from sales where org_id=$1', self.org)
        await self.apply(self.till, [sale_event('till-1', store=TILL_STORE)])
        self.assertEqual((await self.counts())['sales'], 1)


class SeparateSalesTests(TwoSourceCase):
    async def test_two_genuinely_different_orders_of_the_same_total_stay_separate(self):
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        other = sale_event('till-1', store=TILL_STORE,
                           lines=[line(sku='SOAP-1', qty='1', price='18.000')],
                           email='someone@example.com', phone=None)
        await self.apply(self.till, [other])
        counts = await self.counts()
        self.assertEqual(counts['sales'], 2)
        self.assertEqual(await self.revenue(), Decimal('36.000'))

    async def test_a_near_match_is_reviewed_and_both_sales_stand(self):
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        near = sale_event('till-1', store=TILL_STORE,
                          lines=[line(sku='SOAP-1', qty='1', price='18.000')],
                          email='someone@example.com', phone=None)
        await self.apply(self.till, [near])
        row = await self.pool.fetchrow(
            """select kind, reason, status, details from pos_conflicts
               where org_id=$1 and reason='possible_cross_source_duplicate'""", self.org)
        self.assertIsNotNone(row)
        self.assertEqual((row['kind'], row['status']), ('sale', 'open'))
        self.assertEqual((await self.counts())['sales'], 2)      # nothing merged

    async def test_an_hour_apart_is_not_even_a_near_match(self):
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        later = sale_event('till-1', store=TILL_STORE, when=WHEN + dt.timedelta(hours=2),
                           email='someone@example.com', phone=None,
                           lines=[line(sku='SOAP-1', qty='1', price='18.000')])
        await self.apply(self.till, [later])
        self.assertEqual((await self.counts())['pos_conflicts'], 0)
        self.assertEqual((await self.counts())['sales'], 2)

    async def test_a_sale_the_same_source_already_holds_is_not_its_own_near_match(self):
        await self.apply(self.till, [sale_event('till-1', store=TILL_STORE)])
        await self.apply(self.till, [sale_event('till-2', store=TILL_STORE,
                                                email='b@example.com', phone=None,
                                                lines=[line(sku='SOAP-1', qty='1', price='18.000')])])
        self.assertEqual((await self.counts())['pos_conflicts'], 0)


class PolicyOffTests(TwoSourceCase):
    """The default. Nothing is matched, nothing is flagged, both sales stand."""

    shares_orders = False

    async def test_deduplication_is_off_unless_the_owner_turns_it_on(self):
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        await self.apply(self.till, [sale_event('till-1', store=TILL_STORE)])
        counts = await self.counts()
        self.assertEqual(counts['sales'], 2)
        self.assertEqual(counts['pos_sale_identity'], 0)
        self.assertEqual(counts['pos_conflicts'], 0)
        self.assertEqual(await self.revenue(), Decimal('36.000'))


class TenantIsolationTests(TwoSourceCase):
    async def test_another_business_with_the_identical_order_is_untouched(self):
        other_org = await self.pool.fetchval(
            "insert into organizations(name) values('Other shop') returning id")
        self.addAsyncCleanup(self.pool.execute, 'delete from organizations where id=$1', other_org)
        other_branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Their store') returning id", other_org)
        await self.pool.execute(
            """insert into products(org_id,name,sku,cost,price)
               values($1,'Olive soap','SOAP-1',4,9)""", other_org)
        other_conn = await self.pool.fetchval(
            """insert into pos_connections(org_id, provider_code, account_ref, display_name,
                                           status, config)
               values($1,'woocommerce',$2,'Their store','connected',$3) returning id""",
            other_org, 'https://theirs.example.test',
            {'channel': 'online', 'shares_orders': True,
             'branch_map': {'https://theirs.example.test': str(other_branch)}})

        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        await pipeline.apply_events(
            str(other_org), dict(await self.pool.fetchrow(
                'select * from pos_connections where id=$1', other_conn)),
            [sale_event('woo-1', store='https://theirs.example.test')], audit='pos.test')

        # Identical evidence, different business: a real sale each, no link.
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from sales where org_id=$1', other_org), 1)
        self.assertEqual((await self.counts())['sales'], 1)
        self.assertEqual(await self.pool.fetchval(
            """select count(*) from pos_conflicts where org_id=$1
               and reason='cross_source_duplicate_linked'""", other_org), 0)

    async def test_the_identity_table_refuses_a_connection_from_another_business(self):
        other_org = await self.pool.fetchval(
            "insert into organizations(name) values('Other shop') returning id")
        self.addAsyncCleanup(self.pool.execute, 'delete from organizations where id=$1', other_org)
        with self.assertRaises(Exception):
            await self.pool.execute(
                """insert into pos_sale_identity(org_id, fingerprint, sale_id, source_connection_id)
                   values($1,'x:1',null,$2)""", other_org, self.till)


class InventoryAuthorityTests(TwoSourceCase):
    """T4.2 — one source owns a branch's stock; the rest are observers."""

    shares_orders = False

    def balance(self, qty='40'):
        mv = model.InventoryMovement(
            external_id='bal-1', product=model.ProductRef(name='Olive soap', sku='SOAP-1'),
            branch='Main store', delta=Decimal(qty), occurred_at=WHEN, absolute=True)
        return model.Event(type=model.EVENT_INVENTORY, external_id='bal-1',
                           occurred_at=WHEN, payload=mv)

    async def declare(self, connection_id):
        await self.pool.execute(
            """insert into pos_inventory_authority(org_id, branch_id, connection_id)
               values($1,$2,$3) on conflict (org_id, branch_id)
               do update set connection_id=excluded.connection_id""",
            self.org, self.branch, connection_id)

    def _balance_for(self, store):
        ev = self.balance()
        ev.payload.store_id = store
        return ev

    async def test_with_no_authority_declared_every_source_still_writes(self):
        await self.apply(self.till, [self._balance_for(TILL_STORE)])
        self.assertEqual(await self.stock(), Decimal('40.000'))

    async def test_only_the_authority_writes_the_stock_of_record(self):
        await self.declare(self.till)
        ev = self._balance_for(WOO_STORE)
        ev.payload.delta = Decimal('7')
        await self.apply(self.online, [ev])
        self.assertEqual(await self.stock(), Decimal('100.000'))        # untouched

        observed = await self.pool.fetchrow(
            """select quantity, connection_id from pos_inventory_observed
               where org_id=$1 and branch_id=$2""", self.org, self.branch)
        self.assertEqual(observed['quantity'], Decimal('7.000'))
        self.assertEqual(str(observed['connection_id']), str(self.online))

    async def test_the_authority_itself_writes_as_before(self):
        await self.declare(self.till)
        await self.apply(self.till, [self._balance_for(TILL_STORE)])
        self.assertEqual(await self.stock(), Decimal('40.000'))
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_inventory_observed where org_id=$1', self.org), 0)

    async def test_a_sale_from_a_non_authoritative_source_does_not_move_the_stock(self):
        await self.declare(self.till)
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        self.assertEqual(await self.stock(), Decimal('100.000'))
        # The sale is recorded in full all the same: revenue is never withheld.
        self.assertEqual(await self.revenue(), Decimal('18.000'))

    async def test_a_sale_from_the_authority_moves_the_stock(self):
        await self.declare(self.till)
        await self.apply(self.till, [sale_event('till-1', store=TILL_STORE)])
        self.assertEqual(await self.stock(), Decimal('98.000'))

    async def test_a_branch_can_have_only_one_authority(self):
        await self.declare(self.till)
        await self.declare(self.online)
        rows = await self.pool.fetch(
            'select connection_id from pos_inventory_authority where org_id=$1 and branch_id=$2',
            self.org, self.branch)
        self.assertEqual(len(rows), 1)
        self.assertEqual(str(rows[0]['connection_id']), str(self.online))

    async def test_an_observed_balance_never_reaches_a_report(self):
        """Nothing joins pos_inventory_observed to stock, value or profit."""
        await self.declare(self.till)
        ev = self._balance_for(WOO_STORE)
        ev.payload.delta = Decimal('7')
        await self.apply(self.online, [ev])
        self.assertEqual(await self.pool.fetchval(
            """select coalesce(sum(quantity),0) from inventory_levels
               where org_id=$1 and branch_id=$2""", self.org, self.branch), Decimal('100.000'))


class CostPolicyTests(TwoSourceCase):
    """The approved cost_known policy, against the real tables."""

    shares_orders = False

    async def test_a_sale_whose_source_keeps_no_cost_is_recorded_as_unknown(self):
        ev = sale_event('woo-1', store=WOO_STORE,
                        lines=[line(cost='0', cost_known=False)])
        await self.apply(self.online, [ev])
        row = await self.pool.fetchrow(
            'select unit_cost, cost_known, line_total from sale_items where org_id=$1', self.org)
        self.assertFalse(row['cost_known'])
        self.assertEqual(row['unit_cost'], Decimal('0.000'))
        self.assertEqual(row['line_total'], Decimal('18.000'))      # revenue intact

    async def test_an_unknown_cost_never_overwrites_the_product_cost(self):
        """Rule: a source that keeps no cost must not say the cost is zero."""
        ev = sale_event('woo-1', store=WOO_STORE, lines=[line(cost='0', cost_known=False)])
        await self.apply(self.online, [ev])
        self.assertEqual(await self.pool.fetchval(
            'select cost from products where id=$1', self.product), Decimal('4.000'))

    async def test_a_source_that_states_a_cost_is_unaffected(self):
        await self.apply(self.till, [sale_event('till-1', store=TILL_STORE)])
        row = await self.pool.fetchrow(
            'select unit_cost, cost_known from sale_items where org_id=$1', self.org)
        self.assertTrue(row['cost_known'])
        self.assertEqual(row['unit_cost'], Decimal('4.000'))

    async def test_reports_count_an_unknown_cost_as_missing(self):
        from app.services.reports import queries
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE,
                                                  lines=[line(cost='0', cost_known=False)])])
        await self.apply(self.till, [sale_event('till-1', store=TILL_STORE,
                                                when=WHEN + dt.timedelta(hours=3),
                                                email='b@example.com', phone=None)])
        start, end = WHEN.date(), WHEN.date()
        missing = await queries.missing_cost(str(self.org), start, end)
        self.assertEqual(missing['lines_without_cost'], 1)
        self.assertEqual(missing['total_lines'], 2)
        self.assertEqual(missing['revenue_without_cost'], Decimal('18.000'))

    async def test_the_dashboard_says_profit_is_incomplete(self):
        from app.services import insights
        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE,
                                                  lines=[line(cost='0', cost_known=False)])])
        head = await insights.headline(str(self.org), WHEN.date(), WHEN.date())
        self.assertTrue(head['profit_incomplete'])
        self.assertEqual(head['lines_without_cost'], 1)
        self.assertEqual(head['cost_coverage_pct'], 0.0)
        self.assertEqual(head['revenue'], Decimal('18.000'))        # sales still reported

    async def test_a_sale_with_every_cost_known_is_not_called_incomplete(self):
        from app.services import insights
        await self.apply(self.till, [sale_event('till-1', store=TILL_STORE)])
        head = await insights.headline(str(self.org), WHEN.date(), WHEN.date())
        self.assertFalse(head['profit_incomplete'])
        self.assertEqual(head['cost_coverage_pct'], 100.0)


class ExcelProtectionTests(TwoSourceCase):
    """T4.3's guarantees, re-checked under the new paths."""

    async def test_an_excel_owned_sale_is_never_claimed_as_a_duplicate(self):
        sale_id = await self.pool.fetchval(
            """insert into sales(org_id,branch_id,invoice_number,sold_at,subtotal,discount,tax,total,
                                 status,payment_method)
               values($1,$2,'F-1',$3,18,0,0,18,'completed','cash') returning id""",
            self.org, self.branch, WHEN)
        await self.pool.execute(
            """insert into sale_items(org_id,sale_id,product_id,quantity,unit_price,discount,
                                      line_total,unit_cost)
               values($1,$2,$3,2,9,0,18,4)""", self.org, sale_id, self.product)

        await self.apply(self.online, [sale_event('woo-1', store=WOO_STORE)])
        # The file's sale is untouched and still has no owning connection.
        self.assertIsNone(await self.pool.fetchval(
            'select pos_connection_id from sales where id=$1', sale_id))
        self.assertEqual(await self.pool.fetchval(
            'select total from sales where id=$1', sale_id), Decimal('18.000'))
        # And the online order is its own sale: it was never merged into the file's.
        self.assertEqual((await self.counts())['sales'], 2)

    async def test_a_historical_unit_cost_is_never_recomputed(self):
        await self.apply(self.till, [sale_event('till-1', store=TILL_STORE)])
        before = await self.pool.fetchval(
            'select unit_cost from sale_items where org_id=$1', self.org)
        await self.pool.execute('update products set cost=99 where id=$1', self.product)
        await self.apply(self.till, [sale_event('till-2', store=TILL_STORE,
                                                when=WHEN + dt.timedelta(hours=5),
                                                email='b@example.com', phone=None)])
        self.assertEqual(await self.pool.fetchval(
            """select unit_cost from sale_items si join sales s on s.id=si.sale_id
               where si.org_id=$1 and s.invoice_number='till-1'""", self.org), before)


class LeaseFencingTests(TwoSourceCase):
    async def test_a_lease_that_has_moved_on_commits_no_identity(self):
        row = await self.row(self.online)
        row['_queue_lease'] = {'id': str(uuid.uuid4()), 'token': str(uuid.uuid4())}
        with self.assertRaises(jobs.LostLease):
            await pipeline.apply_events(str(self.org), row,
                                        [sale_event('woo-1', store=WOO_STORE)], audit='pos.test')
        counts = await self.counts()
        self.assertEqual(counts['sales'], 0)
        self.assertEqual(counts['pos_sale_identity'], 0)
