"""WooCommerce linking end to end on a disposable PostgreSQL (T3.1).

The real flow runs over a mocked store transport and real transactions, so the
intent's single use, expiry and tenant binding, the key's encryption at rest,
the read-only requirement, the store-to-organization binding and the currency
guard are all observed against the database rather than asserted about it.

Fixtures follow the documented shapes: the callback body WooCommerce posts
({key_id, user_id, consumer_key, consumer_secret, key_permissions}), the
settings value for woocommerce_currency, and the v3 order (see test_woocommerce).
"""

import asyncio
import json
import os
import unittest.mock as mock
import uuid

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app import db
from app.auth import Ctx, User
from app.services.pos import net_guard, pipeline, woocommerce as woo, woocommerce_auth as auth
from app.services.pos.pg_support import ConnectPostgresCase
from app.services.pos.test_woocommerce import DOC_ORDER, STORE

ENV = {'WOOCOMMERCE_ENABLED': 'on',
       'WOOCOMMERCE_CALLBACK_URL': 'https://api.idrak.example/integrations/woocommerce/callback',
       'WOOCOMMERCE_RETURN_URL': 'https://app.idrak.example/en/app/integrations/woocommerce/callback'}


class StoreCase(ConnectPostgresCase):
    """A store that answers as a WooCommerce store, with every reply under test control."""

    currency = 'JOD'

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.enterContext(mock.patch.dict(os.environ, {
            **ENV, 'IDRAK_CONNECT_ENCRYPTION_KEY': Fernet.generate_key().decode()}))
        await self.pool.execute('update organizations set currency=$2 where id=$1', self.org, 'JOD')
        # The store binding outlives an organization by design (a store stays its
        # business's, even after disconnect), so each test starts from no binding
        # and clears its own before the organization is removed.
        for table in ('pos_wc_credentials', 'pos_wc_intents'):
            await self.pool.execute(f'delete from {table}')
            self.addAsyncCleanup(self.pool.execute, f'delete from {table}')
        self.user = await self.pool.fetchval(
            'insert into auth.users(id) values(gen_random_uuid()) returning id')
        self.addAsyncCleanup(self.pool.execute, 'delete from auth.users where id=$1', self.user)
        self.ctx = Ctx(User(str(self.user), 'owner@example.org', None, False), str(self.org), 'owner')
        self.calls = []
        self.orders = [DOC_ORDER]
        self.settings_status = 200
        # The guard is exercised directly in test_woocommerce; here the transport is
        # mocked, so no name is resolved and no socket is opened.
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path))
        if path == '/wp-json/wc/v3':
            return httpx.Response(200, json={'namespace': 'wc/v3', 'version': '9.4.0'})
        if path.endswith('/settings/general/woocommerce_currency'):
            if self.settings_status != 200:
                return httpx.Response(self.settings_status, json={'code': 'woocommerce_rest_cannot_view'})
            return httpx.Response(200, json={'id': 'woocommerce_currency', 'value': self.currency})
        if path.endswith('/orders'):
            return httpx.Response(200, json=self.orders)
        return httpx.Response(404, json={'code': 'rest_no_route'})

    async def begin(self, store=f'https://{STORE}', ctx=None):
        return await auth.begin(store, ctx or self.ctx, transport=self.transport)

    def body(self, token, **over) -> dict:
        return {'key_id': 7, 'user_id': token, 'consumer_key': 'ck_' + 'a' * 40,
                'consumer_secret': 'cs_' + 'b' * 40, 'key_permissions': 'read', **over}

    async def stored(self, account_ref=STORE) -> dict | None:
        return await self.pool.fetchrow(
            'select * from pos_wc_credentials where provider_code=$1 and account_ref=$2',
            auth.PROVIDER, account_ref)

    async def link(self, ctx=None) -> dict:
        """The whole happy path: begin, the store's callback, then finish."""
        started = await self.begin(ctx=ctx)
        await auth.callback(self.body(started['intent']))
        return await auth.finish(started['intent'], ctx or self.ctx, transport=self.transport)


class BeginTests(StoreCase):
    async def test_a_store_address_is_validated_before_anything_is_stored(self):
        for bad in ('http://shop.example.com', 'https://127.0.0.1', 'https://shop.internal',
                    'https://user:pw@shop.example.com', 'not a url at all'):
            with self.assertRaises(HTTPException) as caught:
                await self.begin(bad)
            self.assertEqual(caught.exception.status_code, 400, bad)
        self.assertEqual(await self.pool.fetchval('select count(*) from pos_wc_intents'), 0)
        self.assertEqual(self.calls, [])

    async def test_beginning_records_one_intent_and_returns_the_stores_own_url(self):
        started = await self.begin()
        self.assertTrue(started['authorize_url'].startswith(f'https://{STORE}/wc-auth/v1/authorize?'))
        self.assertIn('scope=read', started['authorize_url'])
        self.assertEqual(started['store'], STORE)
        self.assertEqual(started['wc_version'], '9.4.0')
        row = await self.pool.fetchrow('select * from pos_wc_intents')
        self.assertEqual(str(row['org_id']), str(self.org))
        self.assertEqual(str(row['user_id']), str(self.user))
        self.assertEqual(row['origin'], f'https://{STORE}')
        self.assertIsNone(row['used_at'])
        self.assertEqual(self.calls, [('GET', '/wp-json/wc/v3')])

    async def test_an_address_that_is_not_woocommerce_is_refused(self):
        def handler(request):
            return httpx.Response(200, json={'hello': 'wordpress'})

        self.transport = httpx.MockTransport(handler)
        with self.assertRaises(HTTPException) as caught:
            await self.begin()
        self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual(await self.pool.fetchval('select count(*) from pos_wc_intents'), 0)

    async def test_a_store_that_does_not_answer_is_a_temporary_failure(self):
        self.transport = httpx.MockTransport(lambda r: httpx.Response(503, json={}))
        with self.assertRaises(HTTPException) as caught:
            await self.begin()
        self.assertEqual(caught.exception.status_code, 502)

    async def test_a_store_bound_to_another_business_cannot_be_started(self):
        other = await self.pool.fetchval("insert into organizations(name) values('Other') returning id")
        self.addAsyncCleanup(self.pool.execute, 'delete from organizations where id=$1', other)
        # A binding holds its organization in place (on delete restrict), so it goes first.
        self.addAsyncCleanup(self.pool.execute, 'delete from pos_wc_credentials where org_id=$1', other)
        await self.pool.execute(
            '''insert into pos_wc_credentials(provider_code, account_ref, org_id, credentials_encrypted)
               values($1,$2,$3,'x')''', auth.PROVIDER, STORE, other)
        with self.assertRaises(HTTPException) as caught:
            await self.begin()
        self.assertEqual(caught.exception.status_code, 409)


class CallbackTests(StoreCase):
    async def test_the_store_key_is_stored_encrypted_and_never_in_the_clear(self):
        started = await self.begin()
        result = await auth.callback(self.body(started['intent']))
        self.assertEqual(result, {'stored': True, 'store': STORE})
        self.assertNotIn('consumer_secret', json.dumps(result))
        row = await self.stored()
        blob = row['credentials_encrypted']
        self.assertNotIn('cs_', blob)
        self.assertNotIn('ck_', blob)
        self.assertEqual(row['key_permissions'], 'read')
        self.assertEqual(str(row['org_id']), str(self.org))
        creds = auth._decrypt(blob)
        self.assertEqual(creds['consumer_secret'], 'cs_' + 'b' * 40)

    async def test_a_replayed_callback_claims_nothing(self):
        started = await self.begin()
        await auth.callback(self.body(started['intent']))
        first = (await self.stored())['credentials_encrypted']
        with self.assertRaises(HTTPException) as caught:
            await auth.callback(self.body(started['intent'], consumer_secret='cs_' + 'z' * 40))
        self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual((await self.stored())['credentials_encrypted'], first)

    async def test_an_expired_intent_claims_nothing(self):
        started = await self.begin()
        await self.pool.execute("update pos_wc_intents set expires_at = now() - interval '1 minute'")
        with self.assertRaises(HTTPException):
            await auth.callback(self.body(started['intent']))
        self.assertIsNone(await self.stored())

    async def test_an_unknown_or_forged_intent_claims_nothing(self):
        await self.begin()
        forged = auth.sign_intent(str(uuid.uuid4()), self.org, self.user, f'https://{STORE}',
                                  int(__import__('time').time()) + 600)
        for token in (forged, 'rubbish', ''):
            with self.assertRaises(HTTPException):
                await auth.callback(self.body(token))
        self.assertIsNone(await self.stored())

    async def test_a_signature_from_another_key_claims_nothing(self):
        """An intent row can exist and still be refused: the signature is bound to
        the organization, the user and the origin, not just to the nonce."""
        started = await self.begin()
        nonce = str((await self.pool.fetchrow('select nonce from pos_wc_intents'))['nonce'])
        expires = int(auth.parse_intent(started['intent'])['expires'])
        wrong = f'{nonce}.{expires}.' + 'a' * 64
        with self.assertRaises(HTTPException):
            await auth.callback(self.body(wrong))
        # The row is spent by the claim, so even a correct retry now finds nothing.
        self.assertIsNone(await self.stored())

    async def test_a_key_that_is_not_read_only_is_refused_and_not_stored(self):
        for permissions in ('write', 'read_write', 'READ_WRITE', '', 'admin'):
            started = await self.begin()
            with self.assertRaises(HTTPException) as caught:
                await auth.callback(self.body(started['intent'], key_permissions=permissions))
            self.assertEqual(caught.exception.status_code, 400, permissions)
            self.assertIsNone(await self.stored(), permissions)

    async def test_a_malformed_callback_body_is_refused(self):
        started = await self.begin()
        for payload in ('not a dict', {}, {'user_id': started['intent']},
                        self.body(started['intent'], consumer_key='x'),
                        self.body(started['intent'], consumer_secret=''),
                        self.body(started['intent'], consumer_secret='c' * 9000)):
            with self.assertRaises(HTTPException):
                await auth.callback(payload)
        self.assertIsNone(await self.stored())

    async def test_two_callbacks_racing_leave_one_key_and_one_claim(self):
        started = await self.begin()
        results = await asyncio.gather(
            auth.callback(self.body(started['intent'])),
            auth.callback(self.body(started['intent'])),
            return_exceptions=True)
        ok = [r for r in results if not isinstance(r, Exception)]
        failed = [r for r in results if isinstance(r, HTTPException)]
        self.assertEqual(len(ok), 1)
        self.assertEqual(len(failed), 1)
        self.assertEqual(await self.pool.fetchval('select count(*) from pos_wc_credentials'), 1)

    async def test_a_second_business_cannot_take_a_bound_store(self):
        """The binding is checked again at the callback, under the store's lock,
        not only when the owner started."""
        await self.link()
        other = await self.pool.fetchval("insert into organizations(name) values('Other') returning id")
        self.addAsyncCleanup(self.pool.execute, 'delete from organizations where id=$1', other)
        other_user = await self.pool.fetchval(
            'insert into auth.users(id) values(gen_random_uuid()) returning id')
        self.addAsyncCleanup(self.pool.execute, 'delete from auth.users where id=$1', other_user)
        nonce = str(uuid.uuid4())
        expires = int(__import__('time').time()) + 600
        token = auth.sign_intent(nonce, other, other_user, f'https://{STORE}', expires)
        await self.pool.execute(
            '''insert into pos_wc_intents(nonce, org_id, user_id, origin, expires_at)
               values($1,$2,$3,$4, now() + interval '10 minutes')''',
            uuid.UUID(nonce), other, other_user, f'https://{STORE}')
        with self.assertRaises(HTTPException) as caught:
            await auth.callback({'key_id': 9, 'user_id': f'{nonce}.{expires}.' + token.split(".")[-1],
                                 'consumer_key': 'ck_' + 'c' * 40, 'consumer_secret': 'cs_' + 'd' * 40,
                                 'key_permissions': 'read'})
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(str((await self.stored())['org_id']), str(self.org))


class FinishTests(StoreCase):
    async def test_a_linked_store_becomes_a_connection_of_this_business(self):
        result = await self.link()
        self.assertEqual(result['currency'], 'JOD')
        self.assertFalse(result['automatic_updates'])
        conn = await self.pool.fetchrow(
            'select * from pos_connections where id=$1 and org_id=$2',
            uuid.UUID(result['connection_id']), self.org)
        self.assertEqual(conn['provider_code'], 'woocommerce')
        self.assertEqual(conn['account_ref'], STORE)
        self.assertEqual(conn['status'], 'connected')
        cfg = json.loads(conn['config']) if isinstance(conn['config'], str) else conn['config']
        self.assertEqual(cfg['channel'], 'online')
        self.assertEqual(cfg['origin'], f'https://{STORE}')
        self.assertTrue(cfg['branch_id'])
        # Reading orders on a schedule is T3.3: nothing is queued yet.
        self.assertEqual(await self.pool.fetchval('select count(*) from pos_jobs'), 0)
        self.assertTrue(await self.pool.fetchval(
            "select count(*) from audit_log where action='pos.woocommerce_connected'"))

    async def test_linking_twice_keeps_one_connection_and_one_branch(self):
        first = await self.link()
        second = await self.link()
        self.assertEqual(first['connection_id'], second['connection_id'])
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_connections where org_id=$1 and provider_code=$2',
            self.org, 'woocommerce'), 1)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from branches where org_id=$1', self.org), 1)

    async def test_a_currency_mismatch_refuses_the_connection(self):
        self.currency = 'USD'
        started = await self.begin()
        await auth.callback(self.body(started['intent']))
        with self.assertRaises(HTTPException) as caught:
            await auth.finish(started['intent'], self.ctx, transport=self.transport)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn('USD', caught.exception.detail)
        self.assertEqual(await self.pool.fetchval('select count(*) from pos_connections where provider_code=$1',
                                                  'woocommerce'), 0)

    async def test_the_currency_falls_back_to_an_order_when_settings_are_refused(self):
        """A read key whose WordPress user may not manage the store still states a
        currency on every order; nothing is assumed from silence."""
        self.settings_status = 403
        result = await self.link()
        self.assertEqual(result['currency'], 'JOD')

    async def test_a_store_that_states_no_currency_is_refused_rather_than_guessed(self):
        self.settings_status = 403
        self.orders = []
        started = await self.begin()
        await auth.callback(self.body(started['intent']))
        with self.assertRaises(HTTPException) as caught:
            await auth.finish(started['intent'], self.ctx, transport=self.transport)
        self.assertEqual(caught.exception.status_code, 502)

    async def test_finishing_before_the_store_sent_its_key_is_refused(self):
        started = await self.begin()
        with self.assertRaises(HTTPException) as caught:
            await auth.finish(started['intent'], self.ctx, transport=self.transport)
        self.assertEqual(caught.exception.status_code, 409)

    async def test_another_user_or_business_cannot_finish_this_link(self):
        started = await self.begin()
        await auth.callback(self.body(started['intent']))
        other_org = await self.pool.fetchval("insert into organizations(name) values('Other') returning id")
        self.addAsyncCleanup(self.pool.execute, 'delete from organizations where id=$1', other_org)
        intruder = Ctx(User(str(uuid.uuid4()), 'x@example.org', None, False), str(other_org), 'owner')
        with self.assertRaises(HTTPException) as caught:
            await auth.finish(started['intent'], intruder, transport=self.transport)
        self.assertEqual(caught.exception.status_code, 400)
        same_org_other_user = Ctx(User(str(uuid.uuid4()), 'y@example.org', None, False),
                                  str(self.org), 'owner')
        with self.assertRaises(HTTPException):
            await auth.finish(started['intent'], same_org_other_user, transport=self.transport)


class CredentialAccessTests(StoreCase):
    async def test_credentials_are_only_readable_by_the_owning_business(self):
        await self.link()
        creds = await auth.credentials({'account_ref': STORE}, self.org)
        self.assertEqual(creds['consumer_key'], 'ck_' + 'a' * 40)
        with self.assertRaises(woo.SourceAuthError):
            await auth.credentials({'account_ref': STORE}, str(uuid.uuid4()))
        with self.assertRaises(woo.SourceAuthError):
            await auth.credentials({'account_ref': 'other-shop.example.com'}, self.org)

    async def test_a_key_recorded_as_more_than_read_is_not_handed_out(self):
        await self.link()
        await self.pool.execute(
            "update pos_wc_credentials set credentials_encrypted=$2, key_permissions='read_write'"
            ' where account_ref=$1', STORE,
            auth._encrypt({'consumer_key': 'ck', 'consumer_secret': 'cs',
                           'origin': f'https://{STORE}', 'permissions': 'read_write'}))
        with self.assertRaises(woo.SourceAuthError):
            await auth.credentials({'account_ref': STORE}, self.org)

    async def test_disconnecting_wipes_the_key_and_keeps_the_binding(self):
        await self.link()
        conn = await self.pool.fetchrow(
            'select * from pos_connections where org_id=$1 and provider_code=$2', self.org, 'woocommerce')
        await auth.disconnect(dict(conn), self.org)
        row = await self.stored()
        self.assertIsNone(row['credentials_encrypted'])
        self.assertEqual(str(row['org_id']), str(self.org))
        with self.assertRaises(woo.SourceAuthError):
            await auth.credentials(dict(conn), self.org)

    async def test_the_pipeline_builds_a_store_adapter_from_the_stored_key(self):
        await self.link()
        conn = dict(await self.pool.fetchrow(
            'select * from pos_connections where org_id=$1 and provider_code=$2', self.org, 'woocommerce'))
        conn['config'] = json.loads(conn['config']) if isinstance(conn['config'], str) else conn['config']
        adapter = await pipeline._adapter_for(conn, self.org)
        self.assertIsInstance(adapter, woo.WooCommerceAdapter)
        self.assertEqual(adapter.client.origin, f'https://{STORE}')
        self.assertEqual(adapter.store_id, STORE)
        adapter.client.close()

    async def test_a_connection_whose_key_was_wiped_cannot_be_used(self):
        await self.link()
        conn = dict(await self.pool.fetchrow(
            'select * from pos_connections where org_id=$1 and provider_code=$2', self.org, 'woocommerce'))
        conn['config'] = json.loads(conn['config']) if isinstance(conn['config'], str) else conn['config']
        await auth.disconnect(conn, self.org)
        with self.assertRaises(woo.SourceAuthError):
            await pipeline._adapter_for(conn, self.org)


class IsolationTests(StoreCase):
    async def test_two_businesses_can_each_link_their_own_store(self):
        await self.link()
        other = await self.pool.fetchval(
            "insert into organizations(name, currency) values('Other','JOD') returning id")
        self.addAsyncCleanup(self.pool.execute, 'delete from organizations where id=$1', other)
        self.addAsyncCleanup(self.pool.execute, 'delete from pos_wc_credentials where org_id=$1', other)
        other_user = await self.pool.fetchval(
            'insert into auth.users(id) values(gen_random_uuid()) returning id')
        self.addAsyncCleanup(self.pool.execute, 'delete from auth.users where id=$1', other_user)
        ctx = Ctx(User(str(other_user), 'o@example.org', None, False), str(other), 'owner')
        started = await auth.begin('https://other-shop.example.com', ctx, transport=self.transport)
        await auth.callback(self.body(started['intent']))
        result = await auth.finish(started['intent'], ctx, transport=self.transport)
        self.assertEqual(await self.pool.fetchval('select count(*) from pos_wc_credentials'), 2)
        mine = await self.stored()
        theirs = await self.stored('other-shop.example.com')
        self.assertEqual(str(mine['org_id']), str(self.org))
        self.assertEqual(str(theirs['org_id']), str(other))
        self.assertNotEqual(result['connection_id'], None)

    async def test_the_new_tables_are_closed_to_the_api_roles(self):
        for table in ('pos_wc_credentials', 'pos_wc_intents'):
            enabled = await self.pool.fetchval(
                'select relrowsecurity from pg_class where relname=$1', table)
            self.assertTrue(enabled, table)
            for role in ('anon', 'authenticated'):
                self.assertFalse(await self.pool.fetchval(
                    'select has_table_privilege($1, $2, $3)', role, table, 'SELECT'),
                    f'{role} can read {table}')

    async def test_spent_intents_are_tidied_away(self):
        started = await self.begin()
        await auth.callback(self.body(started['intent']))
        self.assertEqual(await auth.purge_intents(24), 0)
        await self.pool.execute("update pos_wc_intents set expires_at = now() - interval '2 days'")
        self.assertEqual(await auth.purge_intents(24), 1)
        self.assertEqual(await self.pool.fetchval('select count(*) from pos_wc_intents'), 0)
        # The key it produced is untouched by housekeeping.
        self.assertIsNotNone((await self.stored())['credentials_encrypted'])


class BackwardCompatibilityTests(StoreCase):
    async def test_an_existing_loyverse_connection_is_untouched(self):
        before = dict(await self.pool.fetchrow(
            'select * from pos_connections where id=$1', self.connection_id))
        await self.link()
        after = dict(await self.pool.fetchrow(
            'select * from pos_connections where id=$1', self.connection_id))
        self.assertEqual(before, after)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_oauth_credentials'), 0)

    async def test_nothing_is_written_to_sales_or_inventory_by_linking(self):
        """T3.1 binds a store; it imports nothing. Excel-owned history and the
        snapshot ordering from Batch 4 cannot be touched by a link."""
        await self.link()
        for table in ('sales', 'sale_items', 'inventory_levels', 'products', 'pos_source_records'):
            self.assertEqual(await self.pool.fetchval(f'select count(*) from {table}'), 0, table)

    async def test_the_provider_is_catalogued_but_not_offered(self):
        row = await self.pool.fetchrow("select * from pos_providers where code='woocommerce'")
        self.assertEqual(row['status'], 'coming_soon')
        self.assertFalse(row['is_implemented'])


if __name__ == '__main__':
    import unittest
    unittest.main()
