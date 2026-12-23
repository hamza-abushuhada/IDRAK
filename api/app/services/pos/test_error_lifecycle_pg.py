"""When a sync error stops being something a merchant can act on.

An open error is a request for attention: open_errors holds the whole
connection at "update delayed", so one that nobody can clear reports a fault
the shop cannot find. These tests fix when an error retires -- only once the
record it names is demonstrably stored and nothing is awaiting a person -- and,
just as much, when it must not: an event that has only ever failed, and one
whose question is still open, both stay open.

Real PostgreSQL, real migrations, real rows.
"""

import uuid

from app.services.pos import reconcile
from app.services.pos.pg_support import ConnectPostgresCase


class LifecycleCase(ConnectPostgresCase):
    async def a_connection(self, *, provider='loyverse', ref=None) -> dict:
        row = await self.pool.fetchrow(
            """insert into pos_connections(org_id, provider_code, account_ref, display_name,
                                           status, config)
               values($1,$2,$3,'Shop','connected','{}'::jsonb)
               returning id, org_id, provider_code, account_ref""",
            self.org, provider, ref or f'acct-{uuid.uuid4().hex[:8]}')
        return dict(row)

    async def an_error(self, conn, *, external_id, event_type='sale', error='unmapped_store'):
        await self.pool.execute(
            """insert into pos_sync_errors(org_id, connection_id, event_type, external_id,
                                           payload, error, status)
               values($1,$2,$3,$4,'{}'::jsonb,$5,'open')""",
            conn['org_id'], conn['id'], event_type, external_id, error)

    async def a_stored_record(self, conn, *, external_id, event_type='sale', entity='sales'):
        await self.pool.execute(
            """insert into pos_source_records(org_id, connection_id, provider_code, account_ref,
                                              event_type, external_id, entity, content_hash)
               values($1,$2,$3,$4,$5,$6,$7,'hash-1')""",
            conn['org_id'], conn['id'], conn['provider_code'], conn['account_ref'],
            event_type, external_id, entity)

    async def a_question(self, conn, *, external_id, event_type='sale'):
        await self.pool.execute(
            """insert into pos_conflicts(org_id, connection_id, event_type, external_id,
                                         kind, reason, status)
               values($1,$2,$3,$4,'sale','unmatched_product','open')""",
            conn['org_id'], conn['id'], event_type, external_id)

    async def sweep(self, conn) -> int:
        async with self.pool.acquire() as c:
            return await reconcile._clear_imported(c, str(conn['org_id']), conn)

    async def state_of(self, conn, external_id) -> tuple:
        row = await self.pool.fetchrow(
            """select status, resolved_at from pos_sync_errors
                where connection_id=$1 and external_id=$2""", conn['id'], external_id)
        return row['status'], row['resolved_at']


class WhatRetires(LifecycleCase):
    async def test_an_error_whose_record_is_stored_and_unquestioned(self):
        """Production's exact shape: imported once, into the right branch, and
        still reading as a failure a day later."""
        conn = await self.a_connection()
        await self.an_error(conn, external_id='1-0007')
        await self.a_stored_record(conn, external_id='1-0007')
        self.assertEqual(1, await self.sweep(conn))
        status, resolved_at = await self.state_of(conn, '1-0007')
        self.assertEqual('resolved', status)
        self.assertIsNotNone(resolved_at)

    async def test_a_refund_retires_under_its_own_event_type(self):
        conn = await self.a_connection(provider='woocommerce')
        await self.an_error(conn, external_id='23-r35', event_type='refund',
                            error='refund_without_lines')
        await self.a_stored_record(conn, external_id='23-r35', event_type='refund')
        self.assertEqual(1, await self.sweep(conn))
        self.assertEqual('resolved', (await self.state_of(conn, '23-r35'))[0])


class WhatStaysOpen(LifecycleCase):
    async def test_an_event_that_has_only_ever_failed(self):
        """Nothing was stored, so there is nothing to show and nothing to retire."""
        conn = await self.a_connection()
        await self.an_error(conn, external_id='demo-bad-0001',
                            error="unknown payment method: 'giftcard'")
        self.assertEqual(0, await self.sweep(conn))
        self.assertEqual('open', (await self.state_of(conn, 'demo-bad-0001'))[0])

    async def test_a_record_stored_but_still_awaiting_a_person(self):
        """A conflict is a question. While it stands, the error beside it stands."""
        conn = await self.a_connection()
        await self.an_error(conn, external_id='stock-7', event_type='inventory',
                            error='unmatched_product')
        await self.a_stored_record(conn, external_id='stock-7', event_type='inventory',
                                   entity='inventory_levels')
        await self.a_question(conn, external_id='stock-7', event_type='inventory')
        self.assertEqual(0, await self.sweep(conn))
        self.assertEqual('open', (await self.state_of(conn, 'stock-7'))[0])

    async def test_the_same_id_stored_under_a_different_event_type(self):
        """A stock balance for id 9 does not vouch for a sale called 9."""
        conn = await self.a_connection()
        await self.an_error(conn, external_id='9', event_type='sale')
        await self.a_stored_record(conn, external_id='9', event_type='inventory',
                                   entity='inventory_levels')
        self.assertEqual(0, await self.sweep(conn))
        self.assertEqual('open', (await self.state_of(conn, '9'))[0])

    async def test_a_resolved_question_releases_the_error_on_the_next_pass(self):
        conn = await self.a_connection()
        await self.an_error(conn, external_id='stock-8', event_type='inventory',
                            error='unmatched_product')
        await self.a_stored_record(conn, external_id='stock-8', event_type='inventory',
                                   entity='inventory_levels')
        await self.a_question(conn, external_id='stock-8', event_type='inventory')
        self.assertEqual(0, await self.sweep(conn))
        await self.pool.execute(
            "update pos_conflicts set status='resolved', resolved_at=now() where connection_id=$1",
            conn['id'])
        self.assertEqual(1, await self.sweep(conn))


class WhoItTouches(LifecycleCase):
    async def test_never_another_connection(self):
        """Two shops, the same source id. One is settled; the other is not."""
        mine = await self.a_connection(ref='acct-mine')
        theirs = await self.a_connection(ref='acct-theirs')
        await self.an_error(mine, external_id='1-0007')
        await self.an_error(theirs, external_id='1-0007')
        await self.a_stored_record(mine, external_id='1-0007')
        self.assertEqual(1, await self.sweep(mine))
        self.assertEqual('resolved', (await self.state_of(mine, '1-0007'))[0])
        self.assertEqual('open', (await self.state_of(theirs, '1-0007'))[0])

    async def test_a_record_on_another_account_does_not_vouch(self):
        conn = await self.a_connection(ref='acct-a')
        other = await self.a_connection(ref='acct-b')
        await self.an_error(conn, external_id='1-0009')
        await self.a_stored_record(other, external_id='1-0009')
        self.assertEqual(0, await self.sweep(conn))
        self.assertEqual('open', (await self.state_of(conn, '1-0009'))[0])

    async def test_running_it_twice_changes_nothing(self):
        conn = await self.a_connection()
        await self.an_error(conn, external_id='1-0008')
        await self.a_stored_record(conn, external_id='1-0008')
        self.assertEqual(1, await self.sweep(conn))
        was = await self.state_of(conn, '1-0008')
        self.assertEqual(0, await self.sweep(conn))
        self.assertEqual(was, await self.state_of(conn, '1-0008'))

    async def test_it_deletes_nothing(self):
        conn = await self.a_connection()
        await self.an_error(conn, external_id='1-0007')
        await self.a_stored_record(conn, external_id='1-0007')
        await self.sweep(conn)
        self.assertEqual(1, await self.pool.fetchval(
            'select count(*) from pos_sync_errors where connection_id=$1', conn['id']))
        self.assertEqual(1, await self.pool.fetchval(
            'select count(*) from pos_source_records where connection_id=$1', conn['id']))
