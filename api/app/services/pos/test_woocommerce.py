"""WooCommerce mapping, outbound guard and intent signing (T3.1, T3.2).

Pure tests: no database, no network. The order fixture follows the documented
v3 order shape field for field (developer.woocommerce.com/docs/apis/rest-api/v3),
and the same amounts are used for both tax modes, because a store that charges
tax inclusively and one that adds it must come to the same money — only where
the tax sits differs.
"""

import copy
import datetime as dt
import unittest
from decimal import Decimal

import httpx

from app.services.pos import model, net_guard, woocommerce as woo, woocommerce_auth

STORE = 'shop.example.com'

# Tax-exclusive order as WooCommerce reports one: a coupon on the first line,
# shipping and a fee, every amount a string, every timestamp in both forms.
DOC_ORDER = {
    'id': 727, 'parent_id': 0, 'number': '727', 'order_key': 'wc_order_abc', 'created_via': 'checkout',
    'version': '9.4.0', 'status': 'completed', 'currency': 'JOD',
    'date_created': '2026-03-01T10:00:00', 'date_created_gmt': '2026-03-01T07:00:00',
    'date_modified': '2026-03-01T10:05:00', 'date_modified_gmt': '2026-03-01T07:05:00',
    'discount_total': '2.00', 'discount_tax': '0.32', 'shipping_total': '2.00', 'shipping_tax': '0.32',
    'cart_tax': '3.68', 'total': '30.16', 'total_tax': '4.16', 'prices_include_tax': False,
    'customer_id': 12, 'customer_note': '',
    'billing': {'first_name': 'Dana', 'last_name': 'Q', 'email': 'dana@example.com', 'phone': '0790000000',
                'address_1': '1 Rainbow St', 'city': 'Amman', 'country': 'JO'},
    'shipping': {'first_name': 'Dana', 'last_name': 'Q', 'address_1': '1 Rainbow St', 'city': 'Amman'},
    'payment_method': 'cod', 'payment_method_title': 'Cash on delivery', 'transaction_id': '',
    'date_paid': '2026-03-01T10:01:00', 'date_paid_gmt': '2026-03-01T07:01:00',
    'date_completed': '2026-03-01T10:05:00', 'date_completed_gmt': '2026-03-01T07:05:00',
    'cart_hash': 'abc', 'meta_data': [],
    'line_items': [
        {'id': 11, 'name': 'Olive soap', 'parent_name': None, 'product_id': 93, 'variation_id': 0,
         'quantity': 2, 'tax_class': '', 'subtotal': '20.00', 'subtotal_tax': '3.20',
         'total': '18.00', 'total_tax': '2.88', 'taxes': [{'id': 1, 'total': '2.88', 'subtotal': '3.20'}],
         'meta_data': [], 'sku': 'SOAP-1', 'global_unique_id': '6291000000011', 'price': '9.00',
         'image': {'id': 5, 'src': 'https://shop.example.com/soap.jpg'}},
        {'id': 12, 'name': 'Zaatar jar', 'parent_name': None, 'product_id': 22, 'variation_id': 23,
         'quantity': 1, 'tax_class': '', 'subtotal': '5.00', 'subtotal_tax': '0.80',
         'total': '5.00', 'total_tax': '0.80', 'taxes': [], 'meta_data': [], 'sku': 'ZA-250',
         'global_unique_id': '', 'price': '5.00', 'image': {'id': 0, 'src': ''}},
    ],
    'tax_lines': [{'id': 20, 'rate_code': 'JO-VAT-1', 'rate_id': 1, 'label': 'VAT', 'compound': False,
                   'tax_total': '3.68', 'shipping_tax_total': '0.32', 'meta_data': []}],
    'shipping_lines': [{'id': 30, 'method_title': 'Flat rate', 'method_id': 'flat_rate',
                        'total': '2.00', 'total_tax': '0.32', 'taxes': [], 'meta_data': []}],
    'fee_lines': [{'id': 40, 'name': 'Gift wrap', 'tax_class': '', 'tax_status': 'taxable',
                   'total': '1.00', 'total_tax': '0.16', 'taxes': [], 'meta_data': []}],
    'coupon_lines': [{'id': 50, 'code': 'spring10', 'discount': '2.00', 'discount_tax': '0.32',
                      'meta_data': []}],
    'refunds': [],
}

DOC_REFUND = {
    'id': 801, 'date_created': '2026-03-02T10:00:00', 'date_created_gmt': '2026-03-02T07:00:00',
    'amount': '20.88', 'reason': 'Damaged', 'refunded_by': 1, 'refunded_payment': True,
    'meta_data': [],
    'line_items': [{'id': 11, 'name': 'Olive soap', 'product_id': 93, 'variation_id': 0,
                    'quantity': -2, 'tax_class': '', 'subtotal': '-18.00', 'subtotal_tax': '-2.88',
                    'total': '-18.00', 'total_tax': '-2.88', 'taxes': [], 'meta_data': [],
                    'sku': 'SOAP-1', 'price': '-9.00'}],
    'tax_lines': [], 'shipping_lines': [], 'fee_lines': [],
}


def order(**over) -> dict:
    return {**DOC_ORDER, **over}


def inclusive(**over) -> dict:
    """The same order billed tax-inclusively: the shopper paid the same 30.16."""
    return {**DOC_ORDER, 'prices_include_tax': True,
            'line_items': [{**li} for li in DOC_ORDER['line_items']], **over}


# A simple product and a variable one, as the products endpoint reports them.
DOC_PRODUCT = {
    'id': 93, 'name': 'Olive soap', 'slug': 'olive-soap', 'type': 'simple', 'status': 'publish',
    'date_created_gmt': '2026-01-05T08:00:00', 'date_modified_gmt': '2026-03-01T06:00:00',
    'sku': 'SOAP-1', 'global_unique_id': '6291000000011', 'price': '9.00', 'regular_price': '9.00',
    'sale_price': '', 'manage_stock': True, 'stock_quantity': 40, 'stock_status': 'instock',
    'backorders': 'no', 'categories': [{'id': 9, 'name': 'Soap', 'slug': 'soap'}],
    'tags': [], 'images': [], 'attributes': [], 'variations': [], 'meta_data': [],
}

DOC_VARIABLE = {
    'id': 22, 'name': 'Zaatar jar', 'slug': 'zaatar', 'type': 'variable', 'status': 'publish',
    'date_created_gmt': '2026-01-06T08:00:00', 'date_modified_gmt': '2026-03-01T06:30:00',
    'sku': 'ZA', 'global_unique_id': '', 'price': '5.00', 'regular_price': '',
    'manage_stock': True, 'stock_quantity': 12, 'stock_status': 'instock',
    'categories': [{'id': 10, 'name': 'Pantry', 'slug': 'pantry'}],
    'attributes': [{'id': 1, 'name': 'Size', 'position': 0, 'visible': True, 'variation': True,
                    'options': ['250g', '500g']}],
    'variations': [23, 24], 'meta_data': [],
}

DOC_VARIATION = {
    'id': 23, 'date_created_gmt': '2026-01-06T08:00:00', 'date_modified_gmt': '2026-03-01T06:30:00',
    'sku': 'ZA-250', 'global_unique_id': '6291000000028', 'price': '5.00', 'regular_price': '5.00',
    'status': 'publish', 'manage_stock': True, 'stock_quantity': 7, 'stock_status': 'instock',
    'attributes': [{'id': 1, 'name': 'Size', 'option': '250g'}], 'meta_data': [],
}


def product(**over) -> dict:
    return {**DOC_PRODUCT, **over}


def variation(**over) -> dict:
    return {**DOC_VARIATION, **over}


class GuardTests(unittest.TestCase):
    """Every rule the brief sets for a merchant-supplied address."""

    def test_only_https_and_a_clean_url_is_accepted(self):
        for bad in ('http://shop.example.com', 'ftp://shop.example.com', 'ws://shop.example.com',
                    'https://user:pass@shop.example.com', 'https://shop.example.com/wp-json',
                    'https://shop.example.com/?x=1', 'https://shop.example.com#frag',
                    '', '   ', None, 123, 'https://' + 'a' * 600 + '.com'):
            with self.assertRaises(net_guard.UnsafeDestination):
                net_guard.normalise_origin(bad)

    def test_a_bare_host_is_read_as_https_and_normalised(self):
        self.assertEqual(net_guard.normalise_origin('Shop.Example.com')['origin'], 'https://shop.example.com')
        self.assertEqual(net_guard.normalise_origin('https://shop.example.com:443/')['account_ref'],
                         'shop.example.com')
        self.assertEqual(net_guard.normalise_origin('https://shop.example.com:8443')['account_ref'],
                         'shop.example.com:8443')
        # A trailing dot is the same store, not a second one.
        self.assertEqual(net_guard.normalise_origin('https://shop.example.com.')['host'], 'shop.example.com')

    def test_non_public_destinations_are_refused_in_every_notation(self):
        for bad in ('https://127.0.0.1', 'https://127.8.8.8', 'https://[::1]', 'https://10.1.2.3',
                    'https://192.168.0.10', 'https://172.16.5.5', 'https://169.254.169.254',
                    'https://[fe80::1]', 'https://[fc00::1]', 'https://[fd00:ec2::254]',
                    'https://0.0.0.0', 'https://224.0.0.1', 'https://100.100.100.200',
                    'https://192.0.0.192', 'https://[::ffff:169.254.169.254]',
                    'https://[::ffff:10.0.0.1]', 'https://100.64.1.1'):
            with self.assertRaises(net_guard.UnsafeDestination, msg=bad):
                net_guard.normalise_origin(bad)

    def test_ipv6_embedded_v4_is_judged_on_the_inner_address(self):
        # 6to4 and IPv4-mapped forms both decode to a v4 address that must be checked.
        for bad in ('::ffff:127.0.0.1', '2002:7f00:0001::', '2002:a00:1::'):
            with self.assertRaises(net_guard.UnsafeDestination, msg=bad):
                net_guard.check_address(bad)
        net_guard.check_address('2606:4700:4700::1111')   # a public v6 address stays usable

    def test_internal_and_metadata_names_are_refused_by_name(self):
        for bad in ('metadata.google.internal', 'shop.internal', 'shop.local', 'shop.localhost',
                    'db.home.arpa', 'shop.lan', 'localhost', 'intranet', 'shop..example.com',
                    '-shop.example.com', 'shop.example.com-', 'shop.example.1'):
            with self.assertRaises(net_guard.UnsafeDestination, msg=bad):
                net_guard.check_host_name(bad)

    def test_a_name_that_resolves_anywhere_private_is_refused_whole(self):
        import socket
        from unittest import mock
        answers = [(socket.AF_INET, 1, 6, '', ('93.184.216.34', 443)),
                   (socket.AF_INET, 1, 6, '', ('127.0.0.1', 443))]
        with mock.patch.object(socket, 'getaddrinfo', return_value=answers):
            with self.assertRaises(net_guard.UnsafeDestination):
                net_guard.resolve_public('shop.example.com')
        with mock.patch.object(socket, 'getaddrinfo', return_value=answers[:1]):
            self.assertEqual(net_guard.resolve_public('shop.example.com'), '93.184.216.34')

    def test_resolution_failure_fails_closed(self):
        import socket
        from unittest import mock
        for error in (socket.gaierror('nope'), OSError('nope')):
            with mock.patch.object(socket, 'getaddrinfo', side_effect=error):
                with self.assertRaises(net_guard.UnsafeDestination):
                    net_guard.resolve_public('shop.example.com')
        with mock.patch.object(socket, 'getaddrinfo', return_value=[]):
            with self.assertRaises(net_guard.UnsafeDestination):
                net_guard.resolve_public('shop.example.com')

    def test_an_unknown_address_family_is_refused(self):
        import socket
        from unittest import mock
        # A family that is neither AF_INET nor AF_INET6 (AF_UNIX does not exist on
        # every platform, so the number is given directly).
        with mock.patch.object(socket, 'getaddrinfo',
                               return_value=[(99, 1, 6, '', ('/x', 0))]):
            with self.assertRaises(net_guard.UnsafeDestination):
                net_guard.resolve_public('shop.example.com')

    def test_the_connecting_backend_validates_the_address_it_connects_to(self):
        """The anti-rebinding property: one call resolves, checks and connects, so
        there is no window in which a fresh DNS answer could be used."""
        from unittest import mock
        backend = net_guard.GuardedBackend()
        with mock.patch.object(net_guard, 'resolve_public', return_value='93.184.216.34') as resolve, \
             mock.patch('httpcore.SyncBackend.connect_tcp', return_value='stream') as connect:
            backend.connect_tcp('shop.example.com', 443, timeout=3)
        resolve.assert_called_once_with('shop.example.com', 443)
        self.assertEqual(connect.call_args.args[0], '93.184.216.34')

    def test_a_response_over_the_cap_is_refused_while_being_read(self):
        with self.assertRaises(net_guard.UnsafeDestination):
            net_guard.read_capped(httpx.Response(200, content=b'x' * 2048), limit=1024)
        self.assertEqual(net_guard.read_capped(httpx.Response(200, content=b'ok'), limit=1024), b'ok')

    def test_the_transport_is_bounded_and_never_trusts_the_environment(self):
        self.assertLessEqual(net_guard.CONNECT_TIMEOUT, 15)
        self.assertLessEqual(net_guard.READ_TIMEOUT, 30)
        self.assertEqual(net_guard.MAX_REDIRECT_FREE_HOPS, 0)
        transport = net_guard.guarded_transport()
        self.assertIsInstance(transport._pool._network_backend, net_guard.GuardedBackend)


class ClientTests(unittest.TestCase):
    def client(self, handler, origin=f'https://{STORE}'):
        return woo.Client(origin, 'ck_test', 'cs_test', transport=httpx.MockTransport(handler))

    def test_the_key_travels_as_basic_auth_and_never_in_the_query(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen['auth'] = request.headers.get('authorization', '')
            seen['url'] = str(request.url)
            return httpx.Response(200, json={'namespace': 'wc/v3'})

        self.client(handler).index()
        self.assertTrue(seen['auth'].startswith('Basic '))
        self.assertNotIn('consumer_key', seen['url'])
        self.assertNotIn('cs_test', seen['url'])

    def test_a_redirect_is_never_followed(self):
        with self.assertRaises(woo.SourceTemporaryError):
            self.client(lambda r: httpx.Response(302, headers={'location': 'https://evil.example.net/steal'})).index()

    def test_status_codes_map_to_auth_or_temporary(self):
        for code, expected in ((401, woo.SourceAuthError), (403, woo.SourceAuthError),
                               (404, woo.SourceAuthError), (429, woo.SourceTemporaryError),
                               (500, woo.SourceTemporaryError), (503, woo.SourceTemporaryError),
                               (418, woo.SourceTemporaryError)):
            with self.assertRaises(expected, msg=code):
                self.client(lambda r, c=code: httpx.Response(c, json={})).index()

    def test_a_malformed_or_oversized_body_is_refused(self):
        from unittest import mock
        with self.assertRaises(woo.SourceTemporaryError):
            self.client(lambda r: httpx.Response(200, content=b'<html>not json')).index()
        with mock.patch.object(net_guard, 'MAX_BYTES', 16):
            with self.assertRaises(net_guard.UnsafeDestination):
                self.client(lambda r: httpx.Response(200, json={'namespace': 'x' * 100})).index()

    def test_a_request_aimed_at_another_origin_is_refused_before_it_is_sent(self):
        sent = []

        def handler(request):
            sent.append(str(request.url))
            return httpx.Response(200, json={})

        client = self.client(handler)
        with self.assertRaises(woo.SourceAuthError):
            client.get('https://evil.example.net/wp-json/wc/v3/orders')
        self.assertEqual(sent, [])

    def test_pages_are_walked_to_the_count_the_store_reports(self):
        pages = {}

        def handler(request: httpx.Request) -> httpx.Response:
            page = int(request.url.params.get('page'))
            pages[page] = request.url.params.get('per_page')
            # A full page means "ask again"; the page count says when to stop.
            rows = [{'id': page}] * woo.PER_PAGE if page <= 3 else []
            return httpx.Response(200, json=rows, headers={'X-WP-TotalPages': '3'})

        got = self.client(handler)._paged('/wp-json/wc/v3/orders', {})
        self.assertEqual(sorted({r['id'] for r in got}), [1, 2, 3])
        self.assertEqual(len(got), 3 * woo.PER_PAGE)
        self.assertEqual(sorted(pages), [1, 2, 3])
        self.assertEqual(set(pages.values()), {str(woo.PER_PAGE)})

    def test_the_orders_query_asks_for_gmt_and_modified_order(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(dict(request.url.params))
            return httpx.Response(200, json=[])

        self.client(handler).orders(modified_after='2026-03-01T00:00:00')
        self.assertEqual(seen['orderby'], 'modified')
        self.assertEqual(seen['order'], 'asc')
        self.assertEqual(seen['dates_are_gmt'], 'true')
        self.assertEqual(seen['modified_after'], '2026-03-01T00:00:00')
        self.assertEqual(seen['status'], 'processing,completed')

    def test_a_probe_maps_what_it_sees_and_stores_nothing(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith('/orders'):
                return httpx.Response(200, json=[order(), order(id=728, number='728', total='99.00')])
            return httpx.Response(200, json={'namespace': 'wc/v3', 'version': '9.4.0'})

        adapter = woo.WooCommerceAdapter(f'https://{STORE}', 'ck', 'cs', {'branch_name': 'Online'},
                                         transport=httpx.MockTransport(handler))
        events = adapter.probe()
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0].payload.total(), Decimal('26.680'))
        with self.assertRaises(model.InvalidEvent):
            events[1].validate()       # the mismatching one is reportable, not importable

    def test_initial_import_runs_through_the_cursor_not_a_separate_pass(self):
        adapter = woo.WooCommerceAdapter(f'https://{STORE}', 'ck', 'cs', {},
                                         transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[])))
        self.assertEqual(adapter.initial_events(), [])


class EligibilityTests(unittest.TestCase):
    def test_only_a_paid_live_order_is_a_realised_sale(self):
        self.assertEqual(woo.eligibility(order()), 'realised')
        self.assertEqual(woo.eligibility(order(status='processing')), 'realised')
        # Paid is not enough on its own, and a live status is not enough either.
        self.assertEqual(woo.eligibility(order(date_paid_gmt=None)), 'not_realised')
        for status in woo.NOT_REALISED_STATUSES:
            self.assertEqual(woo.eligibility(order(status=status)), 'not_realised', status)
        self.assertEqual(woo.eligibility(order(status='cancelled')), 'void')
        self.assertEqual(woo.eligibility(order(status='refunded')), 'returned')

    def test_an_unknown_status_is_refused_rather_than_assumed(self):
        with self.assertRaises(model.InvalidEvent):
            woo.eligibility(order(status='shipped-to-mars'))

    def test_an_unrealised_order_maps_to_nothing_at_all(self):
        for status in woo.NOT_REALISED_STATUSES:
            self.assertIsNone(woo.map_order(order(status=status)), status)
        self.assertIsNone(woo.map_order(order(date_paid_gmt=None)))


class MappingTests(unittest.TestCase):
    def test_a_paid_order_maps_once_with_the_stores_own_totals(self):
        ev = woo.map_order(order(), branch='Online', store_id=STORE)
        self.assertEqual(ev.type, model.EVENT_SALE)
        self.assertEqual(ev.external_id, '727')
        sale = ev.payload
        self.assertEqual(sale.invoice_number, '727')
        self.assertEqual(sale.status, 'completed')
        self.assertEqual(sale.occurred_at, dt.datetime(2026, 3, 1, 7, 1, tzinfo=dt.timezone.utc))
        self.assertEqual(ev.version, '2026-03-01T07:05:00')
        self.assertEqual(sale.subtotal(), Decimal('23.000'))
        self.assertEqual(sale.tax, Decimal('3.680'))
        self.assertEqual(sale.total(), Decimal('26.680'))
        self.assertEqual(sale.discount, Decimal('0'))       # the coupon lives on the line
        self.assertEqual([l.discount for l in sale.lines], [Decimal('2.000'), Decimal('0.000')])
        self.assertEqual(sale.lines[0].unit_price, Decimal('10'))
        self.assertEqual(sale.customer_external_id, '12')
        self.assertEqual(sale.customer_email, 'dana@example.com')
        sale.validate()

    def test_both_tax_modes_come_to_the_same_money(self):
        """prices_include_tax says how a shop displays its prices, nothing more. The
        same order is booked the same way whichever the merchant chose."""
        net = woo.map_order(order()).payload
        gross = woo.map_order(inclusive()).payload
        self.assertEqual((gross.tax, gross.lines[0].unit_price, gross.lines[0].discount),
                         (net.tax, net.lines[0].unit_price, net.lines[0].discount))
        self.assertEqual(gross.tax, Decimal('3.680'))
        self.assertEqual(net.total(), gross.total())
        self.assertEqual(gross.total(), Decimal('26.680'))

    def test_shipping_and_fees_stay_out_of_the_products_but_inside_the_check(self):
        sale = woo.map_order(order()).payload
        names = [l.product.name for l in sale.lines]
        self.assertEqual(names, ['Olive soap', 'Zaatar jar'])
        self.assertNotIn('Flat rate', names)
        self.assertNotIn('Gift wrap', names)
        # They are on the sale, apart from its total, so what the customer paid
        # can be shown in full: 26.680 of goods and tax, 3.480 of charges.
        self.assertEqual(sale.charges(), Decimal('3.480'))
        self.assertEqual(sale.total() + sale.charges(), Decimal('30.160'))
        # Dropping the shipping charge must break the gate, not pass silently.
        with self.assertRaises(woo.ReconciliationError):
            woo.map_order(order(shipping_lines=[]))
        with self.assertRaises(woo.ReconciliationError):
            woo.map_order(order(fee_lines=[]))

    def test_an_order_that_does_not_add_up_is_not_imported(self):
        with self.assertRaises(woo.ReconciliationError):
            woo.map_order(order(total='99.00'))
        woo.map_order(order(total='30.17'))          # inside the rounding tolerance
        with self.assertRaises(woo.ReconciliationError):
            woo.map_order(order(total='30.20'))

    def test_a_line_discount_is_never_deducted_twice(self):
        sale = woo.map_order(order()).payload
        coupon = sum(woo._d(c['discount']) for c in order()['coupon_lines'])
        self.assertEqual(sum(l.discount for l in sale.lines), coupon)
        self.assertEqual(sale.discount, Decimal('0'))

    def test_a_variation_is_its_own_product_and_a_gtin_becomes_the_barcode(self):
        sale = woo.map_order(order()).payload
        self.assertEqual(sale.lines[0].product.external_id, '93')     # no variation
        self.assertEqual(sale.lines[1].product.external_id, '23')     # the variation itself
        self.assertEqual(sale.lines[0].product.barcode, '6291000000011')
        self.assertIsNone(sale.lines[1].product.barcode)
        self.assertEqual(sale.lines[0].product.sku, 'SOAP-1')

    def test_no_cost_is_invented_where_the_source_keeps_none(self):
        sale = woo.map_order(order()).payload
        self.assertTrue(all(l.cost_known is False for l in sale.lines))
        self.assertTrue(all(l.unit_cost == 0 for l in sale.lines))
        # A zero cost is not a claim of zero: the flag is what the pipeline must read.
        self.assertTrue(model.SaleLine(product=model.ProductRef(name='x'), quantity=Decimal('1'),
                                       unit_price=Decimal('1')).cost_known)

    def test_the_cost_the_shop_keeps_is_the_cost_that_is_booked(self):
        """`value` is the whole line's cost; a product nobody costed is reported as 0."""
        o = copy.deepcopy(order())
        qty = Decimal(str(o['line_items'][0]['quantity']))
        o['line_items'][0]['cost_of_goods_sold'] = {'value': 4.245 * float(qty)}
        o['line_items'][1]['cost_of_goods_sold'] = {'value': 0}
        first, second = woo.map_order(o).payload.lines[:2]
        self.assertTrue(first.cost_known)
        self.assertEqual(model.q3(first.unit_cost), Decimal('4.245'))
        self.assertFalse(second.cost_known)
        self.assertEqual(second.unit_cost, 0)

    def test_a_refund_gives_back_the_cost_the_shop_states_on_it(self):
        line = woo._line({'product_id': 220, 'quantity': -1, 'subtotal': '-5.175', 'total': '-5.175',
                          'name': 'Detergent', 'cost_of_goods_sold': {'value': -4.245}}, as_return=True)
        self.assertEqual((line.unit_cost, line.cost_known), (Decimal('4.245'), True))

    def test_a_cost_in_a_shape_nobody_documented_is_unknown_not_an_error(self):
        for odd in (None, [], 'x', {'value': 'free'}, {'value': ''}, {'value': None}, {}):
            line = woo._line({'product_id': 1, 'quantity': 1, 'subtotal': '9', 'total': '9', 'name': 'Soap',
                              'cost_of_goods_sold': odd})
            self.assertEqual((line.unit_cost, line.cost_known), (0, False), odd)

    def test_a_cancelled_order_is_voided_and_a_refunded_one_is_still_its_sale(self):
        """A full refund does not unmake the sale; it adds a refund beside it.

        Reading a 'refunded' order as a return document left the platform
        subtracting a sale it had never added: production held order 32, a
        single `returned` row of JD 5.220 with no completed twin, which netted
        to -4.500 where the truth was 0. The refund objects are read separately
        and subtract themselves, exactly as they do for a partial refund, where
        the order stays 'completed'.
        """
        void = woo.map_order(order(status='cancelled'))
        self.assertEqual(void.type, model.EVENT_SALE_VOID)
        self.assertEqual(void.payload.status, 'void')
        refunded = woo.map_order(order(status='refunded'))
        self.assertEqual(refunded.type, model.EVENT_SALE)
        self.assertEqual(refunded.payload.status, 'completed')
        self.assertEqual(refunded.payload.total(), woo.map_order(order()).payload.total())

    def test_a_cancelled_order_with_no_lines_still_voids(self):
        void = woo.map_order(order(status='cancelled', line_items=[]))
        self.assertEqual(void.payload.status, 'void')
        void.payload.validate()

    def test_a_missing_id_number_or_timestamp_is_a_bad_event(self):
        for bad in (order(id=None), order(id=0), order(id='727'), 'not an order',
                    order(date_paid_gmt='yesterday'), order(line_items=[])):
            with self.assertRaises(model.InvalidEvent):
                woo.map_order(bad)

    def test_a_zero_quantity_line_is_skipped_without_breaking_the_order(self):
        extra = {**DOC_ORDER['line_items'][1], 'id': 13, 'quantity': 0, 'subtotal': '0.00',
                 'subtotal_tax': '0.00', 'total': '0.00', 'total_tax': '0.00'}
        sale = woo.map_order(order(line_items=[*DOC_ORDER['line_items'], extra])).payload
        self.assertEqual(len(sale.lines), 2)

    def test_a_malformed_amount_is_refused_rather_than_read_as_zero(self):
        lines = [{**DOC_ORDER['line_items'][0], 'total': 'abc'}, DOC_ORDER['line_items'][1]]
        with self.assertRaises(model.InvalidEvent):
            woo.map_order(order(line_items=lines))

    def test_an_identical_delivery_hashes_the_same_and_a_changed_one_does_not(self):
        first = woo.map_order(order()).content_hash()
        self.assertEqual(first, woo.map_order(order()).content_hash())
        changed = order(line_items=[{**DOC_ORDER['line_items'][0], 'quantity': 3,
                                     'subtotal': '30.00', 'subtotal_tax': '4.80',
                                     'total': '28.00', 'total_tax': '4.48'},
                                    DOC_ORDER['line_items'][1]],
                        total='41.76')
        self.assertNotEqual(first, woo.map_order(changed).content_hash())


class PaymentTests(unittest.TestCase):
    def test_only_gateways_woocommerce_ships_are_named_and_the_rest_are_other(self):
        self.assertEqual(woo.payment_method_for('cod'), 'cash')
        self.assertEqual(woo.payment_method_for('cheque'), 'check')
        self.assertEqual(woo.payment_method_for('bacs'), 'other')
        self.assertEqual(woo.payment_method_for('paypal'), 'online')
        self.assertEqual(woo.payment_method_for('COD'), 'cash')
        # A third-party gateway id says nothing about the instrument: never 'card'.
        for unknown in ('stripe', 'ppcp-gateway', 'hyperpay', 'tap', 'anything'):
            self.assertEqual(woo.payment_method_for(unknown), 'other', unknown)
        for empty in ('', '   ', None, 7):
            self.assertEqual(woo.payment_method_for(empty), 'unspecified')
        self.assertTrue(set(woo.CORE_GATEWAYS.values()) <= model.VALID_PAYMENTS)

    def test_the_gateway_the_store_named_is_kept_beside_the_mapped_method(self):
        rows = woo.payment_breakdown(order())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['source_type'], 'cod')
        self.assertEqual(rows[0]['source_name'], 'Cash on delivery')
        self.assertEqual(rows[0]['method'], 'cash')
        self.assertEqual(rows[0]['amount'], Decimal('30.160'))
        self.assertEqual(rows[0]['paid_at'], dt.datetime(2026, 3, 1, 7, 1, tzinfo=dt.timezone.utc))
        self.assertEqual(woo.payment_breakdown(order(payment_method='')), [])

    def test_the_breakdown_rides_with_the_sale(self):
        sale = woo.map_order(order()).payload
        self.assertEqual(len(sale.payments), 1)
        self.assertEqual(sale.payment_method, 'cash')


class RefundTests(unittest.TestCase):
    def test_a_refund_becomes_a_returned_document_carrying_positive_amounts(self):
        """The store states a refund in negatives; this platform states a return
        document in positives and subtracts it once, by status. Keeping the
        store's sign meant the net-of-returns rule negated it a second time, so a
        refund added its own value to revenue."""
        ev = woo.map_refund(DOC_REFUND, order(), branch='Online', store_id=STORE)
        self.assertEqual(ev.type, model.EVENT_REFUND)
        self.assertEqual(ev.external_id, '727-r801')
        self.assertEqual(ev.payload.invoice_number, '727-R801')
        self.assertEqual(ev.payload.status, 'returned')
        self.assertEqual(ev.payload.lines[0].quantity, Decimal('2'))
        self.assertGreater(ev.payload.lines[0].unit_price, 0)
        self.assertEqual(ev.payload.subtotal(), Decimal('18.000'))
        self.assertEqual(ev.payload.total(), Decimal('20.880'))
        ev.payload.validate()

    def test_a_refund_whose_lines_disagree_with_its_amount_is_not_imported(self):
        with self.assertRaises(woo.ReconciliationError):
            woo.map_refund({**DOC_REFUND, 'amount': '99.00'}, order())
        woo.map_refund({**DOC_REFUND, 'amount': '20.89'}, order())   # inside the tolerance

    def test_an_amount_only_refund_is_an_order_level_entry_not_guesswork(self):
        """Money given back with no product named is still money given back.

        It used to be refused and sent to review, which kept its value out of
        every total until a person resolved it by hand — production held JD 4.500
        and JD 5.220 that way. It is now an order-level adjustment: the store's
        own amount and timestamp, against the order it belongs to, with nothing
        invented about products, quantities, stock or cost.
        """
        ev = woo.map_refund({**DOC_REFUND, 'line_items': []}, order())
        self.assertEqual(ev.type, model.EVENT_REFUND)
        self.assertEqual(ev.payload.status, 'returned')
        self.assertEqual(ev.payload.lines, [])
        self.assertEqual(ev.payload.adjustment, Decimal('20.880'))
        self.assertEqual(ev.payload.subtotal(), Decimal('20.880'))
        self.assertEqual(ev.payload.total(), Decimal('20.880'))
        self.assertEqual(ev.payload.external_id, '727-r801')
        self.assertEqual(ev.payload.invoice_number, '727-R801')
        self.assertEqual(ev.payload.occurred_at.isoformat(),
                         woo._gmt(DOC_REFUND['date_created_gmt']).isoformat())
        ev.payload.validate()

    def test_a_refund_with_neither_lines_nor_an_amount_is_still_refused(self):
        with self.assertRaises(woo.NoRefundLines):
            woo.map_refund({**DOC_REFUND, 'line_items': [], 'amount': '0', 'total': '0'}, order())

    def test_a_refund_on_a_tax_inclusive_order_gives_back_its_tax_as_tax(self):
        ev = woo.map_refund(DOC_REFUND, inclusive())
        self.assertEqual(ev.payload.tax, Decimal('2.880'))
        self.assertEqual(ev.payload.total(), Decimal('20.880'))

    def test_a_refund_of_delivery_alone_is_money_back_and_not_a_return_of_goods(self):
        ev = woo.map_refund({**DOC_REFUND, 'line_items': [], 'amount': '2.32', 'total': '-2.32',
                             'shipping_lines': [{'total': '-2.00', 'total_tax': '-0.32'}]}, order())
        s = ev.payload
        self.assertEqual((s.lines, s.adjustment, s.total()), ([], Decimal('0'), Decimal('0')))
        self.assertEqual((s.shipping, s.charges_tax), (Decimal('2.000'), Decimal('0.320')))
        s.validate()

    def test_a_line_refunded_by_amount_only_moves_money_and_no_stock(self):
        line = {**DOC_REFUND['line_items'][0], 'quantity': 0, 'subtotal': '-5.00', 'total': '-5.00',
                'subtotal_tax': '-0.80', 'total_tax': '-0.80'}
        ev = woo.map_refund({**DOC_REFUND, 'line_items': [line], 'amount': '5.80', 'total': '-5.80'}, order())
        self.assertEqual((ev.payload.lines, ev.payload.adjustment, ev.payload.tax),
                         ([], Decimal('5.000'), Decimal('0.80')))

    def test_a_refund_with_no_ids_is_a_bad_event(self):
        for refund, parent in (({}, order()), ({'id': 'x'}, order()), (DOC_REFUND, {'number': '1'})):
            with self.assertRaises(model.InvalidEvent):
                woo.map_refund(refund, parent)


class UnimportableTests(unittest.TestCase):
    def test_an_unmappable_order_carries_its_reason_for_review(self):
        ev = woo.UnimportableOrder.of(order(), woo.ReconciliationError('does not add up'))
        self.assertEqual(ev.external_id, '727')
        with self.assertRaises(model.InvalidEvent) as caught:
            ev.validate()
        self.assertIn('does not add up', str(caught.exception))


class IntentTests(unittest.TestCase):
    """The signed intent, without touching the database."""

    def setUp(self):
        import os
        from unittest import mock
        from cryptography.fernet import Fernet
        self.enterContext(mock.patch.dict(os.environ, {
            'IDRAK_CONNECT_ENCRYPTION_KEY': Fernet.generate_key().decode(),
            'WOOCOMMERCE_ENABLED': 'on',
            'WOOCOMMERCE_CALLBACK_URL': 'https://api.idrak.example/integrations/woocommerce/callback',
            'WOOCOMMERCE_RETURN_URL': 'https://app.idrak.example/en/app/integrations/woocommerce/callback'}))
        from app.services.pos import woocommerce_auth as auth
        self.auth = auth
        self.org, self.user = '11111111-1111-1111-1111-111111111111', '22222222-2222-2222-2222-222222222222'

    def token(self, **over):
        import time
        import uuid as _u
        data = {'nonce': str(_u.uuid4()), 'org_id': self.org, 'user_id': self.user,
                'origin': f'https://{STORE}', 'expires': int(time.time()) + 600, **over}
        return data, self.auth.sign_intent(data['nonce'], data['org_id'], data['user_id'],
                                           data['origin'], data['expires'])

    def test_a_genuine_token_verifies_and_a_tampered_one_does_not(self):
        from fastapi import HTTPException
        data, token = self.token()
        self.assertEqual(self.auth.verify_intent(token, self.org, self.user, data['origin']),
                         data['nonce'])
        for args in ((token, 'other-org', self.user, data['origin']),
                     (token, self.org, 'other-user', data['origin']),
                     (token, self.org, self.user, 'https://evil.example.net'),
                     (token[:-1] + ('0' if token[-1] != '0' else '1'), self.org, self.user, data['origin'])):
            with self.assertRaises(HTTPException):
                self.auth.verify_intent(*args)

    def test_an_expired_token_is_refused(self):
        import time
        from fastapi import HTTPException
        data, token = self.token(expires=int(time.time()) - 1)
        with self.assertRaises(HTTPException):
            self.auth.verify_intent(token, self.org, self.user, data['origin'])

    def test_a_malformed_token_never_reaches_a_lookup(self):
        from fastapi import HTTPException
        for bad in (None, '', 'x', 'a.b.c.d', 'not-a-uuid.1.' + '0' * 64, 'x' * 300,
                    '11111111-1111-1111-1111-111111111111.abc.' + '0' * 64,
                    '11111111-1111-1111-1111-111111111111.1.' + 'z' * 64):
            with self.assertRaises(HTTPException):
                self.auth.parse_intent(bad)

    def test_the_authorize_url_asks_for_read_only_and_every_mandatory_parameter(self):
        from urllib.parse import parse_qs, urlsplit
        cfg = self.auth.config()
        parts = urlsplit(self.auth.authorize_url(f'https://{STORE}', cfg, 'token-123'))
        self.assertEqual(parts.scheme, 'https')
        self.assertEqual(parts.netloc, STORE)
        self.assertEqual(parts.path, '/wc-auth/v1/authorize')
        q = parse_qs(parts.query)
        self.assertEqual(q['scope'], ['read'])
        self.assertNotIn('write', q['scope'][0])
        self.assertEqual(q['user_id'], ['token-123'])
        self.assertEqual(q['callback_url'], [cfg['callback_url']])
        self.assertEqual(q['return_url'], [cfg['return_url']])
        self.assertTrue(q['app_name'][0])
        self.assertTrue(cfg['callback_url'].startswith('https://'))

    def test_configuration_is_all_or_nothing_and_never_echoed(self):
        import os
        from unittest import mock
        from fastapi import HTTPException
        for env in ({'WOOCOMMERCE_ENABLED': 'off'},
                    {'WOOCOMMERCE_CALLBACK_URL': 'http://api.idrak.example/cb'},
                    {'WOOCOMMERCE_RETURN_URL': ''}):
            with mock.patch.dict(os.environ, env):
                with self.assertRaises(HTTPException):
                    self.auth.config()
                self.assertFalse(self.auth.available())

    def test_a_key_must_look_like_a_key_at_all(self):
        self.assertTrue(self.auth.valid_key('ck_' + 'a' * 40))
        for bad in (None, '', 'short', 'x' * 300, 'line\nbreak' + 'a' * 20, 'has space ' * 3):
            self.assertFalse(self.auth.valid_key(bad))


if __name__ == '__main__':
    unittest.main()


class IncrementalTests(unittest.TestCase):
    """T3.3: windows, overlap, checkpoints, refunds and update detection."""

    def _adapter(self, handler, config=None, cursor=None, **kw):
        now = dt.datetime(2026, 3, 10, 12, 0, tzinfo=dt.timezone.utc)
        adp = woo.WooCommerceAdapter(f'https://{STORE}', 'ck', 'cs', config or {},
                                     transport=httpx.MockTransport(handler),
                                     now=lambda: now, **kw)
        return adp, now

    def _ctx(self, cursor=None, config=None):
        from app.services.pos import adapter as ad
        return ad.AdapterContext(org_id='org', config=config or {}, cursor=cursor or {})

    def test_a_window_is_read_whole_and_the_checkpoint_is_the_window_end(self):
        seen = []

        def handler(request):
            seen.append(dict(request.url.params))
            if request.url.path.endswith('/orders'):
                page = int(request.url.params.get('page', 1))
                if page == 1:
                    rows = [order(id=700 + i, number=str(700 + i)) for i in range(woo.PER_PAGE)]
                    return httpx.Response(200, json=rows, headers={'X-WP-TotalPages': '2'})
                return httpx.Response(200, json=[order(id=999, number='999')],
                                      headers={'X-WP-TotalPages': '2'})
            return httpx.Response(200, json=[])

        adp, now = self._adapter(handler, config={'import_since': '2026-03-09T12:00:00'})
        events, cursor = adp.fetch_changes(self._ctx(config={'import_since': '2026-03-09T12:00:00'}))
        self.assertEqual(len(events), woo.PER_PAGE + 1)        # both pages, nothing lost
        self.assertEqual(cursor['updated_at_min'], '2026-03-10T12:00:00')
        self.assertFalse(adp.has_more)
        self.assertEqual(seen[0]['dates_are_gmt'], 'true')
        self.assertEqual(seen[0]['orderby'], 'modified')
        self.assertEqual(seen[0]['order'], 'asc')

    def test_the_next_run_re_enters_the_window_by_the_overlap(self):
        windows = []

        def handler(request):
            windows.append((request.url.params.get('modified_after'),
                            request.url.params.get('modified_before')))
            return httpx.Response(200, json=[])

        adp, now = self._adapter(handler)
        _, cursor = adp.fetch_changes(self._ctx(cursor={'updated_at_min': '2026-03-10T11:00:00'}))
        self.assertEqual(windows[0][0], '2026-03-10T10:55:00')   # five minutes before the checkpoint
        self.assertEqual(cursor['updated_at_min'], '2026-03-10T12:00:00')

    def test_the_overlap_never_reaches_behind_the_history_the_owner_chose(self):
        windows = []

        def handler(request):
            windows.append(request.url.params.get('modified_after'))
            return httpx.Response(200, json=[])

        adp, _ = self._adapter(handler)
        adp.fetch_changes(self._ctx(cursor={'updated_at_min': '2026-03-10T11:00:00'},
                                    config={'import_since': '2026-03-10T10:58:00'}))
        self.assertEqual(windows[0], '2026-03-10T10:58:00')

    def test_a_long_history_is_walked_in_windows_and_asks_to_be_resumed(self):
        def handler(request):
            return httpx.Response(200, json=[])

        adp, _ = self._adapter(handler, config={'import_since': '2020-01-01T00:00:00'},
                               single_window=True)
        _, cursor = adp.fetch_changes(self._ctx(config={'import_since': '2020-01-01T00:00:00'}))
        self.assertTrue(adp.has_more)                     # one window per lease, then requeue
        self.assertEqual(cursor['updated_at_min'], '2020-01-08T00:00:00')

    def test_a_refund_is_read_from_its_own_endpoint_and_only_once(self):
        calls = []

        def handler(request):
            calls.append(request.url.path)
            if request.url.path.endswith('/refunds'):
                return httpx.Response(200, json=[DOC_REFUND])
            if request.url.path.endswith('/orders'):
                return httpx.Response(200, json=[order(refunds=[{'id': 801, 'reason': 'Damaged',
                                                                 'total': '-20.88'}])])
            return httpx.Response(200, json=[])

        adp, _ = self._adapter(handler, config={'import_since': '2026-03-09T12:00:00'})
        events, _ = adp.fetch_changes(self._ctx(config={'import_since': '2026-03-09T12:00:00'}))
        kinds = [(e.external_id, e.payload.status) for e in events]
        self.assertIn(('727-r801', 'returned'), kinds)
        self.assertEqual(sum(1 for c in calls if c.endswith('/refunds')), 1)

    def test_an_order_with_no_refunds_costs_no_extra_request(self):
        calls = []

        def handler(request):
            calls.append(request.url.path)
            if request.url.path.endswith('/orders'):
                return httpx.Response(200, json=[order()])
            return httpx.Response(200, json=[])

        adp, _ = self._adapter(handler, config={'import_since': '2026-03-09T12:00:00'})
        adp.fetch_changes(self._ctx(config={'import_since': '2026-03-09T12:00:00'}))
        self.assertFalse([c for c in calls if c.endswith('/refunds')])

    def test_an_edited_order_keeps_its_identity_and_changes_its_fingerprint(self):
        first = woo.map_order(order(), branch='Online', store_id=STORE)
        edited = woo.map_order(order(status='cancelled'), branch='Online', store_id=STORE)
        self.assertEqual(first.external_id, edited.external_id)
        self.assertNotEqual(first.content_hash(), edited.content_hash())
        self.assertEqual(edited.payload.status, 'void')

    def test_a_cancellation_is_asked_for_so_it_cannot_stay_a_live_sale(self):
        self.assertIn('cancelled', woo.ELIGIBLE_STATUSES)
        self.assertIn('refunded', woo.ELIGIBLE_STATUSES)
        self.assertIn('completed', woo.ELIGIBLE_STATUSES)
        self.assertNotIn('pending', woo.ELIGIBLE_STATUSES)

    def test_an_unmappable_order_is_reported_not_dropped(self):
        def handler(request):
            if request.url.path.endswith('/orders'):
                return httpx.Response(200, json=[order(total='99.00')])
            return httpx.Response(200, json=[])

        adp, _ = self._adapter(handler, config={'import_since': '2026-03-09T12:00:00'})
        events, _ = adp.fetch_changes(self._ctx(config={'import_since': '2026-03-09T12:00:00'}))
        self.assertEqual(len(events), 1)
        with self.assertRaises(model.InvalidEvent):
            events[0].validate()

    def test_a_temporary_store_failure_leaves_the_checkpoint_alone(self):
        from app.services.pos.woocommerce import SourceTemporaryError
        adp, _ = self._adapter(lambda r: httpx.Response(503),
                               config={'import_since': '2026-03-09T12:00:00'})
        with self.assertRaises(SourceTemporaryError):
            adp.fetch_changes(self._ctx(config={'import_since': '2026-03-09T12:00:00'}))

    def test_a_revoked_key_is_an_auth_failure_not_a_retry(self):
        from app.services.pos.woocommerce import SourceAuthError
        adp, _ = self._adapter(lambda r: httpx.Response(401),
                               config={'import_since': '2026-03-09T12:00:00'})
        with self.assertRaises(SourceAuthError):
            adp.fetch_changes(self._ctx(config={'import_since': '2026-03-09T12:00:00'}))


class CatalogueTests(unittest.TestCase):
    """T3.4: products, variations, and stock only where the store keeps it."""

    def _adapter(self, handler, config=None):
        return woo.WooCommerceAdapter(f'https://{STORE}', 'ck', 'cs', config or {'branch_name': 'Online'},
                                      transport=httpx.MockTransport(handler),
                                      now=lambda: dt.datetime(2026, 3, 10, 12, 0, tzinfo=dt.timezone.utc))

    def _ctx(self, cursor=None):
        from app.services.pos import adapter as ad
        return ad.AdapterContext(org_id='org', config={}, cursor=cursor or {})

    def _catalogue(self, request):
        if '/variations' in request.url.path:
            return httpx.Response(200, json=[variation(), variation(id=24, sku='ZA-500',
                                                                    global_unique_id='',
                                                                    stock_quantity=5,
                                                                    attributes=[{'id': 1, 'name': 'Size',
                                                                                 'option': '500g'}])])
        if request.url.path.endswith('/products'):
            return httpx.Response(200, json=[product(), DOC_VARIABLE])
        return httpx.Response(200, json=[])

    def test_a_simple_product_maps_with_its_sku_barcode_and_category(self):
        ev = woo.product_event(product())
        self.assertEqual(ev.external_id, '93')
        self.assertEqual(ev.payload.product.sku, 'SOAP-1')
        self.assertEqual(ev.payload.product.barcode, '6291000000011')
        self.assertEqual(ev.payload.product.category, 'Soap')
        self.assertEqual(ev.payload.price, Decimal('9.00'))

    def test_no_cost_is_ever_invented_for_a_catalogue_product(self):
        self.assertIsNone(woo.product_event(product()).payload.cost)
        self.assertIsNone(woo.product_event(variation(), parent=DOC_VARIABLE).payload.cost)

    def test_a_catalogue_product_brings_the_cost_the_shop_keeps(self):
        self.assertEqual(woo.product_event({**product(), 'cost_of_goods_sold': {
            'values': [{'defined_value': 4, 'effective_value': 4}], 'total_value': 4}}).payload.cost, 4)
        self.assertIsNone(woo.product_event({**product(), 'cost_of_goods_sold': {
            'values': [], 'total_value': 0}}).payload.cost)

    def test_a_variable_parent_is_not_sellable_and_its_variations_are(self):
        self.assertIsNone(woo.product_event(DOC_VARIABLE))
        ev = woo.product_event(variation(), parent=DOC_VARIABLE)
        self.assertEqual(ev.external_id, '23')          # the id an order line carries
        self.assertEqual(ev.payload.product.name, 'Zaatar jar — 250g')
        self.assertEqual(ev.payload.product.category, 'Pantry')

    def test_a_draft_product_is_not_in_the_catalogue_yet(self):
        self.assertIsNone(woo.product_event(product(status='draft')))
        self.assertIsNone(woo.product_event(product(status='pending')))
        self.assertIsNotNone(woo.product_event(product(status='private')))

    def test_a_product_without_an_id_or_a_name_is_refused(self):
        with self.assertRaises(model.InvalidEvent):
            woo.product_event(product(id=0))
        with self.assertRaises(model.InvalidEvent):
            woo.product_event(product(name=''))
        with self.assertRaises(model.InvalidEvent):
            woo.product_event(product(price='nine'))

    def test_the_catalogue_pass_expands_variations_and_keeps_its_own_cursor(self):
        adp = self._adapter(self._catalogue)
        events, cursor = adp.fetch_catalog(self._ctx())
        ids = sorted(e.external_id for e in events)
        self.assertEqual(ids, ['23', '24', '93'])        # the variable parent itself is not one
        self.assertIn('catalog_updated_at_min', cursor)
        self.assertNotIn('updated_at_min', cursor)       # the order checkpoint is untouched

    def test_the_catalogue_pass_asks_only_for_what_changed(self):
        seen = []

        def handler(request):
            if request.url.path.endswith('/products'):
                seen.append(dict(request.url.params))
            return self._catalogue(request)

        adp = self._adapter(handler)
        now = adp._now()
        _, patch = adp.fetch_catalog(self._ctx(cursor={
            'catalog_updated_at_min': '2026-03-01T00:00:00',
            'catalog_full_at': woo._fmt(now - dt.timedelta(hours=1))}))
        # Five minutes of overlap: a change saved as the last pass was reading.
        self.assertEqual(seen[0]['modified_after'], '2026-02-28T23:55:00')
        self.assertEqual(seen[0]['dates_are_gmt'], 'true')
        self.assertNotIn('catalog_full_at', patch)

    def test_the_whole_catalogue_is_read_again_once_a_day(self):
        """A variation can change without its product's date moving."""
        seen = []

        def handler(request):
            if request.url.path.endswith('/products'):
                seen.append(dict(request.url.params))
            return self._catalogue(request)

        adp = self._adapter(handler)
        for cursor in ({'catalog_updated_at_min': '2026-03-01T00:00:00'},
                       {'catalog_updated_at_min': '2026-03-01T00:00:00',
                        'catalog_full_at': woo._fmt(adp._now() - dt.timedelta(hours=25))}):
            _, patch = adp.fetch_catalog(self._ctx(cursor=cursor))
            self.assertNotIn('modified_after', seen[-1])
            self.assertIn('catalog_full_at', patch)

    # -- stock -----------------------------------------------------------
    def test_stock_is_read_only_where_the_store_manages_it(self):
        self.assertEqual(woo.stock_quantity(product()), Decimal('40'))
        self.assertIsNone(woo.stock_quantity(product(manage_stock=False, stock_status='instock')))

    def test_an_unmanaged_product_is_never_recorded_as_zero(self):
        row = product(manage_stock=False, stock_status='outofstock', stock_quantity=None)
        self.assertIsNone(woo.stock_quantity(row))
        self.assertIsNone(woo.stock_event(row, branch='Online', store_id=STORE))

    def test_a_managed_product_with_no_number_is_unknown_not_zero(self):
        self.assertIsNone(woo.stock_quantity(product(manage_stock=True, stock_quantity=None)))

    def test_a_variation_can_defer_its_stock_to_its_parent(self):
        var = variation(manage_stock='parent', stock_quantity=None)
        self.assertEqual(woo.stock_quantity(var, DOC_VARIABLE), Decimal('12'))
        self.assertIsNone(woo.stock_quantity(var, {**DOC_VARIABLE, 'manage_stock': False}))
        self.assertIsNone(woo.stock_quantity(var, None))

    def test_a_balance_sets_the_level_and_is_keyed_by_store_and_product(self):
        ev = woo.stock_event(product(), branch='Online', store_id=STORE)
        self.assertEqual(ev.type, model.EVENT_INVENTORY)
        self.assertTrue(ev.payload.absolute)
        self.assertEqual(ev.external_id, f'{STORE}:93')
        self.assertEqual(ev.payload.delta, Decimal('40'))
        self.assertEqual(ev.payload.branch, 'Online')

    def test_replaying_the_same_balance_is_the_same_fingerprint(self):
        when = dt.datetime(2026, 3, 10, 12, 0, tzinfo=dt.timezone.utc)
        a = woo.stock_event(product(), branch='Online', store_id=STORE, checked_at=when)
        b = woo.stock_event(product(), branch='Online', store_id=STORE, checked_at=when)
        self.assertEqual(a.content_hash(), b.content_hash())
        c = woo.stock_event(product(stock_quantity=39), branch='Online', store_id=STORE, checked_at=when)
        self.assertNotEqual(a.content_hash(), c.content_hash())

    def test_the_stock_pass_covers_the_catalogue_and_skips_the_unmanaged(self):
        def handler(request):
            if '/variations' in request.url.path:
                return httpx.Response(200, json=[variation(),
                                                 variation(id=24, manage_stock=False,
                                                           stock_status='outofstock')])
            if request.url.path.endswith('/products'):
                return httpx.Response(200, json=[product(), DOC_VARIABLE,
                                                 product(id=94, sku='X', manage_stock=False)])
            return httpx.Response(200, json=[])

        adp = self._adapter(handler)
        events, cursor = adp.fetch_inventory(self._ctx())
        self.assertEqual(sorted(e.external_id for e in events), [f'{STORE}:23', f'{STORE}:93'])
        self.assertIn('inventory_checked_at', cursor)
        self.assertNotIn('updated_at_min', cursor)


class WebhookTests(unittest.TestCase):
    """T3.3: receiving a delivery a read-only key could never have registered."""

    def _adapter(self):
        return woo.WooCommerceAdapter(f'https://{STORE}', 'ck', 'cs', {},
                                      transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[])))

    def _sign(self, body: bytes, secret: str) -> str:
        import base64 as b64
        import hashlib
        import hmac as h
        return b64.b64encode(h.new(secret.encode(), body, hashlib.sha256).digest()).decode()

    def test_a_correctly_signed_delivery_verifies(self):
        body = b'{"id":727}'
        self.assertTrue(woo.verify_signature(body, 'sh_secret', self._sign(body, 'sh_secret')))

    def test_a_tampered_body_or_a_wrong_secret_does_not(self):
        body = b'{"id":727}'
        sig = self._sign(body, 'sh_secret')
        self.assertFalse(woo.verify_signature(b'{"id":728}', 'sh_secret', sig))
        self.assertFalse(woo.verify_signature(body, 'other', sig))

    def test_without_a_secret_nothing_verifies(self):
        body = b'{"id":727}'
        self.assertFalse(woo.verify_signature(body, '', self._sign(body, 'sh_secret')))
        self.assertFalse(woo.verify_signature(body, 'sh_secret', ''))
        self.assertFalse(woo.verify_signature(body, 'sh_secret', 'not base64!!'))

    def test_only_the_documented_order_topics_are_accepted(self):
        adp, body, secret = self._adapter(), b'{"id":727}', 'sh_secret'
        sig = self._sign(body, secret)
        for topic in woo.WEBHOOK_TOPICS:
            self.assertTrue(adp.verify_webhook({'X-WC-Webhook-Topic': topic,
                                                'X-WC-Webhook-Signature': sig}, body, secret))
        self.assertFalse(adp.verify_webhook({'X-WC-Webhook-Topic': 'customer.created',
                                             'X-WC-Webhook-Signature': sig}, body, secret))

    def test_header_case_does_not_matter_and_a_missing_signature_fails(self):
        adp, body, secret = self._adapter(), b'{"id":727}', 'sh_secret'
        self.assertTrue(adp.verify_webhook({'x-wc-webhook-signature': self._sign(body, secret)},
                                           body, secret))
        self.assertFalse(adp.verify_webhook({}, body, secret))


class TheOwnerComesBackToTheirOwnLanguage(unittest.TestCase):
    """A merchant connecting in English was returned to an Arabic page.

    The configured return URL can only name one locale, because IDRAK's app
    routes are locale-prefixed, and that locale was Arabic. WooCommerce takes
    the return URL as a request parameter rather than a registered one, so the
    language the merchant is actually working in can be honoured here.
    """

    URL = 'https://idrak.online/ar/app/integrations/woocommerce/callback'

    def test_english_returns_to_the_english_page(self):
        self.assertEqual(woocommerce_auth.localized_return(self.URL, 'en'),
                         'https://idrak.online/en/app/integrations/woocommerce/callback')

    def test_arabic_is_unchanged(self):
        self.assertEqual(woocommerce_auth.localized_return(self.URL, 'ar'), self.URL)

    def test_an_unknown_locale_changes_nothing(self):
        for locale in (None, '', 'fr', '../evil', 'EN'):
            self.assertEqual(woocommerce_auth.localized_return(self.URL, locale), self.URL)

    def test_only_the_locale_segment_can_change(self):
        """The host and the rest of the path stay exactly as configured."""
        from urllib.parse import urlsplit
        out = urlsplit(woocommerce_auth.localized_return(self.URL, 'en'))
        base = urlsplit(self.URL)
        self.assertEqual((out.scheme, out.netloc), (base.scheme, base.netloc))
        self.assertEqual(out.path.split('/')[2:], base.path.split('/')[2:])

    def test_a_url_without_a_locale_segment_is_left_alone(self):
        plain = 'https://idrak.online/integrations/woocommerce/callback'
        self.assertEqual(woocommerce_auth.localized_return(plain, 'en'), plain)
