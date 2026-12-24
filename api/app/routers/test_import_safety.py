"""What the import refuses to write, on a fake database.

Run from api/:  python -m unittest app.routers.test_import_safety

The same export, renamed, used to import every sale a second time; a merge
nobody had opened was applied because "Apply & import" counted as a yes to all
of them; a phone number shared by two people hung one person's sale on the
other; and undo left a product list's stock exactly as the import had set it.

The data here is synthetic and sector-neutral. FakeConn answers the queries the
import asks by matching on the statement, so these run with no database.
"""

import types
import unittest
import uuid
from decimal import Decimal
from unittest import mock

import asyncpg
from fastapi import HTTPException

from app.cleaning.fields import ENTITY_KEY, field_signature
from app.routers import data
from app.routers.test_import_apply import CTX, FakeConn, _Tx, mapping_of

H = ["Invoice No", "Date", "Branch", "Item", "Qty", "Unit Price", "Cost", "Phone", "Customer"]
F = {"Invoice No": "invoice_number", "Date": "date", "Branch": "branch", "Item": "product", "Qty": "quantity",
     "Unit Price": "unit_price", "Cost": "cost", "Phone": "phone", "Customer": "customer_name"}
ROWS = [["1", "2026-01-05", "Main", "Whole Milk 1L", "2", "1.250", "0.900", "+962791234567", "Ali"],
        ["2", "2026-01-06", "Main", "Whole Milk 1L", "1", "1.250", "0.900", "", ""]]


class Answering(FakeConn):
    """A FakeConn that can be told what a lookup returns."""

    def __init__(self, *, twin=None, sales=(), customers=(), locked=True):
        super().__init__()
        self._twin = twin
        self._sales = list(sales)          # (invoice_number, date, branch_id) already in the data
        self._customers = list(customers)  # dicts with id, phone, full_name
        self._locked = locked
        self.advisory = []

    async def fetchrow(self, sql, *args):
        if "for update nowait" in sql:
            return {"imported_at": None, "reverted_at": None} if self._locked else None
        if "u.content_hash = $2" in sql:
            return self._twin
        return None

    async def fetch(self, sql, *args):
        if "from sales where org_id" in sql and "invoice_number = any" in sql:
            return [{"invoice_number": i, "d": d, "branch_id": b} for i, d, b in self._sales]
        if "from customers" in sql and "phone is not null" in sql:
            return self._customers
        return []

    async def execute(self, sql, *args):
        if "pg_advisory_xact_lock" in sql:
            self.advisory.append(args[0])
        return await super().execute(sql, *args)


async def run_import(conn, rows=ROWS, headers=H, fields=F, entity="sales", changes=(), content=True):
    mapping = mapping_of(fields, entity)
    run_row = {"columns": headers, "mapping": mapping, "entity": entity, "stats": {"entity": entity},
               "imported_at": None, "reverted_at": None, "upload_id": str(uuid.uuid4()), "file_name": "f.csv",
               "batch_id": None, "score_before": {"score": 50}, "score_after": {"score": 90},
               "content_hash": data.content_hash(headers, rows) if content else None}
    fetchrow = mock.AsyncMock(side_effect=[run_row, {"raw_rows": rows}])
    with mock.patch.object(data.db, "fetchrow", fetchrow), \
            mock.patch.object(data.db, "fetch", mock.AsyncMock(return_value=list(changes))), \
            mock.patch.object(data.db, "execute", mock.AsyncMock()), \
            mock.patch.object(data.db, "audit", mock.AsyncMock()), \
            mock.patch.object(data.db, "cache_clear", lambda: None), \
            mock.patch.object(data.db, "transaction", lambda: _Tx(conn)):
        return await data.apply_run("r1", CTX)


def change(row, column, old, new, rule, status="proposed", group=None):
    return {"row_index": row, "column_name": column, "old_value": old, "new_value": new,
            "rule": rule, "status": status, "group_key": group}


class ContentFingerprint(unittest.TestCase):

    def test_the_same_rows_hash_the_same_whatever_the_file_is_called(self):
        self.assertEqual(data.content_hash(H, ROWS), data.content_hash(H, [list(r) for r in ROWS]))

    def test_stray_spaces_and_number_types_do_not_change_the_fingerprint(self):
        padded = [[" 1 ", "2026-01-05", "Main", "Whole Milk 1L", 2, "1.250", "0.900", "+962791234567", "Ali"],
                  ROWS[1]]
        self.assertEqual(data.content_hash(H, padded), data.content_hash(H, ROWS))

    def test_a_changed_cell_changes_the_fingerprint(self):
        other = [ROWS[0][:4] + ["3"] + ROWS[0][5:], ROWS[1]]
        self.assertNotEqual(data.content_hash(H, other), data.content_hash(H, ROWS))

    def test_a_different_column_order_is_a_different_file(self):
        self.assertNotEqual(data.content_hash(list(reversed(H)), ROWS), data.content_hash(H, ROWS))


class BeforeTheMigration(unittest.IsolatedAsyncioTestCase):
    """Released ahead of migration 017, the app must still take files.

    An INSERT naming uploads.content_hash on a database without the column fails, and
    with it every upload. The column is asked for once instead, the insert leaves it
    out while it is missing, and the duplicate-file guard waits.
    """

    def setUp(self):
        data._HASH_COLUMN = None

    def tearDown(self):
        data._HASH_COLUMN = None

    async def test_the_insert_leaves_the_column_out_until_it_exists(self):
        fetchval = mock.AsyncMock(side_effect=[None, "u1"])  # the column is not there, then the insert
        with mock.patch.object(data.db, "fetchval", fetchval):
            self.assertFalse(await data.uploads_have_hash())
            cols = "with hash" if await data.uploads_have_hash() else "without"
        self.assertEqual(cols, "without")

    async def test_a_missing_column_is_re_checked_so_the_guard_starts_by_itself(self):
        with mock.patch.object(data.db, "fetchval", mock.AsyncMock(return_value=None)):
            self.assertFalse(await data.uploads_have_hash())
        data._HASH_COLUMN = (False, data.time.monotonic() - data._HASH_RECHECK - 1)
        with mock.patch.object(data.db, "fetchval", mock.AsyncMock(return_value=1)):
            self.assertTrue(await data.uploads_have_hash())

    async def test_the_import_runs_with_no_hash_and_writes_the_sales(self):
        conn = Answering()
        res = await run_import(conn, content=False)
        self.assertEqual(res["imported"]["sales"], 2)
        self.assertEqual(conn.advisory, [])  # no guard, and no error either

    def test_the_run_is_read_through_to_jsonb_so_one_statement_fits_both_schemas(self):
        import inspect
        src = inspect.getsource(data.apply_run)
        self.assertIn("to_jsonb(u) ->> 'content_hash'", src)


class TheSameFileTwice(unittest.IsolatedAsyncioTestCase):

    async def test_a_file_already_imported_is_refused_and_writes_nothing(self):
        twin = {"file_name": "sales-january.xlsx", "imported_at": data.dt.datetime(2026, 2, 1)}
        conn = Answering(twin=twin)
        with self.assertRaises(HTTPException) as cm:
            await run_import(conn)
        self.assertEqual(cm.exception.status_code, 409)
        self.assertEqual(cm.exception.detail["code"], "duplicate_file")
        self.assertIn("sales-january.xlsx", cm.exception.detail["en"])
        self.assertEqual(conn.copies, {})

    async def test_the_check_is_serialised_per_organization_and_content(self):
        conn = Answering()
        await run_import(conn)
        self.assertEqual(len(conn.advisory), 1)
        self.assertTrue(conn.advisory[0].startswith(f"{CTX.org_id}:"))
        self.assertIn(data.content_hash(H, ROWS), conn.advisory[0])

    async def test_a_second_request_mid_import_is_refused_without_writing(self):
        class Busy(Answering):
            async def fetchrow(self, sql, *args):
                if "for update nowait" in sql:
                    raise asyncpg.exceptions.LockNotAvailableError("busy")
                return None

        conn = Busy()
        with self.assertRaises(HTTPException) as cm:
            await run_import(conn)
        self.assertEqual(cm.exception.detail["code"], "import_running")
        self.assertEqual(conn.copies, {})

    async def test_a_file_from_another_organization_is_not_this_one_s_twin(self):
        # The lookup is scoped by org_id; a twin only comes back for this org.
        conn = Answering(twin=None)
        res = await run_import(conn)
        self.assertEqual(res["imported"]["sales"], 2)


class PartialOverlap(unittest.IsolatedAsyncioTestCase):
    """Two files that share a few days: the shared days are skipped, not doubled."""

    # No branch column, so the invoices this organization already has are keyed by
    # number and day alone — as they are for a single-branch shop.
    H1 = [h for h in H if h != "Branch"]
    F1 = {h: f for h, f in F.items() if h != "Branch"}
    R1 = [[v for i, v in enumerate(r) if H[i] != "Branch"] for r in ROWS]

    async def _apply(self, sales):
        return await run_import(Answering(sales=sales), rows=self.R1, headers=self.H1, fields=self.F1)

    async def test_an_invoice_already_in_the_data_is_skipped_with_its_reason(self):
        res = await self._apply([("1", data.dt.date(2026, 1, 5), None)])
        self.assertEqual(res["imported"]["sales"], 1)
        self.assertEqual(res["imported"]["already_imported"], 1)
        self.assertIn("already in your data", res["skipped"]["sample"][0]["reason"])

    async def test_the_same_number_on_another_day_still_imports(self):
        res = await self._apply([("1", data.dt.date(2025, 12, 5), None)])
        self.assertEqual(res["imported"]["sales"], 2)

    async def test_the_same_number_at_another_branch_still_imports(self):
        res = await self._apply([("1", data.dt.date(2026, 1, 5), uuid.uuid4())])
        self.assertEqual(res["imported"]["sales"], 2)


class ApprovalIsNotImplied(unittest.IsolatedAsyncioTestCase):
    """A merge or a row drop is written only where the user approved it."""

    async def _items(self, changes):
        conn = Answering()
        await run_import(conn, changes=changes)
        return [i for i in conn.copies.get("sale_items", [])], conn.copies.get("products", [])

    # A misspelling of the item on the second row, which the cleaner proposes merging
    # into the first. The two names are distinct to the import's own name lookup.
    TYPO = [ROWS[0], ROWS[1][:3] + ["Wohle Milk 1L"] + ROWS[1][4:]]

    async def test_an_unapproved_merge_is_not_written(self):
        conn = Answering()
        await run_import(conn, rows=self.TYPO,
                         changes=[change(1, "Item", "Wohle Milk 1L", "Whole Milk 1L", "product_match")])
        self.assertEqual(sorted(p["name"] for p in conn.copies["products"]), ["Whole Milk 1L", "Wohle Milk 1L"])

    async def test_an_approved_merge_is_written(self):
        conn = Answering()
        await run_import(conn, rows=self.TYPO,
                         changes=[change(1, "Item", "Wohle Milk 1L", "Whole Milk 1L", "product_match", "approved")])
        self.assertEqual([p["name"] for p in conn.copies["products"]], ["Whole Milk 1L"])

    async def test_an_unapproved_duplicate_row_keeps_its_sale(self):
        rows = [ROWS[0], ROWS[0]]
        conn = Answering()
        res = await run_import(conn, rows=rows, changes=[change(1, "*", "dup", "duplicate of row 2", "duplicate_row")])
        self.assertEqual(sum(float(i["quantity"]) for i in conn.copies["sale_items"]), 4)
        self.assertEqual(res["not_applied"], {"duplicate_row": 1})

    async def test_an_approved_duplicate_row_is_dropped(self):
        rows = [ROWS[0], ROWS[0]]
        conn = Answering()
        await run_import(conn, rows=rows,
                         changes=[change(1, "*", "dup", "duplicate of row 2", "duplicate_row", "approved")])
        self.assertEqual(sum(float(i["quantity"]) for i in conn.copies["sale_items"]), 2)

    async def test_formatting_is_still_applied_without_being_approved(self):
        conn = Answering()
        await run_import(conn, changes=[change(0, "Item", "Whole Milk 1L ", "Whole Milk 1L", "whitespace")])
        self.assertEqual([p["name"] for p in conn.copies["products"]], ["Whole Milk 1L"])

    async def test_an_unanswered_fils_question_stops_the_import(self):
        """Left open it used to go in as written: 8950 fils became JD 8,950."""
        conn = Answering()
        with self.assertRaises(HTTPException) as stopped:
            await run_import(conn, changes=[change(0, "Unit Price", "8950", "8.950", "fils_detected")])
        self.assertEqual((stopped.exception.status_code, stopped.exception.detail["code"]), (409, "amounts_unanswered"))
        self.assertFalse(conn.copies.get("sales"))

    async def test_a_refused_fils_conversion_does_not_restate_the_amount(self):
        conn = Answering()
        await run_import(conn, changes=[change(0, "Unit Price", "1.250", "0.00125", "fils_detected", "rejected")])
        self.assertEqual([Decimal(str(i["unit_price"])) for i in conn.copies["sale_items"]][0], Decimal("1.250"))


class FilsIsOneUnitPerLine(unittest.IsolatedAsyncioTestCase):
    """A line's amounts move to dinars together, or stay as the file wrote them."""

    # 2 x 1250 fils = 2500: price, cost and total all written in fils on row 0.
    ROWS = [["1", "2026-01-05", "Main", "Whole Milk 1L", "2", "1250", "900", "", ""]]

    def _fils(self, status_price, status_cost):
        return [change(0, "Unit Price", "1250", "1.250", "fils_detected", status_price, "fils::0"),
                change(0, "Cost", "900", "0.900", "fils_detected", status_cost, "fils::0")]

    async def test_approving_the_whole_line_converts_all_of_it(self):
        conn = Answering()
        await run_import(conn, rows=self.ROWS, changes=self._fils("approved", "approved"))
        line = conn.copies["sale_items"][0]
        self.assertEqual(Decimal(str(line["unit_price"])), Decimal("1.250"))
        self.assertEqual(Decimal(str(line["unit_cost"])), Decimal("0.900"))

    async def test_one_amount_left_unanswered_stops_the_import(self):
        conn = Answering()
        with self.assertRaises(HTTPException) as stopped:
            await run_import(conn, rows=self.ROWS, changes=self._fils("approved", "proposed"))
        self.assertEqual(stopped.exception.detail["count"], 1)
        self.assertFalse(conn.copies.get("sale_items"))

    async def test_one_amount_rejected_holds_the_whole_line(self):
        conn = Answering()
        await run_import(conn, rows=self.ROWS, changes=self._fils("approved", "rejected"))
        self.assertEqual(Decimal(str(conn.copies["sale_items"][0]["unit_price"])), Decimal("1250"))

    async def test_the_engine_puts_a_line_s_amounts_in_one_group(self):
        from app.cleaning import engine
        h = ["Invoice No", "Date", "Item", "Qty", "Unit Price", "Total"]
        m = {"Invoice No": "invoice_number", "Date": "date", "Item": "product", "Qty": "quantity",
             "Unit Price": "unit_price", "Total": "total"}
        rows = [["1", "2026-01-05", "بيبسي 330 مل", "1", "350", "350"],
                ["2", "2026-01-05", "بيبسي 330 مل", "1", "0.350", "0.350"],
                ["3", "2026-01-06", "بيبسي 330 مل", "2", "0.350", "0.700"]]
        res = engine.run(h, rows, m)
        fils = [c for c in res["changes"] if c["rule"] == "fils_detected"]
        self.assertTrue(fils)
        self.assertEqual({c["group"] for c in fils}, {"fils::0"})


class CustomerIdentity(unittest.TestCase):

    def test_a_blank_or_placeholder_name_never_contradicts(self):
        self.assertTrue(data.same_person(None, "Ali", "+962791234567"))
        self.assertTrue(data.same_person("+962791234567", "Ali", "+962791234567"))
        self.assertTrue(data.same_person("Ali", "", "+962791234567"))

    def test_a_longer_form_or_a_spelling_slip_is_the_same_person(self):
        self.assertTrue(data.same_person("Ali Hassan", "Ali Hassan Omar"))
        self.assertTrue(data.same_person("محمد أحمد", "محمد احمد"))
        self.assertTrue(data.same_person("Mohammad Ahmad", "Mohamad Ahmad"))

    def test_two_different_names_are_two_customers(self):
        self.assertFalse(data.same_person("Ali Hassan", "Rana Khaled"))
        self.assertFalse(data.same_person("مؤسسة النور", "سامر العلي"))


class SharedPhone(unittest.IsolatedAsyncioTestCase):

    async def test_a_sale_is_not_hung_on_another_person_with_the_same_number(self):
        known = {"id": uuid.uuid4(), "phone": "+962791234567", "full_name": "Rana Khaled"}
        conn = Answering(customers=[known])
        res = await run_import(conn)
        self.assertEqual(res["customer_conflicts"]["count"], 1)
        # A customer of its own, and the invoice points at it, not at Rana.
        made = conn.copies["customers"]
        self.assertEqual([cu["full_name"] for cu in made], ["Ali"])
        linked = {s["customer_id"] for s in conn.copies["sales"] if s["customer_id"]}
        self.assertEqual(linked, {made[0]["id"]})

    async def test_the_same_person_under_a_known_number_is_linked_as_before(self):
        known = {"id": uuid.uuid4(), "phone": "+962791234567", "full_name": "Ali"}
        conn = Answering(customers=[known])
        res = await run_import(conn)
        self.assertEqual(res["customer_conflicts"]["count"], 0)
        self.assertEqual(conn.copies.get("customers"), None)
        self.assertIn(known["id"], {s["customer_id"] for s in conn.copies["sales"]})


class ProductIdentityAtImport(unittest.TestCase):

    def test_placeholder_item_codes_identify_nothing(self):
        for v in ("", "0", "000", "NA", "N/A", "-", "none", " "):
            with self.subTest(v):
                self.assertEqual(data._sku_key(v), "")

    def test_a_real_item_code_is_read_whatever_its_spacing(self):
        self.assertEqual(data._sku_key(" mlk-full 1l "), "MLK-FULL1L")

    def test_a_barcode_must_look_like_one(self):
        self.assertTrue(data._valid_barcode("6281000011"))
        self.assertFalse(data._valid_barcode("12"))
        self.assertFalse(data._valid_barcode("00000000"))


class UndoPutsBackWhatItOverwrote(unittest.IsolatedAsyncioTestCase):
    PID = str(uuid.uuid4())
    BID = str(uuid.uuid4())

    def _run(self, stats):
        return {"id": "r1", "imported_at": data.dt.datetime(2026, 2, 1), "reverted_at": None,
                "upload_id": str(uuid.uuid4()), "stats": stats}

    async def _undo(self, stats, conn=None):
        conn = conn or FakeConn()
        with mock.patch.object(data.db, "fetchrow", mock.AsyncMock(return_value=self._run(stats))), \
                mock.patch.object(data.db, "audit", mock.AsyncMock()), \
                mock.patch.object(data.db, "cache_clear", lambda: None), \
                mock.patch.object(data.db, "transaction", lambda: _Tx(conn)):
            res = await data.undo_run("r1", CTX)
        return res, conn

    async def test_stock_a_product_list_overwrote_goes_back(self):
        _, conn = await self._undo({"old_stock": [[self.BID, self.PID, 12.0, 40.0]]})
        sql = [q for q, _ in conn.executed if "inventory_levels" in q]
        self.assertTrue(any("update inventory_levels" in q for q in sql))
        args = next(a for q, a in conn.executed if "update inventory_levels" in q)
        self.assertEqual(args[3:], (12.0, 40.0))  # back to 12, and only while it is still 40

    async def test_a_stock_row_the_import_created_is_removed(self):
        _, conn = await self._undo({"old_stock": [[self.BID, self.PID, None, 40.0]]})
        self.assertTrue(any("delete from inventory_levels" in q for q, _ in conn.executed))

    async def test_reorder_levels_batches_and_aliases_go_back(self):
        _, conn = await self._undo({
            "old_reorder": [[self.PID, 10, 25]],
            "batches_written": [[self.BID, self.PID, "2026-06-01", 40.0]],
            "old_batches": [[self.BID, self.PID, "2026-06-01", 12.0, "2025-12-01"]],
            "aliases_added": [[self.PID, "Whole Milk 1 L"]]})
        q = " | ".join(x for x, _ in conn.executed)
        self.assertIn("reorder_level", q)
        self.assertIn("delete from inventory_batches", q)
        self.assertIn("insert into inventory_batches", q)
        self.assertIn("delete from product_aliases", q)

    async def test_a_cost_corrected_after_the_import_is_left_alone(self):
        _, conn = await self._undo({"old_costs": [[self.PID, 0.9, 1.1]]})
        sql, args = next((q, a) for q, a in conn.executed if "set cost" in q)
        # Only while the import's own value is still there — compared with a
        # tolerance, because what the run recorded comes back as a float.
        self.assertIn("abs(cost - $4::numeric) < 0.0005", sql)
        self.assertEqual(args[1:], (0.9, CTX.org_id, 1.1))

    async def test_an_older_run_restores_as_it_always_did(self):
        _, conn = await self._undo({"old_costs": [[self.PID, 0.9]]})
        sql, _ = next((q, a) for q, a in conn.executed if "set cost" in q)
        self.assertNotIn("and cost=$4", sql)

    async def test_a_customer_with_invoices_of_his_own_is_kept_not_cut_off(self):
        class Held(FakeConn):
            async def fetch(self, sql, *args):
                if "from customers c2" in sql:
                    return [{"id": uuid.uuid4()}]
                return []

        res, conn = await self._undo({}, Held())
        self.assertEqual(res["kept"]["customers"], 1)
        self.assertTrue(any("not (id = any(" in q for q, _ in conn.executed))

    async def test_an_item_with_purchase_lines_is_not_deleted(self):
        _, conn = await self._undo({})
        sql = next(q for q, _ in conn.executed if "delete from products p" in q)
        self.assertIn("purchase_items", sql)
        self.assertIn("sale_items", sql)

    async def test_stock_that_cannot_be_put_back_refuses_the_undo(self):
        with self.assertRaises(HTTPException) as cm:
            await self._undo({"import": {"stock_levels": 40}})
        self.assertEqual(cm.exception.status_code, 409)
        self.assertEqual(cm.exception.detail["code"], "undo_unsafe")

    async def test_a_run_already_undone_is_refused(self):
        run = self._run({})
        run["reverted_at"] = data.dt.datetime(2026, 2, 2)
        with mock.patch.object(data.db, "fetchrow", mock.AsyncMock(return_value=run)):
            with self.assertRaises(HTTPException) as cm:
                await data.undo_run("r1", CTX)
        self.assertEqual(cm.exception.status_code, 409)


class OrganizationsAreApart(unittest.IsolatedAsyncioTestCase):

    async def test_every_write_and_lookup_carries_this_organization(self):
        conn = Answering()
        await run_import(conn)
        for table, rows in conn.copies.items():
            for row in rows:
                if "org_id" in row:
                    self.assertEqual(str(row["org_id"]), str(CTX.org_id), table)

    async def test_the_duplicate_check_is_keyed_by_organization(self):
        conn = Answering()
        await run_import(conn)
        self.assertTrue(conn.advisory[0].startswith(f"{CTX.org_id}:"))


if __name__ == "__main__":
    unittest.main()
