"""WooCommerce money, read back through the engine that reports it.

Every WooCommerce test before this one stopped at the adapter or at the sales
table. That is where three defects hid: each stored row looked right on its own,
and only the platform's net-of-returns rule — `salesnet`, which every report,
dashboard and assistant answer goes through — turned them into wrong money.

    * a refund with lines was stored with the store's negative amounts and then
      negated a second time by that rule, so it ADDED its own value to revenue;
    * a fully refunded order was stored as a return document with no sale to
      return against, so it was subtracted having never been added;
    * a refund stated as an amount only was refused altogether and left to a
      person to resolve, so real money sat outside every total.

The fixture is the QA store's own order set, numbers and all: sixteen orders in
every status WooCommerce can give them, and three refunds — one with lines, two
as amounts only. Expected totals are computed here, in plain arithmetic over the
fixture, the way the store's own reports compute them, and never from the
adapter or from `salesnet`; the point is for two independent calculations to
meet.
"""

import re
from decimal import ROUND_HALF_UP, Decimal

import httpx

from app.services import salesnet
from app.services.pos import pipeline
from app.services.pos.test_woocommerce import STORE
from app.services.pos.test_woocommerce_pg import SyncCase

JOD = Decimal

# --- the catalogue -------------------------------------------------------
def _p(pid, sku, name, price, stock=None):
    return {'id': pid, 'name': name, 'slug': sku.lower(), 'type': 'simple', 'status': 'publish',
            'date_created_gmt': '2026-12-01T08:00:00', 'date_modified_gmt': '2026-12-22T06:00:00',
            'sku': sku, 'global_unique_id': '', 'price': price, 'regular_price': price,
            'sale_price': '', 'manage_stock': stock is not None, 'stock_quantity': stock,
            'stock_status': 'instock', 'backorders': 'no', 'categories': [], 'tags': [],
            'images': [], 'attributes': [], 'variations': [], 'meta_data': []}


PRODUCTS = [
    _p(11, 'BEANS-1KG', 'Arabica beans 1kg', '12.50', 35),
    _p(12, 'TRAIN-1H', 'Barista training hour', '25.00'),
    _p(13, 'CUP-STD', 'Ceramic cup', '4.50', 4),
    _p(14, 'FILT-100', 'Paper filters 100', '3.25', 4),
    _p(15, 'TIN-LTD', 'Limited tin', '19.00'),
    {**_p(16, 'BLEND', 'House blend', '10.50'), 'type': 'variable', 'variations': [17, 18],
     'attributes': [{'id': 1, 'name': 'Grind', 'position': 0, 'visible': True,
                     'variation': True, 'options': ['Whole', 'Fine']}]},
]
VARIATIONS = [
    {'id': 17, 'date_created_gmt': '2026-12-01T08:00:00', 'date_modified_gmt': '2026-12-22T06:00:00',
     'sku': 'BLEND-WHOLE', 'global_unique_id': '', 'price': '10.00', 'regular_price': '10.00',
     'status': 'publish', 'manage_stock': True, 'stock_quantity': 25, 'stock_status': 'instock',
     'attributes': [{'id': 1, 'name': 'Grind', 'option': 'Whole'}], 'meta_data': []},
    {'id': 18, 'date_created_gmt': '2026-12-01T08:00:00', 'date_modified_gmt': '2026-12-22T06:00:00',
     'sku': 'BLEND-FINE', 'global_unique_id': '', 'price': '10.50', 'regular_price': '10.50',
     'status': 'publish', 'manage_stock': False, 'stock_quantity': None, 'stock_status': 'instock',
     'attributes': [{'id': 1, 'name': 'Grind', 'option': 'Fine'}], 'meta_data': []},
]


# --- the orders ----------------------------------------------------------
def _li(iid, pid, sku, name, qty, subtotal, subtotal_tax, total, total_tax, variation_id=0):
    return {'id': iid, 'name': name, 'product_id': pid, 'variation_id': variation_id,
            'quantity': qty, 'tax_class': '', 'subtotal': subtotal, 'subtotal_tax': subtotal_tax,
            'total': total, 'total_tax': total_tax, 'taxes': [], 'meta_data': [], 'sku': sku}


def _o(oid, status, total, tax, lines, *, paid='2026-12-22T13:23:00', inclusive=False,
       shipping=None, refunds=()):
    return {'id': oid, 'number': str(oid), 'status': status, 'currency': 'JOD',
            'date_created_gmt': '2026-12-22T13:22:00',
            'date_paid_gmt': paid, 'date_modified_gmt': '2026-12-22T13:40:00',
            'prices_include_tax': inclusive, 'total': total, 'total_tax': tax,
            'discount_total': '0.00', 'shipping_total': '0.00', 'shipping_tax': '0.00',
            'payment_method': 'cod', 'payment_method_title': 'Cash on delivery',
            'customer_id': 2, 'billing': {}, 'line_items': lines, 'tax_lines': [],
            'shipping_lines': ([] if shipping is None else [shipping]),
            'fee_lines': [], 'coupon_lines': [], 'refunds': list(refunds), 'meta_data': []}


BEANS = dict(pid=11, sku='BEANS-1KG', name='Arabica beans 1kg')
CUP = dict(pid=13, sku='CUP-STD', name='Ceramic cup')

ORDERS = [
    # Paid and completed, tax exclusive.
    _o(21, 'completed', '29.00', '4.00', [_li(1, 11, 'BEANS-1KG', 'Arabica beans 1kg', 2,
                                              '25.00', '4.00', '25.00', '4.00')],
       refunds=[{'id': 37, 'total': '-14.50'}]),
    # Processing but never paid: not revenue.
    _o(22, 'processing', '24.64', '2.39', [_li(3, 11, 'BEANS-1KG', 'Arabica beans 1kg', 1,
                                               '12.50', '2.00', '12.50', '2.00'),
                                           _li(4, 14, 'FILT-100', 'Paper filters 100', 3,
                                               '9.75', '0.39', '9.75', '0.39')], paid=None),
    _o(23, 'completed', '20.88', '2.88', [_li(7, 13, 'CUP-STD', 'Ceramic cup', 4,
                                              '18.00', '2.88', '18.00', '2.88')],
       refunds=[{'id': 35, 'total': '-4.50'}]),
    _o(24, 'completed', '29.00', '4.00', [_li(10, 12, 'TRAIN-1H', 'Barista training hour', 1,
                                              '25.00', '4.00', '25.00', '4.00')]),
    # Shipping: outside the sale, inside the gate.
    _o(25, 'completed', '17.40', '2.40', [_li(12, 11, 'BEANS-1KG', 'Arabica beans 1kg', 1,
                                              '12.50', '2.00', '12.50', '2.00')],
       shipping={'id': 11, 'method_title': 'Flat rate', 'total': '2.50', 'total_tax': '0.40'}),
    _o(26, 'completed', '10.44', '1.44', [_li(14, 13, 'CUP-STD', 'Ceramic cup', 2,
                                              '9.00', '1.44', '9.00', '1.44')]),
    _o(27, 'completed', '36.54', '5.04', [_li(16, 18, 'BLEND-FINE', 'House blend — Fine', 3,
                                              '31.50', '5.04', '31.50', '5.04', variation_id=18)]),
    _o(28, 'pending', '130.50', '18.00', [_li(18, 11, 'BEANS-1KG', 'Arabica beans 1kg', 9,
                                              '112.50', '18.00', '112.50', '18.00')], paid=None),
    _o(29, 'cancelled', '130.50', '18.00', [_li(20, 11, 'BEANS-1KG', 'Arabica beans 1kg', 9,
                                                '112.50', '18.00', '112.50', '18.00')], paid=None),
    _o(30, 'failed', '130.50', '18.00', [_li(22, 11, 'BEANS-1KG', 'Arabica beans 1kg', 9,
                                             '112.50', '18.00', '112.50', '18.00')], paid=None),
    _o(31, 'on-hold', '130.50', '18.00', [_li(24, 11, 'BEANS-1KG', 'Arabica beans 1kg', 9,
                                              '112.50', '18.00', '112.50', '18.00')], paid=None),
    # Fully refunded: a sale that happened, and a refund beside it.
    _o(32, 'refunded', '5.22', '0.72', [_li(27, 13, 'CUP-STD', 'Ceramic cup', 1,
                                            '4.50', '0.72', '4.50', '0.72')], paid=None,
       refunds=[{'id': 33, 'total': '-5.22'}]),
    # A line discount: 9.00 - 8.10.
    _o(36, 'completed', '9.396', '1.296', [_li(29, 13, 'CUP-STD', 'Ceramic cup', 2,
                                               '9.000', '1.44', '8.100', '1.296')],
       paid='2026-12-22T13:32:12'),
    # Tax-inclusive pricing: the shopper's price carries the tax.
    _o(38, 'completed', '12.50', '1.724', [_li(33, 11, 'BEANS-1KG', 'Arabica beans 1kg', 1,
                                               '10.775862', '1.724', '10.775862', '1.724')],
       paid='2026-12-22T13:37:01', inclusive=True),
    _o(39, 'completed', '43.50', '6.00', [_li(35, 11, 'BEANS-1KG', 'Arabica beans 1kg', 3,
                                              '37.50', '6.00', '37.50', '6.00')],
       paid='2026-12-22T14:05:56', inclusive=True),
    _o(40, 'pending', '12.50', '1.724', [_li(37, 11, 'BEANS-1KG', 'Arabica beans 1kg', 1,
                                             '10.775862', '1.724', '10.775862', '1.724')],
       paid=None, inclusive=True),
]

REFUNDS = {
    21: [{'id': 37, 'amount': '14.50', 'total': '-14.50', 'total_tax': '-2.00',
          'date_created_gmt': '2026-12-22T13:32:36', 'reason': 'One bag back',
          'line_items': [_li(31, 11, 'BEANS-1KG', 'Arabica beans 1kg', -1,
                             '-12.50', '-2.00', '-12.50', '-2.00')]}],
    # Amount only: no products named, no quantities, no tax stated.
    23: [{'id': 35, 'amount': '4.50', 'total': '-4.50', 'total_tax': '0.00',
          'date_created_gmt': '2026-12-22T13:23:36', 'reason': 'Goodwill',
          'line_items': []}],
    32: [{'id': 33, 'amount': '5.22', 'total': '-5.22', 'total_tax': '0.00',
          'date_created_gmt': '2026-12-22T13:23:15', 'reason': 'Returned in full',
          'line_items': []}],
}


# --- what the store's own books say, computed here and nowhere else -------
def _q3(value: Decimal) -> Decimal:
    """Three decimals, half up — the platform's one rounding rule for money."""
    return value.quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)


def expected() -> dict:
    """Gross, returns, net and tax straight from the fixture.

    This is deliberately not the adapter's arithmetic and not salesnet's. A sale
    counts when the store took money for it: completed or processing AND paid,
    or refunded, which can only happen to money already taken. Its revenue is
    what the lines came to after discount, plus the tax when the shopper's price
    carried it, because then the price IS the revenue line. Shipping and fees are
    charges, not goods, and sit outside the sale on both sides of this comparison.

    A refund's revenue is the amount the store states less the tax the store
    states on it, so a refund and the sale it reverses are measured alike.
    """
    gross = tax = Decimal('0')
    for o in ORDERS:
        paid = bool(o['date_paid_gmt'])
        if not ((o['status'] in ('completed', 'processing') and paid) or o['status'] == 'refunded'):
            continue
        inclusive = o['prices_include_tax']
        for li in o['line_items']:
            gross += _q3(Decimal(li['total'])
                         + (Decimal(li['total_tax']) if inclusive else Decimal('0')))
            if not inclusive:
                tax += _q3(Decimal(li['total_tax']))
    returns = returns_tax = Decimal('0')
    for rs in REFUNDS.values():
        for r in rs:
            rtax = abs(Decimal(r['total_tax']))
            returns += _q3(abs(Decimal(r['amount'])) - rtax)
            returns_tax += _q3(rtax)
    return {'gross': _q3(gross), 'returns': _q3(returns), 'net': _q3(gross - returns),
            'tax': _q3(tax - returns_tax)}


class EngineCase(SyncCase):
    """The QA store's own orders, imported and then totalled the way reports do."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.products, self.variations = PRODUCTS, VARIATIONS
        self.orders = ORDERS
        await self._import()

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if '/variations' in path:
            self.calls.append((request.method, path))
            return httpx.Response(200, json=self.variations)
        found = re.search(r'/orders/(\d+)/refunds$', path)
        if found:
            self.calls.append((request.method, path))
            return httpx.Response(200, json=REFUNDS.get(int(found.group(1)), []))
        return super().handle(request)

    async def _import(self):
        """Catalogue, then stock, then every order with its refunds — the real
        order, through the pipeline, over the store's own replies."""
        from app.services.pos import woocommerce
        with self.patched():
            # 'initial' is what connecting a shop passes: these two passes are
            # the new shop's first catalogue and stock, not a scheduled sweep.
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog',
                                      trigger='initial')
            await pipeline.run_stream(str(self.org), await self.row(), 'inventory',
                                      trigger='initial')
            adapter = woocommerce.WooCommerceAdapter(
                f'https://{STORE}', 'ck_x', 'cs_y',
                (await self.row())['config'], self.transport)
            events = []
            for o in ORDERS:
                events.extend(adapter._order_events(o, set()))
        self.outcome = await pipeline.apply_events(str(self.org), await self.row(), events)

    async def money(self) -> dict:
        """Gross, returns, net, tax and profit through salesnet's own fragments —
        the very SQL every report, dashboard and assistant answer is built from."""
        row = await self.pool.fetchrow(f"""
            select
              coalesce(sum(case when s.status='completed' then {salesnet.NET_SALE} end),0) gross,
              coalesce(sum(case when s.status='returned'  then {salesnet.NET_SALE} end),0) returns,
              coalesce(sum({salesnet.SIGN} * {salesnet.NET_SALE}),0) net,
              coalesce(sum({salesnet.SIGN} * s.tax),0) tax,
              coalesce(sum({salesnet.SIGN} * {salesnet.SALE_PROFIT}),0) profit,
              count(*) filter (where {salesnet.COUNTED}) counted
            from sales s where s.org_id=$1""", self.org)
        return dict(row)


class TheStoresBooksAndIdraksAgree(EngineCase):
    async def test_gross_net_returns_and_tax_all_match_the_source(self):
        want, got = expected(), await self.money()
        self.assertEqual(got['gross'], want['gross'], 'gross revenue')
        self.assertEqual(got['returns'], want['returns'], 'returns')
        self.assertEqual(got['net'], want['net'], 'net revenue')
        self.assertEqual(got['tax'], want['tax'], 'tax, net of returns')

    async def test_the_figures_are_the_ones_production_was_reconciled_against(self):
        """A second, fixed expectation: if the fixture drifts, this says so."""
        self.assertEqual(expected(), {'gross': Decimal('189.600'), 'returns': Decimal('22.220'),
                                      'net': Decimal('167.380'), 'tax': Decimal('19.376')})

    async def test_every_order_the_store_never_took_money_for_is_absent(self):
        booked = {r['invoice_number'] for r in await self.pool.fetch(
            'select invoice_number from sales where org_id=$1', self.org)}
        self.assertEqual(booked, {'21', '21-R37', '23', '23-R35', '24', '25', '26', '27',
                                  '32', '32-R33', '36', '38', '39'})
        self.assertNotIn('22', booked, 'processing but never paid')
        for unpaid in ('28', '30', '31', '40'):
            self.assertNotIn(unpaid, booked)

    async def test_a_cancelled_order_is_recorded_as_seen_and_counts_nothing(self):
        row = await self.pool.fetchrow(
            "select status from sales where org_id=$1 and invoice_number='29'", self.org)
        self.assertIsNone(row, 'a cancellation of an order never imported books nothing')
        self.assertIsNotNone(await self.pool.fetchrow(
            """select 1 from pos_source_records where org_id=$1 and entity='sales'
                and external_id='29'""", self.org), 'but it is remembered, so it is not re-read')


class ARefundSubtracts(EngineCase):
    async def test_a_refund_with_lines_is_subtracted_not_added(self):
        """The defect: stored negative, negated again by SIGN, so +12.500."""
        row = await self.pool.fetchrow(
            "select subtotal, tax, total, status from sales where org_id=$1 and invoice_number='21-R37'",
            self.org)
        self.assertEqual(row['status'], 'returned')
        self.assertEqual((row['subtotal'], row['tax'], row['total']),
                         (Decimal('12.500'), Decimal('2.000'), Decimal('14.500')))
        contribution = await self.pool.fetchval(
            f"""select {salesnet.SIGN} * {salesnet.NET_SALE} from sales s
                 where s.org_id=$1 and s.invoice_number='21-R37'""", self.org)
        self.assertEqual(contribution, Decimal('-12.500'))

    async def test_a_fully_refunded_order_is_a_sale_and_a_refund_netting_to_the_source(self):
        """The defect: one `returned` row, no completed twin, subtracted having
        never been added. The store's own books show 4.500 sold and 5.220 given
        back, including the tax the refund did not itemise; IDRAK must say the
        same, not round it to a convenient zero."""
        rows = {r['invoice_number']: r for r in await self.pool.fetch(
            """select invoice_number, status, subtotal, tax, total from sales
                where org_id=$1 and invoice_number in ('32','32-R33')""", self.org)}
        self.assertEqual(rows['32']['status'], 'completed')
        self.assertEqual((rows['32']['subtotal'], rows['32']['tax']),
                         (Decimal('4.500'), Decimal('0.720')))
        self.assertEqual(rows['32-R33']['status'], 'returned')
        self.assertEqual(rows['32-R33']['subtotal'], Decimal('5.220'))
        net = await self.pool.fetchval(
            f"""select coalesce(sum({salesnet.SIGN} * {salesnet.NET_SALE}),0) from sales s
                 where s.org_id=$1 and s.invoice_number in ('32','32-R33')""", self.org)
        self.assertEqual(net, Decimal('-0.720'))

    async def test_an_amount_only_refund_subtracts_its_amount_and_nothing_else(self):
        sale = await self.pool.fetchrow(
            """select id, subtotal, discount, tax, total, sold_at from sales
                where org_id=$1 and invoice_number='23-R35'""", self.org)
        self.assertEqual((sale['subtotal'], sale['discount'], sale['tax'], sale['total']),
                         (Decimal('4.500'), Decimal('0.000'), Decimal('0.000'), Decimal('4.500')))
        self.assertEqual(sale['sold_at'].isoformat(), '2026-12-22T13:23:36+00:00')
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from sale_items where sale_id=$1', sale['id']), 0)

    async def test_no_conflict_is_left_for_a_person_to_resolve(self):
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_conflicts where org_id=$1 and status='open'", self.org), 0)
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_sync_errors where org_id=$1 and status='open'", self.org), 0)
        self.assertEqual(self.outcome['failed'], 0)


class AnErrorNobodyCanActOnRetires(EngineCase):
    """The shape production was stuck in: a record imported correctly, once,
    while the error raised against it by an earlier pass stayed open -- and an
    open error holds the whole connection at "update delayed"."""

    async def _open_error(self, external_id, *, event_type='sale', error='unmapped_store'):
        await self.pool.execute(
            """insert into pos_sync_errors(org_id, connection_id, event_type, external_id,
                                           payload, error, status)
               values($1,$2,$3,$4,'{}'::jsonb,$5,'open')""",
            self.org, self.connection['connection_id'], event_type, external_id, error)

    async def _status(self, external_id):
        return await self.pool.fetchval(
            """select status from pos_sync_errors
                where connection_id=$1 and external_id=$2""",
            self.connection['connection_id'], external_id)

    async def test_a_second_pass_over_the_same_order_clears_it(self):
        """Nothing changes in the store. The same order is read again, found
        already correct, and skipped -- and that is exactly the pass that used
        to walk past the error without clearing it."""
        await self._open_error('21')
        self.assertEqual('open', await self._status('21'))
        await self._import()
        self.assertEqual('resolved', await self._status('21'))

    async def test_an_order_the_store_never_had_keeps_its_error(self):
        await self._open_error('9999')
        await self._import()
        self.assertEqual('open', await self._status('9999'))

    async def test_a_question_still_awaiting_an_answer_holds_it_open(self):
        await self._open_error('23', error='needs_review')
        await self.pool.execute(
            """insert into pos_conflicts(org_id, connection_id, event_type, external_id,
                                         kind, reason, status)
               values($1,$2,'sale','23','sale','unmatched_product','open')""",
            self.org, self.connection['connection_id'])
        await self._import()
        self.assertEqual('open', await self._status('23'))

    async def test_the_second_pass_imports_nothing_new(self):
        """The clearing must not come at the price of rewriting the books."""
        before = await self.pool.fetchval('select count(*) from sales where org_id=$1', self.org)
        await self._import()
        self.assertEqual(before, await self.pool.fetchval(
            'select count(*) from sales where org_id=$1', self.org))
        self.assertEqual(0, self.outcome['imported'])


class TheSyncHistorySaysWhyItRan(EngineCase):
    """Every pass files a trigger, and the history is read by the merchant."""

    async def test_a_new_shops_first_catalogue_is_filed_as_initial_not_scheduled(self):
        await self.pool.execute('delete from pos_sync_jobs where connection_id=$1',
                                self.connection['connection_id'])
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog',
                                      trigger='initial')
            await pipeline.run_stream(str(self.org), await self.row(), 'inventory',
                                      trigger='initial')
        rows = await self.pool.fetch(
            """select trigger from pos_sync_jobs where connection_id=$1
                order by started_at""", self.connection['connection_id'])
        self.assertEqual([r['trigger'] for r in rows], ['initial', 'initial'],
                         'connecting started both passes; no scheduler did')

    async def test_a_scheduled_pass_is_still_filed_as_scheduled(self):
        await self.pool.execute('delete from pos_sync_jobs where connection_id=$1',
                                self.connection['connection_id'])
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
        self.assertEqual(await self.pool.fetchval(
            """select trigger from pos_sync_jobs where connection_id=$1
                order by started_at desc limit 1""", self.connection['connection_id']), 'scheduled')


class WhatARefundMustNotDisturb(EngineCase):
    async def test_an_amount_only_refund_moves_no_stock_and_claims_no_cost(self):
        """It names no product, so it must not pretend to know one."""
        for invoice in ('23-R35', '32-R33'):
            sid = await self.pool.fetchval(
                'select id from sales where org_id=$1 and invoice_number=$2', self.org, invoice)
            self.assertEqual(await self.pool.fetchval(
                'select count(*) from sale_items where sale_id=$1', sid), 0, invoice)
        self.assertEqual(await self.pool.fetchval(
            """select quantity from inventory_levels il join products p on p.id=il.product_id
                where p.org_id=$1 and p.sku='CUP-STD'""", self.org), Decimal('4.000'),
            'the store stays the balance of record')

    async def test_no_cost_is_ever_claimed_for_a_source_that_states_none(self):
        self.assertEqual(await self.pool.fetchval(
            """select count(*) from sale_items si join sales s on s.id=si.sale_id
                where s.org_id=$1 and si.cost_known""", self.org), 0)
        self.assertEqual(await self.pool.fetchval(
            'select coalesce(sum(cost),0) from products where org_id=$1', self.org), 0)

    async def test_profit_is_not_claimed_where_cost_is_unknown(self):
        """Every line's cost is unstated, so profit equals revenue and must be
        read as such — not as margin the merchant earned."""
        money = await self.money()
        self.assertEqual(money['profit'], money['net'])

    async def test_importing_twice_changes_no_figure(self):
        before = await self.money()
        await self._import()
        after = await self.money()
        self.assertEqual(after, before)
        self.assertEqual(await self.pool.fetchval(
            """select count(*) from sales where org_id=$1 and invoice_number in
                ('21-R37','23-R35','32-R33','32')""", self.org), 4)
