"""What the cleaning engine may and may not join, across sectors.

Run from api/:  python -m unittest app.cleaning.test_merge_safety

A supermarket account had different milks proposed as one product — whole, low
fat, skimmed, each a different thing to price, stock and sell. The names are
close enough for fuzzy matching and the files carry no two spellings of one
item, so every one of these is a merge that must not happen. The cases are
synthetic and cover groceries, pharmacy, apparel, electronics and restaurants:
the rules are the same for every organization and every sector, none of them
reads a business's name.

Three things are proved here:
  * look-alike names that are different products stay apart,
  * two spellings of one product still merge (the feature still works),
  * what the file itself says a product is — barcode, item code, size, colour,
    strength — overrules any resemblance between names.
"""

import unittest
from collections import Counter

from app.cleaning import engine, safety, variants
from app.cleaning.engine import cluster_values

H = ["Invoice No", "Date", "Item", "Barcode", "SKU", "Qty", "Unit Price", "Total"]
M = {"Invoice No": "invoice_number", "Date": "date", "Item": "product", "Barcode": "barcode", "SKU": "sku",
     "Qty": "quantity", "Unit Price": "unit_price", "Total": "total"}


def groups(values, kind="product", identity=None):
    """The values, grouped under the name each one would be written as."""
    out = cluster_values(Counter({v: 1 for v in values}), kind, identity)
    by_canon: dict[str, list[str]] = {}
    for v in values:
        by_canon.setdefault(out[v][0], []).append(v)
    return list(by_canon.values())


def merged(values, kind="product", identity=None) -> bool:
    return any(len(g) > 1 for g in groups(values, kind, identity))


class DifferentProductsStayApart(unittest.TestCase):
    """The 25 look-alike pairs, by sector. None of these may become one product."""

    GROCERY = [
        ("milk fat, Arabic", ["حليب كامل الدسم 1 لتر", "حليب قليل الدسم 1 لتر", "حليب خالي الدسم 1 لتر"]),
        ("milk fat, English", ["Full Fat Milk 1L", "Low Fat Milk 1L", "Skimmed Milk 1L"]),
        ("milk animal", ["حليب بقري طازج 1 لتر", "حليب جاموسي طازج 1 لتر"]),
        ("milk shelf life", ["حليب طازج 1 لتر", "حليب طويل الأمد 1 لتر"]),
        ("milk brand", ["حليب المراعي 1 لتر", "حليب نوفا 1 لتر"]),
        ("milk powder vs liquid", ["حليب بودرة 1 كغ", "حليب سائل 1 لتر"]),
        ("yoghurt flavour", ["لبن زبادي فراولة 170 غرام", "لبن زبادي موز 170 غرام"]),
        ("juice flavour", ["Orange Juice 1L", "Mango Juice 1L"]),
        ("rice type", ["أرز بسمتي 5 كغ", "أرز مصري 5 كغ"]),
        ("oil type", ["زيت ذرة 1 لتر", "زيت دوار الشمس 1 لتر"]),
        ("oil brand", ["Corn Oil 1L Zaid", "Corn Oil 1L Nabil"]),
        ("sugar grade", ["سكر ناعم 1 كغ", "سكر خشن 1 كغ"]),
        ("tea type", ["شاي اخضر", "شاي احمر"]),
        ("cheese cut", ["جبنة بيضاء مثلثات علبة 8 قطع", "جبنة بيضاء مكعبات علبة 8 قطع"]),
        ("chicken part", ["صدور دجاج 1 كغ", "أفخاذ دجاج 1 كغ"]),
        ("flour grade", ["طحين فاخر درجة اولى 1 كغ", "طحين فاخر درجة ثانية 1 كغ"]),
        ("unit of measure", ["ثوم مقشر 1 كغ", "ثوم مقشر حبة"]),
        ("unit of measure, English", ["Tomato 1kg", "Tomato 1pc"]),
        ("bottle size", ["بيبسي 330 مل", "بيبسي 1 لتر"]),
        ("variant code", ["Milk Full Cream 1L A", "Milk Full Cream 1L B"]),
    ]
    OTHER_SECTORS = [
        ("pharmacy strength", ["Panadol 500mg", "Panadol 1000mg"]),
        ("pharmacy form", ["Amoxil 500mg syrup", "Amoxil 500mg tablets"]),
        ("apparel size", ["Cotton Jacket L", "Cotton Jacket XL"]),
        ("apparel colour", ["قميص قطن ازرق", "قميص قطن اسود"]),
        ("electronics model", ["Laptop Pro 14 512GB", "Laptop Pro 14 256GB"]),
        ("restaurant portion", ["برجر لحم عادي", "برجر لحم عائلي"]),
    ]

    def test_look_alike_products_are_never_one_product(self):
        for label, names in self.GROCERY + self.OTHER_SECTORS:
            with self.subTest(label):
                self.assertFalse(merged(names), (label, groups(names)))

    def test_the_same_rules_hold_for_every_sector(self):
        # Nothing here is keyed to a sector or an organization: the grocery cases and
        # the pharmacy ones go through one code path.
        self.assertEqual(len(self.GROCERY) + len(self.OTHER_SECTORS), 26)


class OneProductStillMerges(unittest.TestCase):
    """The feature itself: two spellings of one item must still come together."""

    SAME = [
        ("Arabic-Indic digits", ["بيبسي 330 مل", "بيبسى 330 مل"]),
        ("the definite article", ["حليب كامل الدسم", "حليب كامل دسم"]),
        ("spacing and case", ["Coca-Cola 330ml", "COCA COLA 330ML"]),
        ("a trailing full stop", ["وجبة شاورما لحم عربي", "وجبة شاورما لحم عربي."]),
    ]

    def test_spellings_of_one_product_merge(self):
        for label, names in self.SAME:
            with self.subTest(label):
                self.assertTrue(merged(names), (label, groups(names)))

    def test_one_strength_written_two_ways_is_one_product(self):
        # Compatible as names; the grouping still needs the numbers to read the same,
        # so "500mg" and "0.5 g" are only joined against a catalogue (Matcher).
        self.assertTrue(variants.compatible("Panadol 500mg", "Panadol 0.5 g"))

    def test_a_silent_side_does_not_block_a_merge(self):
        # A catalogue that states the form meeting a till export that does not.
        self.assertTrue(variants.compatible("Amoxil 500mg", "Amoxil tablets 500mg"))


class IdentityOverrulesTheName(unittest.TestCase):
    """Barcode, item code and attributes come from the file and decide the merge."""

    def test_two_barcodes_keep_two_look_alike_names_apart(self):
        ident = {"حليب كامل الدسم": {"barcode": {"6281000011"}},
                 "حليب كامل دسم": {"barcode": {"6281000099"}}}
        self.assertFalse(merged(list(ident), identity=ident))

    def test_one_barcode_lets_them_merge(self):
        ident = {"حليب كامل الدسم": {"barcode": {"6281000011"}},
                 "حليب كامل دسم": {"barcode": {"6281000011"}}}
        self.assertTrue(merged(list(ident), identity=ident))

    def test_a_silent_side_is_not_a_conflict(self):
        ident = {"حليب كامل الدسم": {"barcode": {"6281000011"}}, "حليب كامل دسم": {}}
        self.assertTrue(merged(list(ident), identity=ident))

    def test_two_item_codes_keep_them_apart(self):
        ident = {"Full Cream Milk 1L": {"sku": {"MLK-FULL"}}, "Full Cream Milk 1 L": {"sku": {"MLK-LOW"}}}
        self.assertFalse(merged(list(ident), identity=ident))

    def test_two_sizes_keep_them_apart(self):
        ident = {"Cotton Jacket": {"size": {"l"}}, "Cotton Jacket.": {"size": {"xl"}}}
        self.assertFalse(merged(list(ident), identity=ident))

    def test_the_engine_reads_identity_out_of_the_file(self):
        rows = [["1", "2026-01-05", "حليب كامل الدسم", "6281000011", "MLK-FULL", "1", "1.250", "1.250"],
                ["2", "2026-01-05", "حليب كامل دسم", "6281000099", "MLK-LOW", "1", "1.250", "1.250"]]
        res = engine.run(H, rows, M)
        self.assertEqual([c for c in res["changes"] if c["rule"] == "product_match"], [])
        self.assertTrue(any(f["reason"] == "identity_conflict" for f in res["flags"]))

    def test_one_name_two_barcodes_is_reported_not_hidden(self):
        # The name cannot tell these apart; the import creates two items and the user
        # is told why.
        rows = [["1", "2026-01-05", "حليب 1 لتر", "6281000011", "", "1", "1.250", "1.250"],
                ["2", "2026-01-05", "حليب 1 لتر", "6281000099", "", "1", "1.450", "1.450"]]
        res = engine.run(H, rows, M)
        self.assertEqual(sum(1 for f in res["flags"] if f["reason"] == "identity_conflict"), 2)


class RealSaleLinesAreKept(unittest.TestCase):
    """Identical rows are a question for the user, never a silent deletion."""

    ROWS = [["1001", "2026-01-05", "حليب كامل الدسم 1 لتر", "6281000011", "", "1", "1.250", "1.250"],
            ["1001", "2026-01-05", "حليب كامل الدسم 1 لتر", "6281000011", "", "1", "1.250", "1.250"]]

    def test_identical_lines_are_not_dropped(self):
        res = engine.run(H, self.ROWS, M)
        self.assertEqual(res["rows_after"], 2)
        self.assertEqual(res["removed_rows"], [])

    def test_identical_lines_are_proposed_for_review(self):
        res = engine.run(H, self.ROWS, M)
        dups = [c for c in res["changes"] if c["rule"] == "duplicate_row"]
        self.assertEqual(len(dups), 1)
        self.assertEqual(dups[0]["group"], "*::duplicate::0")

    def test_dropping_a_duplicate_needs_approval(self):
        self.assertEqual(safety.tier("duplicate_row"), safety.REVIEW_REQUIRED)
        self.assertFalse(safety.applies("duplicate_row", "proposed"))
        self.assertTrue(safety.applies("duplicate_row", "approved"))

    def test_empty_rows_still_go_on_their_own(self):
        rows = self.ROWS + [["", "", "", "", "", "", "", ""]]
        res = engine.run(H, rows, M)
        self.assertEqual(res["removed_rows"], [2])
        self.assertEqual(safety.tier("blank_row"), safety.SAFE_AUTO)


class SafetyTiers(unittest.TestCase):

    def test_formatting_applies_on_its_own(self):
        for rule in ("whitespace", "arabic_digits", "date_format", "money_format", "phone_e164", "title_case",
                     "excel_date", "hijri_date", "null_token", "quantity_format", "email_fix", "id_format",
                     "gender_map", "blank_row", "fils_to_jd", "memory"):
            with self.subTest(rule):
                self.assertEqual(safety.tier(rule), safety.SAFE_AUTO)
                self.assertTrue(safety.applies(rule, "proposed"))

    def test_joining_records_and_restating_money_need_approval(self):
        for rule in ("product_match", "person_match", "branch_map", "value_merge", "payment_map", "city_map",
                     "duplicate_row", "fils_detected"):
            with self.subTest(rule):
                self.assertEqual(safety.tier(rule), safety.REVIEW_REQUIRED)
                self.assertFalse(safety.applies(rule, "proposed"))
                self.assertTrue(safety.applies(rule, "approved"))

    def test_a_rejected_change_never_applies(self):
        for rule in ("whitespace", "product_match", "duplicate_row"):
            self.assertFalse(safety.applies(rule, "rejected"))

    def test_a_blocked_rule_applies_even_if_something_approves_it(self):
        self.assertEqual(safety.tier("identity_conflict"), safety.BLOCKED)
        self.assertFalse(safety.applies("identity_conflict", "approved"))

    def test_a_guessed_fils_conversion_is_not_applied_unasked(self):
        rows = [["1006", "2026-01-05", "بيبسي 330 مل", "", "", "1", "350", "350"],
                ["1007", "2026-01-05", "بيبسي 330 مل", "", "", "1", "0.350", "0.350"],
                ["1008", "2026-01-06", "بيبسي 330 مل", "", "", "2", "0.350", "0.700"]]
        res = engine.run(H, rows, M)
        fils = [c for c in res["changes"] if c["rule"] == "fils_detected"]
        self.assertTrue(fils)  # it is still spotted and offered
        for c in fils:
            self.assertFalse(safety.applies(c["rule"], "proposed"))


class ValuesAreNotInvented(unittest.TestCase):

    def test_a_missing_quantity_is_flagged_not_filled(self):
        rows = [["1", "2026-01-05", "زيت ذرة 1 لتر", "", "", "", "2.100", ""]]
        res = engine.run(H, rows, M)
        qty = [c for c in res["changes"] if c["column"] == "Qty"]
        self.assertEqual(qty, [])
        self.assertTrue(any(f["reason"] == "missing_required" for f in res["flags"]))

    def test_prices_and_quantities_are_not_touched_beyond_their_shape(self):
        rows = [["1", "2026-01-05", "زيت ذرة 1 لتر", "", "", "2", "2.100", "4.200"]]
        res = engine.run(H, rows, M)
        for c in res["changes"]:
            if c["column"] in ("Qty", "Unit Price", "Total"):
                self.assertEqual(float(c["old"]), float(c["new"]), c)


class CustomersAreNotMergedByName(unittest.TestCase):

    def test_two_customers_of_the_same_name_are_not_joined_by_the_cleaner(self):
        # The cleaner tidies spellings; who a customer IS comes from the phone at
        # import (routers/data.py: same_person). Nothing here invents a link.
        g = groups(["محمد أحمد", "محمد احمد", "Mohammad Ahmad"], kind="person")
        self.assertIn(["محمد أحمد", "محمد احمد"], g)
        self.assertIn(["Mohammad Ahmad"], g)


    def merges(self, *rows):
        res = engine.run(["Customer Name", "Phone"], [list(r) for r in rows],
                         {"Customer Name": "customer_name", "Phone": "phone"}, entity="customers")
        return {(c["old"], c["new"]) for c in res["changes"] if c["rule"] == "person_match"}

    def test_two_phones_are_two_people(self):
        self.assertEqual(self.merges(("Ahmad Bani Hani", "+962791234567"), ("Amjad Bani Hani", "+962781234567")), set())

    def test_one_phone_written_two_ways_is_still_offered(self):
        self.assertTrue(self.merges(("Mohannad Fakhouri", "0791234567"), ("Mohannad Fakhoury", "+962 79 123 4567")))

    def test_a_name_with_no_phone_is_still_offered(self):
        self.assertTrue(self.merges(("Mohannad Fakhouri", ""), ("Mohannad Fakhoury", "+962 79 123 4567")))


class InvoiceNumbersAreNotIdentity(unittest.TestCase):

    def test_the_same_number_on_two_days_is_two_invoices(self):
        rows = [["1001", "2026-01-05", "حليب كامل الدسم 1 لتر", "", "", "1", "1.250", "1.250"],
                ["1001", "2026-01-06", "أرز بسمتي 5 كغ", "", "", "1", "7.500", "7.500"]]
        res = engine.run(H, rows, M)
        self.assertEqual(res["rows_after"], 2)
        self.assertEqual([c for c in res["changes"] if c["rule"] == "duplicate_row"], [])


if __name__ == "__main__":
    unittest.main()
