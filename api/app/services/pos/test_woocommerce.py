"""WooCommerce mapping, outbound guard and intent signing (T3.1, T3.2).

Pure tests: no database, no network. The order fixture follows the documented
v3 order shape field for field (developer.woocommerce.com/docs/apis/rest-api/v3),
and the same amounts are used for both tax modes, because a store that charges
tax inclusively and one that adds it must come to the same money — only where
the tax sits differs.
"""

import datetime as dt
import unittest
from decimal import Decimal

import httpx

from app.services.pos import model, net_guard, woocommerce as woo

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

    def test_incremental_sync_is_not_pretended_to_exist(self):
        adapter = woo.WooCommerceAdapter(f'https://{STORE}', 'ck', 'cs', {},
                                         transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
        with self.assertRaises(NotImplementedError):
            adapter.fetch_changes(None)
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
        """prices_include_tax moves where the tax sits, not what was paid."""
        net = woo.map_order(order()).payload
        gross = woo.map_order(inclusive()).payload
        self.assertEqual(gross.tax, Decimal('0'))
        self.assertEqual(gross.lines[0].unit_price, Decimal('11.600'))
        self.assertEqual(gross.lines[0].discount, Decimal('2.320'))
        self.assertEqual(net.total(), gross.total())
        self.assertEqual(gross.total(), Decimal('26.680'))

    def test_shipping_and_fees_stay_out_of_the_products_but_inside_the_check(self):
        sale = woo.map_order(order()).payload
        names = [l.product.name for l in sale.lines]
        self.assertEqual(names, ['Olive soap', 'Zaatar jar'])
        self.assertNotIn('Flat rate', names)
        self.assertNotIn('Gift wrap', names)
        self.assertEqual(woo._extras(order()), Decimal('3.480'))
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

    def test_a_cancelled_order_is_voided_and_a_refunded_one_is_returned(self):
        void = woo.map_order(order(status='cancelled'))
        self.assertEqual(void.type, model.EVENT_SALE_VOID)
        self.assertEqual(void.payload.status, 'void')
        returned = woo.map_order(order(status='refunded'))
        self.assertEqual(returned.type, model.EVENT_REFUND)
        self.assertEqual(returned.payload.status, 'returned')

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
    def test_a_refund_becomes_a_returned_sale_of_its_own(self):
        ev = woo.map_refund(DOC_REFUND, order(), branch='Online', store_id=STORE)
        self.assertEqual(ev.type, model.EVENT_REFUND)
        self.assertEqual(ev.external_id, '727-r801')
        self.assertEqual(ev.payload.invoice_number, '727-R801')
        self.assertEqual(ev.payload.status, 'returned')
        self.assertEqual(ev.payload.lines[0].quantity, Decimal('2'))
        self.assertEqual(ev.payload.total(), Decimal('-20.880'))
        ev.payload.validate()

    def test_a_refund_whose_lines_disagree_with_its_amount_is_not_imported(self):
        with self.assertRaises(woo.ReconciliationError):
            woo.map_refund({**DOC_REFUND, 'amount': '99.00'}, order())
        woo.map_refund({**DOC_REFUND, 'amount': '20.89'}, order())   # inside the tolerance

    def test_an_amount_only_refund_is_reported_instead_of_being_spread_by_guesswork(self):
        with self.assertRaises(model.InvalidEvent):
            woo.map_refund({**DOC_REFUND, 'line_items': []}, order())

    def test_a_refund_on_a_tax_inclusive_order_keeps_the_gross_price(self):
        ev = woo.map_refund(DOC_REFUND, inclusive())
        self.assertEqual(ev.payload.tax, Decimal('0'))
        self.assertEqual(ev.payload.total(), Decimal('-20.880'))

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
