"""Payments, branch mapping and the snapshot/receipt interaction on real PostgreSQL.

Built on the Batch 3 harness: the real LoyverseAdapter over a mocked transport,
through the ordinary queue and pipeline, so every assertion here is about what
actually lands in the database. Fixtures follow the documented response shapes.
Nothing here proves real Loyverse behaviour.
"""

import datetime as dt
import unittest.mock as mock
import uuid
from decimal import Decimal

import httpx

from app.services.pos import identity, jobs, loyverse, loyverse_oauth, model, pipeline
from app.services.pos.test_catalog import STORE, OTHER_STORE
from app.services.pos.test_catalog_pg import CatalogCase, VARIANT, item
from app.services.pos.test_loyverse import DOC_RECEIPT
from app.services.pos.test_payments import pay

SECOND_STORE = "7c0a81ea-6f40-11ea-bde9-1269e7c5a22d"


class ReceiptCase(CatalogCase):
    """A connection with its catalogue already imported, ready to take receipts."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.receipts = []
        await self.run_stream("catalog")

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/receipts"):
            self.calls.append((request.method, request.url.path, dict(request.url.params)))
            return httpx.Response(200, json={"receipts": self.receipts, "cursor": None})
        if request.url.path.endswith("/stores"):
            self.calls.append((request.method, request.url.path, dict(request.url.params)))
            return self.page(request, "stores", self.stores_payload())
        return super().handle(request)

    def stores_payload(self) -> list:
        return [{"id": STORE, "name": "Main store", "created_at": "2020-01-01T00:00:00.000Z",
                 "updated_at": "2020-01-01T00:00:00.000Z", "deleted_at": None}]

    def receipt(self, **over) -> dict:
        r = {**DOC_RECEIPT, "store_id": STORE,
             "line_items": [{**DOC_RECEIPT["line_items"][0], "variant_id": VARIANT, "sku": "10010"}]}
        r.update(over)
        return r

    async def apply(self, *receipts) -> dict:
        cfg = (await self.connection())["config"]
        adp = loyverse.LoyverseAdapter("synthetic-access-token", cfg)
        events = []
        for r in receipts:
            ev = loyverse.map_receipt(r, adp.stores, adp.allowed, adp.employees)
            if ev is not None:
                events.append(ev)
        return await pipeline.apply_events(str(self.org), await self.connection(), events)

    async def payments_of(self, invoice="2-1008") -> list[dict]:
        return [dict(r) for r in await self.pool.fetch(
            """select p.seq, p.source_type, p.source_type_id, p.source_name, p.method, p.amount, p.paid_at
               from pos_sale_payments p join sales s on s.id=p.sale_id
               where p.org_id=$1 and s.invoice_number=$2 order by p.seq""", self.org, invoice)]

    async def sale(self, invoice="2-1008") -> dict | None:
        row = await self.pool.fetchrow(
            """select id, payment_method, subtotal, discount, tax, total, status, branch_id
               from sales where org_id=$1 and invoice_number=$2""", self.org, invoice)
        return dict(row) if row else None


class PaymentFidelityTests(ReceiptCase):
    async def test_a_gateway_receipt_reports_that_method_and_keeps_its_parts(self):
        result = await self.apply(self.receipt(payments=[pay("WORLDPAY", 17.52,
                                                            payment_type_id="pt-wp", name="Worldpay")]))

        self.assertEqual(result["imported"], 1)
        self.assertEqual((await self.sale())["payment_method"], "card")
        rows = await self.payments_of()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["source_type"], rows[0]["source_type_id"], rows[0]["source_name"],
                          rows[0]["method"], rows[0]["amount"]),
                         ("WORLDPAY", "pt-wp", "Worldpay", "card", Decimal("17.520")))

    async def test_a_cheque_is_not_recorded_as_a_card(self):
        await self.apply(self.receipt(payments=[pay("CHECK", 17.52)]))
        self.assertEqual((await self.sale())["payment_method"], "check")

    async def test_a_split_payment_is_mixed_and_both_parts_are_kept(self):
        await self.apply(self.receipt(payments=[pay("CASH", 2), pay("WORLDPAY", 15.52),
                                                pay("CASHROUNDING", 0.01)]))

        sale = await self.sale()
        self.assertEqual(sale["payment_method"], "mixed", "no half speaks for the other")
        rows = await self.payments_of()
        self.assertEqual([(r["method"], r["amount"]) for r in rows],
                         [("cash", Decimal("2.000")), ("card", Decimal("15.520")), (None, Decimal("0.010"))])
        self.assertEqual(sum(r["amount"] for r in rows), Decimal("17.530"),
                         "the tenders add up to what was taken, rounding included")
        self.assertEqual(sale["total"], Decimal("17.520"), "the sale total is the receipt's, untouched")

    async def test_the_payment_rows_never_change_the_sale_figures(self):
        await self.apply(self.receipt(payments=[pay("CASH", 17.52)]))
        plain = await self.sale()
        await self.pool.execute("delete from sales where org_id=$1", self.org)
        await self.pool.execute("delete from pos_source_records where org_id=$1", self.org)
        await self.apply(self.receipt(payments=[pay("CASH", 5), pay("WORLDPAY", 6), pay("CHECK", 6.52)]))
        split = await self.sale()
        for key in ("subtotal", "discount", "tax", "total"):
            self.assertEqual(plain[key], split[key], key)
        self.assertEqual(len(await self.payments_of()), 3)

    async def test_a_receipt_with_no_payment_line_claims_nothing(self):
        await self.apply(self.receipt(payments=[]))
        self.assertEqual((await self.sale())["payment_method"], "unspecified")
        self.assertEqual(await self.payments_of(), [], "nothing invented to fill the gap")

    async def test_an_unknown_payment_type_is_other_and_still_recorded(self):
        await self.apply(self.receipt(payments=[pay("SOMETHING_NEW", 17.52)]))
        self.assertEqual((await self.sale())["payment_method"], "other")
        rows = await self.payments_of()
        self.assertEqual((rows[0]["source_type"], rows[0]["method"]), ("SOMETHING_NEW", "other"))

    async def test_a_replay_does_not_duplicate_payment_rows(self):
        await self.apply(self.receipt(payments=[pay("CASH", 2), pay("WORLDPAY", 15.52)]))
        again = await self.apply(self.receipt(payments=[pay("CASH", 2), pay("WORLDPAY", 15.52)]))

        self.assertEqual(again["skipped"], 1)
        self.assertEqual(len(await self.payments_of()), 2, "two tenders, not four")
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from sales where org_id=$1", self.org), 1)

    async def test_a_changed_tender_replaces_the_rows_rather_than_adding(self):
        await self.apply(self.receipt(payments=[pay("CASH", 17.52)]))
        updated = await self.apply(self.receipt(
            payments=[pay("WORLDPAY", 17.52)], updated_at="2020-06-24T08:35:47.047Z"))

        self.assertEqual(updated["updated"], 1)
        rows = await self.payments_of()
        self.assertEqual([(r["method"], r["amount"]) for r in rows], [("card", Decimal("17.520"))])
        self.assertEqual((await self.sale())["payment_method"], "card")

    async def test_a_refund_keeps_its_own_tender_and_does_not_duplicate_the_sale(self):
        await self.apply(self.receipt(payments=[pay("CASH", 17.52)]))
        refund = self.receipt(receipt_number="2-1009", receipt_type="REFUND",
                              refund_for="2-1008", payments=[pay("CASH", 17.52)])
        result = await self.apply(refund)

        self.assertEqual(result["imported"], 1)
        self.assertEqual((await self.sale("2-1009"))["status"], "returned")
        self.assertEqual(len(await self.payments_of("2-1009")), 1)
        self.assertEqual(len(await self.payments_of("2-1008")), 1, "the sale's own tender is untouched")

    async def test_rounding_keeps_the_sale_total_consistent_with_the_source(self):
        """The rounding line is part of what was tendered, never of the sale total."""
        await self.apply(self.receipt(payments=[pay("CASH", 17.5), pay("CASHROUNDING", 0.02)]))
        self.assertEqual((await self.sale())["total"], Decimal("17.520"))
        self.assertEqual((await self.sale())["payment_method"], "cash")

    async def test_payment_rows_belong_to_their_tenant_and_connection(self):
        await self.apply(self.receipt(payments=[pay("CASH", 17.52)]))
        row = await self.pool.fetchrow(
            "select org_id, connection_id from pos_sale_payments where org_id=$1", self.org)
        self.assertEqual((str(row["org_id"]), str(row["connection_id"])),
                         (str(self.org), str(self.connection_id)))
        self.assertTrue(await self.pool.fetchval(
            "select relrowsecurity from pg_class where relname='pos_sale_payments'"),
            "row level security is on")

    async def test_payment_rows_go_when_the_sale_goes(self):
        await self.apply(self.receipt(payments=[pay("CASH", 17.52)]))
        await self.pool.execute("delete from sales where org_id=$1", self.org)
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_sale_payments where org_id=$1", self.org), 0)


class BranchMappingTests(ReceiptCase):
    def stores_payload(self) -> list:
        if self.no_stores:
            return []
        return [{"id": STORE, "name": self.main_name, "created_at": "2020-01-01T00:00:00.000Z",
                 "updated_at": "2020-01-01T00:00:00.000Z", "deleted_at": None},
                *self.extra_stores]

    async def asyncSetUp(self):
        self.main_name = "Main store"
        self.extra_stores = []
        self.no_stores = False
        await super().asyncSetUp()

    async def branches(self) -> list[str]:
        return [r["name"] for r in await self.pool.fetch(
            "select name from branches where org_id=$1 order by name", self.org)]

    async def test_a_store_renamed_at_the_source_keeps_its_branch(self):
        before = (await self.connection())["config"]["branch_map"][STORE]
        self.main_name = "Downtown store"

        await self.run_stream("catalog")

        cfg = (await self.connection())["config"]
        self.assertEqual(cfg["branch_map"][STORE], before, "the mapping is by store id, not by name")
        self.assertEqual(await self.branches(), ["Main store"], "IDRAK's own branch name is the owner's")
        self.assertEqual(cfg["store_names"][STORE], "Downtown store", "the source's name is recorded")

    async def test_a_store_added_later_gets_a_branch_of_its_own(self):
        self.extra_stores = [{"id": SECOND_STORE, "name": "Airport kiosk",
                              "created_at": "2020-12-01T00:00:00.000Z",
                              "updated_at": "2020-12-01T00:00:00.000Z", "deleted_at": None}]

        await self.run_stream("catalog")

        cfg = (await self.connection())["config"]
        self.assertIn(SECOND_STORE, cfg["branch_map"])
        self.assertIn(SECOND_STORE, cfg["allowed_store_ids"])
        self.assertEqual(await self.branches(), ["Airport kiosk", "Main store"])

        # And its receipts now resolve instead of piling up as conflicts.
        cfg = (await self.connection())["config"]
        adp = loyverse.LoyverseAdapter("synthetic-access-token", cfg)
        ev = loyverse.map_receipt(self.receipt(receipt_number="3-1", store_id=SECOND_STORE),
                                  adp.stores, adp.allowed)
        await pipeline.apply_events(str(self.org), await self.connection(), [ev])
        sale = await self.sale("3-1")
        self.assertEqual(str(sale["branch_id"]), cfg["branch_map"][SECOND_STORE])

    async def test_a_deleted_store_is_left_alone(self):
        self.extra_stores = [{"id": SECOND_STORE, "name": "Closed kiosk",
                              "created_at": "2020-01-01T00:00:00.000Z",
                              "updated_at": "2020-12-01T00:00:00.000Z",
                              "deleted_at": "2020-12-01T00:00:00.000Z"}]

        await self.run_stream("catalog")

        self.assertNotIn(SECOND_STORE, (await self.connection())["config"]["branch_map"])
        self.assertEqual(await self.branches(), ["Main store"])

    async def test_a_legacy_store_with_history_is_left_for_review(self):
        """A store whose sales were filed under a branch chosen before mapping
        existed is not silently re-pointed at a new branch."""
        await self.pool.execute(
            """update pos_connections set config = config || jsonb_build_object(
                   'branch_map', '{}'::jsonb,
                   'allowed_store_ids', jsonb_build_array($2::text))
               where id=$1""", self.connection_id, STORE)

        await self.run_stream("catalog")

        cfg = (await self.connection())["config"]
        self.assertEqual(cfg["branch_map"], {}, "no mapping is invented for it")
        self.assertEqual(await self.branches(), ["Main store"], "and no second branch is created")

    async def test_an_unmapped_store_is_a_conflict_never_a_default_branch(self):
        other = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Somewhere else') returning id", self.org)
        self.assertIsNotNone(other)
        await self.pool.execute(
            """update pos_connections set config = config || jsonb_build_object(
                   'allowed_store_ids', jsonb_build_array($2::text, $3::text))
               where id=$1""", self.connection_id, STORE, OTHER_STORE)

        cfg = (await self.connection())["config"]
        adp = loyverse.LoyverseAdapter("synthetic-access-token", cfg)
        ev = loyverse.map_receipt(self.receipt(receipt_number="9-1", store_id=OTHER_STORE),
                                  adp.stores, adp.allowed)
        result = await pipeline.apply_events(str(self.org), await self.connection(), [ev])

        self.assertEqual((result["imported"], result["failed"]), (0, 1))
        conflict = await self.pool.fetchrow(
            "select kind, reason from pos_conflicts where org_id=$1 and status='open'", self.org)
        self.assertEqual(conflict["kind"], "branch")
        self.assertIn("unmapped_store", conflict["reason"])
        self.assertIsNone(await self.sale("9-1"), "nothing was filed under an unrelated branch")

    async def test_a_mapping_that_points_nowhere_is_a_conflict(self):
        await self.pool.execute(
            """update pos_connections set config = config || jsonb_build_object(
                   'branch_map', jsonb_build_object($2::text, $3::text)) where id=$1""",
            self.connection_id, STORE, str(uuid.uuid4()))

        result = await self.apply(self.receipt())

        self.assertEqual(result["failed"], 1)
        self.assertEqual(await self.pool.fetchval(
            "select kind from pos_conflicts where org_id=$1 and status='open'", self.org), "branch")

    async def test_another_tenants_branch_is_never_used(self):
        other_org = await self.pool.fetchval(
            "insert into organizations(name) values('Other shop') returning id")
        self.addAsyncCleanup(self.pool.execute, "delete from organizations where id=$1", other_org)
        theirs = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Main store') returning id", other_org)
        await self.pool.execute(
            """update pos_connections set config = config || jsonb_build_object(
                   'branch_map', jsonb_build_object($2::text, $3::text)) where id=$1""",
            self.connection_id, STORE, str(theirs))

        result = await self.apply(self.receipt())

        self.assertEqual(result["failed"], 1, "a branch in another organization is not a branch here")
        self.assertIsNone(await self.sale())

    async def test_the_store_refresh_is_skipped_when_the_source_says_nothing(self):
        self.main_name = "Main store"
        before = (await self.connection())["config"]
        self.no_stores = True
        await self.run_stream("catalog")
        self.assertEqual((await self.connection())["config"]["branch_map"], before["branch_map"])
        self.assertEqual(await self.branches(), ["Main store"])


class SnapshotAndReceiptTests(ReceiptCase):
    """Batch 3 regression: an absolute balance and a receipt must not both move stock."""

    def level(self, stock, when) -> dict:
        return {"variant_id": VARIANT, "store_id": STORE, "in_stock": stock, "updated_at": when}

    async def snapshot(self, stock, when) -> None:
        self.levels = [self.level(stock, when)]
        await self.pool.execute("update pos_connections set cursor = cursor - 'inventory_updated_at_min'"
                                " - 'inventory_checked_at' where id=$1", self.connection_id)
        await self.run_stream("inventory")

    async def test_a_delayed_receipt_already_inside_the_snapshot_does_not_reduce_stock_again(self):
        await self.snapshot(10, "2020-12-01T09:00:00.000Z")

        # The sale happened an hour before the balance was stated: those two units
        # are already out of the 10.
        result = await self.apply(self.receipt(receipt_date="2020-12-01T08:00:00.000Z",
                                               created_at="2020-12-01T08:00:00.000Z",
                                               updated_at="2020-12-01T08:00:00.000Z"))

        self.assertEqual(result["imported"], 1, "the sale is still imported in full")
        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("10.000")}],
                         "stock is the balance the source stated, not the balance minus the sale")
        self.assertEqual((await self.sale())["total"], Decimal("17.520"), "the money is unaffected")

    async def test_a_sale_after_the_snapshot_still_reduces_stock(self):
        await self.snapshot(10, "2020-12-01T09:00:00.000Z")

        await self.apply(self.receipt(receipt_date="2020-12-01T10:00:00.000Z",
                                      created_at="2020-12-01T10:00:00.000Z",
                                      updated_at="2020-12-01T10:00:00.000Z"))

        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("8.000")}],
                         "a sale the balance cannot know about moves the level")

    async def test_a_repeated_delivery_of_the_same_receipt_reduces_stock_once(self):
        await self.snapshot(10, "2020-12-01T09:00:00.000Z")
        receipt = self.receipt(receipt_date="2020-12-01T10:00:00.000Z",
                               created_at="2020-12-01T10:00:00.000Z",
                               updated_at="2020-12-01T10:00:00.000Z")
        await self.apply(receipt)

        again = await self.apply(receipt)

        self.assertEqual(again["skipped"], 1)
        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("8.000")}])

    async def test_a_later_snapshot_takes_the_level_back_from_the_sale(self):
        await self.snapshot(10, "2020-12-01T09:00:00.000Z")
        await self.apply(self.receipt(receipt_date="2020-12-01T10:00:00.000Z",
                                      created_at="2020-12-01T10:00:00.000Z",
                                      updated_at="2020-12-01T10:00:00.000Z"))
        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("8.000")}])

        await self.snapshot(7, "2020-12-01T11:00:00.000Z")

        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("7.000")}],
                         "the newest balance is the truth, whatever moved before it")

    async def test_an_older_snapshot_cannot_make_the_level_look_fresher(self):
        await self.snapshot(10, "2020-12-01T09:00:00.000Z")
        await self.snapshot(99, "2020-12-01T07:00:00.000Z")  # stale: skipped by version

        snapshot_at = await self.pool.fetchval(
            "select snapshot_at from inventory_levels where org_id=$1", self.org)
        self.assertEqual(snapshot_at, dt.datetime(2020, 12, 1, 9, tzinfo=dt.timezone.utc))
        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("10.000")}])

    async def test_an_updated_receipt_does_not_give_back_stock_a_snapshot_replaced(self):
        await self.snapshot(10, "2020-12-01T09:00:00.000Z")
        sold = {"receipt_date": "2020-12-01T10:00:00.000Z", "created_at": "2020-12-01T10:00:00.000Z"}
        await self.apply(self.receipt(updated_at="2020-12-01T10:00:00.000Z", **sold))
        await self.snapshot(5, "2020-12-01T12:00:00.000Z")

        # The receipt is corrected after the newer balance arrived.
        await self.apply(self.receipt(updated_at="2020-12-01T13:00:00.000Z", **sold))

        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("5.000")}],
                         "the reversal does not undo a movement the balance already replaced")

    async def test_a_connection_without_inventory_permission_keeps_deducting(self):
        """No balance is ever stated for it, so nothing supersedes its sales."""
        await self.grant(" ".join(loyverse_oauth.CORE_SCOPES))
        await self.pool.execute(
            """insert into inventory_levels(org_id,branch_id,product_id,quantity)
               select $1, $2, id, 10 from products where org_id=$1""", self.org, self.branch)

        await self.apply(self.receipt(receipt_date="2020-12-01T08:00:00.000Z",
                                      created_at="2020-12-01T08:00:00.000Z",
                                      updated_at="2020-12-01T08:00:00.000Z"))

        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("8.000")}])
        self.assertIsNone(await self.pool.fetchval(
            "select snapshot_at from inventory_levels where org_id=$1", self.org))

    async def test_an_excel_owned_level_is_never_superseded(self):
        """A level no source has ever stated a balance for keeps the sale's effect."""
        product = await self.pool.fetchval("select id from products where org_id=$1", self.org)
        await self.pool.execute(
            """insert into inventory_levels(org_id,branch_id,product_id,quantity,snapshot_at)
               values($1,$2,$3,10,null)""", self.org, self.branch, product)

        await self.apply(self.receipt(receipt_date="2020-12-01T08:00:00.000Z",
                                      created_at="2020-12-01T08:00:00.000Z",
                                      updated_at="2020-12-01T08:00:00.000Z"))

        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("8.000")}])


class StreamFailureTests(ReceiptCase):
    async def test_a_store_refresh_runs_under_the_shared_rate_budget(self):
        account = (await self.connection())["account_ref"]
        await self.pool.execute(
            """insert into pos_loyverse_budget(account_ref, org_id, requests)
               select $1, $2, array_agg(clock_timestamp()) from generate_series(1,300)
               on conflict (account_ref) do update set requests=excluded.requests""",
            account, self.org)
        before = (await self.connection())["config"]["branch_map"]

        await jobs.enqueue_stream(self.org, self.connection_id, "catalog")
        outcome = await jobs.run_maintenance_one()

        self.assertEqual(outcome["status"], "retry")
        self.assertEqual((await self.connection())["config"]["branch_map"], before)

    async def test_a_temporary_store_failure_leaves_the_mapping_untouched(self):
        before = (await self.connection())["config"]["branch_map"]
        with mock.patch.object(loyverse.Client, "stores",
                               lambda self: (_ for _ in ()).throw(loyverse.SourceTemporaryError("down"))):
            with self.assertRaises(loyverse.SourceTemporaryError):
                await self.run_stream("catalog")
        self.assertEqual((await self.connection())["config"]["branch_map"], before)

    async def test_two_workers_cannot_both_refresh_the_stores(self):
        await jobs.enqueue_stream(self.org, self.connection_id, "catalog")
        job = await jobs.claim(kinds=("catalog",))
        await self.pool.execute("update pos_jobs set lease_token=$2 where org_id=$1", self.org, uuid.uuid4())
        with self.assertRaises(jobs.LostLease):
            await pipeline.run_stream(str(self.org), job["connection"], "catalog")

    async def test_a_sale_cannot_write_payments_for_an_excel_owned_sale(self):
        """The replacement is refused, so no tender is attached to Excel history."""
        await self.apply(self.receipt(payments=[pay("CASH", 17.52)]))
        await self.pool.execute("update sales set pos_connection_id=null where org_id=$1", self.org)
        await self.pool.execute("delete from pos_sale_payments where org_id=$1", self.org)

        result = await self.apply(self.receipt(payments=[pay("WORLDPAY", 17.52)],
                                               updated_at="2020-06-24T08:35:47.047Z"))

        self.assertEqual(result["failed"], 1)
        self.assertEqual(await self.payments_of(), [], "no tender was written over Excel's sale")
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from sales where org_id=$1", self.org), 1)

    async def test_historical_cost_survives_a_payment_change(self):
        await self.apply(self.receipt(payments=[pay("CASH", 17.52)]))
        cost = await self.pool.fetchval("select unit_cost from sale_items where org_id=$1", self.org)

        await self.apply(self.receipt(payments=[pay("WORLDPAY", 17.52)],
                                      updated_at="2020-06-24T08:35:47.047Z"))

        self.assertEqual(await self.pool.fetchval(
            "select unit_cost from sale_items where org_id=$1", self.org), cost)


class BackwardCompatibilityTests(ReceiptCase):
    async def test_a_receipt_imported_before_this_change_is_not_re_imported_twice(self):
        await self.apply(self.receipt(payments=[pay("CASH", 17.52)]))
        sale_id = (await self.sale())["id"]
        # Rewrite the stored fingerprint to what it was before payments were hashed.
        cfg = (await self.connection())["config"]
        adp = loyverse.LoyverseAdapter("synthetic-access-token", cfg)
        ev = loyverse.map_receipt(self.receipt(payments=[pay("CASH", 17.52)]), adp.stores, adp.allowed)
        legacy = model.Event(type=ev.type, external_id=ev.external_id, occurred_at=ev.occurred_at,
                             version=ev.version,
                             payload=model.Sale(**{**ev.payload.__dict__, "payments": []}))
        await self.pool.execute(
            "update pos_source_records set content_hash=$2 where org_id=$1",
            self.org, legacy.content_hash())
        await self.pool.execute("delete from pos_sale_payments where org_id=$1", self.org)

        result = await self.apply(self.receipt(payments=[pay("CASH", 17.52)]))

        self.assertEqual((result["imported"], result["updated"]), (0, 1),
                         "it is recognised as the same receipt and updated in place")
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from sales where org_id=$1", self.org), 1, "never a second sale")
        self.assertNotEqual(str((await self.sale())["id"]), str(sale_id), "replaced, not duplicated")
        self.assertEqual(len(await self.payments_of()), 1, "and the tenders are recorded now")

    async def test_a_sale_from_a_source_that_states_no_tenders_is_unaffected(self):
        sale = model.Sale(external_id="file-1", invoice_number="file-1",
                          occurred_at=dt.datetime(2020, 6, 23, tzinfo=dt.timezone.utc),
                          branch="Main store", store_id=STORE, payment_method="cash",
                          lines=[model.SaleLine(product=model.ProductRef(name="T-shirt", sku="10010"),
                                                quantity=Decimal("1"), unit_price=Decimal("10"))])
        ev = model.Event(type=model.EVENT_SALE, external_id="file-1",
                         occurred_at=sale.occurred_at, payload=sale, version="1")

        result = await pipeline.apply_events(str(self.org), await self.connection(), [ev])

        self.assertEqual(result["imported"], 1)
        self.assertEqual((await self.sale("file-1"))["payment_method"], "cash")
        self.assertEqual(await self.payments_of("file-1"), [])

    async def test_the_existing_payment_vocabulary_is_still_valid(self):
        for method in ("cash", "card", "cliq", "wallet", "online"):
            self.assertIn(method, model.VALID_PAYMENTS, method)
        with self.assertRaises(model.InvalidEvent):
            model.Sale(external_id="x", invoice_number="x",
                       occurred_at=dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc),
                       payment_method="bitcoin",
                       lines=[model.SaleLine(product=model.ProductRef(name="X"),
                                             quantity=Decimal("1"), unit_price=Decimal("1"))]).validate()


if __name__ == "__main__":
    unittest.main()
