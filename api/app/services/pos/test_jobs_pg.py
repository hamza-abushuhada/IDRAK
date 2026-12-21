"""Real concurrent claims, leases, trigger coalescing and recovery on a disposable PostgreSQL."""

import asyncio
import unittest.mock as mock
from uuid import uuid4

import asyncpg

from app import db
from app.services.pos import jobs, loyverse, pipeline
from app.services.pos.pg_support import ConnectPostgresCase
from app.services.pos.test_loyverse import STORE, STORES, synthetic


class JobsPostgresTests(ConnectPostgresCase):
    async def expire(self):
        await self.pool.execute(
            """update pos_jobs set lease_until=now()-interval '1 second'
               where org_id=$1 and state='leased'""", self.org)

    async def test_tenant_fk_rls_and_cancellation(self):
        other_org = uuid4()
        self.assertIsNone(await jobs.enqueue(other_org, self.connection_id))
        with self.assertRaises(asyncpg.ForeignKeyViolationError):
            await self.pool.execute("insert into pos_jobs(org_id,connection_id,kind) values($1,$2,'incremental')",
                                    other_org, self.connection_id)
        for table in ("pos_jobs", "pos_loyverse_budget"):
            self.assertTrue(await self.pool.fetchval(
                """select relrowsecurity and not exists(select 1 from pg_policy where polrelid=r.oid)
                   from pg_class r where relname=$1""", table))
            for role in ("anon", "authenticated"):
                self.assertFalse(await self.pool.fetchval(
                    "select has_table_privilege($1::name,$2::text,'SELECT,INSERT,UPDATE,DELETE')", role, table))
        await jobs.enqueue(self.org, self.connection_id)
        self.assertIsNone(await jobs.claim(other_org, self.connection_id))
        lease = await jobs.claim()
        async with db.transaction() as c:
            await c.execute("update pos_connections set status='disconnected' where id=$1", self.connection_id)
            await jobs.cancel(c, self.org, self.connection_id)
        with self.assertRaises(jobs.LostLease):
            await jobs._finish(lease, {"status": "failed", "error": "reconnect_required"})
        self.assertIsNone(await jobs.enqueue(self.org, self.connection_id))
        self.assertEqual(await self.pool.fetchval("select state from pos_jobs where org_id=$1", self.org), "cancelled")

    async def test_concurrent_claim_and_webhook_during_lease(self):
        ids = await asyncio.gather(*(jobs.enqueue(self.org, self.connection_id, trigger="webhook") for _ in range(8)))
        self.assertEqual(len(set(ids)), 1)
        # An independent transaction holding the row must never block another worker.
        async with db.transaction() as c:
            await c.execute("select 1 from pos_jobs where id=$1 for update", ids[0])
            self.assertIsNone(await asyncio.wait_for(jobs.claim(), 3))
        first, second = await asyncio.gather(jobs.claim(), jobs.claim())
        self.assertEqual(sum(job is not None for job in (first, second)), 1)
        lease = first or second
        self.assertEqual(await jobs.enqueue(self.org, self.connection_id, trigger="webhook"), ids[0])
        self.assertEqual((await jobs._finish(lease, {"status": "success"}))["status"], "queued")
        with mock.patch.object(pipeline, "run_sync", return_value={"status": "success"}) as sync:
            results = await asyncio.gather(jobs.run_one(), jobs.run_one())
            self.assertCountEqual([r["status"] for r in results], ["idle", "success"])
            sync.assert_awaited_once()

    async def test_expired_lease_reclaimed_once_and_stale_writes_rejected(self):
        await jobs.enqueue(self.org, self.connection_id)
        stale = await jobs.claim()
        await self.expire()
        first, second = await asyncio.gather(jobs.claim(), jobs.claim())
        self.assertEqual(sum(job is not None for job in (first, second)), 1)
        current = first or second
        self.assertEqual(current["attempts"], 2)
        with self.assertRaises(jobs.LostLease):
            await jobs._finish(stale, {"status": "failed", "error": "reconnect_required"})
        self.assertEqual(await self.pool.fetchval("select status from pos_connections where id=$1", self.connection_id),
                         "connected")
        await jobs._finish(current, {"status": "success"})
        self.assertIsNone(await jobs.claim())

    async def test_crash_after_checkpoint_replays_sale_exactly_once(self):
        branch = await self.pool.fetchval("insert into branches(org_id,name) values($1,'Shop') returning id", self.org)
        await self.pool.execute("insert into products(org_id,name,sku) values($1,'Ice cream','10010')", self.org)
        await self.pool.execute("update pos_connections set config=$2 where id=$1", self.connection_id,
                                {"branch_map": {STORE: str(branch)}, "sales_adjust_inventory": False})
        await jobs.enqueue(self.org, self.connection_id)
        event = loyverse.map_receipt(synthetic(customer_id=None), STORES)
        source = mock.Mock(has_more=False)
        source.fetch_changes.return_value = ([event], {"updated_at_min": "2020-06-23T09:00:00Z"})
        with mock.patch.object(pipeline, "_adapter_for", return_value=source):
            lease = await jobs.claim()
            result = await pipeline.run_sync(str(self.org), None, lease["connection"])
            self.assertEqual(result["imported"], 1)
            # Worker dies before acknowledging the job. A repeated overlapping
            # window sees the same receipt and must reuse the saved identity.
            await self.expire()
            self.assertEqual((await jobs.run_one())["status"], "success")
        self.assertEqual(source.fetch_changes.call_args.args[0].cursor, source.fetch_changes.return_value[1])
        self.assertEqual(await self.pool.fetchval("select count(*) from sales where org_id=$1", self.org), 1)
        self.assertEqual(await self.pool.fetchval("select count(*) from pos_source_records where org_id=$1", self.org), 1)

    async def test_retry_backoff_is_durable_and_bounded(self):
        job_id = await jobs.enqueue(self.org, self.connection_id)
        await self.pool.execute("update pos_jobs set max_attempts=2 where id=$1", job_id)
        with mock.patch.object(pipeline, "run_sync", side_effect=jobs.SourceTemporaryError("429")):
            self.assertEqual((await jobs.run_one())["status"], "retry")
            self.assertEqual(await jobs.enqueue(self.org, self.connection_id), job_id)
            self.assertIsNone(await jobs.claim())
            self.assertTrue(await self.pool.fetchval(
                """select attempts=1 and run_after between now()+interval '10 seconds' and now()+interval '30 seconds'
                   from pos_jobs where id=$1""", job_id))
            await self.pool.execute("update pos_jobs set run_after=now() where id=$1", job_id)
            self.assertEqual((await jobs.run_one())["status"], "failed")
            self.assertIsNone(await jobs.claim())

    async def test_checkpoint_resets_attempts_and_keeps_prior_record_errors_visible(self):
        job_id = await jobs.enqueue(self.org, self.connection_id, kind="initial_import")
        await self.pool.execute("update pos_jobs set max_attempts=1 where id=$1", job_id)
        windows = [{"status": "failed", "has_more": True}, {"status": "success", "has_more": False}]
        with mock.patch.object(pipeline, "run_sync", side_effect=windows):
            self.assertEqual((await jobs.run_one())["status"], "queued")
            self.assertEqual((await jobs.run_one())["status"], "partial")
        self.assertEqual(await self.pool.fetchval("select last_error from pos_jobs where id=$1", job_id),
                         "records_failed")

    async def test_scheduler_only_enqueues_due_connections_and_respects_exhaustion(self):
        self.assertEqual(await jobs.schedule_due(), 0)
        await self.pool.execute("update pos_connections set config=$1, last_sync_at=now() where id=$2",
                                {"auto_sync": True}, self.connection_id)
        self.assertEqual(await jobs.schedule_due(), 0)
        await self.pool.execute("update pos_connections set last_sync_at=null where id=$1", self.connection_id)
        self.assertEqual(sum(await asyncio.gather(jobs.schedule_due(), jobs.schedule_due())), 1)
        lease = await jobs.claim()
        self.assertEqual(lease["payload"]["trigger"], "scheduled")
        self.assertEqual(await jobs.schedule_due(), 0)
        await self.pool.execute("update pos_jobs set max_attempts=1 where id=$1", lease["job_id"])
        await self.expire()
        self.assertIsNone(await jobs.claim())
        self.assertEqual(await jobs.schedule_due(), 0)
        self.assertEqual(await self.pool.fetchval("select state from pos_jobs where id=$1", lease["job_id"]), "failed")

    async def test_sliding_budget_is_shared_per_account_under_contention(self):
        account = await self.pool.fetchval("select account_ref from pos_connections where id=$1", self.connection_id)
        results = await asyncio.gather(*(jobs.reserve_loyverse_request(self.org, account) for _ in range(302)),
                                       return_exceptions=True)
        self.assertEqual(results.count(None), 300)
        self.assertEqual(sum(isinstance(x, jobs.SourceTemporaryError) for x in results), 2)
        await self.pool.execute(
            """update pos_loyverse_budget set requests[1]=now()-interval '301 seconds'
               where org_id=$1 and account_ref=$2""", self.org, account)
        await jobs.reserve_loyverse_request(self.org, account)
        with self.assertRaises(jobs.SourceTemporaryError):
            await jobs.reserve_loyverse_request(self.org, account)
        other = str(uuid4())
        await self.pool.execute(
            """insert into pos_connections(org_id,provider_code,account_ref,display_name,status)
               values($1,'loyverse',$2,'Other account','connected')""", self.org, other)
        await jobs.reserve_loyverse_request(self.org, other)
