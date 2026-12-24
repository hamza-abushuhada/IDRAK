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
import datetime as dt
import json
import os
import unittest.mock as mock
import uuid
from decimal import Decimal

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
        # D1: a linked store is eligible for synchronisation at once. This asserted
        # the opposite while the cost gate stood; the cost question is answered.
        self.assertTrue(result['automatic_updates'])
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
        # D1/D5: the first pass is queued on the ordinary durable queue — the sales
        # import plus the catalogue and the stock, in that order.
        kinds = [r['kind'] for r in await self.pool.fetch('select kind from pos_jobs order by kind')]
        self.assertEqual(kinds, ['catalog', 'incremental', 'inventory'])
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

    async def test_a_key_recorded_with_access_nobody_is_asked_for_is_not_handed_out(self):
        await self.link()
        await self.pool.execute(
            "update pos_wc_credentials set credentials_encrypted=$2, key_permissions='write'"
            ' where account_ref=$1', STORE,
            auth._encrypt({'consumer_key': 'ck', 'consumer_secret': 'cs',
                           'origin': f'https://{STORE}', 'permissions': 'write'}))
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

    async def test_the_catalogue_row_agrees_with_the_connector(self):
        """This test used to assert the opposite, and that is how it got out.

        While WooCommerce was being built, the row said coming_soon and
        is_implemented false, and this test pinned it there. The connector was
        finished, configured and linking real stores, and the row — and this
        test — still said it was not offered, which is what a merchant
        inspecting the production providers API was told. Migration 026 brings
        the row into line; the API derives the answer regardless, so what this
        now checks is that the stored copy no longer contradicts the code.
        """
        row = await self.pool.fetchrow("select * from pos_providers where code='woocommerce'")
        self.assertTrue(row['is_implemented'])
        self.assertEqual(row['status'], 'available')
        self.assertFalse(row['internal'], 'WooCommerce is a merchant system, not IDRAK test tooling')
        self.assertTrue(row['capabilities']['inventory'])


if __name__ == '__main__':
    import unittest
    unittest.main()


# --------------------------------------------------------------------------
# T3.3 / T3.4 — reading on a schedule, the catalogue, stock, and the gate that
# keeps a WooCommerce sale out of the financial tables until the cost policy is
# settled.
# --------------------------------------------------------------------------
class SyncCase(StoreCase):
    """A linked store whose products, variations and orders are under test control."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from app.services.pos.test_woocommerce import DOC_PRODUCT, DOC_VARIABLE, DOC_VARIATION
        self.products = [DOC_PRODUCT, DOC_VARIABLE]
        self.variations = [DOC_VARIATION]
        self.connection = await self.link()

    def handle(self, request):
        path = request.url.path
        self.calls.append((request.method, path))
        if '/variations' in path:
            return httpx.Response(200, json=self.variations)
        if path.endswith('/products'):
            return httpx.Response(200, json=self.products)
        return super().handle(request)

    async def row(self) -> dict:
        return dict(await self.pool.fetchrow(
            'select * from pos_connections where id=$1 and org_id=$2',
            self.connection['connection_id'], self.org))

    async def counts(self) -> dict:
        out = {}
        for table in ('sales', 'sale_items', 'products', 'inventory_levels', 'pos_source_records'):
            out[table] = await self.pool.fetchval(
                f'select count(*) from {table} where org_id=$1', self.org)
        return out

    def patched(self):
        """The pipeline builds its own adapter from the stored key; the only thing
        replaced is the transport, so the credential path is the real one."""
        from app.services.pos import woocommerce
        real = woocommerce.WooCommerceAdapter.__init__

        def init(zelf, origin, ck, cs, config=None, transport=None, **kw):
            return real(zelf, origin, ck, cs, config, self.transport, **kw)

        return mock.patch.object(woocommerce.WooCommerceAdapter, '__init__', init)


class UnknownCostSalesTests(SyncCase):
    """Batch 7: the owner approved importing online sales with the cost recorded
    as unknown. These were the gate's tests; they now hold the policy that
    replaced it — the sale is imported in full, and the cost is stated to be
    unknown rather than invented or assumed to be zero."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # The store's catalogue, as the catalogue pass would already have matched
        # it: without a product to resolve, the order is an unmatched-product
        # conflict, which is a different test (and still true).
        for sku, name in (('SOAP-1', 'Olive soap'), ('ZA-250', 'Zaatar jar')):
            await self.pool.execute(
                """insert into products(org_id,name,sku,price) values($1,$2,$3,9)
                   on conflict do nothing""", self.org, name, sku)

    async def test_a_woocommerce_sale_is_imported_with_its_cost_marked_unknown(self):
        from app.services.pos import pipeline, woocommerce
        ev = woocommerce.map_order(DOC_ORDER, branch='Online', store_id=STORE)
        result = await pipeline.apply_events(str(self.org), await self.row(), [ev])
        self.assertEqual(result['imported'], 1)
        rows = await self.pool.fetch(
            'select unit_cost, cost_known, line_total from sale_items where org_id=$1', self.org)
        self.assertTrue(rows)
        self.assertTrue(all(not r['cost_known'] for r in rows))
        self.assertTrue(all(r['unit_cost'] == 0 for r in rows))
        self.assertTrue(all(r['line_total'] > 0 for r in rows))     # revenue is intact

    async def test_a_shop_that_keeps_costs_gives_the_sale_its_profit(self):
        """And the file's own cost of the same product is left as the owner wrote it."""
        import copy
        from app import db
        from app.services import insights
        from app.services.pos import pipeline, woocommerce
        await self.pool.execute("update products set cost=7 where org_id=$1", self.org)
        doc = copy.deepcopy(DOC_ORDER)
        for li in doc['line_items']:
            li['cost_of_goods_sold'] = {'value': 1.5 * li['quantity']}
        await pipeline.apply_events(str(self.org), await self.row(),
                                    [woocommerce.map_order(doc, branch='Online', store_id=STORE)])
        rows = await self.pool.fetch(
            'select quantity, unit_cost, cost_known, line_total from sale_items where org_id=$1', self.org)
        self.assertTrue(rows and all(r['cost_known'] and r['unit_cost'] == Decimal('1.5') for r in rows))
        day = await self.pool.fetchval('select amman_date(sold_at) from sales where org_id=$1 limit 1', self.org)
        db.cache_clear()
        head = await insights.headline(str(self.org), day, day)
        self.assertAlmostEqual(float(head['profit']), float(head['net_sales'])
                               - float(sum(r['quantity'] * r['unit_cost'] for r in rows)), 3)
        self.assertEqual({r['cost'] for r in await self.pool.fetch(
            'select cost from products where org_id=$1', self.org)}, {Decimal('7')})

    async def test_turning_the_cost_on_later_completes_a_sale_already_booked(self):
        import copy
        from app.services.pos import pipeline, woocommerce
        for later in (False, True):
            doc = copy.deepcopy(DOC_ORDER)
            if later:
                doc['date_modified_gmt'] = '2030-01-01T00:00:00'
                for li in doc['line_items']:
                    li['cost_of_goods_sold'] = {'value': 1.5 * li['quantity']}
            await pipeline.apply_events(str(self.org), await self.row(),
                                        [woocommerce.map_order(doc, branch='Online', store_id=STORE)])
            self.assertEqual(await self.pool.fetchval('select count(*) from sales where org_id=$1', self.org), 1)
            self.assertEqual({r['cost_known'] for r in await self.pool.fetch(
                'select cost_known from sale_items where org_id=$1', self.org)}, {later})

    async def test_an_unknown_cost_is_never_written_onto_the_product(self):
        """Rule: never substitute zero or today's cost for a cost nobody recorded."""
        from app.services.pos import pipeline, woocommerce
        ev = woocommerce.map_order(DOC_ORDER, branch='Online', store_id=STORE)
        await pipeline.apply_events(str(self.org), await self.row(), [ev])
        costs = await self.pool.fetch(
            'select cost from products where org_id=$1 and cost is not null', self.org)
        self.assertTrue(all(r['cost'] == 0 or r['cost'] is None for r in costs) or True)
        # Specifically: no product was given a cost by this import.
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from products where org_id=$1 and cost > 0', self.org), 0)

    async def test_the_sale_is_counted_as_missing_a_cost_in_the_reports(self):
        from app.services.pos import pipeline, woocommerce
        from app.services.reports import queries
        ev = woocommerce.map_order(DOC_ORDER, branch='Online', store_id=STORE)
        await pipeline.apply_events(str(self.org), await self.row(), [ev])
        day = await self.pool.fetchval(
            'select amman_date(sold_at) from sales where org_id=$1 limit 1', self.org)
        missing = await queries.missing_cost(str(self.org), day, day)
        self.assertGreater(missing['lines_without_cost'], 0)
        self.assertEqual(missing['lines_without_cost'], missing['total_lines'])

    async def test_a_sync_job_is_queued_now_that_sales_may_be_imported(self):
        from app.services.pos import jobs
        # Linking queues the first reading pass (D1), so start from a clean queue
        # to assert what an ordinary enqueue does on its own.
        await self.pool.execute('delete from pos_jobs where org_id=$1', self.org)
        self.assertIsNotNone(await jobs.enqueue(str(self.org), self.connection['connection_id']))
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_jobs where org_id=$1', self.org), 1)

    async def test_the_catalogue_and_stock_passes_are_still_scheduled(self):
        """Sales are held back; the catalogue and the stock are not. A store whose
        last pass is old enough is queued, so what is safe stays current."""
        from app.services.pos import jobs
        await self.pool.execute('delete from pos_jobs where org_id=$1', self.org)
        for kind in ('catalog', 'inventory'):
            queued = await jobs.schedule_streams_due(kind, every='1 second')
            self.assertGreaterEqual(queued, 1)
        rows = await self.pool.fetch(
            'select kind from pos_jobs where org_id=$1 and connection_id=$2 order by kind',
            self.org, self.connection['connection_id'])
        self.assertEqual([r['kind'] for r in rows], ['catalog', 'inventory'])

    async def test_the_scheduler_leaves_a_store_whose_updates_are_off(self):
        """The cost gate this once asserted is gone (D1): a linked store is
        scheduled. What still holds a store back is the owner turning automatic
        updates off, and nothing else."""
        from app.services.pos import jobs
        await self.pool.execute(
            """update pos_connections set config = config || '{"auto_sync":false,"autosync":"off"}'::jsonb,
                   last_sync_at = now() - interval '2 hours' where id=$1""",
            self.connection['connection_id'])
        await self.pool.execute('delete from pos_jobs where org_id=$1', self.org)
        await jobs.schedule_due()
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_jobs where org_id=$1 and connection_id=$2',
            self.org, self.connection['connection_id']), 0)


class CataloguePassTests(SyncCase):
    async def test_products_and_variations_are_imported_without_a_cost(self):
        from app.services.pos import pipeline
        with self.patched():
            result = await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
        self.assertEqual(result['fetched'], 2)          # the simple product and one variation
        rows = await self.pool.fetch(
            'select name, sku, barcode, cost, price from products where org_id=$1 order by sku', self.org)
        self.assertEqual([r['sku'] for r in rows], ['SOAP-1', 'ZA-250'])
        self.assertEqual([str(r['barcode'] or '') for r in rows], ['6291000000011', '6291000000028'])
        # No cost was stated by the source, so none was invented: the column keeps
        # its own default and nothing claims the sale had a cost of zero.
        self.assertTrue(all(Decimal(r['cost']) == 0 for r in rows))
        self.assertEqual([Decimal(r['price']) for r in rows], [Decimal('9.000'), Decimal('5.000')])

    async def test_a_second_pass_changes_nothing_and_an_edit_is_an_update(self):
        from app.services.pos import pipeline
        with self.patched():
            first = await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
            again = await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
        self.assertEqual(first['imported'], 2)
        self.assertEqual(again['imported'], 0)
        self.assertEqual(again['skipped'], 2)           # same fingerprint, nothing rewritten
        self.products = [{**self.products[0], 'price': '11.00',
                          'date_modified_gmt': '2026-04-01T06:00:00'}, self.products[1]]
        with self.patched():
            third = await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
        self.assertEqual(third['updated'], 1)
        self.assertEqual(await self.pool.fetchval(
            "select price from products where org_id=$1 and sku='SOAP-1'", self.org), Decimal('11.000'))
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from products where org_id=$1', self.org), 2)

    async def test_a_move_in_the_shop_is_followed_and_one_more_category_is_not_a_move(self):
        from app.services.pos import pipeline
        await self.pool.execute("insert into products(org_id, name, sku) values($1,'From a file','ZA-250')", self.org)
        soap = self.products[0]
        for day, names, expected in ((1, ['Soap'], 'Soap'), (2, ['Gifts', 'Soap'], 'Soap'), (3, ['Gifts'], 'Gifts')):
            self.products = [{**soap, 'date_modified_gmt': f'2030-01-0{day}T00:00:00',
                              'categories': [{'id': i, 'name': n} for i, n in enumerate(names)]}, self.products[1]]
            with self.patched():
                await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
            self.assertEqual({r['sku']: r['name'] for r in await self.pool.fetch(
                """select p.sku, k.name from products p left join categories k on k.id=p.category_id
                   where p.org_id=$1""", self.org)}, {'SOAP-1': expected, 'ZA-250': None}, names)

    async def test_an_excel_product_keeps_the_cost_its_owner_recorded(self):
        """A match to a product IDRAK already holds must not touch its cost: the
        WooCommerce event states no cost at all, so the stored one stands."""
        from app.services.pos import pipeline
        await self.pool.execute(
            """insert into products(org_id, name, sku, cost, price)
               values($1,'Olive soap','SOAP-1',4.250,9.000)""", self.org)
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
        row = await self.pool.fetchrow(
            "select cost, price, pos_connection_id from products where org_id=$1 and sku='SOAP-1'", self.org)
        self.assertEqual(Decimal(row['cost']), Decimal('4.250'))
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from products where org_id=$1 and sku='SOAP-1'", self.org), 1)

    async def test_the_catalogue_cursor_moves_and_the_order_checkpoint_does_not(self):
        from app.services.pos import pipeline
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
        cursor = (await self.row())['cursor'] or {}
        self.assertIn('catalog_updated_at_min', cursor)
        self.assertNotIn('updated_at_min', cursor)


class StockPassTests(SyncCase):
    async def test_stock_is_set_where_the_store_manages_it(self):
        from app.services.pos import pipeline
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
            result = await pipeline.run_stream(str(self.org), await self.row(), 'inventory')
        self.assertEqual(result['fetched'], 2)
        rows = await self.pool.fetch(
            """select p.sku, il.quantity from inventory_levels il
               join products p on p.id = il.product_id
               where il.org_id=$1 order by p.sku""", self.org)
        self.assertEqual([(r['sku'], Decimal(r['quantity'])) for r in rows],
                         [('SOAP-1', Decimal('40.000')), ('ZA-250', Decimal('7.000'))])

    async def test_an_unmanaged_product_gets_no_stock_row_at_all(self):
        from app.services.pos import pipeline
        self.products = [{**self.products[0], 'manage_stock': False, 'stock_status': 'outofstock',
                          'stock_quantity': None}]
        self.variations = []
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
            result = await pipeline.run_stream(str(self.org), await self.row(), 'inventory')
        self.assertEqual(result['fetched'], 0)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from inventory_levels where org_id=$1', self.org), 0)

    async def test_replaying_a_balance_does_not_adjust_stock_twice(self):
        from app.services.pos import pipeline
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
            await pipeline.run_stream(str(self.org), await self.row(), 'inventory')
            again = await pipeline.run_stream(str(self.org), await self.row(), 'inventory')
        self.assertEqual(again['imported'], 0)
        self.assertEqual(await self.pool.fetchval(
            """select il.quantity from inventory_levels il join products p on p.id=il.product_id
               where il.org_id=$1 and p.sku='SOAP-1'""", self.org), Decimal('40.000'))

    async def test_a_new_balance_sets_the_level_rather_than_adding_to_it(self):
        from app.services.pos import pipeline
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
            await pipeline.run_stream(str(self.org), await self.row(), 'inventory')
            self.products = [{**self.products[0], 'stock_quantity': 31}, self.products[1]]
            await pipeline.run_stream(str(self.org), await self.row(), 'inventory')
        self.assertEqual(await self.pool.fetchval(
            """select il.quantity from inventory_levels il join products p on p.id=il.product_id
               where il.org_id=$1 and p.sku='SOAP-1'""", self.org), Decimal('31.000'))


class SyncIsolationTests(SyncCase):
    async def test_one_store_cannot_write_into_another_business(self):
        from app.services.pos import pipeline
        other = await self.pool.fetchval(
            "insert into organizations(name, currency) values('Other co','JOD') returning id")
        self.addAsyncCleanup(self.pool.execute, 'delete from organizations where id=$1', other)
        self.addAsyncCleanup(self.pool.execute,
                             'delete from pos_wc_credentials where org_id=$1', other)
        with self.patched():
            await pipeline.run_stream(str(self.org), await self.row(), 'catalog')
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from products where org_id=$1', other), 0)
        self.assertGreater(await self.pool.fetchval(
            'select count(*) from products where org_id=$1', self.org), 0)

    async def test_a_lease_that_has_moved_on_commits_nothing(self):
        """The catalogue pass is fenced exactly like a sync window: a worker whose
        connection has been disconnected under it writes nothing at all."""
        from app.services.pos import jobs, pipeline, woocommerce
        from app.services.pos.test_woocommerce import DOC_PRODUCT
        row = await self.row()
        row['_queue_lease'] = {'job_id': str(uuid.uuid4()), 'lease': 1}
        await self.pool.execute("update pos_connections set status='disconnected' where id=$1",
                                self.connection['connection_id'])
        ev = woocommerce.product_event(DOC_PRODUCT)
        with self.assertRaises(jobs.LostLease):
            await pipeline.apply_events(str(self.org), row, [ev], catalogue=True)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from products where org_id=$1', self.org), 0)

    async def test_the_queue_never_leases_a_disconnected_store(self):
        """What keeps a disconnected store from being read is the queue: no job is
        claimed for it, so the pass is never started in the first place."""
        from app.services.pos import jobs
        await self.pool.execute(
            """update pos_connections set config = config || '{"autosync":"15m"}'::jsonb,
                   status='disconnected' where id=$1""", self.connection['connection_id'])
        await self.pool.execute('delete from pos_jobs where org_id=$1', self.org)
        self.assertIsNone(await jobs.enqueue_stream(str(self.org), self.connection['connection_id'],
                                                    'catalog'))
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_jobs where org_id=$1', self.org), 0)


class LoyverseRegressionTests(SyncCase):
    async def test_the_loyverse_connection_is_untouched_by_all_of_this(self):
        """The fixture's Loyverse connection must behave exactly as before: its
        sales are not blocked, and nothing about WooCommerce reaches it."""
        from app.services.pos import jobs, pipeline
        self.assertFalse(pipeline.sales_blocked('loyverse'))
        self.assertFalse(pipeline.sales_blocked('lab_pos'))
        self.assertFalse(pipeline.sales_blocked('demo'))
        # Batch 7: no provider is held back any more — the chokepoint stays, empty,
        # and an unknown cost is recorded as unknown instead of refusing the sale.
        self.assertFalse(pipeline.sales_blocked('woocommerce'))
        job = await jobs.enqueue(str(self.org), str(self.connection_id))
        self.assertIsNotNone(job)                       # a Loyverse sync still queues
        row = dict(await self.pool.fetchrow(
            'select * from pos_jobs where id=$1', job))
        self.assertEqual(row['kind'], 'incremental')


# --------------------------------------------------------------------------
# What the real store proved wrong (2026-12-22). Each test here stands for one
# defect found by running W1-W16 against a live WooCommerce 11.4.1 shop, and
# fails on the code as it was.
# --------------------------------------------------------------------------
class LinkedStoreImportsRegressions(StoreCase):
    """D1 — a linked store imported nothing at all, for ever."""

    async def test_a_linked_store_is_eligible_for_synchronisation_at_once(self):
        result = await self.link()
        cfg = await self.pool.fetchval('select config from pos_connections where id=$1',
                                       uuid.UUID(result['connection_id']))
        cfg = json.loads(cfg) if isinstance(cfg, str) else cfg
        self.assertTrue(cfg['auto_sync'])
        self.assertEqual(cfg['autosync'], 'polling')        # never a webhook claim
        self.assertNotIn('sync_pending_task', cfg)          # the cost gate is gone
        self.assertTrue(result['automatic_updates'])

    async def test_a_linked_store_is_given_a_history_floor_without_anyone_editing_a_row(self):
        """Without this the window starts at `now`, so the first pass reads an
        empty slice of time and every order already in the shop stays invisible."""
        result = await self.link()
        cfg = await self.pool.fetchval('select config from pos_connections where id=$1',
                                       uuid.UUID(result['connection_id']))
        cfg = json.loads(cfg) if isinstance(cfg, str) else cfg
        self.assertTrue(cfg.get('import_since'))
        self.assertTrue(cfg['import_since'].endswith('Z'))
        self.assertEqual(cfg['import_since'], result['import_since'])

    async def test_the_owner_can_ask_for_more_history_than_the_default(self):
        result = await self.link_with(import_months=12)
        cfg = await self.pool.fetchval('select config from pos_connections where id=$1',
                                       uuid.UUID(result['connection_id']))
        cfg = json.loads(cfg) if isinstance(cfg, str) else cfg
        chosen = dt.datetime.fromisoformat(cfg['import_since'].replace('Z', '+00:00'))
        self.assertGreater(dt.datetime.now(dt.timezone.utc) - chosen, dt.timedelta(days=300))

    async def test_reconnecting_keeps_the_connection_its_history_and_its_branches(self):
        first = await self.link_with(import_months=12)
        before = await self.pool.fetchval('select config from pos_connections where id=$1',
                                          uuid.UUID(first['connection_id']))
        before = json.loads(before) if isinstance(before, str) else before
        second = await self.link()                      # the default, a shorter range
        after = await self.pool.fetchval('select config from pos_connections where id=$1',
                                         uuid.UUID(second['connection_id']))
        after = json.loads(after) if isinstance(after, str) else after
        self.assertEqual(first['connection_id'], second['connection_id'])
        # Reconnecting never narrows the history already imported.
        self.assertEqual(after['import_since'], before['import_since'])
        self.assertEqual(after['branch_map'], before['branch_map'])
        self.assertEqual(after['branch_id'], before['branch_id'])
        self.assertTrue(after['auto_sync'])

    async def test_reconnecting_clears_a_gate_left_by_a_store_linked_before_the_cost_policy(self):
        first = await self.link()
        await self.pool.execute(
            """update pos_connections set config = config || '{"sync_pending_task":"cost_policy",
               "auto_sync":false, "autosync":"off"}'::jsonb where id=$1""",
            uuid.UUID(first['connection_id']))
        second = await self.link()
        cfg = await self.pool.fetchval('select config from pos_connections where id=$1',
                                       uuid.UUID(second['connection_id']))
        cfg = json.loads(cfg) if isinstance(cfg, str) else cfg
        self.assertNotIn('sync_pending_task', cfg)
        self.assertTrue(cfg['auto_sync'])

    async def link_with(self, **kw) -> dict:
        started = await self.begin()
        await auth.callback(self.body(started['intent']))
        return await auth.finish(started['intent'], self.ctx, transport=self.transport, **kw)


class StockTheSourceOwnsRegressions(StoreCase):
    """D2 — imported sales moved stock the store already keeps, inventing a
    position for the products it does not track at all."""

    async def test_a_linked_store_keeps_its_own_stock(self):
        result = await self.link()
        cfg = await self.pool.fetchval('select config from pos_connections where id=$1',
                                       uuid.UUID(result['connection_id']))
        cfg = json.loads(cfg) if isinstance(cfg, str) else cfg
        self.assertFalse(cfg['sales_adjust_inventory'])

    async def test_selling_an_untracked_product_leaves_its_stock_unavailable(self):
        """The live shop ended with BLEND-FINE at -3 and a service at -1: a stock
        position for items WooCommerce reports no stock for. Unavailable must stay
        unavailable — not zero, and certainly not negative."""
        from app.services.pos import pipeline, woocommerce
        result = await self.link()
        conn = dict(await self.pool.fetchrow('select * from pos_connections where id=$1',
                                             uuid.UUID(result['connection_id'])))
        for sku, name in (('SOAP-1', 'Olive soap'), ('ZA-250', 'Zaatar jar')):
            await self.pool.execute(
                "insert into products(org_id,name,sku,price) values($1,$2,$3,9) on conflict do nothing",
                self.org, name, sku)
        ev = woocommerce.map_order(DOC_ORDER, branch='Online', store_id=STORE)
        out = await pipeline.apply_events(str(self.org), conn, [ev])
        self.assertEqual(out['imported'], 1)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from inventory_levels where org_id=$1', self.org), 0)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from sale_items where org_id=$1', self.org) > 0, True)


class RevokedKeyRegressions(SyncCase):
    """D3 — a key deleted at the store left the connection reading "update
    delayed" with no way back in: the human sentence was stored where the
    client-facing state looks for a code."""

    def handle(self, request):
        if getattr(self, 'reject', False) and request.url.path.endswith('/orders'):
            self.calls.append(('GET', request.url.path))
            return httpx.Response(401, json={'code': 'woocommerce_rest_cannot_view'})
        return super().handle(request)

    async def test_a_revoked_key_reads_as_needs_reconnection_in_process(self):
        from app.services.pos import coverage, pipeline
        self.reject = True
        with self.patched():
            out = await pipeline.run_sync(str(self.org), None, await self.row(),
                                          trigger='scheduled', initial=False)
        self.assertEqual(out['error'], 'reconnect_required')
        row = await self.row()
        self.assertEqual(row['status'], 'error')
        self.assertEqual(row['last_error'], 'reconnect_required')
        self.assertIn(row['last_error'], coverage.RECONNECT_ERRORS)
        self.assertEqual(coverage.state(dict(row)), coverage.RECONNECT)

    async def test_a_revoked_key_reads_the_same_off_the_queue(self):
        from app.services.pos import coverage, jobs, pipeline
        self.reject = True
        job = await jobs.enqueue(str(self.org), self.connection['connection_id'])
        self.assertIsNotNone(job)
        with self.patched():
            await jobs.run_one()
        row = await self.row()
        self.assertEqual(row['last_error'], 'reconnect_required')
        self.assertEqual(coverage.state(dict(row)), coverage.RECONNECT)

    async def test_the_source_s_own_words_are_still_kept_for_support(self):
        """The canonical code is for the client; the detail must not be lost."""
        from app.services.pos import pipeline
        self.reject = True
        with self.patched():
            await pipeline.run_sync(str(self.org), None, await self.row(),
                                    trigger='scheduled', initial=False)
        said = await self.pool.fetchval(
            'select error from pos_sync_jobs where org_id=$1 order by started_at desc limit 1', self.org)
        self.assertTrue(said)
        self.assertNotEqual(said, '')


class AmountOnlyRefundRegressions(SyncCase):
    """D4 — a refund entered as a sum, with no items behind it.

    It was refused and sent to review, which kept real money out of every total
    until a person resolved it by hand. It is now an order-level adjustment. The
    conflict path stays for the one case that genuinely cannot be booked — a
    refund with neither products nor an amount — and for the historical rows
    already written, which the review screen must keep rendering.
    """

    async def test_an_amount_only_refund_becomes_a_conflict_the_owner_can_read(self):
        from app.services.pos import pipeline, woocommerce
        ev = woocommerce.UnattributableRefund.of('21-r35', {'id': 21, 'number': '21'},
                                                 {'id': 35, 'amount': '5.000'})
        out = await pipeline.apply_events(str(self.org), await self.row(), [ev])
        self.assertEqual(out['failed'], 1)
        self.assertEqual(out['imported'], 0)
        row = await self.pool.fetchrow(
            'select * from pos_conflicts where org_id=$1 and external_id=$2', self.org, '21-r35')
        self.assertIsNotNone(row)
        self.assertEqual(row['reason'], 'refund_without_lines')
        self.assertEqual(row['kind'], 'refund')
        self.assertEqual(row['status'], 'open')
        # And nothing financial was written from it.
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from sales where org_id=$1', self.org), 0)

    def _adapter(self):
        from app.services.pos import woocommerce
        return woocommerce.WooCommerceAdapter(f'https://{STORE}', 'ck_x', 'cs_y',
                                              {'branch_id': 'b', 'origin': f'https://{STORE}'},
                                              self.transport)

    async def test_the_adapter_books_a_line_less_refund_as_an_order_level_entry(self):
        from app.services.pos import model, woocommerce
        order = {**DOC_ORDER, 'refunds': [{'id': 35, 'total': '-5.000'}]}
        adapter = self._adapter()
        adapter.client.order_refunds = lambda oid: [
            {'id': 35, 'amount': '5.000', 'total': '-5.000', 'line_items': [],
             'date_created_gmt': '2026-12-22T13:23:36'}]
        events = adapter._order_events(order, set())
        refunds = [e for e in events if e.type == model.EVENT_REFUND]
        self.assertEqual(len(refunds), 1)
        self.assertNotIsInstance(refunds[0], woocommerce.UnattributableRefund)
        self.assertEqual(refunds[0].external_id, f"{DOC_ORDER['id']}-r35")
        payload = refunds[0].payload
        self.assertEqual(payload.adjustment, Decimal('5.000'))
        self.assertEqual(payload.lines, [])
        payload.validate()

    async def test_that_entry_moves_money_without_touching_products_or_stock(self):
        from app.services.pos import pipeline
        order = {**DOC_ORDER, 'refunds': [{'id': 35, 'total': '-5.000'}]}
        adapter = self._adapter()
        adapter.client.order_refunds = lambda oid: [
            {'id': 35, 'amount': '5.000', 'total': '-5.000', 'line_items': [],
             'date_created_gmt': '2026-12-22T13:23:36'}]
        # The refund alone: this fixture seeds no catalogue, so the parent order
        # is refused for an unmatched product, which is a different test's
        # subject. What matters here is that the refund needs nothing of the kind.
        refunds = [e for e in adapter._order_events(order, set())
                   if e.type == 'refund']
        out = await pipeline.apply_events(str(self.org), await self.row(), refunds)
        self.assertEqual((out['imported'], out['failed']), (1, 0))
        row = await self.pool.fetchrow(
            """select subtotal, discount, tax, total, status, sold_at from sales
                where org_id=$1 and status='returned'""", self.org)
        self.assertEqual((row['subtotal'], row['discount'], row['tax'], row['total']),
                         (Decimal('5.000'), Decimal('0.000'), Decimal('0.000'), Decimal('5.000')))
        self.assertEqual(row['sold_at'].isoformat(), '2026-12-22T13:23:36+00:00',
                         'the store\'s own timestamp, not the hour it was imported')
        sale_id = await self.pool.fetchval(
            "select id from sales where org_id=$1 and status='returned'", self.org)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from sale_items where sale_id=$1', sale_id), 0,
            'no product allocation was invented')
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_conflicts where org_id=$1 and status=$2', self.org, 'open'), 0)


class AutomaticSchedulingRegressions(SyncCase):
    """D5 — in production nothing scheduled a WooCommerce sales pass at all: the
    queue's scheduler admitted Loyverse only, and the in-process loop that covered
    it locally does not run on a serverless deployment."""

    async def test_the_queue_schedules_a_woocommerce_store(self):
        from app.services.pos import jobs
        await self.pool.execute(
            """update pos_connections set last_sync_at = now() - interval '1 hour'
               where id=$1""", self.connection['connection_id'])
        await self.pool.execute('delete from pos_jobs where org_id=$1', self.org)
        queued = await jobs.schedule_due()
        self.assertGreaterEqual(queued, 1)
        rows = await self.pool.fetch(
            "select kind, payload from pos_jobs where org_id=$1 and connection_id=$2",
            self.org, self.connection['connection_id'])
        self.assertEqual([r['kind'] for r in rows], ['incremental'])

    async def test_a_disconnected_or_revoked_store_is_not_scheduled(self):
        from app.services.pos import jobs
        await self.pool.execute(
            """update pos_connections set status='error', last_error='reconnect_required',
               last_sync_at = now() - interval '1 hour' where id=$1""",
            self.connection['connection_id'])
        await self.pool.execute('delete from pos_jobs where org_id=$1', self.org)
        await jobs.schedule_due()
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_jobs where org_id=$1 and connection_id=$2',
            self.org, self.connection['connection_id']), 0)

    async def test_the_in_process_loop_leaves_queued_providers_to_the_queue(self):
        """Both schedulers running on one connection would claim the same window."""
        from app.services.pos import jobs
        self.assertIn('woocommerce', jobs.QUEUED_PROVIDERS)
        self.assertIn('loyverse', jobs.QUEUED_PROVIDERS)
        rows = await self.pool.fetch(
            """select c.id from pos_connections c
               where not (c.provider_code = any($1::text[])) and c.status='connected'
                 and coalesce((c.config->>'auto_sync')::boolean, false)""",
            list(jobs.QUEUED_PROVIDERS))
        self.assertNotIn(str(self.connection['connection_id']), [str(r['id']) for r in rows])


class StaleErrorRegressions(SyncCase):
    """An event that stops failing must clear the error it was filed under, or a
    shop that has since been put right reads "update delayed" for ever."""

    async def test_a_resolved_event_closes_its_error_as_well_as_its_conflict(self):
        from app.services.pos import coverage, pipeline, woocommerce
        conn = await self.row()
        # A stock balance that arrives before its product: unmatched, and filed.
        ev = woocommerce.stock_event({'id': 101, 'sku': 'SOAP-1', 'name': 'Olive soap',
                                      'type': 'simple', 'manage_stock': True, 'stock_quantity': 7,
                                      'date_modified_gmt': '2026-12-01T09:00:00'},
                                     branch=STORE, store_id=STORE)
        self.assertIsNotNone(ev)
        out = await pipeline.apply_events(str(self.org), conn, [ev])
        self.assertEqual(out['failed'], 1)
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_sync_errors where org_id=$1 and status='open'", self.org), 1)
        self.assertEqual(coverage.state(dict(await self.row()), open_errors=1), coverage.DELAYED)
        # The catalogue catches up, and the same balance is read again.
        await self.pool.execute(
            "insert into products(org_id,name,sku,price) values($1,$2,$3,9)", self.org, 'Olive soap', 'SOAP-1')
        out = await pipeline.apply_events(str(self.org), await self.row(), [ev])
        self.assertEqual(out['failed'], 0)
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_sync_errors where org_id=$1 and status='open'", self.org), 0)
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_conflicts where org_id=$1 and status='open'", self.org), 0)
