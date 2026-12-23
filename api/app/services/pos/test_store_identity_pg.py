"""One shop is one connection, one branch and one history, wherever it lives.

Production held a single WooCommerce store twice. Its address had changed between
two sessions, the address was all IDRAK knew it by, and so the second visit made a
second branch, imported all thirteen of its sales again and counted the same 35
bags of coffee as 70. These run the whole linking flow against a real database
and a store under test control, from both sides: the store that moved must be
recognised, and two shops that merely look alike must never be joined.
"""

import datetime as dt
import unittest.mock as mock
from decimal import Decimal

import httpx

from app.services.pos import jobs, pipeline, review, woocommerce as woo, woocommerce_auth as auth
from app.services.pos.test_woocommerce import DOC_ORDER, STORE
from app.services.pos.test_woocommerce_pg import SyncCase

MOVED = 'new-home.example.com'
UID = 'ddb22e5e-1975-4d1a-a1c3-8283d7e45c07'
OTHER_UID = '0a1b2c3d-1111-4222-8333-444455556666'


class IdentityCase(SyncCase):
    """Stores by host: which are answering, and who each says it is."""

    async def asyncSetUp(self):
        self.sites = {STORE: {'uid': UID, 'home': f'https://{STORE}'}}
        self.modified = None
        await super().asyncSetUp()

    def handle(self, request):
        site = self.sites.get(request.url.host)
        if site is None:
            raise httpx.ConnectError('no such host', request=request)
        path = request.url.path
        if path.endswith('/system_status'):
            if not site['uid']:
                return httpx.Response(403, json={'code': 'woocommerce_rest_cannot_view'})
            return httpx.Response(200, json={'environment': {'store_id': site['uid'], 'home_url': site['home']}})
        if path == '/wp-json/':
            return httpx.Response(200, json={'name': 'Olive &amp; Co'})
        if path.endswith('/orders') and request.url.params.get('include'):
            wanted = set(request.url.params['include'].split(','))
            return httpx.Response(200, json=[o for o in site.get('orders', self.orders) if str(o['id']) in wanted])
        return super().handle(request)

    async def link_at(self, host):
        # The connection itself asks the old address who it is, so its client has
        # to go through the same mocked transport.
        started = await self.begin(f'https://{host}')
        await auth.callback(self.body(started['intent']))
        return await auth.finish(started['intent'], self.ctx, transport=self.transport)

    async def shape(self):
        return {t: await self.pool.fetchval(f'select count(*) from {t} where org_id=$1', self.org)
                for t in ('branches', 'sales', 'products', 'inventory_levels')} | {
            'connections': await self.pool.fetchval(
                "select count(*) from pos_connections where org_id=$1 and provider_code='woocommerce'", self.org)}

    async def read_everything(self):
        with self.patched():
            for stream in ('catalog', 'inventory'):
                await pipeline.run_stream(str(self.org), await self.row(), stream)
            events = [woo.map_order(o, branch='x', store_id=(await self.row())['account_ref']) for o in self.orders]
            await pipeline.apply_events(str(self.org), await self.row(), events)


class AStoreThatMoved(IdentityCase):
    async def test_it_is_the_same_connection_with_the_same_branch_and_history(self):
        await self.read_everything()
        before, stock = await self.shape(), await self.pool.fetchval(
            'select sum(quantity) from inventory_levels where org_id=$1', self.org)
        self.assertGreater(before['sales'], 0)
        self.sites = {MOVED: {'uid': UID, 'home': f'https://{MOVED}'}}

        again = await self.link_at(MOVED)

        self.assertTrue(again['reconnected'])
        self.assertEqual(again['connection_id'], self.connection['connection_id'])
        row = await self.row()
        self.assertEqual((row['account_ref'], row['config']['origin']), (STORE, f'https://{MOVED}'))
        await self.read_everything()
        self.assertEqual(await self.shape(), before)
        self.assertEqual(await self.pool.fetchval(
            'select sum(quantity) from inventory_levels where org_id=$1', self.org), stock)

    async def test_a_connection_from_before_the_id_was_recorded_is_known_by_its_orders(self):
        self.orders = [DOC_ORDER, {**DOC_ORDER, 'id': 728, 'number': '728', 'date_paid_gmt': '2026-03-12T10:00:00'}]
        await self.read_everything()
        await self.pool.execute("update pos_connections set status='disconnected', "
                                "config = config - 'store_uuid' - 'home_url' where org_id=$1", self.org)
        self.sites = {MOVED: {'uid': UID, 'home': f'https://{MOVED}'}}
        again = await self.link_at(MOVED)
        self.assertEqual(again['connection_id'], self.connection['connection_id'])
        self.assertEqual((await self.row())['config']['store_uuid'], UID)

    async def test_the_key_moves_with_the_store_and_the_old_address_keeps_none(self):
        self.sites = {MOVED: {'uid': UID, 'home': f'https://{MOVED}'}}
        await self.link_at(MOVED)
        self.assertIsNotNone((await self.stored(STORE))['credentials_encrypted'])
        self.assertIsNone((await self.stored(MOVED))['credentials_encrypted'])


class ShopsThatOnlyLookAlike(IdentityCase):
    async def test_a_different_store_is_its_own_connection_and_branch(self):
        self.sites[MOVED] = {'uid': OTHER_UID, 'home': f'https://{MOVED}'}
        other = await self.link_at(MOVED)
        self.assertNotEqual(other['connection_id'], self.connection['connection_id'])
        shape = await self.shape()
        self.assertEqual((shape['connections'], shape['branches']), (2, 2))

    async def test_a_copy_that_inherited_the_id_stays_apart_while_the_original_answers(self):
        """A staging copy of a shop carries its id. Both sites are real."""
        self.sites[MOVED] = {'uid': UID, 'home': f'https://{MOVED}'}
        real = woo.Client.__init__

        def init(zelf, *a, **kw):
            kw['transport'] = self.transport
            return real(zelf, *a, **kw)
        with mock.patch.object(woo.Client, '__init__', init):
            other = await self.link_at(MOVED)
        self.assertNotEqual(other['connection_id'], self.connection['connection_id'])

    async def test_the_same_order_number_paid_at_another_moment_proves_nothing(self):
        self.orders = [DOC_ORDER, {**DOC_ORDER, 'id': 728, 'number': '728'}]
        await self.read_everything()
        await self.pool.execute("update pos_connections set status='disconnected', "
                                "config = config - 'store_uuid' - 'home_url' where org_id=$1", self.org)
        theirs = [{**o, 'date_paid_gmt': '2026-01-05T09:00:00'} for o in self.orders]
        self.sites = {MOVED: {'uid': None, 'home': None, 'orders': theirs}}
        other = await self.link_at(MOVED)
        self.assertNotEqual(other['connection_id'], self.connection['connection_id'])

    async def test_another_store_at_a_reused_address_does_not_inherit_the_first_ones_books(self):
        await self.read_everything()
        self.sites = {STORE: {'uid': OTHER_UID, 'home': f'https://{STORE}'}}
        other = await self.link_at(STORE)
        self.assertNotEqual(other['connection_id'], self.connection['connection_id'])
        old = await self.pool.fetchrow('select status, account_ref from pos_connections where id=$1',
                                       self.connection['connection_id'])
        self.assertEqual(old['status'], 'disconnected')
        new = await self.pool.fetchval('select account_ref from pos_connections where id=$1', other['connection_id'])
        self.assertEqual(new, f'{STORE}~{OTHER_UID[:8]}')


class StockFollowsTheSale(IdentityCase):
    async def test_a_sale_and_the_balance_it_leaves_arrive_in_the_same_pass(self):
        """35 in IDRAK, 33 in the store: the order had arrived and its stock had not."""
        await self.read_everything()
        now = dt.datetime.now(dt.timezone.utc)
        stamp = now.strftime('%Y-%m-%dT%H:%M:%S')
        soap = next(p for p in self.products if p['sku'] == 'SOAP-1')
        self.products = [{**p, 'stock_quantity': 38} if p is soap else p for p in self.products]
        self.orders = [{**DOC_ORDER, 'id': 900, 'number': '900', 'date_paid_gmt': stamp, 'date_modified_gmt': stamp,
                        'line_items': [{**li, 'product_id': soap['id'], 'variation_id': 0} for li in DOC_ORDER['line_items']]}]
        with self.patched():
            out = await pipeline.run_sync(str(self.org), None, await self.row(), trigger='scheduled')
        self.assertGreaterEqual(out['imported'], 1)
        self.assertEqual(await self.pool.fetchval(
            """select il.quantity from inventory_levels il join products p on p.id=il.product_id
               where il.org_id=$1 and p.sku='SOAP-1'""", self.org), Decimal('38'))

    async def test_a_pass_that_finds_nothing_new_writes_nothing(self):
        await self.read_everything()
        jobs_before = await self.pool.fetchval('select count(*) from pos_sync_jobs where org_id=$1', self.org)
        with self.patched():
            out = await pipeline.run_stream(str(self.org), await self.row(), 'inventory', trigger='scheduled')
        self.assertEqual((out['imported'], out['updated']), (0, 0))
        self.assertGreater(out['fetched'], 0)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_sync_jobs where org_id=$1', self.org), jobs_before)

    async def test_a_level_that_drifted_is_put_right_though_the_store_said_nothing_new(self):
        await self.read_everything()
        await self.pool.execute('update inventory_levels set quantity=1 where org_id=$1', self.org)
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'inventory', trigger='scheduled')
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from inventory_levels where org_id=$1 and quantity=1', self.org), 0)


class AQuestionWithAnAnswer(IdentityCase):
    """An order naming a product IDRAK does not have, from question to books."""

    async def ask(self):
        order = {**DOC_ORDER, 'id': 910, 'number': '910', 'line_items': [
            {**li, 'product_id': 5000 + i, 'variation_id': 0, 'sku': '', 'global_unique_id': ''}
            for i, li in enumerate(DOC_ORDER['line_items'])]}
        self.orders = [order]
        ev = woo.map_order(order, branch='x', store_id=STORE)
        await pipeline.apply_events(str(self.org), await self.row(), [ev])
        return await review.questions(str(self.org))

    async def test_it_names_the_item_and_offers_the_likely_product(self):
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
        q, = await self.ask()
        self.assertEqual((q['kind'], q['reason']), ('product', 'unmatched_product'))
        self.assertEqual(q['item']['name'], 'Olive soap')
        self.assertEqual(q['suggestions'][0]['name'], 'Olive soap')
        self.assertEqual(q['source_reference'], '910')

    async def test_one_item_is_one_question_however_often_it_sold(self):
        await self.ask()
        self.assertEqual(await review.waiting(str(self.org)), 1)
        await self.pool.execute(
            """insert into pos_conflicts(org_id,connection_id,event_type,external_id,kind,reference_id,reason)
               select org_id,connection_id,event_type,external_id||'-again',kind,reference_id,reason
                 from pos_conflicts where org_id=$1""", self.org)
        self.assertEqual(await review.waiting(str(self.org)), 1)

    async def test_answering_it_brings_the_sale_in_without_anyone_syncing(self):
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
        for _ in range(len(DOC_ORDER['line_items'])):
            q, = await self.ask()
            await review.match(str(self.org), str(self.user), str(q['id']),
                               product_id=q['suggestions'][0]['id'], create=False)
        self.assertEqual(await self.pool.fetchval('select count(*) from sales where org_id=$1', self.org), 0)
        # The order is older than the checkpoint, so only being asked for by
        # number brings it back.
        await self.pool.execute("update pos_connections set cursor=$2 where id=$1", self.connection['connection_id'],
                                {'updated_at_min': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')})
        with self.patched():
            await pipeline.run_sync(str(self.org), None, await self.row(), trigger='scheduled')
        self.assertEqual(await self.pool.fetchval('select count(*) from sales where org_id=$1', self.org), 1)
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_sync_errors where org_id=$1 and status='open'", self.org), 0)
        self.assertEqual(await review.questions(str(self.org)), [])

    async def test_a_new_product_can_be_made_from_what_the_source_said(self):
        q, = await self.ask()
        out = await review.match(str(self.org), str(self.user), str(q['id']), product_id=None, create=True)
        made = await self.pool.fetchrow('select name, price from products where id=$1', out['product_id'])
        self.assertEqual((made['name'], made['price']), ('Olive soap', Decimal('10.000')))

    async def test_another_business_can_neither_answer_nor_be_answered_with(self):
        q, = await self.ask()
        other = await self.pool.fetchval("insert into organizations(name) values('Other') returning id")
        self.addAsyncCleanup(self.pool.execute, 'delete from organizations where id=$1', other)
        theirs = await self.pool.fetchval("insert into products(org_id,name) values($1,'Theirs') returning id", other)
        with self.assertRaises(LookupError):
            await review.match(str(other), str(self.user), str(q['id']), product_id=str(theirs), create=False)
        with self.assertRaises(LookupError):
            await review.match(str(self.org), str(self.user), str(q['id']), product_id=str(theirs), create=False)
        self.assertFalse(await review.set_aside(str(other), str(self.user), str(q['id'])))

    async def test_a_record_left_out_stays_out_and_stops_troubling_the_connection(self):
        q, = await self.ask()
        self.assertTrue(await review.set_aside(str(self.org), str(self.user), str(q['id'])))
        self.assertEqual(await self.ask(), [])
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_sync_errors where org_id=$1 and status='open'", self.org), 0)

    async def test_the_same_failure_seen_again_is_one_error_and_one_question(self):
        for _ in range(3):
            self.assertEqual(len(await self.ask()), 1)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_sync_errors where org_id=$1', self.org), 1)


class TheFirstImportFinishes(IdentityCase):
    async def test_every_window_is_read_in_one_go_products_first(self):
        """Weeks of history used to arrive one pass at a time, a quarter hour apart."""
        order = []

        async def sync(org, user, conn, **kw):
            order.append('sales')
            return {'status': 'success', 'has_more': order.count('sales') < 4}

        async def stream(org, conn, kind, **kw):
            order.append(kind)
            return {'status': 'success'}
        with mock.patch.object(pipeline, 'run_sync', sync), mock.patch.object(pipeline, 'run_stream', stream):
            out = await jobs.refresh(str(self.org), self.connection['connection_id'])
        self.assertEqual(order, ['catalog', 'sales', 'sales', 'sales', 'sales', 'inventory'])
        self.assertEqual(out['status'], 'success')

    async def test_an_open_app_asks_only_for_what_is_stale_and_only_its_own(self):
        cid = self.connection['connection_id']
        await self.pool.execute('delete from pos_jobs where org_id=$1', self.org)
        await self.pool.execute('update pos_connections set last_sync_at=now() where org_id=$1', self.org)
        self.assertEqual(await jobs.enqueue_stale(str(self.org)), [])
        await self.pool.execute("update pos_connections set last_sync_at=now()-interval '3 minutes' where id=$1", cid)
        other = await self.pool.fetchval("insert into organizations(name) values('Other') returning id")
        self.addAsyncCleanup(self.pool.execute, 'delete from organizations where id=$1', other)
        self.assertEqual(await jobs.enqueue_stale(str(other)), [])
        self.assertEqual([str(i) for i in await jobs.enqueue_stale(str(self.org))], [str(cid)])
        self.assertEqual(await jobs.enqueue_stale(str(self.org)), [], 'already on its way')
