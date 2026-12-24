"""Multi-sector regression suite: one real-shaped file per business type, end to end.

Run from api/:  python -m unittest app.cleaning.test_sectors

Fixtures (cleaning/fixtures/*.csv) are small cuts of the real test exports (clothing,
restaurant, supermarket) plus a hand-made pharmacy file. Each runs the way an upload does:
detect the sector, map the columns (headers + values), clean with the sector's rules, check
the contract, then import the cleaned rows on a fake database.

What must hold for every sector:
  * the sector is detected, and the columns map with > 95% accuracy;
  * the sector's own columns (size, colour, batch, order type...) are kept, not dropped;
  * no real price is turned into a thousandth of itself (a 150 JD coat stays 150);
  * variants (L / XL, 500 mg / 1000 mg, Extra) are never merged into one product;
  * totals after returns are right: net = sales - returns, to the fils.
"""
import json
import os
import unittest
import uuid
from collections import Counter
from decimal import Decimal
from unittest import mock

from app.cleaning import contract, engine, sector as SEC, variants
from app.cleaning.engine import Matcher, cluster_values
from app.cleaning.fields import FIELDS, auto_map
from app.cleaning.io import read_table
from app.routers import data
from app.routers.test_import_apply import CTX, FakeConn, _Tx, mapping_of

HERE = os.path.join(os.path.dirname(__file__), "fixtures")

# header -> the field a person would pick. 95% of these must come out right.
TRUTH = {
    "clothing": {"رقم الفاتورة": "invoice_number", "التاريخ": "date", "الفرع": "branch", "الكاشير": "cashier", "الصنف": "product",
                 "المقاس": "size", "اللون": "color", "الباركود": "barcode", "رمز الصنف": "sku", "الفئة": "category", "الكمية": "quantity",
                 "سعر الوحدة": "unit_price", "التكلفة": "cost", "الإجمالي": "total", "الخصم": "discount", "الضريبة": "tax",
                 "طريقة الدفع": "payment_method", "اسم الزبون": "customer_name", "الهاتف": "phone", "الإيميل": "email",
                 "المدينة": "city", "المنطقة": "area", "المورد": "supplier", "ملاحظات": "notes"},
    "restaurant": {"رقم الطلب": "invoice_number", "التاريخ": "date", "الوقت": "sale_time", "الفرع": "branch", "الكاشير": "cashier",
                   "نوع الطلب": "order_type", "رقم الطاولة": "table_number", "اسم الوجبة / الصنف": "product", "الفئة": "category",
                   "الكمية": "quantity", "سعر الوجبة": "unit_price", "التكلفة التقديرية": "cost", "الإجمالي": "total", "الخصم": "discount",
                   "الضريبة (16%)": "tax", "طريقة الدفع": "payment_method", "اسم الزبون": "customer_name", "هاتف الزبون": "phone",
                   "ملاحظات وتعديلات الزبون": "notes"},
    "supermarket": {"رقم الفاتورة": "invoice_number", "التاريخ": "date", "الفرع": "branch", "الكاشير": "cashier", "الصنف": "product",
                    "الباركود": "barcode", "رمز الصنف": "sku", "الفئة": "category", "الكمية": "quantity", "سعر الوحدة": "unit_price",
                    "التكلفة": "cost", "الإجمالي": "total", "الخصم": "discount", "الضريبة": "tax", "طريقة الدفع": "payment_method",
                    "اسم الزبون": "customer_name", "رقم الهاتف": "phone", "الإيميل": "email", "المدينة": "city", "المنطقة": "area",
                    "ملاحظات": "notes"},
    "pharmacy": {"رقم الفاتورة": "invoice_number", "التاريخ": "date", "الفرع": "branch", "الصيدلي": "cashier", "اسم الدواء": "product",
                 "التركيز": "strength", "رقم التشغيلة": "batch_number", "تاريخ الانتهاء": "expiry_date", "الكمية": "quantity",
                 "سعر الوحدة": "unit_price", "التكلفة": "cost", "الإجمالي": "total", "الخصم": "discount", "طريقة الدفع": "payment_method",
                 "شركة التأمين": "insurance", "اسم المريض": "customer_name", "الهاتف": "phone"},
}


def load(name):
    path = os.path.join(HERE, name + ".csv")
    with open(path, "rb") as f:
        headers, rows, _ = read_table(path, f.read())
    return headers, rows


class Pipeline:
    """What upload + clean does for a file, without the database."""

    def __init__(self, name, sector=None):
        self.name = name
        self.headers, self.rows = load(name)
        self.detected = SEC.detect(self.headers, self.rows[:SEC.SAMPLE_ROWS])
        self.mapping_full = auto_map(self.headers, self.rows)
        self.fields = {h: m["field"] for h, m in self.mapping_full.items()}
        self.sector = sector or self.detected["sector"]
        self.res = engine.run(self.headers, self.rows, self.fields, sector=self.sector)
        self.col = {h: i for i, h in enumerate(self.headers)}

    def cleaned(self, field):
        h = next(h for h, f in self.fields.items() if f == field)
        return [r[self.col[h]] for r in self.res["clean_rows"]]

    def raw(self, field):
        h = next(h for h, f in self.fields.items() if f == field)
        return [r[self.col[h]] for r in self.rows]

    def kept(self):
        gone = set(self.res["removed_rows"])
        return [i for i in range(len(self.rows)) if i not in gone]

    def changes(self, rule):
        return [c for c in self.res["changes"] if c["rule"] == rule]

    def flags(self, reason):
        return [f for f in self.res["flags"] if f["reason"] == reason]


async def import_cleaned(p: Pipeline, blocking=()):
    """apply_run on the cleaned rows; blocking: [(row, column, reason)] as the clean step stores them."""
    conn = FakeConn()
    run_row = {"columns": p.headers, "mapping": mapping_of(p.fields, "sales"), "entity": "sales",
               "stats": {"entity": "sales", "blocking_all": [list(b) for b in blocking]},
               "imported_at": None, "reverted_at": None, "upload_id": str(uuid.uuid4()), "file_name": "f.csv", "batch_id": None,
               "score_before": {"score": 50}, "score_after": {"score": 90}}
    rows = p.res["clean_rows"]
    fetchrow = mock.AsyncMock(side_effect=[run_row, {"raw_rows": rows}])
    with mock.patch.object(data.db, "fetchrow", fetchrow), mock.patch.object(data.db, "fetch", mock.AsyncMock(return_value=[])), \
            mock.patch.object(data.db, "execute", mock.AsyncMock()), mock.patch.object(data.db, "audit", mock.AsyncMock()), \
            mock.patch.object(data.db, "cache_clear", lambda: None), mock.patch.object(data.db, "transaction", lambda: _Tx(conn)):
        res = await data.apply_run("r1", CTX)
    return res, conn


def num(v):
    return Decimal(str(v).replace(",", ".").replace("JD", "").strip())


class EverySector(unittest.TestCase):
    """The same checks over the four fixtures."""

    @classmethod
    def setUpClass(cls):
        cls.p = {n: Pipeline(n) for n in TRUTH}

    def test_the_sector_is_detected(self):
        for name, p in self.p.items():
            self.assertEqual(p.detected["sector"], name, (name, p.detected["scores"]))

    def test_column_mapping_accuracy_is_over_95_percent(self):
        for name, truth in TRUTH.items():
            got = self.p[name].fields
            right = sum(1 for h, f in truth.items() if got.get(h) == f)
            self.assertGreaterEqual(right / len(truth), 0.95,
                                    (name, {h: (f, got.get(h)) for h, f in truth.items() if got.get(h) != f}))

    def test_every_file_is_an_importable_sales_log(self):
        for name, p in self.p.items():
            self.assertEqual(p.res["entity"], "sales", name)
            self.assertTrue(p.res["contract"]["ok"], (name, p.res["contract"]))

    def test_sector_columns_are_mapped_not_dropped(self):
        wanted = {"clothing": {"size", "color"}, "restaurant": {"order_type", "table_number"},
                  "pharmacy": {"batch_number", "strength", "insurance", "expiry_date"}}
        for name, fields in wanted.items():
            self.assertTrue(fields <= set(self.p[name].fields.values()), (name, fields))
            for f in fields:
                self.assertEqual(FIELDS[f][0], "attr" if f != "expiry_date" else "date")

    def test_a_values_only_view_still_finds_the_columns(self):
        """Headers renamed to nothing useful: the values alone must still find these."""
        for name, expect in {"clothing": {"size"}, "restaurant": {"order_type"}, "pharmacy": {"expiry_date"}}.items():
            p = self.p[name]
            blind = [f"col{i}" for i in range(len(p.headers))]
            m = auto_map(blind, p.rows)
            found = {x["field"] for x in m.values() if x["field"]}
            self.assertTrue(expect <= found, (name, expect, found))
            for x in m.values():
                if x["field"] in expect:
                    self.assertTrue(x["review"])  # values alone are never trusted without a look


class Clothing(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = Pipeline("clothing")

    def test_no_price_is_destroyed(self):
        p = self.p
        prices_in = [num(v) for v in p.raw("unit_price") if v not in ("", None)]
        self.assertTrue(any(v >= 100 for v in prices_in))  # the 150 / 210 / 120 JD items are in the file
        kept = {(c["row"]) for c in p.changes("fils_detected")}
        # Every unit price that is not one of the fils-written sock prices comes out numerically equal.
        out = dict(zip(p.kept(), p.cleaned("unit_price")))
        for ri, raw in enumerate(p.raw("unit_price")):
            if ri in kept or ri not in out or raw in ("", None) or num(raw) in (850, 820, 890, 780):
                continue
            self.assertEqual(num(out[ri]), num(raw), (ri, raw, out[ri]))
        expensive = [ri for ri, raw in enumerate(p.raw("unit_price")) if raw and num(raw) in (150, 120, 210)]
        self.assertGreaterEqual(len(expensive), 5)
        for ri in expensive:
            self.assertNotIn(ri, kept)
            self.assertEqual(num(out[ri]), num(p.raw("unit_price")[ri]))
        self.assertEqual(p.flags("possible_fils") and [f for f in p.flags("possible_fils") if num(p.raw("unit_price")[f["row"]]) >= 100 and
                                                       num(p.raw("unit_price")[f["row"]]) not in (850, 820, 890, 780)], [])

    def test_fils_are_only_converted_when_the_row_confirms_them(self):
        p = self.p
        h_price = next(h for h, f in p.fields.items() if f == "unit_price")
        h_total = next(h for h, f in p.fields.items() if f == "total")
        for c in p.changes("fils_detected"):
            if c["column"] != h_price:
                continue
            row = p.rows[c["row"]]
            total = row[p.col[h_total]]
            self.assertNotIn(str(total).strip(), ("", "N/A"), c)         # the row's own total is what proves it
            self.assertAlmostEqual(float(num(c["new"])) * float(num(row[p.col[next(h for h, f in p.fields.items() if f == "quantity")]])),
                                   float(num(total)), delta=0.02 * float(num(total)) + 0.011)
        # the rest is flagged, not converted, and holds the import back for those invoices
        left = p.flags("possible_fils")
        self.assertTrue(left)
        for f in left:
            self.assertEqual(p.fields[f["column"]], "unit_price")
            self.assertTrue(data._blocks(f, p.fields.get))

    def test_sizes_and_colours_survive_cleaning_intact(self):
        p = self.p
        kept = p.kept()
        self.assertEqual(Counter(p.raw("size")[i] for i in kept), Counter(p.cleaned("size")))
        self.assertEqual(Counter(p.raw("color")[i] for i in kept), Counter(p.cleaned("color")))
        self.assertTrue({"موحد", "L", "XL", "4-5Y", "30"} <= set(p.cleaned("size")))

    def test_a_missing_expiry_date_is_not_a_quality_problem(self):
        self.assertEqual(self.p.flags("missing_expiry"), [])
        self.assertFalse(SEC.pack("clothing").expiry)

    def test_size_exchanges_are_valid_returns_not_total_mismatches(self):
        p = self.p
        mismatched = {f["row"] for f in p.flags("total_mismatch")}
        q, t = p.raw("quantity"), p.raw("total")
        for ri, (qv, tv) in enumerate(zip(q, t)):
            if str(qv).startswith("-") and tv not in ("", "N/A", None) and str(tv).startswith("-") and ri not in mismatched:
                return
        self.fail("no negative-quantity row with a matching negative total was accepted")

    async def test_net_totals_after_returns_to_the_fils(self):
        p = self.p
        blocking = [[f["row"], f["column"], f["reason"]] for f in p.res["flags"] if data._blocks(f, p.fields.get)]
        res, conn = await import_cleaned(p, blocking)
        sales = conn.copies["sales"]
        done = sum((s["total"] for s in sales if s["status"] == "completed"), Decimal("0"))
        back = sum((s["total"] for s in sales if s["status"] == "returned"), Decimal("0"))
        self.assertGreater(back, 0)
        # the coat sold for 150 and a dress exchanged for 210 are in; nothing is a thousand times off
        totals = [s["total"] for s in sales if s["status"] == "completed"]
        self.assertIn(Decimal("150.000"), totals)
        self.assertIn(Decimal("300.000"), totals)
        self.assertLess(max(totals), Decimal("1000"))
        self.assertEqual(res["returns"]["value"], float(back))
        net = done - back
        self.assertGreater(net, 0)
        # lines add up to the sale totals (no tax mode set: total = sum of lines - discount)
        items = conn.copies["sale_items"]
        self.assertEqual(sum((i["line_total"] for i in items), Decimal("0")),
                         sum((s["subtotal"] for s in sales), Decimal("0")))

    async def test_sizes_and_colours_are_saved_with_the_sale_lines(self):
        blocking = [[f["row"], f["column"], f["reason"]] for f in self.p.res["flags"] if data._blocks(f, self.p.fields.get)]
        res, conn = await import_cleaned(self.p, blocking)
        lines = [json.loads(r["attributes"]) for r in conn.copies["_idrak_attrs"] if r["kind"] == "item"]
        self.assertTrue(lines and all("size" in a and "color" in a for a in lines))
        self.assertEqual(set(res["imported"]["attributes"]["keys"]), {"size", "color"})
        self.assertEqual(len(lines), res["imported"]["attributes"]["lines"])


class Pharmacy(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = Pipeline("pharmacy")

    def test_expiry_dates_are_dates_ahead_not_future_sales(self):
        p = self.p
        self.assertEqual(p.fields["تاريخ الانتهاء"], "expiry_date")
        self.assertEqual(p.flags("future_date"), [])
        self.assertTrue(all(c["column"] != "تاريخ الانتهاء" or c["rule"] != "future_date" for c in p.res["changes"]))

    def test_a_missing_expiry_date_is_flagged_strictly(self):
        missing = self.p.flags("missing_expiry")
        self.assertGreaterEqual(len(missing), 4)
        self.assertTrue(SEC.pack("pharmacy").expiry and SEC.pack("supermarket").expiry)
        self.assertFalse(any(data._blocks(f, self.p.fields.get) for f in missing))  # reviewed, never blocking

    def test_a_real_expensive_item_is_left_alone(self):
        p = self.p
        prices = p.cleaned("unit_price")
        self.assertIn("120.000", prices)
        self.assertEqual(p.changes("fils_detected"), [])
        self.assertEqual(p.flags("possible_fils"), [])

    def test_strengths_and_forms_never_merge_into_one_product(self):
        names = ["Panadol 500mg", "Panadol 1000mg", "Panadol Extra", "Brufen 400mg", "Brufen 600mg", "Augmentin 625mg tablets",
                 "Augmentin 1g tablets"]
        grouped = cluster_values(Counter({n: 3 for n in names}), "product")
        self.assertEqual(len({grouped[n][0] for n in names}), len(names))
        catalog = Matcher([{"name": n, "keys": [n]} for n in names], variants=True)
        for n in names:
            self.assertEqual(catalog.match(n)[0], n)
        self.assertNotEqual(catalog.match("Panadol Extra 500mg")[0], "Panadol 500mg")
        self.assertFalse(variants.compatible("Panadol 500mg", "Panadol 1000mg"))
        self.assertFalse(variants.compatible("Panadol", "Panadol Extra"))
        self.assertTrue(variants.compatible("Panadol 500mg", "Panadol 0.5 g"))
        self.assertTrue(variants.compatible("Amoxil 500mg", "Amoxil tablets 500mg"))

    def test_the_cleaned_file_keeps_each_medicine_apart(self):
        prods = set(self.p.cleaned("product"))
        self.assertTrue({"Panadol 500mg", "Panadol 1000mg", "Panadol Extra"} <= prods)

    async def test_batch_strength_insurer_and_expiry_are_saved_and_the_return_nets_out(self):
        p = self.p
        res, conn = await import_cleaned(p, [])
        saved = conn.copies["_idrak_attrs"]
        line = [json.loads(r["attributes"]) for r in saved if r["kind"] == "item"]
        self.assertTrue(all({"batch_number", "strength"} <= set(a) for a in line))
        self.assertTrue(any("expiry_date" in a for a in line))
        invoice = [json.loads(r["attributes"]) for r in saved if r["kind"] == "sale"]
        self.assertTrue(invoice and all(set(a) == {"insurance"} for a in invoice))
        sales = conn.copies["sales"]
        gross = sum((s["total"] for s in sales if s["status"] == "completed"), Decimal("0"))
        back = sum((s["total"] for s in sales if s["status"] == "returned"), Decimal("0"))
        self.assertEqual(back, Decimal("1.250"))
        expected = sum((num(t) for t, q in zip(p.cleaned("total"), p.cleaned("quantity")) if num(q) > 0), Decimal("0"))
        self.assertEqual(gross, expected.quantize(Decimal("0.001")))


class Restaurant(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = Pipeline("restaurant")

    def test_order_type_and_table_are_kept(self):
        p = self.p
        types = set(p.cleaned("order_type"))
        self.assertTrue(len(types) >= 3, types)
        self.assertEqual(Counter(p.raw("order_type")[i] for i in p.kept()), Counter(p.cleaned("order_type")))
        self.assertTrue(any(p.cleaned("table_number")))

    def test_prices_are_not_guessed_as_fils_without_the_rows_own_proof(self):
        p = self.p
        h_total = next(h for h, f in p.fields.items() if f == "total")
        for c in p.changes("fils_detected"):
            if p.fields[c["column"]] == "unit_price":
                self.assertNotIn(p.rows[c["row"]][p.col[h_total]].strip(), ("", "N/A", "n/a"), c)
        self.assertTrue(p.flags("possible_fils") or p.changes("fils_detected"))

    def test_portion_sizes_stay_separate_products(self):
        names = ["برجر لحم صغير", "برجر لحم عائلي", "برجر لحم", "Pepsi 330ml", "Pepsi 1 L", "Pepsi 2 L"]
        grouped = cluster_values(Counter({n: 2 for n in names}), "product")
        self.assertEqual(len({grouped[n][0] for n in names}), len(names))
        self.assertFalse(variants.compatible("برجر عادي", "برجر عائلي"))
        self.assertTrue(variants.compatible("برجر", "برجر عادي"))


class Supermarket(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = Pipeline("supermarket")

    def test_mixed_fils_are_still_found_statistically(self):
        p = self.p
        self.assertTrue(SEC.pack("supermarket").fils == "statistical")
        out = p.changes("fils_detected")
        self.assertTrue(out)
        for c in out:
            self.assertLess(num(c["new"]), 100)
        self.assertEqual(p.flags("possible_fils"), [])

    def test_hindi_digits_and_mixed_dates_are_cleaned(self):
        p = self.p
        self.assertTrue(p.changes("arabic_digits"))
        self.assertTrue(all(len(d) == 10 and d[4] == "-" for d in p.cleaned("date") if d))


class Contract(unittest.IsolatedAsyncioTestCase):
    def test_a_wrong_mapping_is_stopped_before_it_fills_the_dashboard_with_zeros(self):
        p = Pipeline("clothing")
        wrong = dict(p.fields)
        wrong["الفرع"] = "date"        # the branch names read as the sale date
        wrong["اللون"] = "unit_price"  # the colours read as prices
        res = engine.run(p.headers, p.rows, wrong, sector="clothing")
        out = res["contract"]
        self.assertFalse(out["ok"])
        self.assertEqual({v["column"] for v in out["violations"]}, {"الفرع", "اللون"})
        self.assertTrue(all(v["share"] > 0.9 for v in out["violations"]))

    def test_the_right_mapping_passes_and_blank_or_placeholder_cells_do_not_count(self):
        for name in TRUTH:
            self.assertTrue(Pipeline(name).res["contract"]["ok"], name)

    def test_the_threshold_is_30_percent(self):
        headers = ["Invoice", "Date", "Item", "Qty", "Unit Price"]
        fields = {"Invoice": "invoice_number", "Date": "date", "Item": "product", "Qty": "quantity", "Unit Price": "unit_price"}
        def rows(bad):
            return [[str(i), "2026-01-05", "Zinger", "1", "abc" if i < bad else "3.250"] for i in range(40)]
        ok = engine.run(headers, rows(10), fields)["contract"]       # 25% unreadable
        stop = engine.run(headers, rows(14), fields)["contract"]     # 35% unreadable
        self.assertTrue(ok["ok"])
        self.assertEqual([v["column"] for v in stop["violations"]], ["Unit Price"])
        self.assertEqual(contract.MAX_BAD_SHARE, 0.30)

    async def test_the_import_refuses_a_run_that_broke_the_contract(self):
        from fastapi import HTTPException
        p = Pipeline("clothing")
        conn = FakeConn()
        bad = {"entity": "sales", "contract": {"ok": False, "violations": [{"column": "الفرع", "field": "date", "bad": 90, "total": 100, "share": 0.9}]}}
        run_row = {"columns": p.headers, "mapping": mapping_of(p.fields, "sales"), "entity": "sales", "stats": bad, "imported_at": None,
                   "reverted_at": None, "upload_id": "u", "file_name": "f.csv", "batch_id": None}
        with mock.patch.object(data.db, "fetchrow", mock.AsyncMock(side_effect=[run_row, None])), \
                mock.patch.object(data.db, "transaction", lambda: _Tx(conn)):
            with self.assertRaises(HTTPException) as cm:
                await data.apply_run("r1", CTX)
        self.assertEqual(cm.exception.status_code, 409)
        self.assertEqual(cm.exception.detail["code"], "ingestion_contract")
        self.assertEqual(conn.copies, {})


class Detection(unittest.TestCase):
    def test_unclear_files_stay_general_and_keep_the_old_behaviour(self):
        d = SEC.detect(["A", "B", "C"], [["1", "x", "2"], ["2", "y", "3"], ["3", "z", "4"]])
        self.assertEqual(d["sector"], "general")
        self.assertEqual(SEC.pack("general").fils, "statistical")

    def test_the_users_choice_beats_the_detection(self):
        headers, rows = load("clothing")
        mapping = {SEC.SECTOR_KEY: {"detected": SEC.detect(headers, rows[:25]), "sector": "pharmacy"}}
        st = SEC.sector_state(headers, rows[:25], mapping)
        self.assertEqual((st["detected"], st["chosen"], st["sector"]), ("clothing", "pharmacy", "pharmacy"))
        self.assertEqual(SEC.sector_state(headers, rows[:25], {SEC.SECTOR_KEY: {"detected": mapping[SEC.SECTOR_KEY]["detected"]}})["sector"], "clothing")

    def test_a_file_that_does_not_say_takes_the_shops_own_type(self):
        """A grocery's customer and price lists were labelled "General trade"."""
        headers = ["Invoice", "Item", "Qty", "Price"]
        rows = [["1", "Product", "1", "2"]] * 5
        self.assertEqual(SEC.detect(headers, rows)["sector"], "general")
        d = SEC.detect(headers, rows, prior="pharmacy")
        self.assertEqual(d["sector"], "pharmacy")
        self.assertIn(SEC.OWN_TYPE, d["signals"])

    def test_an_order_type_column_does_not_make_a_grocery_a_restaurant(self):
        headers = ["Receipt", "Date", "Product", "Qty", "Price", "Order Type"]
        rows = [[str(i), "2026-01-05", f"Item {i}", "1", "2.000", "Delivery" if i % 2 else "Takeaway"] for i in range(10)]
        self.assertEqual(SEC.detect(headers, rows, prior="supermarket")["sector"], "supermarket")
        # With nothing said in Settings, or a restaurant's own file, it reads as before.
        self.assertEqual(SEC.detect(headers, rows)["sector"], "restaurant")
        self.assertEqual(SEC.detect(headers, rows, prior="restaurant")["sector"], "restaurant")

    def test_a_file_that_clearly_says_otherwise_still_wins(self):
        """"Mini-market" is what sign-up starts on, so many shops never chose it."""
        for name in ("clothing", "restaurant", "pharmacy"):
            headers, rows = load(name)
            d = SEC.detect(headers, rows[:25], prior="supermarket")
            self.assertEqual(d["sector"], name)
            self.assertNotIn(SEC.OWN_TYPE, d["signals"])

    def test_the_types_a_shop_can_choose_are_known(self):
        self.assertEqual(SEC.from_industry("fashion"), "clothing")
        self.assertEqual(SEC.from_industry("minimarket"), "supermarket")


if __name__ == "__main__":
    unittest.main()
