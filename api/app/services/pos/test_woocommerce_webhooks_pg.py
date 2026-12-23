"""WooCommerce instant updates, against a store that keeps its own webhooks.

The mocked store behaves as WooCommerce 11 does, read from its source: it checks
a new address with an unsigned ping, never shows a secret back, signs the raw
body with base64 HMAC-SHA256, refuses writes made with a read key, and stops
delivering to a hook it has disabled. Everything on IDRAK's side is real.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import unittest
import unittest.mock as mock

import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.services.pos import jobs, reconcile, woocommerce as woo, woocommerce_auth as auth, woocommerce_webhooks as hooks
from app.services.pos.test_woocommerce import DOC_ORDER, STORE
from app.services.pos.test_woocommerce_pg import SyncCase

FOREIGN = {'id': 900, 'name': 'Shipping app', 'topic': 'order.created', 'status': 'active',
           'delivery_url': 'https://shipping.example.net/hook', '_secret': 'theirs'}


class HookStoreCase(SyncCase):
    scope = 'read_write'

    async def asyncSetUp(self):
        self.hooks = {900: dict(FOREIGN)}
        self.next_id, self.refuse, self.rejects_topic = 1, None, None
        await super().asyncSetUp()
        self.enterContext(mock.patch.dict(os.environ, {'POS_AUTOSYNC_WEBHOOKS': 'on'}))
        real = hooks.HookClient.__init__
        self.enterContext(mock.patch.object(hooks.HookClient, '__init__', lambda z, o, k, s, transport=None: real(
            z, o, k, s, transport=self.transport)))
        for sku, name in (('SOAP-1', 'Olive soap'), ('ZA-250', 'Zaatar jar')):
            await self.pool.execute("insert into products(org_id,name,sku,price) values($1,$2,$3,9)", self.org, name, sku)

    async def begin(self, store=f'https://{STORE}', ctx=None):
        return await auth.begin(store, ctx or self.ctx, transport=self.transport, instant=self.scope == 'read_write')

    def body(self, token, **over):
        return super().body(token, **{'key_permissions': self.scope, **over})

    def handle(self, request):
        path = request.url.path
        found = re.fullmatch(r'/wp-json/wc/v3/webhooks(?:/(\d+))?', path)
        if not found:
            if request.method != 'GET':
                raise AssertionError(f'IDRAK tried to write to {path}')
            return super().handle(request)
        self.calls.append((request.method, path))
        if self.refuse:
            return httpx.Response(self.refuse, json={'code': 'no'})
        if request.method != 'GET' and self.scope == 'read':
            return httpx.Response(401, json={'code': 'woocommerce_rest_authentication_error'})
        hid = int(found[1]) if found[1] else None
        body = json.loads(request.content) if request.content else {}
        shown = lambda h: {k: v for k, v in h.items() if k != '_secret'}  # noqa: E731
        if request.method == 'GET':
            return httpx.Response(200, json=[shown(h) for h in self.hooks.values()])
        if request.method == 'POST':
            if body['topic'] == self.rejects_topic:
                return httpx.Response(400, json={'code': 'woocommerce_rest_webhook_invalid_topic'})
            hid, self.next_id = self.next_id, self.next_id + 1
            self.hooks[hid] = {'id': hid}
        elif hid not in self.hooks:
            return httpx.Response(400, json={'code': 'woocommerce_rest_shop_webhook_invalid_id'})
        if request.method == 'DELETE':
            assert request.url.params.get('force') == 'true'
            return httpx.Response(200, json=shown(self.hooks.pop(hid)))
        self.hooks[hid] |= {**{k: v for k, v in body.items() if k != 'secret'}, '_secret': body['secret']}
        return httpx.Response(201 if request.method == 'POST' else 200, json=shown(self.hooks[hid]))

    def ours(self) -> dict:
        return {h['topic']: h for i, h in self.hooks.items() if i != 900}

    async def register(self) -> dict:
        return await hooks.assert_webhooks(await self.row(), str(self.org))

    def signed(self, topic, payload, *, secret=None, delivery='d1') -> tuple[dict, bytes]:
        raw = json.dumps(payload).encode()
        secret = secret or self.ours()[topic]['_secret']
        return {'x-wc-webhook-topic': topic, 'x-wc-webhook-delivery-id': delivery,
                'x-wc-webhook-signature': base64.b64encode(hmac.new(secret.encode(), raw, hashlib.sha256).digest()).decode()}, raw

    async def notify(self, topic, payload, **kw) -> dict:
        headers, raw = self.signed(topic, payload, **kw)
        return await hooks.receive(self.connection['connection_id'], headers, raw)

    async def work(self):
        with self.patched():
            return await jobs.refresh(self.org, self.connection['connection_id'], budget_seconds=20)

    async def waiting(self) -> dict:
        return {r['kind']: r['payload'] for r in await self.pool.fetch(
            "select kind, payload from pos_jobs where connection_id=$1 and state='queued'", self.connection['connection_id'])}

    async def settled(self):
        """Everything connecting queued is done."""
        await self.pool.execute('delete from pos_jobs where org_id=$1', self.org)


class WhatTheOwnerApproves(HookStoreCase):
    async def test_the_store_is_asked_for_exactly_what_was_chosen(self):
        for instant, scope in ((True, 'read_write'), (False, 'read')):
            started = await auth.begin(f'https://{STORE}', self.ctx, transport=self.transport, instant=instant)
            self.assertIn(f'scope={scope}&', started['authorize_url'])
            self.assertEqual(started['instant'], instant)

    async def test_a_key_with_any_other_access_is_refused_both_ways(self):
        before = (await self.stored())['credentials_encrypted']
        for instant, given in ((True, 'read'), (True, 'write'), (False, 'read_write'), (False, 'write'), (True, '')):
            started = await auth.begin(f'https://{STORE}', self.ctx, transport=self.transport, instant=instant)
            with self.assertRaises(HTTPException) as caught:
                await auth.callback(self.body(started['intent'], key_permissions=given))
            self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual((await self.stored())['credentials_encrypted'], before)

    async def test_an_approval_to_read_cannot_be_finished_as_one_to_write(self):
        started = await auth.begin(f'https://{STORE}', self.ctx, transport=self.transport, instant=False)
        await self.pool.execute("update pos_wc_intents set scope='read_write' where used_at is null")
        with self.assertRaises(HTTPException):
            await auth.callback(self.body(started['intent'], key_permissions='read_write'))

    async def test_the_database_holds_no_third_kind(self):
        import asyncpg
        with self.assertRaises(asyncpg.CheckViolationError):
            await self.pool.execute("update pos_wc_intents set scope='write'")


class Registering(HookStoreCase):
    async def test_connecting_queues_it_and_the_worker_registers_every_topic(self):
        self.assertTrue(self.connection['instant'])
        self.assertIn('webhook_health', await self.waiting())
        out = await jobs.run_maintenance_one(('webhook_health',), self.org, self.connection['connection_id'])
        self.assertEqual(out['report']['state'], 'recreated')
        self.assertEqual(set(self.ours()), set(woo.WEBHOOK_TOPICS))
        url = f"https://api.idrak.example/integrations/woocommerce/webhook/{self.connection['connection_id']}"
        self.assertEqual({(h['delivery_url'], h['status']) for h in self.ours().values()}, {(url, 'active')})
        self.assertEqual(self.hooks[900], FOREIGN)
        cfg = (await self.row())['config']
        self.assertEqual((cfg['webhooks'], cfg['autosync'], cfg['key_scope']),
                         (sorted(woo.WEBHOOK_TOPICS), 'webhook', 'read_write'))

    async def test_the_secret_is_one_per_connection_encrypted_and_plain_ascii(self):
        await self.register()
        secrets_ = {h['_secret'] for h in self.ours().values()}
        self.assertEqual(len(secrets_), 1)
        secret = secrets_.pop()
        # WooCommerce signs with the HTML-decoded secret, so nothing it could change.
        self.assertRegex(secret, r'^[A-Za-z0-9_-]{40,}$')
        row = await self.stored()
        self.assertNotIn(secret, json.dumps({k: str(v) for k, v in row.items()}))
        self.assertNotIn(secret, json.dumps((await self.row())['config']))
        self.assertEqual(auth._decrypt(row['webhook_secret_encrypted'])['secret'], secret)

    async def test_a_second_check_writes_nothing(self):
        await self.register()
        self.calls.clear()
        self.assertEqual((await self.register())['state'], 'healthy')
        self.assertEqual({m for m, _ in self.calls}, {'GET'})

    async def test_disabled_missing_moved_and_doubled_hooks_are_put_right_and_no_other_is_touched(self):
        await self.register()
        mine = sorted(i for i in self.hooks if i != 900)
        secret = self.hooks[mine[0]]['_secret']
        self.hooks[mine[0]].update(status='disabled', _secret='forgotten')
        gone = self.hooks.pop(mine[1])['topic']
        self.hooks[mine[2]]['delivery_url'] = self.hooks[mine[2]]['delivery_url'].replace('api.', 'old-api.')
        self.hooks[77] = {**self.hooks[mine[3]], 'id': 77}
        self.hooks[901] = {**FOREIGN, 'id': 901, 'status': 'disabled'}
        self.assertEqual((await self.register())['state'], 'recreated')
        ours = {i: h for i, h in self.hooks.items() if i < 900}
        self.assertEqual(sorted(h['topic'] for h in ours.values()), sorted(woo.WEBHOOK_TOPICS))
        self.assertIn(gone, self.ours())
        self.assertEqual({(h['status'], h['_secret']) for h in ours.values()}, {('active', secret)})
        self.assertEqual(len({h['delivery_url'] for h in ours.values()}), 1)
        self.assertEqual((self.hooks[900], self.hooks[901]), (FOREIGN, {**FOREIGN, 'id': 901, 'status': 'disabled'}))
        self.assertEqual(sorted((await self.stored())['webhook_ids']), sorted(ours))

    async def test_a_topic_the_store_does_not_know_does_not_cost_the_others(self):
        self.rejects_topic = 'order.restored'
        self.assertNotEqual((await self.register())['state'], 'failed')
        self.assertEqual(len(self.ours()), len(woo.WEBHOOK_TOPICS) - 1)

    async def test_a_store_that_refuses_is_read_on_the_schedule_and_told_so(self):
        for status in (401, 403):
            self.refuse = status
            outcome = await reconcile.check_webhook(await self.row())
            self.assertEqual((outcome['status'], outcome['report']['state']), ('success', 'failed'))
            row = await self.row()
            self.assertEqual((row['status'], row['last_error']), ('connected', None))
            self.assertNotIn('webhooks', row['config'])
            from app.services.pos import coverage
            self.assertEqual(coverage.summary(row)['instant_updates'], 'problem')

    async def test_a_store_off_the_air_is_tried_again_and_keeps_what_was_confirmed(self):
        await self.register()
        self.refuse = 503
        outcome = await reconcile.check_webhook(await self.row())
        self.assertEqual((outcome['status'], outcome['error']), ('failed', 'temporarily_unavailable'))
        self.assertTrue((await self.row())['config']['webhooks'])


class ReadingOnlyStaysReadingOnly(HookStoreCase):
    scope = 'read'

    async def test_nothing_is_registered_and_the_scheduled_check_says_why(self):
        self.assertFalse(self.connection['instant'])
        self.assertNotIn('webhook_health', await self.waiting())
        self.assertEqual((await self.register())['state'], 'consent_needed')
        outcome = await reconcile.check_webhook(await self.row())
        self.assertEqual((outcome['status'], outcome['report']['state']), ('success', 'consent_needed'))
        self.assertEqual({m for m, p in self.calls if 'webhooks' in p}, set())
        cfg = (await self.row())['config']
        self.assertEqual((cfg['autosync'], cfg['key_scope']), ('polling', 'read'))

    async def test_turning_instant_updates_on_keeps_the_connection_and_its_history(self):
        with self.patched():
            await jobs.refresh(self.org, self.connection['connection_id'], budget_seconds=20)
        before, was = await self.counts(), await self.row()
        self.assertGreater(before['sales'], 0)
        self.scope = 'read_write'
        again = await self.link()
        self.assertEqual((again['connection_id'], again['reconnected'], again['instant']),
                         (self.connection['connection_id'], True, True))
        await self.register()
        with self.patched():
            await jobs.refresh(self.org, again['connection_id'], budget_seconds=20)
        self.assertEqual(await self.counts(), before)
        now = await self.row()
        self.assertEqual(now['config']['branch_map'], was['config']['branch_map'])
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_connections where org_id=$1 and provider_code='woocommerce'", self.org), 1)
        self.assertEqual(len(self.ours()), len(woo.WEBHOOK_TOPICS))


class Receiving(HookStoreCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.register()
        await self.settled()

    async def rejected(self, conn_id, headers, raw):
        with self.assertRaises(hooks.Rejected):
            await hooks.receive(conn_id, headers, raw)
        self.assertEqual(await self.waiting(), {})
        self.assertEqual(await self.pool.fetchval('select count(*) from pos_webhook_deliveries'), 0)

    async def test_only_this_stores_own_signature_over_these_bytes_is_accepted(self):
        cid = self.connection['connection_id']
        headers, raw = self.signed('order.updated', {'id': 727})
        await self.rejected(cid, headers, raw + b' ')
        await self.rejected(cid, {**headers, 'x-wc-webhook-signature': ''}, raw)
        await self.rejected(cid, {**headers, 'x-wc-webhook-signature': 'not base64!'}, raw)
        await self.rejected(cid, *self.signed('order.updated', {'id': 727}, secret='someone-elses'))
        await self.rejected('not-a-uuid', headers, raw)
        await self.rejected('00000000-0000-0000-0000-000000000001', headers, raw)

    async def test_one_businesss_secret_opens_nothing_in_another(self):
        other = await self.pool.fetchval("insert into organizations(name,currency) values('Other','JOD') returning id")
        self.addAsyncCleanup(self.pool.execute, 'delete from organizations where id=$1', other)
        self.addAsyncCleanup(self.pool.execute, 'delete from pos_wc_credentials where org_id=$1', other)
        await self.pool.execute(
            '''insert into pos_wc_credentials(provider_code,account_ref,org_id,credentials_encrypted,webhook_secret_encrypted)
               values('woocommerce','other.example.com',$1,'x',$2)''', other, auth._encrypt({'secret': 'their-own'}))
        theirs = await self.pool.fetchval(
            """insert into pos_connections(org_id,provider_code,account_ref,display_name,status,config)
               values($1,'woocommerce','other.example.com','Other','connected','{"autosync":"webhook"}') returning id""", other)
        await self.rejected(str(theirs), *self.signed('order.updated', {'id': 727}))
        # And a connection row pointing at our store's address gains nothing by it.
        await self.pool.execute('update pos_connections set account_ref=$2 where id=$1', theirs, STORE)
        await self.rejected(str(theirs), *self.signed('order.updated', {'id': 727}))

    async def test_the_stores_unsigned_check_of_the_address_is_answered_and_does_nothing(self):
        self.assertEqual(await hooks.receive(self.connection['connection_id'], {}, b'webhook_id=12'), {'status': 'ok'})
        self.assertEqual(await self.waiting(), {})
        for raw in (b'webhook_id=12&x=1', b'{"id":727}', b''):
            await self.rejected(self.connection['connection_id'], {}, raw)

    async def test_an_order_queues_the_sales_pass_and_a_product_the_other_two(self):
        self.assertEqual(await self.notify('order.updated', {'id': 727}), {'status': 'queued'})
        waiting = await self.waiting()
        self.assertEqual({k: (p['trigger'], p['named']) for k, p in waiting.items()}, {'incremental': ('webhook', ['727'])})
        await self.settled()
        await self.notify('product.updated', {'id': 31, 'parent_id': 30, 'type': 'variation'})
        self.assertEqual({k: p['named'] for k, p in (await self.waiting()).items()}, {'catalog': ['30'], 'inventory': ['30']})

    async def test_the_same_delivery_twice_is_one_and_different_news_is_not(self):
        self.assertEqual((await self.notify('order.updated', {'id': 727}))['status'], 'queued')
        self.assertEqual((await self.notify('order.updated', {'id': 727}))['status'], 'duplicate')
        self.assertEqual((await self.notify('order.updated', {'id': 728}, delivery='d2'))['status'], 'queued')
        rows = await self.pool.fetch('select * from pos_jobs where org_id=$1', self.org)
        self.assertEqual([sorted(r['payload']['named']) for r in rows], [['727', '728']])

    async def test_nothing_is_taken_from_the_body(self):
        """A forged amount would need the secret; even then the store is what is read."""
        await self.notify('order.updated', {**DOC_ORDER, 'total': '999999.000'})
        await self.work()
        totals = [r['total'] for r in await self.pool.fetch('select total from sales where org_id=$1', self.org)]
        self.assertTrue(totals)
        self.assertTrue(all(t < 1000 for t in totals))

    async def test_an_unknown_topic_the_kill_switch_and_a_disconnected_store_do_nothing(self):
        secret = self.ours()['order.updated']['_secret']
        self.assertEqual(await self.notify('customer.updated', {'id': 1}, secret=secret), {'status': 'ignored'})
        with mock.patch.dict(os.environ, {'POS_AUTOSYNC_WEBHOOKS': 'off'}):
            self.assertEqual(await self.notify('order.updated', {'id': 1}), {'status': 'ignored'})
        await self.pool.execute("update pos_connections set status='disconnected' where id=$1", self.connection['connection_id'])
        await self.rejected(self.connection['connection_id'], *self.signed('order.updated', {'id': 1}))

    async def test_over_http(self):
        cid = self.connection['connection_id']
        headers, raw = self.signed('order.updated', {'id': 727})
        for path in (f'/integrations/woocommerce/webhook/{cid}', f'/integrations/webhooks/woocommerce/{cid}'):
            with mock.patch.object(hooks, 'receive', new=mock.AsyncMock(return_value={'status': 'queued'})) as got, \
                    mock.patch.object(db, 'init_pool', new=mock.AsyncMock()):
                self.assertEqual(TestClient(app).post(path, content=raw, headers=headers).status_code, 200)
            self.assertEqual((got.await_args.args[0], got.await_args.args[2]), (cid, raw), 'the bytes as sent')
            with mock.patch.object(hooks, 'receive', new=mock.AsyncMock(side_effect=hooks.Rejected())), \
                    mock.patch.object(db, 'init_pool', new=mock.AsyncMock()):
                self.assertEqual(TestClient(app).post(path, content=raw, headers=headers).status_code, 401)


class FromNotificationToTheBooks(HookStoreCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.register()
        await self.work()
        await self.settled()
        self.sale = lambda: self.pool.fetchrow(
            "select status, total from sales where org_id=$1 and invoice_number=$2", self.org, str(DOC_ORDER['number']))

    async def test_deliveries_are_timed_from_arrival_to_the_books(self):
        await self.notify('order.updated', {'id': DOC_ORDER['id'], 'date_modified_gmt': '2026-12-24T10:00:00'})
        self.assertIsNone(await self.pool.fetchval('select processed_at from pos_webhook_deliveries'))
        await self.work()
        row = await self.pool.fetchrow('select * from pos_webhook_deliveries')
        self.assertGreater(row['processed_at'], row['received_at'])
        self.assertEqual(row['source_at'].isoformat(), '2026-12-24T10:00:00+00:00')

    async def test_repeated_late_and_crossed_notifications_change_nothing(self):
        before, sale = await self.counts(), await self.sale()
        for n in range(6):
            topic = ('order.updated', 'order.created', 'product.updated')[n % 3]
            await self.notify(topic, {'id': DOC_ORDER['id'], 'date_modified_gmt': f'2020-01-0{n + 1}T00:00:00'}, delivery=f'late{n}')
            if n % 2:
                await self.work()
        await self.work()
        self.assertEqual(await self.counts(), before)
        self.assertEqual(await self.sale(), sale)

    async def test_an_order_put_back_on_hold_or_binned_leaves_the_totals_and_returns(self):
        self.assertEqual((await self.sale())['status'], 'completed')
        for n, status in enumerate(('on-hold', 'completed', 'trash', 'processing'), 1):
            self.orders = [{**DOC_ORDER, 'status': status, 'date_modified_gmt': f'2026-12-2{n}T10:00:00'}]
            await self.notify('order.updated', {'id': DOC_ORDER['id'], 'n': n}, delivery=str(n))
            await self.work()
            self.assertEqual((await self.sale())['status'],
                             'completed' if status in woo.REALISED_STATUSES else 'void', status)
        self.assertEqual(await self.pool.fetchval('select count(*) from sales where org_id=$1 and invoice_number=$2',
                                                  self.org, str(DOC_ORDER['number'])), 1)

    async def test_a_basket_nobody_paid_for_leaves_no_trace(self):
        before = await self.counts()
        self.orders = [{**DOC_ORDER, 'id': 9001, 'number': '9001', 'status': 'pending', 'date_paid_gmt': None}]
        await self.notify('order.created', {'id': 9001})
        await self.work()
        self.assertEqual(await self.counts(), before)

    async def test_reconciliation_finds_nothing_to_do_in_a_shop_that_is_right(self):
        with self.patched():
            for _ in range(2):
                report = (await reconcile.run(await self.row()))['report']
                self.assertEqual((report['missing'], report['stale']), (0, 0))

    async def test_reconciliation_recovers_what_no_notification_announced(self):
        self.orders = [DOC_ORDER, {**DOC_ORDER, 'id': 9002, 'number': '9002'}]
        with self.patched():
            report = (await reconcile.run(await self.row()))['report']
        self.assertEqual((report['missing'], report['recovered']), (1, 1))


class Disconnecting(HookStoreCase):
    async def test_our_hooks_leave_the_store_with_the_key_and_the_rest_stay(self):
        await self.register()
        await auth.disconnect(await self.row(), str(self.org), transport=self.transport)
        self.assertEqual(self.hooks, {900: FOREIGN})
        row = await self.stored()
        self.assertEqual((row['credentials_encrypted'], row['webhook_secret_encrypted'], row['webhook_ids']), (None, None, []))

    async def test_a_store_off_the_air_does_not_stop_its_owner_leaving(self):
        await self.register()
        self.refuse = 503
        await auth.disconnect(await self.row(), str(self.org), transport=self.transport)
        self.assertIsNone((await self.stored())['credentials_encrypted'])

    async def test_reconnecting_chooses_a_new_secret_and_keeps_one_hook_each(self):
        await self.register()
        old = self.ours()['order.updated']['_secret']
        self.refuse = 503          # the old hooks could not be removed
        await auth.disconnect(await self.row(), str(self.org), transport=self.transport)
        await self.pool.execute("update pos_connections set status='disconnected' where id=$1", self.connection['connection_id'])
        self.refuse = None
        self.connection = await self.link()
        await self.register()
        self.assertEqual(len(self.hooks), 1 + len(woo.WEBHOOK_TOPICS))
        now = {h['_secret'] for h in self.ours().values()}
        self.assertEqual(len(now), 1)
        self.assertNotIn(old, now)

    async def test_a_check_that_finishes_after_the_owner_left_does_not_bring_it_back(self):
        row = await self.row()
        await self.pool.execute("update pos_connections set status='disconnected' where id=$1", row['id'])
        await hooks._remember(row, str(self.org), [1], ['order.created', 'order.updated'])
        self.assertNotIn('webhooks', (await self.row())['config'])


class TheOnlyThingIdrakCanWrite(unittest.TestCase):
    def test_the_reading_client_has_no_way_to_write(self):
        self.assertFalse([n for n in dir(woo.Client) if n in ('post', 'put', 'delete', 'patch', 'create', 'update', '_write')])

    def test_the_writing_one_reaches_webhooks_and_nothing_else(self):
        seen = []

        def store(request):
            seen.append((request.method, request.url.path))
            return httpx.Response(200, json={'id': 1})
        client = hooks.HookClient(f'https://{STORE}', 'k', 's', transport=httpx.MockTransport(store))
        client.create({}), client.update(5, {}), client.delete(5)
        self.assertEqual(seen, [('POST', '/wp-json/wc/v3/webhooks'), ('PUT', '/wp-json/wc/v3/webhooks/5'),
                                ('DELETE', '/wp-json/wc/v3/webhooks/5')])
        for sneaky in ('../orders/5', '5/../../orders', None and 0 or 'x'):
            with self.assertRaises(ValueError):
                client.update(sneaky, {})
        self.assertEqual(len(seen), 3)
