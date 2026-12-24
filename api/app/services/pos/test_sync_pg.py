"""The queued Loyverse window end to end on a disposable PostgreSQL.

test_jobs_pg covers the queue itself. This file drives the real LoyverseAdapter
over a mocked HTTP transport through pipeline.run_sync, so the claim, the HTTP
budget, the imported sale, the committed checkpoint and the requeue are observed
against real transactions. Receipts are the synthetic fixtures of test_loyverse.
"""

import datetime as dt
import unittest.mock as mock
from decimal import Decimal
from types import SimpleNamespace

import httpx

from app import db
from app.routers import me
from app.services.pos import jobs, loyverse, loyverse_oauth, pipeline
from app.services.pos.pg_support import ConnectPostgresCase
from app.services.pos.test_loyverse import DOC_RECEIPT, STORE, synthetic

# The fixture receipt was updated on 2020-06-23. A one-day window (loyverse.
# INITIAL_WINDOW) starting at the import floor therefore holds it, and a second
# window is still due afterwards: has_more, and the job is requeued.
IMPORT_SINCE = "2020-06-23T00:00:00.000Z"
NOW = dt.datetime(2020, 6, 24, 12, tzinfo=dt.timezone.utc)
FIRST_CHECKPOINT = "2020-06-24T00:00:00.000Z"
LAST_CHECKPOINT = "2020-06-24T12:00:00.000Z"


def _at(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def unmatched(number: str = "2-1009") -> dict:
    """A receipt whose line carries no identifier IDRAK can resolve."""
    r = synthetic(receipt_number=number)
    r["line_items"][0] = {**r["line_items"][0], "item_id": None, "variant_id": None, "sku": "no-such-sku"}
    return r


class SyncPostgresTests(ConnectPostgresCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.calls = []
        self.receipts = [DOC_RECEIPT]
        self.branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Main store') returning id", self.org)
        self.product_id = await self.pool.fetchval(
            """insert into products(org_id,name,sku,cost,price) values($1,'Ice cream','10010',5,10)
               returning id""", self.org)
        await self.pool.execute("update pos_connections set config=$2 where id=$1", self.connection_id,
                                {"channel": "in_store", "auto_sync": True, "store_names": {STORE: "Main store"},
                                 "allowed_store_ids": [STORE], "branch_map": {STORE: str(self.branch)},
                                 # As finish() writes it: the shop owns its stock.
                                 "sales_adjust_inventory": False,
                                 "import_since": IMPORT_SINCE})
        # One window per pass, so what is checked here is the checkpoint itself:
        # what a pass leaves behind when it stops with more still to read.
        self.enterContext(mock.patch.object(pipeline, "READ_BUDGET", 0))
        real_adapter = loyverse.LoyverseAdapter

        def build(*args, **kwargs):
            kwargs.setdefault("transport", httpx.MockTransport(self.handle))
            kwargs.setdefault("now", lambda: NOW)
            return real_adapter(*args, **kwargs)

        self.enterContext(mock.patch.object(loyverse, "LoyverseAdapter", build))
        self.enterContext(mock.patch.object(loyverse_oauth, "access_token",
                                            mock.AsyncMock(return_value="synthetic-access-token")))

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Serve only the receipts whose update falls inside the requested window."""
        self.calls.append(request.url)
        if not request.url.path.endswith("/receipts"):
            return httpx.Response(200, json={})
        low, high = _at(request.url.params["updated_at_min"]), _at(request.url.params["updated_at_max"])
        served = [r for r in self.receipts if low <= _at(r["updated_at"]) < high]
        return httpx.Response(200, json={"receipts": served, "cursor": None})

    async def expire(self):
        await self.pool.execute(
            """update pos_jobs set lease_until=now()-interval '1 second'
               where org_id=$1 and state='leased'""", self.org)

    async def counts(self):
        return {t: await self.pool.fetchval(f"select count(*) from {t} where org_id=$1", self.org)
                for t in ("sales", "sale_items", "pos_source_records", "pos_sync_errors", "pos_conflicts")}

    async def cursor(self):
        return (await self.pool.fetchval("select cursor from pos_connections where id=$1", self.connection_id) or {})

    async def stock(self):
        return await self.pool.fetchval(
            "select quantity from inventory_levels where org_id=$1 and product_id=$2", self.org, self.product_id)

    async def latest_sync_job(self):
        return dict(await self.pool.fetchrow(
            """select status, counts, cursor_after, trigger from pos_sync_jobs
               where org_id=$1 order by started_at desc limit 1""", self.org))

    async def test_queued_window_imports_checkpoints_and_requeues_until_caught_up(self):
        job_id = await jobs.enqueue(self.org, self.connection_id, kind="initial_import", trigger="initial")
        self.assertIsNotNone(job_id)

        self.assertEqual(await jobs.run_one(), {"job_id": job_id, "status": "queued"})

        sale = dict(await self.pool.fetchrow("select * from sales where org_id=$1", self.org))
        self.assertEqual((sale["invoice_number"], sale["status"], str(sale["branch_id"])),
                         ("2-1008", "completed", str(self.branch)))
        self.assertEqual((sale["subtotal"], sale["discount"], sale["tax"], sale["total"]),
                         (Decimal("16.600"), Decimal("0.000"), Decimal("0.920"), Decimal("17.520")))
        self.assertEqual(str(sale["pos_connection_id"]), str(self.connection_id))
        item = dict(await self.pool.fetchrow("select * from sale_items where org_id=$1", self.org))
        self.assertEqual((item["quantity"], item["unit_price"], item["unit_cost"], item["discount"]),
                         (Decimal("2.000"), Decimal("12.000"), Decimal("5.000"), Decimal("7.400")))
        self.assertEqual(str(item["product_id"]), str(self.product_id), "resolved by SKU, no new product")
        self.assertEqual(await self.pool.fetchval("select count(*) from products where org_id=$1", self.org), 1)
        self.assertIsNone(await self.stock(),
                          "a sale must not invent a balance the shop itself owns")

        # The checkpoint and its attempt record commit with the events.
        self.assertEqual((await self.cursor())["updated_at_min"], FIRST_CHECKPOINT)
        first_job = await self.latest_sync_job()
        self.assertEqual((first_job["status"], first_job["trigger"]), ("success", "initial"))
        self.assertEqual(first_job["counts"], {"imported": 1, "updated": 0, "skipped": 0, "failed": 0})
        self.assertEqual(first_job["cursor_after"]["updated_at_min"], FIRST_CHECKPOINT)

        # A window remains, so the same job is queued again with a fresh allowance.
        self.assertTrue(await self.pool.fetchval(
            "select state='queued' and attempts=0 and lease_token is null from pos_jobs where id=$1", job_id))
        # Every page of the window consumed the merchant's shared request budget.
        self.assertEqual(await self.pool.fetchval(
            "select cardinality(requests) from pos_loyverse_budget where org_id=$1", self.org), len(self.calls))

        self.assertEqual(await jobs.run_one(), {"job_id": job_id, "status": "success"})
        self.assertEqual((await self.cursor())["updated_at_min"], LAST_CHECKPOINT)
        self.assertEqual(await self.counts() | {"pos_sync_errors": 0, "pos_conflicts": 0},
                         {"sales": 1, "sale_items": 1, "pos_source_records": 1,
                          "pos_sync_errors": 0, "pos_conflicts": 0})
        self.assertIsNone(await self.stock(),
                          "a sale must not invent a balance the shop itself owns")
        self.assertIsNone(await jobs.claim(), "nothing left to claim once the source is caught up")
        self.assertTrue(await self.pool.fetchval(
            """select last_success_at is not null and last_error is null and sync_count=2
               from pos_connections where id=$1""", self.connection_id))

    async def routed(self):
        """Connect a store called Khalda to a shop that already listed Khalda, and read its stores."""
        await self.pool.execute("update branches set name='Khalda', name_ar='خلدا' where id=$1", self.branch)
        await self.pool.execute("""update pos_connections set config = config || '{"branch_map":{},"allowed_store_ids":[],"store_names":{}}'
                                   where id=$1""", self.connection_id)
        connection = dict(await self.pool.fetchrow("select * from pos_connections where id=$1", self.connection_id))
        await pipeline.refresh_stores(str(self.org), connection, SimpleNamespace(fetch_stores=lambda: {STORE: "Khalda"}))

    async def sold_at(self):
        return {r["invoice_number"]: str(r["branch_id"]) for r in await self.pool.fetch(
            "select invoice_number, branch_id from sales where org_id=$1", self.org)}

    async def test_a_new_sale_lands_on_the_branch_listed_at_sign_up(self):
        await self.routed()
        self.assertEqual(await self.pool.fetchval("select count(*) from branches where org_id=$1", self.org), 1)
        await jobs.enqueue(self.org, self.connection_id, kind="initial_import", trigger="initial")
        await jobs.run_one()
        self.assertEqual(await self.sold_at(), {"2-1008": str(self.branch)})
        self.assertEqual((await self.counts())["pos_conflicts"], 0)

    async def test_a_sale_after_a_merge_lands_on_the_branch_that_stayed(self):
        """History on the branch, so the store got one of its own; the owner then joins them."""
        await self.pool.execute("""insert into sales(org_id,branch_id,invoice_number,sold_at,subtotal,total)
                                   values($1,$2,'old',now(),5,5)""", self.org, self.branch)
        await self.routed()
        copy = await self.pool.fetchval("select id from branches where org_id=$1 and id<>$2", self.org, self.branch)
        self.assertIsNotNone(copy)
        await jobs.enqueue(self.org, self.connection_id, kind="initial_import", trigger="initial")
        await jobs.run_one()
        self.assertEqual((await self.sold_at())["2-1008"], str(copy))
        ctx = SimpleNamespace(org_id=str(self.org), user=SimpleNamespace(id=None))
        for branch, name in ((copy, "The copy"), (self.branch, "The original")):
            await self.pool.execute("update branches set name=$2 where id=$1", branch, name)
        with mock.patch.object(db, "audit", mock.AsyncMock()) as log:
            await me.merge_branch(str(copy), me.MergeBranchIn(into=str(self.branch)), ctx)
        said = log.await_args.args[-1]
        self.assertEqual((said["from"], said["to"]), ("The copy", "The original"), "the activity log names both branches")
        self.receipts.append(synthetic(receipt_number="2-1010", updated_at="2020-06-24T06:00:00.000Z"))
        await jobs.run_one()
        self.assertEqual(await self.sold_at(), {"old": str(self.branch), "2-1008": str(self.branch), "2-1010": str(self.branch)})
        self.assertEqual((await self.counts())["pos_conflicts"], 0)

    async def test_a_sales_window_keeps_the_catalogue_and_stock_checkpoints(self):
        """A real shop found this: the sales pass replaced the whole cursor, wiping the
        catalogue and inventory checkpoints that the stream passes had merged in. The
        streams then looked never-checked and were re-queued on every maintenance
        invocation, spending the merchant's 300-per-300s budget for nothing."""
        await self.pool.execute(
            """update pos_connections set cursor = coalesce(cursor,'{}'::jsonb) || $2::jsonb
               where id=$1""", self.connection_id,
            {"catalog_checked_at": "2026-12-01T00:00:00.000Z",
             "inventory_checked_at": "2026-12-01T00:00:00.000Z",
             "catalog_updated_at_min": "2026-11-30T00:00:00.000Z"})

        await jobs.enqueue(self.org, self.connection_id, kind="initial_import", trigger="initial")
        self.assertEqual((await jobs.run_one())["status"], "queued")

        cursor = await self.cursor()
        self.assertEqual(cursor["updated_at_min"], FIRST_CHECKPOINT, "the window still advances")
        for key in ("catalog_checked_at", "inventory_checked_at", "catalog_updated_at_min"):
            self.assertIn(key, cursor, f"the sales window dropped {key}")
        self.assertEqual(cursor["catalog_checked_at"], "2026-12-01T00:00:00.000Z")

    async def test_replayed_window_adds_no_duplicate_sale_or_stock_movement(self):
        await jobs.enqueue(self.org, self.connection_id)
        self.assertEqual((await jobs.run_one())["status"], "queued")
        before = await self.counts()

        # The source is re-read from the same floor: a reconnect, a repeated
        # overlap or an operator rewinding the cursor must all be harmless.
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)
        await jobs.enqueue(self.org, self.connection_id)
        self.assertEqual((await jobs.run_one())["status"], "queued")

        self.assertEqual(await self.counts(), before)
        self.assertIsNone(await self.stock(),
                          "a sale must not invent a balance the shop itself owns")
        replay = await self.latest_sync_job()
        self.assertEqual(replay["counts"], {"imported": 0, "updated": 0, "skipped": 1, "failed": 0})

    async def test_crash_before_acknowledgement_resumes_from_the_committed_checkpoint(self):
        job_id = await jobs.enqueue(self.org, self.connection_id)
        with mock.patch.object(jobs, "_finish", side_effect=RuntimeError("worker died")):
            with self.assertRaises(RuntimeError):
                await jobs.run_one()
        # The window committed; only the acknowledgement was lost.
        self.assertEqual((await self.counts())["sales"], 1)
        self.assertEqual((await self.cursor())["updated_at_min"], FIRST_CHECKPOINT)
        self.assertTrue(await self.pool.fetchval("select state='leased' from pos_jobs where id=$1", job_id))

        self.assertIsNone(await jobs.claim(), "a live lease is not reclaimed early")
        await self.expire()
        self.assertEqual(await jobs.run_one(), {"job_id": job_id, "status": "success"})
        self.assertEqual((await self.counts())["sales"], 1, "the replayed overlap did not duplicate the sale")
        self.assertIsNone(await self.stock(),
                          "a sale must not invent a balance the shop itself owns")
        self.assertEqual((await self.cursor())["updated_at_min"], LAST_CHECKPOINT)

    async def test_stale_lease_cannot_write_events_after_another_worker_takes_over(self):
        await jobs.enqueue(self.org, self.connection_id)
        stale = await jobs.claim()
        await self.expire()
        current = await jobs.claim()
        self.assertIsNotNone(current)

        with self.assertRaises(jobs.LostLease):
            await pipeline.run_sync(str(self.org), None, stale["connection"])
        self.assertEqual((await self.counts())["sales"], 0, "a fenced worker writes nothing")
        self.assertEqual(await self.cursor(), {})
        self.assertEqual(await self.pool.fetchval("select count(*) from pos_sync_jobs where org_id=$1", self.org), 0)

        result = await pipeline.run_sync(str(self.org), None, current["connection"])
        self.assertEqual(result["imported"], 1)
        self.assertEqual((await self.cursor())["updated_at_min"], FIRST_CHECKPOINT)

    async def test_unresolvable_line_rolls_back_only_its_own_receipt(self):
        self.receipts = [DOC_RECEIPT, unmatched()]
        job_id = await jobs.enqueue(self.org, self.connection_id)
        self.assertEqual((await jobs.run_one())["status"], "queued")

        totals = await self.counts()
        self.assertEqual((totals["sales"], totals["sale_items"], totals["pos_source_records"]), (1, 1, 1))
        self.assertEqual(await self.pool.fetchval("select invoice_number from sales where org_id=$1", self.org),
                         "2-1008", "the sound receipt is kept")
        self.assertIsNone(await self.stock(), "no stock moved for the refused receipt")
        self.assertEqual(await self.pool.fetchval("select count(*) from products where org_id=$1", self.org), 1,
                         "an unmatched line never invents a product")

        error = dict(await self.pool.fetchrow("select * from pos_sync_errors where org_id=$1", self.org))
        self.assertEqual((error["external_id"], error["error"]), ("2-1009", "unmatched_product"))
        conflict = dict(await self.pool.fetchrow("select * from pos_conflicts where org_id=$1", self.org))
        self.assertEqual((conflict["kind"], conflict["reason"], conflict["status"], conflict["external_id"]),
                         ("product", "unmatched_product", "open", "2-1009"))
        self.assertEqual(str(conflict["sync_error_id"]), str(error["id"]))

        attempt = await self.latest_sync_job()
        self.assertEqual((attempt["status"], attempt["counts"]["imported"], attempt["counts"]["failed"]),
                         ("partial", 1, 1))
        self.assertEqual(attempt["cursor_after"]["updated_at_min"], FIRST_CHECKPOINT,
                         "a refused receipt does not hold the window back")

        # The failure is carried to the end of the job, not forgotten at the checkpoint.
        self.assertEqual((await jobs.run_one())["status"], "partial")
        self.assertTrue(await self.pool.fetchval(
            "select had_errors and last_error='records_failed' from pos_jobs where id=$1", job_id))

    async def test_resolved_conflict_closes_and_the_receipt_imports_on_the_next_pass(self):
        self.receipts = [unmatched("2-1009")]
        await jobs.enqueue(self.org, self.connection_id)
        self.assertEqual((await jobs.run_one())["status"], "queued")
        self.assertEqual((await self.counts())["pos_conflicts"], 1)

        # The owner fixes the catalogue; the same receipt is replayed from the floor.
        await self.pool.execute("update products set sku='no-such-sku' where id=$1", self.product_id)
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)
        await jobs.enqueue(self.org, self.connection_id)
        self.assertEqual((await jobs.run_one())["status"], "queued")

        self.assertEqual((await self.counts())["sales"], 1)
        self.assertTrue(await self.pool.fetchval(
            """select status='resolved' and resolved_at is not null from pos_conflicts
               where org_id=$1""", self.org))

    async def test_recovery_policy_after_exhausted_attempts(self):
        """Current, deliberate behaviour: a source outage resumes on the schedule,
        a worker fault waits for review (see HANDOFF.md, recovery decision)."""
        await self.pool.execute("update pos_connections set last_sync_at=null where id=$1", self.connection_id)
        temporary = await jobs.enqueue(self.org, self.connection_id)
        await self.pool.execute("update pos_jobs set max_attempts=1 where id=$1", temporary)
        with mock.patch.object(pipeline, "run_sync", side_effect=jobs.SourceTemporaryError("429")):
            self.assertEqual((await jobs.run_one())["status"], "failed")
        self.assertEqual(await self.pool.fetchval("select last_error from pos_jobs where id=$1", temporary),
                         "temporarily_unavailable")
        self.assertEqual(await jobs.schedule_due(), 1, "an outage is retried by the scheduler")

        faulted = await self.pool.fetchval(
            "select id from pos_jobs where org_id=$1 and state='queued'", self.org)
        await self.pool.execute("update pos_jobs set max_attempts=1 where id=$1", faulted)
        with mock.patch.object(pipeline, "run_sync", side_effect=RuntimeError("bug")):
            self.assertEqual((await jobs.run_one())["status"], "failed")
        self.assertEqual(await self.pool.fetchval("select last_error from pos_jobs where id=$1", faulted),
                         "worker_error")
        self.assertEqual(await jobs.schedule_due(), 0,
                         "a faulting worker is not rescheduled automatically; a manual sync or webhook resumes it")
        self.assertIsNotNone(await jobs.enqueue(self.org, self.connection_id), "the owner can always resume it")

    async def test_revoked_access_stops_the_job_and_asks_for_reconnection(self):
        job_id = await jobs.enqueue(self.org, self.connection_id)
        with mock.patch.object(loyverse_oauth, "access_token",
                               mock.AsyncMock(side_effect=loyverse.SourceAuthError("revoked"))):
            self.assertEqual((await jobs.run_one())["status"], "failed")
        self.assertTrue(await self.pool.fetchval(
            """select state='failed' and last_error='reconnect_required' and attempts=1
               from pos_jobs where id=$1""", job_id))
        self.assertTrue(await self.pool.fetchval(
            """select status='error' and last_error='reconnect_required'
               from pos_connections where id=$1""", self.connection_id))
        self.assertIsNone(await jobs.claim(), "a revoked connection is not retried")
        self.assertEqual((await self.counts())["sales"], 0)
