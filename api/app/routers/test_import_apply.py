"""The import (apply_run) on a fake database: what it writes for sales and purchases.

Run from api/:  python -m unittest app.routers.test_import_apply

Covers the level-1 fixes from a restaurant account: returns kept as returns,
customers created from sales, a missing cost taken from the product's other rows,
a missing payment method kept as "other", and supplier invoices imported as real
purchases (suppliers, purchases, purchase lines).
"""

import types
import unittest
import uuid
from decimal import Decimal
from unittest import mock

from app.cleaning.fields import ENTITY_KEY, field_signature
from app.routers import data

CTX = types.SimpleNamespace(org_id=str(uuid.uuid4()), role="owner", user=types.SimpleNamespace(id=str(uuid.uuid4())),
                            can=lambda perm: True)


class FakeConn:
    """Records what the import writes; every lookup table starts empty."""

    def __init__(self):
        self.copies: dict[str, list[dict]] = {}
        self.inserts: list[tuple[str, tuple]] = []
        self.executed: list[tuple[str, object]] = []

    async def fetch(self, sql, *args):
        return []

    async def fetchrow(self, sql, *args):
        return None

    async def fetchval(self, sql, *args):
        if "returning id" in sql:
            table = sql.split("into", 1)[1].split("(", 1)[0].strip()
            self.inserts.append((table, args))
            return uuid.uuid4()
        return None

    async def execute(self, sql, *args):
        self.executed.append((sql, args))
        return "DELETE 0"

    async def executemany(self, sql, records):
        self.executed.append((sql, list(records)))

    async def copy_records_to_table(self, table, records, columns):
        self.copies.setdefault(table, []).extend(dict(zip(columns, r)) for r in records)


class _Tx:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *exc):
        return False


def mapping_of(fields: dict[str, str], entity: str | None = None) -> dict:
    m = {h: {"field": f, "confidence": 1.0, "source": "user"} for h, f in fields.items()}
    if entity:
        m[ENTITY_KEY] = {"entity": entity, "fields": field_signature(m)}
    return m


async def import_rows(headers, rows, mapping, entity, stats=None):
    conn = FakeConn()
    run_row = {"columns": headers, "mapping": mapping, "entity": entity, "stats": {"entity": entity, **(stats or {})},
               "imported_at": None, "reverted_at": None, "upload_id": str(uuid.uuid4()), "file_name": "f.csv",
               "batch_id": None, "score_before": {"score": 50}, "score_after": {"score": 90},
               "content_hash": data.content_hash(headers, rows)}
    # Order matches apply_run: the run row, then the raw rows.
    fetchrow = mock.AsyncMock(side_effect=[run_row, {"raw_rows": rows}])
    with mock.patch.object(data.db, "fetchrow", fetchrow), \
            mock.patch.object(data.db, "fetch", mock.AsyncMock(return_value=[])), \
            mock.patch.object(data.db, "execute", mock.AsyncMock()), \
            mock.patch.object(data.db, "audit", mock.AsyncMock()), \
            mock.patch.object(data.db, "cache_clear", lambda: None), \
            mock.patch.object(data.db, "transaction", lambda: _Tx(conn)):
        res = await data.apply_run("r1", CTX)
    return res, conn


class Sales(unittest.IsolatedAsyncioTestCase):
    H = ["Invoice No", "Date", "Branch", "Item", "Qty", "Unit Price", "Cost", "Payment", "Customer", "Phone"]
    FIELDS = {"Invoice No": "invoice_number", "Date": "date", "Branch": "branch", "Item": "product", "Qty": "quantity",
              "Unit Price": "unit_price", "Cost": "cost", "Payment": "payment_method", "Customer": "customer_name",
              "Phone": "phone"}
    ROWS = [["1", "2026-01-05", "Khalda", "Zinger", "2", "3.250", "1.350", "cash", "Ali", "+962791234567"],
            ["1", "2026-01-05", "Khalda", "Pepsi", "-1", "0.500", "0.220", "cash", "Ali", "+962791234567"],
            ["2", "2026-01-06", "Khalda", "Fries", "1", "1.750", "", "", "", ""],
            ["3", "2026-01-06", "Khalda", "Fries", "1", "1.750", "0.600", "card", "Ali", "+962791234567"]]

    async def asyncSetUp(self):
        self.res, self.conn = await import_rows(self.H, self.ROWS, mapping_of(self.FIELDS), "sales")
        self.sales = self.conn.copies["sales"]

    async def test_return_line_is_a_returned_sale(self):
        returned = [s for s in self.sales if s["status"] == "returned"]
        self.assertEqual(len(returned), 1)
        self.assertEqual(returned[0]["total"], Decimal("0.500"))
        self.assertEqual(returned[0]["invoice_number"], "1")
        self.assertEqual(self.res["returns"], {"lines": 1, "invoices": 1, "value": 0.5, "imported": True})

    async def test_every_valid_sale_is_kept(self):
        completed = [s for s in self.sales if s["status"] == "completed"]
        self.assertEqual(sorted(s["invoice_number"] for s in completed), ["1", "2", "3"])
        self.assertEqual(self.res["skipped"]["count"], 0)

    async def test_missing_payment_is_other(self):
        inv2 = next(s for s in self.sales if s["invoice_number"] == "2")
        self.assertEqual(inv2["payment_method"], "other")

    async def test_customer_created_from_the_phone_and_linked(self):
        custs = self.conn.copies["customers"]
        self.assertEqual([(c["full_name"], c["phone"], str(c["first_seen"])) for c in custs],
                         [("Ali", "+962791234567", "2026-01-05")])
        linked = {s["invoice_number"] for s in self.sales if s["customer_id"] == custs[0]["id"]}
        self.assertEqual(linked, {"1", "3"})

    async def test_new_product_without_cost_on_its_row_takes_its_other_rows_cost(self):
        fries = [p for p in self.conn.copies["products"] if p["name"] == "Fries"]
        self.assertEqual(len(fries), 1)
        self.assertEqual(fries[0]["cost"], Decimal("0.600"))


class LeftOut(unittest.IsolatedAsyncioTestCase):
    """What a sales import leaves out is listed row by row."""

    async def test_every_row_of_a_held_receipt_is_listed_and_the_wrong_one_comes_first(self):
        rows = [["1", "2026-01-05", "Khalda", "Zinger", "2", "3.250", "1.350", "cash", "", ""],
                ["2", "2026-01-05", "Khalda", "Pepsi", "1", "0.500", "0.220", "cash", "", ""],
                ["2", "2026-01-05", "Khalda", "Fries", "abc", "1.750", "0.600", "cash", "", ""],
                ["2", "2026-01-05", "Khalda", "Zinger", "1", "3.250", "1.350", "cash", "", ""]]
        res, conn = await import_rows(Sales.H, rows, mapping_of(Sales.FIELDS), "sales",
                                      {"blocking_all": [[2, "Qty", "invalid_number"]]})
        self.assertEqual([s["invoice_number"] for s in conn.copies["sales"]], ["1"])
        left = res["skipped"]["sample"]
        self.assertEqual([x["row"] for x in left], [2, 1, 3])
        self.assertEqual(left[0]["reason"], "Number can't be read")
        for waiting in left[1:]:
            self.assertIn("row 3", waiting["reason"])
            self.assertIn("3", waiting["reason_ar"])

    async def test_a_quantity_too_large_to_read_is_reported_not_dropped_quietly(self):
        rows = [["1", "2026-01-05", "Khalda", "Zinger", "2", "3.250", "1.350", "cash", "", ""],
                ["1", "2026-01-05", "Khalda", "Pepsi", "250", "0.500", "0.220", "cash", "", ""]]
        res, conn = await import_rows(Sales.H, rows, mapping_of(Sales.FIELDS), "sales")
        self.assertEqual(conn.copies["sales"][0]["total"], Decimal("6.500"))
        self.assertEqual([(x["row"], "250" in x["reason"]) for x in res["skipped"]["sample"]], [(1, True)])


class SalesTax(unittest.IsolatedAsyncioTestCase):
    """Tax in the file is not sales, whether the price held it or the till added it."""
    H = ["Invoice No", "Date", "Item", "Qty", "Unit Price", "Cost", "Discount", "Tax", "Total"]
    FIELDS = {"Invoice No": "invoice_number", "Date": "date", "Item": "product", "Qty": "quantity",
              "Unit Price": "unit_price", "Cost": "cost", "Discount": "discount", "Tax": "tax", "Total": "total"}
    ROWS = [["1", "2026-01-05", "Soap", "2", "5.000", "3.000", "1.000", "1.440", "10.440"],      # added
            ["2", "2026-01-05", "Shampoo", "2", "5.800", "3.000", "", "1.600", "11.600"],        # in the price
            ["3", "2026-01-05", "Shampoo", "2", "5.800", "3.000", "1.160", "1.440", "10.440"],
            ["4", "2026-01-06", "Shampoo", "-1", "5.800", "3.000", "", "-0.800", "-5.800"],
            ["5", "2026-01-06", "Bread", "1", "2.000", "1.000", "", "0", "2.000"]]

    async def _sales(self, rows):
        res, conn = await import_rows(self.H, rows, mapping_of(self.FIELDS), "sales")
        return res, {(s["invoice_number"], s["status"]): s for s in conn.copies["sales"]}

    async def test_net_sales_leave_the_tax_out(self):
        res, sales = await self._sales(self.ROWS)
        got = {k: (s["total"] - s["tax"], s["tax"], s["total"]) for k, s in sales.items()}
        D = Decimal
        self.assertEqual(got, {("1", "completed"): (D("9.000"), D("1.440"), D("10.440")),
                               ("2", "completed"): (D("10.000"), D("1.600"), D("11.600")),
                               ("3", "completed"): (D("9.000"), D("1.440"), D("10.440")),
                               ("4", "returned"): (D("5.000"), D("0.800"), D("5.800")),
                               ("5", "completed"): (D("2.000"), D("0"), D("2.000"))})
        self.assertEqual(res["tax"], {"receipts": 4, "value": 3.68, "unread": 0, "unread_sample": [],
                                      "missing": 0, "missing_sample": []})

    async def test_a_return_of_goods_taxed_at_the_till_gives_the_tax_back(self):
        res, sales = await self._sales([["9", "2026-01-06", "Soap", "-1", "5.000", "3.000", "", "-0.800", "-5.800"]])
        self.assertEqual((sales["9", "returned"]["total"], sales["9", "returned"]["tax"]), (Decimal("5.800"), Decimal("0.800")))
        self.assertEqual(res["returns"]["value"], 5.8)

    async def test_an_unclear_tax_is_named_and_not_guessed(self):
        res, sales = await self._sales([["7", "2026-01-05", "Soap", "1", "13.600", "3.000", "", "1.600", "13.600"]])
        self.assertEqual((sales["7", "completed"]["total"], sales["7", "completed"]["tax"]), (Decimal("13.600"), Decimal("0")))
        self.assertEqual(res["tax"], {"receipts": 0, "value": 0.0, "unread": 1, "unread_sample": ["7"],
                                      "missing": 0, "missing_sample": []})

    async def test_a_receipt_with_no_tax_written_is_named_in_a_file_that_has_tax(self):
        res, sales = await self._sales(self.ROWS + [
            ["6", "2026-01-07", "Shampoo", "1", "5.800", "3.000", "", "", "5.800"],
            ["8", "2026-01-07", "Shampoo", "1", "5.800", "3.000", "", "abc", "5.800"]])
        self.assertEqual([(sales[k, "completed"]["total"], sales[k, "completed"]["tax"]) for k in "68"],
                         [(Decimal("5.800"), Decimal("0"))] * 2)
        self.assertEqual((res["tax"]["receipts"], res["tax"]["value"]), (4, 3.68))
        self.assertEqual((res["tax"]["missing"], sorted(res["tax"]["missing_sample"])), (2, ["6", "8"]))

    async def test_an_empty_tax_column_says_nothing(self):
        res, _sales = await self._sales([["6", "2026-01-07", "Shampoo", "1", "5.800", "3.000", "", "", "5.800"]])
        self.assertEqual(res["tax"]["missing"], 0)

    async def test_a_file_without_tax_is_read_as_before(self):
        res, conn = await import_rows(Sales.H, Sales.ROWS, mapping_of(Sales.FIELDS), "sales")
        self.assertEqual({s["tax"] for s in conn.copies["sales"]}, {Decimal("0")})
        self.assertEqual(res["tax"], {"receipts": 0, "value": 0.0, "unread": 0, "unread_sample": [],
                                      "missing": 0, "missing_sample": []})


class Purchases(unittest.IsolatedAsyncioTestCase):
    H = ["Invoice", "Date", "Branch", "Supplier", "Item", "Carton Price", "Piece Price", "Qty", "Total", "Notes"]
    FIELDS = {"Invoice": "invoice_number", "Date": "date", "Branch": "branch", "Supplier": "supplier", "Item": "product",
              "Carton Price": "carton_price", "Piece Price": "unit_price", "Qty": "quantity", "Total": "total",
              "Notes": "notes"}
    ROWS = [["90101", "2026-01-05", "Khalda", "Al Wafa", "Chicken breast", "", "2.500", "10", "25.000", "checked"],
            ["90101", "2026-01-05", "Khalda", "Al Wafa", "Bread", "3.919", "", "2", "", ""],
            ["90102", "2026-01-06", "Gardens", "Taybeh", "Chicken breast", "", "2.600", "5", "", ""],
            ["90103", "2026-01-07", "Gardens", "Taybeh", "Garlic", "", "", "", "4.000", ""]]  # no quantity: skipped

    async def asyncSetUp(self):
        self.res, self.conn = await import_rows(self.H, self.ROWS, mapping_of(self.FIELDS, "purchases"), "purchases")

    async def test_invoices_become_purchases_with_lines(self):
        purchases = self.conn.copies["purchases"]
        self.assertEqual(sorted(p["po_number"] for p in purchases), ["90101", "90102"])
        p1 = next(p for p in purchases if p["po_number"] == "90101")
        self.assertEqual((p1["total"], p1["status"], p1["notes"]), (Decimal("32.838"), "received", "checked"))
        lines = sorted((i["quantity"], i["unit_cost"], i["line_total"]) for i in self.conn.copies["purchase_items"])
        self.assertEqual(lines, [(Decimal("2"), Decimal("3.919"), Decimal("7.838")),
                                 (Decimal("5"), Decimal("2.600"), Decimal("13.000")),
                                 (Decimal("10"), Decimal("2.500"), Decimal("25.000"))])

    async def test_suppliers_are_created_once_each(self):
        made = [args[1] for table, args in self.conn.inserts if table == "suppliers"]
        self.assertEqual(made, ["Al Wafa", "Taybeh"])
        self.assertEqual(self.res["imported"]["suppliers_created"], ["Al Wafa", "Taybeh"])

    async def test_line_without_quantity_is_skipped_with_a_reason(self):
        self.assertEqual(self.res["skipped"]["count"], 1)
        self.assertIn("كمية", self.res["skipped"]["sample"][0]["reason_ar"])

    async def test_purchase_ids_are_kept_for_undo_but_not_shown(self):
        self.assertNotIn("purchase_ids", self.res["imported"])
        self.assertEqual(self.res["imported"]["purchases"], 2)
        saved = next(args for sql, args in self.conn.executed if "status='imported'" in sql)
        self.assertEqual(len(saved[1]["purchase_ids"]), 2)


ONE_ROW = [["1", "2026-01-05", "A", "1", "2.500", "1.000"]]


class Bulk(unittest.IsolatedAsyncioTestCase):
    """A big file must not cost one database round trip per product or alias."""
    H = ["Invoice No", "Date", "Item", "Qty", "Unit Price", "Cost"]
    FIELDS = {"Invoice No": "invoice_number", "Date": "date", "Item": "product", "Qty": "quantity", "Unit Price": "unit_price",
              "Cost": "cost"}

    async def test_new_products_are_written_in_one_copy_not_one_insert_each(self):
        rows = [[str(i), "2026-01-05", f"Item {i}", "1", "2.500", "1.000"] for i in range(1, 121)]
        res, conn = await import_rows(self.H, rows, mapping_of(self.FIELDS), "sales")
        self.assertEqual(len(conn.copies["products"]), 120)
        self.assertEqual([t for t, _ in conn.inserts if t == "products"], [])
        # every line points at a product that was written in that copy
        ids = {p["id"] for p in conn.copies["products"]}
        self.assertTrue(all(i["product_id"] in ids for i in conn.copies["sale_items"]))
        self.assertEqual(res["imported"]["products_created"], 120)

    async def test_products_exist_before_the_lines_that_use_them(self):
        order = []

        class Ordered(FakeConn):
            async def copy_records_to_table(self, table, records, columns):
                order.append(table)
                await super().copy_records_to_table(table, records, columns)

        conn = Ordered()
        run_row = {"columns": self.H, "mapping": mapping_of(self.FIELDS), "entity": "sales", "stats": {"entity": "sales"},
                   "imported_at": None, "reverted_at": None, "upload_id": str(uuid.uuid4()), "file_name": "f.csv",
                   "batch_id": None, "score_before": {"score": 50}, "score_after": {"score": 90},
                   "content_hash": data.content_hash(self.H, ONE_ROW)}
        fetchrow = mock.AsyncMock(side_effect=[run_row, {"raw_rows": ONE_ROW}])
        with mock.patch.object(data.db, "fetchrow", fetchrow), mock.patch.object(data.db, "fetch", mock.AsyncMock(return_value=[])), \
                mock.patch.object(data.db, "execute", mock.AsyncMock()), mock.patch.object(data.db, "audit", mock.AsyncMock()), \
                mock.patch.object(data.db, "cache_clear", lambda: None), mock.patch.object(data.db, "transaction", lambda: _Tx(conn)):
            await data.apply_run("r1", CTX)
        self.assertLess(order.index("products"), order.index("sale_items"))


class OneImportAtATime(unittest.IsolatedAsyncioTestCase):
    """A second click or a retry after a timeout must not write the file again."""
    H = ["Invoice No", "Date", "Item", "Qty", "Unit Price", "Cost"]
    FIELDS = {"Invoice No": "invoice_number", "Date": "date", "Item": "product", "Qty": "quantity", "Unit Price": "unit_price",
              "Cost": "cost"}

    async def _apply(self, conn):
        run_row = {"columns": self.H, "mapping": mapping_of(self.FIELDS), "entity": "sales", "stats": {"entity": "sales"},
                   "imported_at": None, "reverted_at": None, "upload_id": str(uuid.uuid4()), "file_name": "f.csv",
                   "batch_id": None, "score_before": {"score": 50}, "score_after": {"score": 90},
                   "content_hash": data.content_hash(self.H, ONE_ROW)}
        fetchrow = mock.AsyncMock(side_effect=[run_row, {"raw_rows": ONE_ROW}])
        with mock.patch.object(data.db, "fetchrow", fetchrow), mock.patch.object(data.db, "fetch", mock.AsyncMock(return_value=[])), \
                mock.patch.object(data.db, "execute", mock.AsyncMock()), mock.patch.object(data.db, "audit", mock.AsyncMock()), \
                mock.patch.object(data.db, "cache_clear", lambda: None), mock.patch.object(data.db, "transaction", lambda: _Tx(conn)):
            return await data.apply_run("r1", CTX)

    async def test_the_run_row_is_locked_before_any_work(self):
        seen = []

        class Locking(FakeConn):
            async def fetchrow(self, sql, *args):
                seen.append(sql)
                if "for update nowait" in sql:
                    return {"imported_at": None, "reverted_at": None}
                return None

        conn = Locking()
        await self._apply(conn)
        self.assertIn("for update nowait", seen[0])
        self.assertIn("cleaning_runs", seen[0])
        self.assertEqual(conn.copies.get("sales") and len(conn.copies["sales"]), 1)

    async def test_a_run_another_request_is_importing_is_refused_without_writing(self):
        from fastapi import HTTPException
        import asyncpg

        class Busy(FakeConn):
            async def fetchrow(self, sql, *args):
                raise asyncpg.exceptions.LockNotAvailableError("busy")

        conn = Busy()
        with self.assertRaises(HTTPException) as cm:
            await self._apply(conn)
        self.assertEqual(cm.exception.status_code, 409)
        self.assertEqual(cm.exception.detail["code"], "import_running")
        self.assertEqual(conn.copies, {})

    async def test_a_run_that_finished_while_waiting_is_not_imported_again(self):
        from fastapi import HTTPException

        class Done(FakeConn):
            async def fetchrow(self, sql, *args):
                return {"imported_at": "2026-12-01T19:57:09+00:00", "reverted_at": None}

        conn = Done()
        with self.assertRaises(HTTPException) as cm:
            await self._apply(conn)
        self.assertEqual(cm.exception.status_code, 409)
        self.assertEqual(conn.copies, {})


if __name__ == "__main__":
    unittest.main()
