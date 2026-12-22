"""Reconciliation and webhook health on a disposable PostgreSQL.

The real LoyverseAdapter runs over a mocked HTTP transport, so recovery is
observed through the ordinary pipeline against real transactions: a deliberately
missed receipt is re-imported, a replay adds nothing, the incremental cursor
never moves, a receipt awaiting review is not re-imported, and a stolen lease
writes nothing. Fixtures are the synthetic receipts of test_loyverse.
"""

import copy
import datetime as dt
import unittest.mock as mock
import uuid
from decimal import Decimal

import httpx

from app import db
from app.services.pos import jobs, loyverse, loyverse_oauth, pipeline, reconcile
from app.services.pos.adapter import SourceAuthError
from app.services.pos.pg_support import ConnectPostgresCase
from app.services.pos.test_loyverse import STORE, STORES, synthetic

IMPORT_SINCE = "2020-06-23T00:00:00.000Z"
NOW = dt.datetime(2020, 6, 24, 12, tzinfo=dt.timezone.utc)
# Inside the default 48-hour trailing window that ends at NOW.
IN_WINDOW = "2020-06-23T09:00:00.000Z"


def _at(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def receipt(number="2-1009", *, updated_at=IN_WINDOW):
    r = synthetic(receipt_number=number)
    r["updated_at"] = updated_at
    r["receipt_date"] = updated_at
    return r


def amended(number="2-1009", *, updated_at):
    """The same receipt with a smaller discount: a new version that still reconciles."""
    r = receipt(number, updated_at=updated_at)
    r["line_items"][0] = {**r["line_items"][0], "total_discount": 6.4, "total_money": 18.6}
    r["total_money"] = 18.52
    return r


def unmatched(number="2-1010", *, updated_at=IN_WINDOW):
    """A receipt whose line carries no identifier IDRAK can resolve."""
    r = receipt(number, updated_at=updated_at)
    r["line_items"][0] = {**r["line_items"][0], "item_id": None, "variant_id": None, "sku": "no-such-sku"}
    return r


class ReconcileCase(ConnectPostgresCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.calls = []
        self.receipts = []
        self.branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Main store') returning id", self.org)
        self.product_id = await self.pool.fetchval(
            """insert into products(org_id,name,sku,cost,price) values($1,'Ice cream','10010',5,10)
               returning id""", self.org)
        await self.pool.execute("update pos_connections set config=$2 where id=$1", self.connection_id,
                                {"channel": "in_store", "auto_sync": True, "store_names": {STORE: "Main store"},
                                 "allowed_store_ids": [STORE], "branch_map": {STORE: str(self.branch)},
                                 "import_since": IMPORT_SINCE})
        real_adapter = loyverse.LoyverseAdapter

        def build(*args, **kwargs):
            kwargs.setdefault("transport", httpx.MockTransport(self.handle))
            kwargs.setdefault("now", lambda: NOW)
            return real_adapter(*args, **kwargs)

        self.enterContext(mock.patch.object(loyverse, "LoyverseAdapter", build))
        self.enterContext(mock.patch.object(loyverse_oauth, "access_token",
                                            mock.AsyncMock(return_value="synthetic-access-token")))
        # The fixtures live in 2020, so every pass of this suite is anchored there.
        real_run = reconcile.run
        self.enterContext(mock.patch.object(
            reconcile, "run", lambda connection, **kw: real_run(connection, now=kw.pop("now", NOW), **kw)))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url)
        if not request.url.path.endswith("/receipts"):
            return httpx.Response(200, json={})
        low, high = _at(request.url.params["updated_at_min"]), _at(request.url.params["updated_at_max"])
        served = [r for r in self.receipts if low <= _at(r["updated_at"]) < high]
        return httpx.Response(200, json={"receipts": served, "cursor": None})

    async def connection(self) -> dict:
        return dict(await self.pool.fetchrow(
            "select * from pos_connections where id=$1 and org_id=$2", self.connection_id, self.org))

    async def sales(self) -> list[dict]:
        return [dict(r) for r in await self.pool.fetch(
            "select invoice_number, total, status, pos_connection_id from sales where org_id=$1"
            " order by invoice_number", self.org)]

    async def stock(self):
        return await self.pool.fetchval(
            "select quantity from inventory_levels where org_id=$1 and product_id=$2", self.org, self.product_id)

    async def run_reconcile(self) -> dict:
        return (await reconcile.run(await self.connection()))["report"]

    async def last_run(self) -> dict:
        return dict(await self.pool.fetchrow(
            "select * from pos_reconcile_runs where org_id=$1 order by checked_at desc limit 1", self.org))


class RecoveryTests(ReconcileCase):
    async def test_missing_receipt_is_recovered_although_the_counts_match(self):
        """The trap decision 2 forbids: as many rows stored as the window serves,
        yet a different receipt in each. Identity comparison catches it."""
        self.receipts = [receipt("2-1009")]
        await jobs.enqueue(self.org, self.connection_id, kind="incremental", trigger="manual")
        await jobs.run_one()
        self.assertEqual([s["invoice_number"] for s in await self.sales()], ["2-1009"])

        # The source now serves a different receipt in the same window: one stored,
        # one expected — equal totals, disjoint identities.
        self.receipts = [receipt("2-1011")]
        stored = await self.pool.fetchval(
            "select count(*) from pos_source_records where org_id=$1 and entity='sales'", self.org)
        self.assertEqual(stored, 1, "a naive count comparison would report no gap")

        report = await self.run_reconcile()
        self.assertEqual((report["expected"], report["present"], report["missing"], report["recovered"]),
                         (1, 0, 1, 1))
        self.assertEqual(report["state"], "recovered")
        self.assertEqual([s["invoice_number"] for s in await self.sales()], ["2-1009", "2-1011"])
        self.assertEqual((await self.last_run())["status"], "recovered")

    async def test_recovery_never_rewinds_the_incremental_cursor(self):
        self.receipts = [receipt("2-1009")]
        await jobs.enqueue(self.org, self.connection_id, kind="incremental", trigger="manual")
        await jobs.run_one()
        before = (await self.connection())["cursor"]
        self.assertTrue(before.get("updated_at_min"))

        self.receipts = [receipt("2-1011")]
        await self.run_reconcile()
        self.assertEqual((await self.connection())["cursor"], before,
                         "the window checkpoint belongs to the incremental pull alone")

    async def test_a_second_pass_recovers_nothing_and_duplicates_nothing(self):
        self.receipts = [receipt("2-1009")]
        first = await self.run_reconcile()
        self.assertEqual((first["missing"], first["recovered"]), (1, 1))
        stock_after_first = await self.stock()

        second = await self.run_reconcile()
        self.assertEqual((second["expected"], second["present"], second["missing"], second["recovered"]),
                         (1, 1, 0, 0))
        self.assertEqual(second["state"], "healthy")
        self.assertEqual(len(await self.sales()), 1, "no duplicate sale")
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from sale_items where org_id=$1", self.org), 1)
        self.assertEqual(await self.stock(), stock_after_first, "no duplicate stock movement")

    async def test_a_stale_receipt_is_refreshed_in_place(self):
        self.receipts = [receipt("2-1009")]
        await self.run_reconcile()
        self.assertEqual((await self.sales())[0]["total"], Decimal("17.520"))

        self.receipts = [amended("2-1009", updated_at="2020-06-23T11:00:00.000Z")]
        report = await self.run_reconcile()
        self.assertEqual((report["missing"], report["stale"], report["recovered"]), (0, 1, 1))
        rows = await self.sales()
        self.assertEqual(len(rows), 1, "the amended receipt replaces its sale")
        self.assertEqual(rows[0]["total"], Decimal("18.520"))

    async def test_a_receipt_awaiting_review_is_counted_not_reimported(self):
        self.receipts = [unmatched("2-1010")]
        first = await self.run_reconcile()
        # The first pass tries once: the line cannot be resolved, so it is parked.
        self.assertEqual((first["missing"], first["recovered"]), (1, 0))
        open_conflicts = await self.pool.fetchval(
            "select count(*) from pos_conflicts where org_id=$1 and status='open'", self.org)
        self.assertEqual(open_conflicts, 1)
        errors_after_first = await self.pool.fetchval(
            "select count(*) from pos_sync_errors where org_id=$1", self.org)

        second = await self.run_reconcile()
        self.assertEqual((second["conflicted"], second["missing"], second["recovered"]), (1, 0, 0))
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_sync_errors where org_id=$1", self.org), errors_after_first,
            "a receipt under review is not retried on every pass")
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_conflicts where org_id=$1", self.org), 1)

    async def test_recovery_is_bounded_per_pass(self):
        self.receipts = [receipt(f"2-2{i:03d}") for i in range(reconcile.MAX_RECOVERED + 5)]
        report = await self.run_reconcile()
        self.assertEqual(report["recovered"], reconcile.MAX_RECOVERED)
        self.assertEqual(report["state"], "gap", "the remainder is reported, not silently dropped")
        self.assertEqual(len(await self.sales()), reconcile.MAX_RECOVERED)

        rest = await self.run_reconcile()
        self.assertEqual(rest["recovered"], 5)
        self.assertEqual(len(await self.sales()), reconcile.MAX_RECOVERED + 5)

    async def test_recovery_stops_when_another_worker_owns_the_window(self):
        """A reconcile job's lease fences recovery exactly as a sync window's does."""
        self.receipts = [receipt("2-1009")]
        await jobs.enqueue_maintenance(self.org, self.connection_id, "reconcile")
        job = await jobs.claim(kinds=("reconcile",))
        self.assertIsNotNone(job)
        await self.pool.execute(
            "update pos_jobs set lease_token=$2 where org_id=$1", self.org, uuid.uuid4())

        with self.assertRaises(jobs.LostLease):
            await pipeline.apply_events(str(self.org), job["connection"],
                                        [_one_event(receipt("2-1009"))])
        self.assertEqual(await self.sales(), [], "a stolen lease writes nothing")

    async def test_a_failing_event_rolls_back_only_its_own_receipt(self):
        self.receipts = [receipt("2-1009"), unmatched("2-1010"), receipt("2-1011")]
        report = await self.run_reconcile()
        self.assertEqual(report["recovered"], 2)
        self.assertEqual([s["invoice_number"] for s in await self.sales()], ["2-1009", "2-1011"])
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_conflicts where org_id=$1 and status='open'", self.org), 1)


def _one_event(raw: dict):
    """Map one raw receipt the way the adapter does, without any HTTP."""
    return loyverse.map_receipt(copy.deepcopy(raw), STORES)


class MaintenanceQueueTests(ReconcileCase):
    async def test_duplicate_maintenance_is_suppressed_per_kind(self):
        first = await jobs.enqueue_maintenance(self.org, self.connection_id, "reconcile")
        self.assertIsNotNone(first)
        self.assertIsNone(await jobs.enqueue_maintenance(self.org, self.connection_id, "reconcile"))
        other = await jobs.enqueue_maintenance(self.org, self.connection_id, "webhook_health")
        self.assertIsNotNone(other, "a different kind is its own work")
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_jobs where org_id=$1 and kind in ('reconcile','webhook_health')",
            self.org), 2)
        with self.assertRaises(ValueError):
            await jobs.enqueue_maintenance(self.org, self.connection_id, "incremental")

    async def test_maintenance_and_sync_never_claim_each_other(self):
        await jobs.enqueue(self.org, self.connection_id, kind="incremental", trigger="manual")
        await jobs.enqueue_maintenance(self.org, self.connection_id, "reconcile")
        sync = await jobs.claim()
        self.assertEqual(sync["kind"], "incremental")
        maintenance = await jobs.claim(kinds=jobs.MAINTENANCE_KINDS)
        self.assertEqual(maintenance["kind"], "reconcile")
        self.assertIsNone(await jobs.claim(kinds=jobs.MAINTENANCE_KINDS), "nothing else is due")

    async def test_the_scheduler_queues_what_is_due_and_nothing_else(self):
        self.assertEqual(await jobs.schedule_maintenance_due("reconcile"), 1)
        await self.pool.execute("delete from pos_jobs where org_id=$1", self.org)
        await self.pool.execute(
            """insert into pos_reconcile_runs(org_id,connection_id,kind,status) values($1,$2,'reconcile','healthy')""",
            self.org, self.connection_id)
        self.assertEqual(await jobs.schedule_maintenance_due("reconcile"), 0, "checked within the day")
        self.assertEqual(await jobs.schedule_maintenance_due("reconcile", every="0 hours"), 1)

    async def test_revoked_access_is_never_scheduled_for_maintenance(self):
        await self.pool.execute(
            "update pos_connections set status='error', last_error='reconnect_required' where id=$1",
            self.connection_id)
        self.assertEqual(await jobs.schedule_maintenance_due("reconcile"), 0)
        self.assertIsNone(await jobs.enqueue_maintenance(self.org, self.connection_id, "reconcile"))

    async def test_a_connection_parked_by_our_own_fault_is_scheduled(self):
        await self.pool.execute(
            "update pos_connections set status='error', last_error='worker failed' where id=$1",
            self.connection_id)
        self.assertEqual(await jobs.schedule_maintenance_due("reconcile"), 1)

    async def test_tenant_isolation_of_maintenance_work(self):
        other_org = await self.pool.fetchval(
            "insert into organizations(name) values('Other shop') returning id")
        self.addAsyncCleanup(self.pool.execute, "delete from organizations where id=$1", other_org)
        other_conn = await self.pool.fetchval(
            """insert into pos_connections(org_id,provider_code,account_ref,display_name,status)
               values($1,'loyverse',$2,'Other merchant','connected') returning id""",
            other_org, str(uuid.uuid4()))
        self.assertIsNone(await jobs.enqueue_maintenance(self.org, other_conn, "reconcile"),
                          "a connection of another organization is invisible")
        self.assertIsNotNone(await jobs.enqueue_maintenance(other_org, other_conn, "reconcile"))
        await db.execute(
            """insert into pos_reconcile_runs(org_id,connection_id,kind,status)
               values($1,$2,'reconcile','healthy')""", other_org, other_conn)
        self.assertIsNone(await reconcile.last_run(self.org, other_conn),
                          "one organization cannot read another's reconciliation history")
        self.assertIsNotNone(await reconcile.last_run(other_org, other_conn))
        with self.assertRaises(Exception):
            await db.execute(
                """insert into pos_reconcile_runs(org_id,connection_id,kind,status)
                   values($1,$2,'reconcile','healthy')""", self.org, other_conn)


class ParkedRecoveryTests(ReconcileCase):
    async def park(self, error="worker_error", *, age="7 hours"):
        await self.pool.execute(
            f"""insert into pos_jobs(org_id,connection_id,kind,payload,state,attempts,last_error,
                    created_at,updated_at)
               values($1,$2,'incremental','{{"trigger":"scheduled"}}'::jsonb,'failed',8,$3,
                    now()-interval '{age}', now()-interval '{age}')""",
            self.org, self.connection_id, error)

    async def test_a_parked_connection_is_readmitted_once_after_the_cool_off(self):
        await self.park()
        self.assertTrue(await jobs.readmit_parked(self.org, self.connection_id))
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_jobs where org_id=$1 and state='queued'", self.org), 1)
        self.assertFalse(await jobs.readmit_parked(self.org, self.connection_id),
                         "the queued retry is the one chance; no cycle")

    async def test_a_fresh_failure_waits_for_the_cool_off(self):
        await self.park(age="10 minutes")
        self.assertFalse(await jobs.readmit_parked(self.org, self.connection_id))

    async def test_an_expired_lease_is_readmitted_too(self):
        await self.park("lease_expired")
        self.assertTrue(await jobs.readmit_parked(self.org, self.connection_id))

    async def test_revoked_credentials_are_never_readmitted(self):
        await self.park("reconnect_required")
        await self.pool.execute(
            "update pos_connections set status='error', last_error='reconnect_required' where id=$1",
            self.connection_id)
        self.assertFalse(await jobs.readmit_parked(self.org, self.connection_id))

    async def test_a_source_outage_is_left_to_the_ordinary_scheduler(self):
        await self.park("temporarily_unavailable")
        self.assertFalse(await jobs.readmit_parked(self.org, self.connection_id))

    async def test_reconciliation_records_the_readmission(self):
        await self.park()
        self.receipts = []
        report = await self.run_reconcile()
        self.assertTrue(report["readmitted"])
        self.assertTrue((await self.last_run())["readmitted"])


class RevokedAccessTests(ReconcileCase):
    async def test_a_revoked_token_parks_the_job_and_asks_for_reconnection(self):
        loyverse_oauth.access_token.side_effect = SourceAuthError("revoked")
        await jobs.enqueue_maintenance(self.org, self.connection_id, "reconcile")
        outcome = await jobs.run_maintenance_one()
        self.assertEqual(outcome["status"], "failed")
        row = await self.pool.fetchrow(
            "select state, last_error from pos_jobs where org_id=$1 and kind='reconcile'", self.org)
        self.assertEqual((row["state"], row["last_error"]), ("failed", "reconnect_required"))
        self.assertEqual(await self.pool.fetchval(
            "select last_error from pos_connections where id=$1", self.connection_id), "reconnect_required")

    async def test_an_exhausted_rate_budget_defers_the_pass_without_failing_it(self):
        account = (await self.connection())["account_ref"]
        await self.pool.execute(
            """insert into pos_loyverse_budget(account_ref, org_id, requests)
               select $1, $2, array_agg(clock_timestamp()) from generate_series(1,300)""",
            account, self.org)
        await jobs.enqueue_maintenance(self.org, self.connection_id, "reconcile")
        outcome = await jobs.run_maintenance_one()
        self.assertEqual(outcome["status"], "retry")
        row = await self.pool.fetchrow(
            "select state, attempts, last_error from pos_jobs where org_id=$1 and kind='reconcile'", self.org)
        self.assertEqual((row["state"], row["attempts"], row["last_error"]),
                         ("queued", 1, "temporarily_unavailable"))
        self.assertEqual(await self.sales(), [])


class WebhookHealthTests(ReconcileCase):
    """Loyverse documents no update operation, so a disabled hook is replaced."""

    OURS = "https://api.example.test/integrations/loyverse/webhook"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.webhook_calls = []
        self.hooks = []
        self.enterContext(mock.patch.object(
            loyverse_oauth, "config",
            lambda: {"client_id": "cid", "client_secret": "s" * 20,
                     "redirect_uri": "https://api.example.test/cb", "webhook_url": self.OURS}))
        await self.pool.execute(
            """insert into pos_oauth_credentials(provider_code, account_ref, org_id, webhook_ids)
               values('loyverse', $1, $2, $3::jsonb)""",
            (await self.connection())["account_ref"], self.org, '["ours-1"]')
        self.addAsyncCleanup(self.pool.execute,
                             "delete from pos_oauth_credentials where org_id=$1", self.org)

    def webhooks(self, request: httpx.Request) -> httpx.Response:
        self.webhook_calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json={"webhooks": self.hooks})
        if request.method == "DELETE":
            self.hooks = [h for h in self.hooks if not request.url.path.endswith(str(h["id"]))]
            return httpx.Response(204)
        return httpx.Response(201, json={"id": "ours-2", "url": self.OURS,
                                         "type": "receipts.update", "status": "ENABLED"})

    async def assert_webhook(self):
        return await loyverse_oauth.assert_webhook(
            await self.connection(), str(self.org), httpx.MockTransport(self.webhooks))

    async def test_an_enabled_hook_of_ours_is_reported_healthy_and_untouched(self):
        self.hooks = [{"id": "ours-1", "url": self.OURS, "type": "receipts.update", "status": "ENABLED"}]
        self.assertEqual((await self.assert_webhook())["state"], "healthy")
        self.assertEqual([m for m, _ in self.webhook_calls], ["GET"], "nothing is written")

    async def test_a_disabled_hook_of_ours_is_replaced_and_foreign_hooks_are_left_alone(self):
        foreign = {"id": "merchant-9", "url": "https://merchant.example.test/hook",
                   "type": "receipts.update", "status": "ENABLED"}
        self.hooks = [foreign,
                      {"id": "ours-1", "url": self.OURS, "type": "receipts.update", "status": "DISABLED"}]
        self.assertEqual((await self.assert_webhook())["state"], "replaced")
        deleted = [p for m, p in self.webhook_calls if m == "DELETE"]
        self.assertEqual(len(deleted), 1, "only the hook IDRAK created is removed")
        self.assertTrue(deleted[0].endswith("/webhooks/ours-1"), deleted[0])
        self.assertIn(foreign, self.hooks, "the merchant's own webhook survives")
        self.assertEqual(await self.pool.fetchval(
            "select webhook_ids from pos_oauth_credentials where account_ref=$1",
            (await self.connection())["account_ref"]), ["ours-2"])

    async def test_a_disabled_hook_we_did_not_create_is_reported_not_deleted(self):
        self.hooks = [{"id": "someone-else", "url": self.OURS,
                       "type": "receipts.update", "status": "DISABLED"}]
        outcome = await self.assert_webhook()
        self.assertEqual(outcome["state"], "failed")
        self.assertNotIn("DELETE", [m for m, _ in self.webhook_calls])
        self.assertIn("not one IDRAK created", outcome["detail"])

    async def test_a_missing_hook_is_recreated(self):
        self.hooks = []
        self.assertEqual((await self.assert_webhook())["state"], "recreated")
        self.assertIn("POST", [m for m, _ in self.webhook_calls])

    async def test_a_rejected_token_raises_rather_than_recreating(self):
        self.enterContext(mock.patch.object(
            self, "webhooks", lambda request: httpx.Response(401, json={})))
        with self.assertRaises(SourceAuthError):
            await self.assert_webhook()

    async def test_the_pass_is_recorded_for_the_scheduler(self):
        self.hooks = [{"id": "ours-1", "url": self.OURS, "type": "receipts.update", "status": "ENABLED"}]
        with mock.patch.object(loyverse_oauth, "assert_webhook",
                               mock.AsyncMock(return_value={"state": "healthy", "detail": None})):
            outcome = await reconcile.check_webhook(await self.connection())
        self.assertEqual(outcome["status"], "success")
        row = await self.pool.fetchrow(
            "select kind, status from pos_reconcile_runs where org_id=$1", self.org)
        self.assertEqual((row["kind"], row["status"]), ("webhook_health", "healthy"))


class SettledErrorsAreRetired(ReconcileCase):
    """An error nobody can act on held the whole connection at "update delayed".

    On production, receipts 1-0007 and 1-0008 were imported by webhook, once
    each, into the right branch. A later pass re-read them while the connection
    had no branch_map and refused both with unmapped_store. Once the mapping was
    settled the two errors could not clear by any ordinary route: the import path
    clears an error only when the same event imports or updates, a receipt that
    is already correct is skipped before it reaches that, and both had fallen
    behind the incremental cursor so nothing would read them again. The merchant
    was left with two errors, a connection reporting a problem, and no way to
    find or clear it.

    Reconciliation does read them, because it re-reads a trailing window on the
    source's own axis. So it is reconciliation that retires them.
    """

    async def _imported_receipt(self) -> str:
        receipt = synthetic(number="1-0007", total="2.500")
        self.receipts = [receipt]
        await pipeline.run_sync(self.org, None, await self.connection(),
                                trigger="webhook", initial=False)
        return receipt["receipt_number"]

    async def _open_error(self, external_id, error="unmapped_store"):
        await self.pool.execute(
            """insert into pos_sync_errors(org_id, connection_id, event_type, external_id, payload, error)
               values($1,$2,'sale',$3,'{}'::jsonb,$4)""",
            self.org, self.connection_id, external_id, error)

    async def _open_errors(self) -> int:
        return await self.pool.fetchval(
            "select count(*) from pos_sync_errors where connection_id=$1 and status='open'",
            self.connection_id)

    async def test_a_receipt_that_is_stored_and_current_has_its_error_retired(self):
        number = await self._imported_receipt()
        await self._open_error(number)
        self.assertEqual(await self._open_errors(), 1)
        report = await self.run_reconcile()
        self.assertEqual(report["cleared"], 1)
        self.assertEqual(await self._open_errors(), 0)
        row = await self.pool.fetchrow(
            "select status, resolved_at from pos_sync_errors where external_id=$1", number)
        self.assertEqual(row["status"], "resolved")
        self.assertIsNotNone(row["resolved_at"])

    async def test_the_sale_itself_is_not_touched(self):
        """Retiring an error is a statement about the error, not about the books."""
        number = await self._imported_receipt()
        await self._open_error(number)
        before = await self.sales()
        await self.run_reconcile()
        self.assertEqual(await self.sales(), before)
        self.assertEqual(len(before), 1, "and certainly not imported a second time")

    async def test_an_error_for_a_receipt_the_window_does_not_cover_is_left_open(self):
        """Reconciliation only speaks about what it actually read."""
        await self._imported_receipt()
        await self._open_error("1-9999")
        report = await self.run_reconcile()
        self.assertEqual(report["cleared"], 0)
        self.assertEqual(await self._open_errors(), 1)

    async def test_a_receipt_still_awaiting_a_decision_keeps_its_error(self):
        """An open conflict is a question for a person; it is not settled."""
        number = await self._imported_receipt()
        await self._open_error(number)
        await self.pool.execute(
            """insert into pos_conflicts(org_id, connection_id, kind, reason, reference_id,
                                         status, event_type, external_id)
               values($1,$2,'sale','possible_duplicate',$3,'open','sale',$3)""",
            self.org, self.connection_id, number)
        report = await self.run_reconcile()
        self.assertEqual(report["cleared"], 0)
        self.assertEqual(await self._open_errors(), 1)

    async def test_a_missing_receipt_is_still_recovered_not_merely_declared_settled(self):
        """The new path must not swallow a genuine gap."""
        self.receipts = [synthetic(number="1-0042", total="5.000")]
        report = await self.run_reconcile()
        self.assertEqual(report["missing"], 1)
        self.assertEqual(report["recovered"], 1)
        self.assertEqual(report["cleared"], 0)


class TheWindowItReportsIsTheWindowItRead(ReconcileCase):
    """A leased pass must still read the whole trailing window.

    fetch_changes walks the source one window at a time, and a worker's lease
    stops it after the first. Reconciliation's window is twice that, so a leased
    pass read the older day only: production's run reported window_start two days
    back, expected 0, status healthy — for a connection with four receipts in the
    day it did not read. "Healthy" has to mean looked at.
    """

    async def test_a_receipt_in_the_second_day_of_the_window_is_seen(self):
        recent = synthetic(receipt_number='1-0099',
                           receipt_date='2020-06-24T09:00:00.000Z',
                           updated_at='2020-06-24T09:00:05.000Z')
        self.receipts = [recent]
        # Already imported, so the pass has nothing to recover and the lease is
        # never fenced: what is under test is whether the receipt was read.
        await pipeline.run_sync(str(self.org), None, await self.connection(), trigger='webhook')

        leased = {**await self.connection(), '_queue_lease': {'id': uuid.uuid4(), 'token': uuid.uuid4()}}
        report = (await reconcile.run(leased))['report']
        self.assertEqual(report['expected'], 1, 'the second day of the window was read')
        self.assertEqual(report['present'], 1)
        self.assertEqual(report['missing'], 0)
