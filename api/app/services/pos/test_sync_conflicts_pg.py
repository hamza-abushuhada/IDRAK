"""Two syncs at once must never hurt each other.

Production's database log held one deadlock: a manual sync landed on a business
whose first import was still running, and PostgreSQL cancelled one of the two.
These run the real writers side by side, in the orders that used to lock each
other out, and check that both finish and that nothing is counted twice.
"""

import asyncio
import datetime as dt
import unittest.mock as mock
import uuid
from decimal import Decimal

from fastapi import BackgroundTasks

from app.auth import Ctx, User
from app.routers import integrations
from app.services.pos import jobs, model, pipeline, review
from app.services.pos.pg_support import ConnectPostgresCase

NOW = dt.datetime(2026, 12, 23, 18, 51, tzinfo=dt.timezone.utc)


def deadlocks(results) -> list:
    return [r for r in results if isinstance(r, BaseException)]


class ConflictCase(ConnectPostgresCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Main') returning id", self.org)
        self.products = [await self.pool.fetchval(
            "insert into products(org_id,name,sku,barcode,price) values($1,$2,$2,$3,5) returning id",
            self.org, f'P{i}', f'62910000000{i:02d}') for i in range(8)]
        self.user = await self.pool.fetchval('insert into auth.users(id) values(gen_random_uuid()) returning id')
        self.addAsyncCleanup(self.pool.execute, 'delete from auth.users where id=$1', self.user)
        self.ctx = Ctx(User(str(self.user), 'owner@example.org', None, False), str(self.org), 'owner')
        await self.pool.execute('delete from pos_connections where org_id=$1', self.org)

    async def connect(self, provider, ref) -> str:
        cid = await self.pool.fetchval(
            """insert into pos_connections(org_id,provider_code,account_ref,display_name,status,config)
               values($1,$2,$3,$3,'connected',$4) returning id""", self.org, provider, ref,
            {'auto_sync': True, 'branch_map': {ref: str(self.branch)}, 'sales_adjust_inventory': False,
             'store_uuid': 'x' * 36})
        for i, pid in enumerate(self.products):
            await self.pool.execute(
                "insert into pos_entity_map(org_id,connection_id,kind,external_id,internal_id) values($1,$2,'product',$3,$4)",
                self.org, cid, str(i), pid)
        return str(cid)

    async def row(self, cid) -> dict:
        from app import db
        return await db.fetchrow('select * from pos_connections where id=$1', cid)

    def balances(self, ref, order, qty=5) -> list:
        return [model.Event(type=model.EVENT_INVENTORY, external_id=str(i), occurred_at=NOW, version=str(qty),
                            payload=model.InventoryMovement(
                                external_id=str(i), product=model.ProductRef(name=f'P{i}', external_id=str(i)),
                                branch='', delta=Decimal(qty), occurred_at=NOW, absolute=True, store_id=ref))
                for i in order]

    def sale(self, n, ref, item=0) -> model.Event:
        return model.Event(type=model.EVENT_SALE, external_id=str(n), occurred_at=NOW, version='1', payload=model.Sale(
            external_id=str(n), invoice_number=str(n), occurred_at=NOW, store_id=ref,
            lines=[model.SaleLine(model.ProductRef(name='x', external_id=str(item)), Decimal(1), Decimal(5))]))

    def slowly(self, seconds=0.05):
        """Give the other writer time to arrive between two rows."""
        real = pipeline._process_event

        async def step(c, *a):
            await real(c, *a)
            await asyncio.sleep(seconds)
        return mock.patch.object(pipeline, '_process_event', step)


class TwoSystemsOfOneBusiness(ConflictCase):
    async def test_a_sync_during_another_systems_first_import_cancels_neither(self):
        """The same shelf, counted by both systems in opposite orders."""
        till, shop = await self.connect('loyverse', 'till'), await self.connect('woocommerce', 'shop.example.com')
        up, down = list(range(8)), list(reversed(range(8)))
        with self.slowly():
            results = await asyncio.gather(
                pipeline.apply_events(str(self.org), await self.row(till), self.balances('till', up)),
                pipeline.apply_events(str(self.org), await self.row(shop), self.balances('shop.example.com', down)),
                return_exceptions=True)
        self.assertEqual(deadlocks(results), [])
        self.assertEqual([r['failed'] for r in results], [0, 0])
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_sync_errors where org_id=$1", self.org), 0)


class ASpentLeaseAndALateWorker(ConflictCase):
    async def test_retiring_a_dead_job_does_not_lock_out_the_worker_that_held_it(self):
        cid = await self.connect('woocommerce', 'shop.example.com')
        await jobs.enqueue(self.org, cid)
        job = await jobs.claim(self.org, cid)
        await self.pool.execute(
            "update pos_jobs set attempts=max_attempts, lease_until=now()-interval '1 second' where connection_id=$1", cid)

        async def late_worker():
            from app import db
            async with db.transaction() as c:
                await c.fetchval('select 1 from pos_connections where id=$1 for update', cid)
                await asyncio.sleep(0.3)
                await jobs.check_lease(c, job['connection'])
        results = await asyncio.gather(late_worker(), self.after(0.1, jobs.claim(self.org, cid)),
                                       return_exceptions=True)
        self.assertEqual([type(r).__name__ for r in results], ['LostLease', 'NoneType'])

    async def after(self, seconds, coro):
        await asyncio.sleep(seconds)
        return await coro


class AnAnswerDuringASync(ConflictCase):
    async def test_matching_a_product_while_its_sales_are_being_read(self):
        cid = await self.connect('woocommerce', 'shop.example.com')
        await self.pool.execute("delete from pos_entity_map where connection_id=$1 and external_id='7'", cid)
        await pipeline.apply_events(str(self.org), await self.row(cid), [self.sale(1, 'shop.example.com', 7)])
        question = await self.pool.fetchval("select id from pos_conflicts where connection_id=$1", cid)

        async def worker():
            from app import db
            async with db.transaction() as c:
                await c.fetchval('select 1 from pos_connections where id=$1 for update', cid)
                await asyncio.sleep(0.3)
                await c.execute("update pos_conflicts set status='resolved' where connection_id=$1", cid)

        async def owner():
            await asyncio.sleep(0.1)
            try:
                return await review.match(str(self.org), str(self.user), str(question),
                                          product_id=str(self.products[7]), create=False)
            except LookupError:
                return 'already answered'
        results = await asyncio.gather(worker(), owner(), return_exceptions=True)
        self.assertEqual(deadlocks(results), [])


class SyncNowDuringAFirstImport(ConflictCase):
    """Support pressing Sync now, over and over, while the first import runs."""

    def adapter(self, windows=4, entered=None, go=None):
        case, state = self, {'n': 0}

        class Shop:
            has_more = False

            def fetch_changes(self, ctx):
                import time
                state['n'] += 1
                if entered is not None:
                    entered.set()
                if go is not None:
                    go.wait(10)
                time.sleep(0.1)
                n = state['n']
                self.has_more = n < windows
                return [case.sale(n, 'shop.example.com', n % 8), *case.balances('shop.example.com', range(8), n)], {'n': n}

            def fetch_catalog(self, ctx):
                return [], {}

            def fetch_inventory(self, ctx):
                return case.balances('shop.example.com', reversed(range(8)), 9), {}

            def stores(self):
                return []
        shop = Shop()
        return mock.patch.object(pipeline, '_adapter_for', mock.AsyncMock(return_value=shop))

    async def press(self, cid):
        """What the route does: ask, and start work only when something was queued."""
        asked = await jobs.request_sync(self.org, cid, self.user)
        if asked and asked['status'] == 'queued':
            await jobs.refresh(self.org, cid, budget_seconds=20)
        return asked

    async def test_the_second_request_is_told_it_is_already_running(self):
        import threading
        cid = await self.connect('woocommerce', 'shop.example.com')
        entered, go = threading.Event(), threading.Event()
        await jobs.enqueue(self.org, cid, trigger='initial')
        with self.adapter(entered=entered, go=go):
            first = asyncio.create_task(jobs.refresh(self.org, cid, budget_seconds=20))
            await asyncio.to_thread(entered.wait, 10)
            before = await self.pool.fetchval('select count(*) from pos_jobs where connection_id=$1', cid)
            asked = await jobs.request_sync(self.org, cid, self.user)
            after = await self.pool.fetchval('select count(*) from pos_jobs where connection_id=$1', cid)
            go.set()
            await first
        self.assertEqual(asked['status'], 'already_running')
        self.assertEqual(before, after, 'nothing was queued beside it')

    async def test_a_crowd_of_requests_during_the_import_harms_nothing(self):
        cid = await self.connect('woocommerce', 'shop.example.com')
        await jobs.enqueue(self.org, cid, trigger='initial')
        with self.adapter():
            async def later(i):
                await asyncio.sleep(i * 0.06)
                return await self.press(cid)
            results = await asyncio.gather(jobs.refresh(self.org, cid, budget_seconds=20),
                                           jobs.drain(20), *(later(i) for i in range(8)), return_exceptions=True)
        self.assertEqual(deadlocks(results), [])
        rows = await self.pool.fetch('select invoice_number, count(*) n from sales where org_id=$1 group by 1', self.org)
        self.assertTrue(rows)
        self.assertEqual({r['n'] for r in rows}, {1}, 'no invoice twice')
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from inventory_levels where org_id=$1", self.org), 8, 'one balance per product')
        self.assertEqual([dict(r) for r in await self.pool.fetch(
            """select kind, state, last_error from pos_jobs where connection_id=$1
                 and (state in ('leased','failed') or last_error is not null)""", cid)], [])
        self.assertEqual(await self.pool.fetchval("select count(*) from pos_sync_errors where org_id=$1", self.org), 0)

    async def test_simultaneous_requests_queue_one_job_of_each_kind(self):
        cid = await self.connect('woocommerce', 'shop.example.com')
        asked = await asyncio.gather(*(jobs.request_sync(self.org, cid, self.user) for _ in range(12)))
        self.assertEqual({a['status'] for a in asked}, {'queued'})
        self.assertEqual(len({a['job_id'] for a in asked}), 1)
        self.assertEqual(await self.pool.fetchval('select count(*) from pos_jobs where connection_id=$1', cid), 3)

    async def test_asking_brings_a_waiting_retry_forward(self):
        cid = await self.connect('woocommerce', 'shop.example.com')
        await jobs.enqueue(self.org, cid)
        await self.pool.execute("update pos_jobs set run_after=now()+interval '4 hours' where connection_id=$1", cid)
        await jobs.request_sync(self.org, cid, self.user)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_jobs where connection_id=$1 and run_after > now()', cid), 0)

    async def test_a_disconnected_or_other_businesss_connection_is_never_queued(self):
        cid = await self.connect('woocommerce', 'shop.example.com')
        self.assertIsNone(await jobs.request_sync(uuid.uuid4(), cid, self.user))
        await self.pool.execute("update pos_connections set status='disconnected' where id=$1", cid)
        self.assertIsNone(await jobs.request_sync(self.org, cid, self.user))
        self.assertEqual(await self.pool.fetchval('select count(*) from pos_jobs where connection_id=$1', cid), 0)


class NewsThatArrivesDuringAPass(ConflictCase):
    async def test_a_notification_during_a_stock_pass_asks_for_one_more(self):
        """It used to be dropped: the open pass may have read past the change already."""
        cid = await self.connect('woocommerce', 'shop.example.com')
        await jobs.enqueue_stream(self.org, cid, 'inventory')
        await jobs.claim(self.org, cid, ('inventory',))
        for _ in range(3):
            await jobs.enqueue_stream(self.org, cid, 'inventory', trigger='webhook', named=[7])
        row = await self.pool.fetchrow('select count(*) over () n, rerun, payload from pos_jobs where connection_id=$1', cid)
        self.assertEqual((row['n'], row['rerun'], row['payload']['named']), (1, True, ['7']))

    async def test_a_pass_reads_what_was_named_before_it_and_leaves_what_was_named_during_it(self):
        cid = await self.connect('woocommerce', 'shop.example.com')
        await jobs.enqueue(self.org, cid, trigger='webhook', named=[1])
        job = await jobs.claim(self.org, cid)
        self.assertEqual(job['payload']['reading'], ['1'])
        await jobs.enqueue(self.org, cid, trigger='webhook', named=[1, 2])
        await jobs._finish(job, {'status': 'success'})
        row = await self.pool.fetchrow('select state, payload from pos_jobs where connection_id=$1', cid)
        # Order 1 changed again while it was being read: it is read again.
        self.assertEqual((row['state'], row['payload'].get('reading'), sorted(row['payload']['named'])),
                         ('queued', None, ['1', '2']))

    async def test_a_pass_that_failed_reads_its_list_again(self):
        cid = await self.connect('woocommerce', 'shop.example.com')
        await jobs.enqueue(self.org, cid, trigger='webhook', named=[1])
        await jobs._finish(await jobs.claim(self.org, cid), {'status': 'failed', 'error': 'temporarily_unavailable'})
        await jobs.enqueue(self.org, cid, trigger='webhook', named=[2])
        await self.pool.execute('update pos_jobs set run_after=now() where connection_id=$1', cid)
        self.assertEqual(sorted((await jobs.claim(self.org, cid))['payload']['reading']), ['1', '2'])


class ABusyDatabaseIsNotABadRecord(ConflictCase):
    async def test_a_cancelled_write_rolls_the_window_back_instead_of_blaming_the_record(self):
        import asyncpg
        cid = await self.connect('woocommerce', 'shop.example.com')
        real = pipeline._persist_event

        async def unlucky(*a, **k):
            await real(*a, **k)
            raise asyncpg.DeadlockDetectedError('deadlock detected')
        with mock.patch.object(pipeline, '_persist_event', unlucky):
            with self.assertRaises(asyncpg.DeadlockDetectedError):
                await pipeline.apply_events(str(self.org), await self.row(cid), [self.sale(1, 'shop.example.com')])
        self.assertEqual(await self.pool.fetchval('select count(*) from sales where org_id=$1', self.org), 0)
        self.assertEqual(await self.pool.fetchval('select count(*) from pos_sync_errors where org_id=$1', self.org), 0)
        await pipeline.apply_events(str(self.org), await self.row(cid), [self.sale(1, 'shop.example.com')])
        self.assertEqual(await self.pool.fetchval('select count(*) from sales where org_id=$1', self.org), 1)


class TheOwnersAnswersAreFollowedByASync(ConflictCase):
    """Both of these queued a job under a reason the queue does not accept: the
    answer was saved, the screen got an error, and no sync followed."""

    async def test_matching_a_product_queues_the_sync_that_lets_its_sales_in(self):
        cid = await self.connect('woocommerce', 'shop.example.com')
        await self.pool.execute("delete from pos_entity_map where connection_id=$1 and external_id='7'", cid)
        await pipeline.apply_events(str(self.org), await self.row(cid), [self.sale(1, 'shop.example.com', 7)])
        question = await self.pool.fetchval("select id from pos_conflicts where connection_id=$1", cid)
        out = await integrations.match_product(
            str(question), integrations.ProductMatchIn(product_id=str(self.products[7])), BackgroundTasks(), self.ctx)
        self.assertTrue(out['ok'])
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_jobs where connection_id=$1 and kind='incremental' and state='queued'", cid), 1)

    async def test_mapping_a_store_queues_a_sync(self):
        cid = await self.connect('loyverse', 'till')
        await self.pool.execute(
            """update pos_connections set config = config - 'branch_map' || '{"store_names":{"s1":"Main"}}' where id=$1""", cid)
        out = await integrations.map_store(
            cid, integrations.StoreMapIn(store_id='s1', branch_id=str(self.branch)), BackgroundTasks(), self.ctx)
        self.assertTrue(out['job_id'])
