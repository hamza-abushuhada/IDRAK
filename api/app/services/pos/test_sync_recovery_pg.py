"""When a sync stops, who is told, and what brings it back.

Production taught both halves of this. A WooCommerce store went off the air;
its job spent all eight attempts and died; and for seven hours the merchant
screen showed a green "Connected" tick, because the failure was recorded on the
job row and nowhere a screen looks. Worse, nothing in the system would ever
have tried that store again: `schedule_due` excludes a connection parked by
exactly that error, and the readmission that exists to undo the parking was
only ever reached through the reconcile pass -- which is scheduled for Loyverse
alone. The link was dead, silent, and unrecoverable at once.

So these tests pin three things: an ending is written where health is read, a
network outage never masquerades as a consent problem, and a store that comes
back on the air is picked up without anyone asking it to be.

Real PostgreSQL, real migrations, real rows.
"""

import uuid

from app.services.pos import coverage, jobs
from app.services.pos.pg_support import ConnectPostgresCase


class RecoveryCase(ConnectPostgresCase):
    async def a_connection(self, *, provider='woocommerce', status='connected',
                           last_error=None, auto_sync=True) -> dict:
        row = await self.pool.fetchrow(
            """insert into pos_connections(org_id, provider_code, account_ref, display_name,
                                           status, last_error, config)
               values($1,$2,$3,'Shop',$4,$5,$6::jsonb)
               returning id, org_id, provider_code, account_ref, status, last_error""",
            self.org, provider, f'acct-{uuid.uuid4().hex[:8]}', status, last_error,
            {'auto_sync': bool(auto_sync)})
        return dict(row)

    async def a_queued_job(self, conn, *, max_attempts=1, kind='incremental') -> str:
        return await self.pool.fetchval(
            """insert into pos_jobs(org_id, connection_id, kind, payload, max_attempts)
               values($1,$2,$3,'{"trigger":"scheduled"}'::jsonb,$4) returning id""",
            conn['org_id'], conn['id'], kind, max_attempts)

    async def a_parked_job(self, conn, *, error='worker_error', age='7 hours') -> str:
        """A job that already spent its budget, that long ago."""
        return await self.pool.fetchval(
            f"""insert into pos_jobs(org_id, connection_id, kind, payload, state, attempts,
                                     max_attempts, last_error, created_at, updated_at)
                values($1,$2,'incremental','{{"trigger":"scheduled"}}'::jsonb,'failed',8,8,$3,
                       now()-interval '{age}', now()-interval '{age}') returning id""",
            conn['org_id'], conn['id'], error)

    async def fail_once(self, conn, *, error='worker_error'):
        """Claim the connection's due job and end that attempt with `error`."""
        job = await jobs.claim(conn['org_id'], conn['id'])
        self.assertIsNotNone(job, 'expected a claimable job')
        return await jobs._finish(job, {'status': 'failed', 'error': error})

    async def connection_error(self, conn):
        return await self.pool.fetchval(
            "select last_error from pos_connections where id=$1", conn['id'])

    async def connection_status(self, conn):
        return await self.pool.fetchval(
            "select status from pos_connections where id=$1", conn['id'])

    async def job_state(self, job_id):
        return await self.pool.fetchrow(
            "select state, last_error, attempts from pos_jobs where id=$1", job_id)

    async def queued_count(self, conn):
        return await self.pool.fetchval(
            "select count(*) from pos_jobs where connection_id=$1 and state='queued'", conn['id'])


class WhenTheBudgetRunsOut(RecoveryCase):
    async def test_a_spent_budget_is_written_where_health_is_read(self):
        conn = await self.a_connection()
        await self.a_queued_job(conn, max_attempts=1)
        await self.fail_once(conn)
        self.assertEqual(await self.connection_error(conn), coverage.SYNC_FAILED)

    async def test_an_unreachable_source_says_so_by_name(self):
        conn = await self.a_connection()
        await self.a_queued_job(conn, max_attempts=1)
        await self.fail_once(conn, error='temporarily_unavailable')
        self.assertEqual(await self.connection_error(conn), coverage.SOURCE_UNREACHABLE)

    async def test_a_failure_with_attempts_left_stays_quiet(self):
        """A retry that will happen by itself is not news for a merchant."""
        conn = await self.a_connection()
        job_id = await self.a_queued_job(conn, max_attempts=4)
        await self.fail_once(conn)
        self.assertIsNone(await self.connection_error(conn))
        self.assertEqual((await self.job_state(job_id))['state'], 'queued')

    async def test_the_link_is_left_schedulable(self):
        """status must stay 'connected': schedule_due looks at nothing else, so
        flipping it here would be the one change that makes an outage final."""
        conn = await self.a_connection()
        await self.a_queued_job(conn, max_attempts=1)
        await self.fail_once(conn)
        self.assertEqual(await self.connection_status(conn), 'connected')

    async def test_a_consent_problem_is_never_overwritten_by_an_outage(self):
        conn = await self.a_connection(status='error', last_error='reconnect_required')
        await self.a_queued_job(conn, max_attempts=1)
        job = await jobs.claim(conn['org_id'], conn['id'])
        self.assertIsNone(job, 'a revoked connection must not be claimable')
        self.assertEqual(await self.connection_error(conn), 'reconnect_required')

    async def test_a_disconnected_link_is_left_alone(self):
        conn = await self.a_connection()
        await self.a_queued_job(conn, max_attempts=1)
        job = await jobs.claim(conn['org_id'], conn['id'])
        await self.pool.execute(
            "update pos_connections set status='disconnected' where id=$1", conn['id'])
        try:
            await jobs._finish(job, {'status': 'failed', 'error': 'worker_error'})
        except jobs.LostLease:
            pass
        self.assertIsNone(await self.connection_error(conn))

    async def test_a_lease_that_died_on_its_last_attempt_is_also_written(self):
        """claim() ends a job here, and used to end it just as silently."""
        conn = await self.a_connection()
        job_id = await self.pool.fetchval(
            """insert into pos_jobs(org_id, connection_id, kind, payload, state,
                                    attempts, max_attempts, lease_until, lease_token)
               values($1,$2,'incremental','{}'::jsonb,'leased',3,3,now()-interval '1 minute',
                      gen_random_uuid())
               returning id""", conn['org_id'], conn['id'])
        self.assertIsNone(await jobs.claim(conn['org_id'], conn['id']))
        self.assertEqual((await self.job_state(job_id))['last_error'], 'lease_expired')
        self.assertEqual(await self.connection_error(conn), coverage.SYNC_FAILED)

    async def test_a_record_level_failure_is_not_a_stopped_link(self):
        """"3 records failed" is a review queue, not a dead connection."""
        conn = await self.a_connection()
        await self.a_queued_job(conn, max_attempts=1)
        job = await jobs.claim(conn['org_id'], conn['id'])
        await jobs._finish(job, {'status': 'failed', 'error': None})
        self.assertNotIn(await self.connection_error(conn) or '', coverage.SYNC_STOPPED_ERRORS)


class WhatTheMerchantIsTold(RecoveryCase):
    async def test_a_stopped_link_stops_reading_connected(self):
        conn = await self.a_connection()
        await self.a_queued_job(conn, max_attempts=1)
        await self.fail_once(conn)
        row = dict(await self.pool.fetchrow(
            """select status, last_error, last_success_at, provider_code
               from pos_connections where id=$1""", conn['id']))
        self.assertEqual(coverage.state(row), coverage.DELAYED)
        self.assertEqual(coverage.sync_health(row)['health'], coverage.SYNC_STOPPED)

    async def test_it_is_never_turned_into_a_reconnection_request(self):
        """The credentials are still good; sending a shop through OAuth to cure
        a network outage would be a lie about the cause."""
        conn = await self.a_connection()
        await self.a_queued_job(conn, max_attempts=1)
        await self.fail_once(conn, error='temporarily_unavailable')
        row = dict(await self.pool.fetchrow(
            """select status, last_error, last_success_at, provider_code
               from pos_connections where id=$1""", conn['id']))
        self.assertNotEqual(coverage.state(row), coverage.RECONNECT)
        self.assertEqual(coverage.sync_health(row)['health'], coverage.SYNC_STOPPED)

    async def test_a_success_clears_it_without_anyone_asking(self):
        conn = await self.a_connection()
        await self.a_queued_job(conn, max_attempts=1)
        await self.fail_once(conn)
        self.assertEqual(await self.connection_error(conn), coverage.SYNC_FAILED)
        # What a successful window writes, as pipeline does it.
        await self.pool.execute(
            """update pos_connections set last_sync_at=now(), last_success_at=now(),
                      last_error=null where id=$1""", conn['id'])
        row = dict(await self.pool.fetchrow(
            """select status, last_error, last_success_at, provider_code
               from pos_connections where id=$1""", conn['id']))
        self.assertEqual(coverage.sync_health(row)['health'], coverage.SYNC_OK)


class WhenItComesBack(RecoveryCase):
    async def test_a_parked_store_is_readmitted_once_the_gate_has_passed(self):
        conn = await self.a_connection()
        await self.a_parked_job(conn, age='7 hours')
        self.assertEqual(await jobs.schedule_readmissions(), 1)
        self.assertEqual(await self.queued_count(conn), 1)

    async def test_readmission_is_not_only_for_loyverse(self):
        """The bug: reconcile is the sole caller of readmit_parked, and reconcile
        is scheduled for Loyverse alone, so a WooCommerce store never recovered."""
        woo = await self.a_connection(provider='woocommerce')
        loy = await self.a_connection(provider='loyverse')
        await self.a_parked_job(woo, age='7 hours')
        await self.a_parked_job(loy, age='7 hours')
        self.assertEqual(await jobs.schedule_readmissions(), 2)
        self.assertEqual(await self.queued_count(woo), 1)
        self.assertEqual(await self.queued_count(loy), 1)

    async def test_a_fresh_failure_waits_for_its_gate(self):
        conn = await self.a_connection()
        await self.a_parked_job(conn, age='1 hour')
        self.assertEqual(await jobs.schedule_readmissions(), 0)

    async def test_a_revoked_consent_is_not_readmitted(self):
        """No amount of retrying grants a scope; that one is the merchant's."""
        conn = await self.a_connection(status='error', last_error='reconnect_required')
        await self.a_parked_job(conn, age='7 hours')
        self.assertEqual(await jobs.schedule_readmissions(), 0)

    async def test_a_disconnected_link_is_not_readmitted(self):
        conn = await self.a_connection(status='disconnected')
        await self.a_parked_job(conn, age='7 hours')
        self.assertEqual(await jobs.schedule_readmissions(), 0)

    async def test_a_link_with_automatic_sync_off_is_not_readmitted(self):
        conn = await self.a_connection(auto_sync=False)
        await self.a_parked_job(conn, age='7 hours')
        self.assertEqual(await jobs.schedule_readmissions(), 0)

    async def test_a_link_that_already_has_work_is_not_doubled(self):
        conn = await self.a_connection()
        await self.a_parked_job(conn, age='7 hours')
        self.assertEqual(await jobs.schedule_readmissions(), 1)
        self.assertEqual(await jobs.schedule_readmissions(), 0)
        self.assertEqual(await self.queued_count(conn), 1)

    async def test_a_record_level_failure_is_not_parking(self):
        """records_failed is not a transport death, and schedule_due still has it."""
        conn = await self.a_connection()
        await self.a_parked_job(conn, error='records_failed', age='7 hours')
        self.assertEqual(await jobs.schedule_readmissions(), 0)

    async def test_the_readmitted_window_is_an_ordinary_scheduled_one(self):
        conn = await self.a_connection()
        await self.a_parked_job(conn, age='7 hours')
        await jobs.schedule_readmissions()
        row = await self.pool.fetchrow(
            """select kind, payload, attempts from pos_jobs
               where connection_id=$1 and state='queued'""", conn['id'])
        self.assertEqual(row['kind'], 'incremental')
        self.assertEqual(row['attempts'], 0)

    async def test_readmission_touches_no_other_organisation(self):
        mine = await self.a_connection()
        await self.a_parked_job(mine, age='7 hours')
        other_org = await self.pool.fetchval(
            "insert into organizations(name) values('Another shop') returning id")
        self.addAsyncCleanup(self.pool.execute,
                             "delete from organizations where id=$1", other_org)
        theirs = await self.pool.fetchrow(
            """insert into pos_connections(org_id, provider_code, account_ref, display_name,
                                           status, config)
               values($1,'woocommerce',$2,'Theirs','connected',$3::jsonb)
               returning id, org_id""", other_org, f'acct-{uuid.uuid4().hex[:8]}',
            {'auto_sync': True})
        await self.a_parked_job(dict(theirs), age='7 hours')
        self.assertEqual(await jobs.schedule_readmissions(), 2)
        self.assertEqual(await self.queued_count(dict(theirs)), 1)
