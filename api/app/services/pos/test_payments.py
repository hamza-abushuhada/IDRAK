"""Payment fidelity and the client-chosen history, without a database or network.

The payment types are the enum the official reference states for
`GET /payment_types.type` and for the same object inline on a receipt's
`payments[]` (read 2026-12-22): CASH, NONINTEGRATEDCARD, CHECK, WORLDPAY, COINEY,
IZETTLE, SUMUP, TYRO, CHECURITY, SMARTPAY, YOCO, NICEPAY, PAYGATE, EZETAP,
FIRSTDATA, SOFTBANK, ONEPAY, KICC, MERCADOPAGO, OTHER — plus CASHROUNDING, which
appears on receipts as a rounding line. Nothing here proves real behaviour.
"""

import datetime as dt
import unittest
from decimal import Decimal

from fastapi import HTTPException

from . import loyverse, loyverse_oauth, model

DOC_PAYMENTS = [
    {"payment_type_id": "42dd2a55-6f40-11ea-bde9-1269e7c5a22d", "name": "Cash", "type": "CASH",
     "money_amount": 5.84, "paid_at": "2020-06-23T08:35:47.047Z", "payment_details": None},
    {"payment_type_id": "77d2bf40-7b12-11ea-bc55-0242ac130003", "name": "Cash rounding",
     "type": "CASHROUNDING", "money_amount": 0.04, "paid_at": "2020-03-10T08:23:20.020Z",
     "payment_details": None},
]
GATEWAYS = ("WORLDPAY", "COINEY", "IZETTLE", "SUMUP", "TYRO", "CHECURITY", "SMARTPAY", "YOCO",
            "NICEPAY", "PAYGATE", "EZETAP", "FIRSTDATA", "SOFTBANK", "ONEPAY", "KICC", "MERCADOPAGO")


def pay(source_type, amount, **over) -> dict:
    return {"payment_type_id": f"pt-{source_type.lower()}", "name": source_type.title(),
            "type": source_type, "money_amount": amount, "paid_at": None, **over}


class PaymentMethodTests(unittest.TestCase):
    def test_every_documented_type_maps_without_guessing(self):
        self.assertEqual(loyverse.payment_method_for("CASH"), "cash")
        self.assertEqual(loyverse.payment_method_for("CHECK"), "check",
                         "a cheque is not a card and must not be reported as one")
        self.assertEqual(loyverse.payment_method_for("NONINTEGRATEDCARD"), "card")
        for gateway in GATEWAYS:
            self.assertEqual(loyverse.payment_method_for(gateway), "card", gateway)
        self.assertEqual(loyverse.payment_method_for("OTHER"), "other",
                         "a merchant-defined type states a name, not a nature")
        self.assertTrue(set(loyverse.PAYMENT_METHODS.values()) <= model.VALID_PAYMENTS)

    def test_a_type_the_reference_does_not_list_is_other_not_card(self):
        for unknown in ("SOMETHING_NEW", "", None, 7):
            self.assertEqual(loyverse.payment_method_for(unknown), "other", repr(unknown))

    def test_case_and_whitespace_follow_the_documented_value(self):
        self.assertEqual(loyverse.payment_method_for(" worldpay "), "card")

    def test_one_tender_decides_the_sale_method(self):
        self.assertEqual(loyverse._payment([pay("CASH", 5.84)]), "cash")
        self.assertEqual(loyverse._payment([pay("WORLDPAY", 5.84)]), "card")
        self.assertEqual(loyverse._payment([pay("CHECK", 5.84)]), "check")

    def test_rounding_never_decides_the_method(self):
        self.assertEqual(loyverse._payment(DOC_PAYMENTS), "cash")
        self.assertEqual(loyverse._payment([pay("CASHROUNDING", 0.04), pay("WORLDPAY", 9)]), "card")

    def test_two_tenders_of_the_same_method_are_that_method(self):
        self.assertEqual(loyverse._payment([pay("WORLDPAY", 5), pay("NONINTEGRATEDCARD", 3)]), "card",
                         "two card gateways are still a card sale")

    def test_a_split_across_methods_is_mixed_not_the_larger_half(self):
        self.assertEqual(loyverse._payment([pay("CASH", 2), pay("WORLDPAY", 98)]), "mixed")
        self.assertEqual(loyverse._payment([pay("CASH", 98), pay("WORLDPAY", 2)]), "mixed",
                         "the larger tender does not speak for the smaller one")
        self.assertEqual(loyverse._payment([pay("CASH", 5), pay("CHECK", 5)]), "mixed")

    def test_a_receipt_with_no_payment_line_claims_nothing(self):
        self.assertEqual(loyverse._payment([]), "unspecified")
        self.assertEqual(loyverse._payment(None), "unspecified")
        self.assertIn("unspecified", model.VALID_PAYMENTS)

    def test_a_zero_amount_tender_still_names_the_method(self):
        """A fully discounted receipt settles for nothing, but by a stated type."""
        self.assertEqual(loyverse._payment([pay("CASH", 0)]), "cash")

    def test_a_refunds_negative_amount_does_not_change_the_method(self):
        self.assertEqual(loyverse._payment([pay("WORLDPAY", -5.84)]), "card")


class BreakdownTests(unittest.TestCase):
    def test_every_tender_is_kept_with_its_source_identity(self):
        rows = loyverse.payment_breakdown(DOC_PAYMENTS)
        self.assertEqual(len(rows), 2, "the rounding line is kept, not dropped")
        self.assertEqual(rows[0], {"source_type": "CASH",
                                   "source_type_id": "42dd2a55-6f40-11ea-bde9-1269e7c5a22d",
                                   "source_name": "Cash", "method": "cash",
                                   "amount": Decimal("5.84"),
                                   "paid_at": dt.datetime(2020, 6, 23, 8, 35, 47, 47000, tzinfo=dt.timezone.utc)})
        self.assertIsNone(rows[1]["method"], "rounding is not a method")
        self.assertEqual(rows[1]["source_type"], "CASHROUNDING")

    def test_the_parts_still_add_up_to_what_was_tendered(self):
        rows = loyverse.payment_breakdown(DOC_PAYMENTS)
        self.assertEqual(sum(r["amount"] for r in rows), Decimal("5.88"))

    def test_a_split_payment_keeps_both_halves(self):
        rows = loyverse.payment_breakdown([pay("CASH", 2), pay("WORLDPAY", 98)])
        self.assertEqual([(r["method"], r["amount"]) for r in rows],
                         [("cash", Decimal("2")), ("card", Decimal("98"))])

    def test_a_missing_identifier_is_recorded_as_missing_not_invented(self):
        rows = loyverse.payment_breakdown([{"type": "CASH", "money_amount": 1}])
        self.assertIsNone(rows[0]["source_type_id"])
        self.assertIsNone(rows[0]["source_name"])
        self.assertEqual(rows[0]["method"], "cash")
        rows = loyverse.payment_breakdown([{"money_amount": 1}])
        self.assertIsNone(rows[0]["source_type"])
        self.assertEqual(rows[0]["method"], "other", "a tender with no stated type is not a card")

    def test_a_malformed_payment_is_reviewable_not_skipped(self):
        with self.assertRaises(model.InvalidEvent):
            loyverse.payment_breakdown(["cash"])

    def test_no_payments_means_no_rows(self):
        self.assertEqual(loyverse.payment_breakdown(None), [])
        self.assertEqual(loyverse.payment_breakdown([]), [])


class ReceiptPaymentTests(unittest.TestCase):
    def receipt(self, payments):
        from .test_loyverse import DOC_RECEIPT
        return {**DOC_RECEIPT, "payments": payments}

    def test_a_named_gateway_reports_that_method_on_the_sale(self):
        from .test_loyverse import STORES
        ev = loyverse.map_receipt(self.receipt([pay("WORLDPAY", 17.52)]), STORES)
        self.assertEqual(ev.payload.payment_method, "card")
        self.assertEqual(ev.payload.payments[0]["source_name"], "Worldpay")
        ev.validate()

    def test_a_cheque_receipt_is_not_a_card_receipt(self):
        from .test_loyverse import STORES
        ev = loyverse.map_receipt(self.receipt([pay("CHECK", 17.52)]), STORES)
        self.assertEqual(ev.payload.payment_method, "check")
        ev.validate()

    def test_the_breakdown_is_part_of_the_content_hash(self):
        """A receipt whose tenders changed is an update, not a duplicate."""
        from .test_loyverse import STORES
        one = loyverse.map_receipt(self.receipt([pay("CASH", 17.52)]), STORES)
        two = loyverse.map_receipt(self.receipt([pay("WORLDPAY", 17.52)]), STORES)
        same = loyverse.map_receipt(self.receipt([pay("CASH", 17.52)]), STORES)
        self.assertEqual(one.content_hash(), same.content_hash())
        self.assertNotEqual(one.content_hash(), two.content_hash())

    def test_a_source_that_reports_no_tenders_hashes_as_before(self):
        """The file import and the Lab report no payments; their hashes must not move."""
        sale = model.Sale(external_id="s1", invoice_number="s1",
                          occurred_at=dt.datetime(2020, 6, 23, tzinfo=dt.timezone.utc),
                          lines=[model.SaleLine(product=model.ProductRef(name="X"),
                                                quantity=Decimal("1"), unit_price=Decimal("10"))])
        self.assertNotIn("payments", sale.canonical())

    def test_the_totals_are_untouched_by_payment_mapping(self):
        from .test_loyverse import STORES
        plain = loyverse.map_receipt(self.receipt([pay("CASH", 17.52)]), STORES)
        split = loyverse.map_receipt(self.receipt([pay("CASH", 2), pay("WORLDPAY", 15.52)]), STORES)
        self.assertEqual(plain.payload.total(), split.payload.total())
        self.assertEqual(plain.payload.subtotal(), split.payload.subtotal())
        self.assertEqual((plain.payload.tax, plain.payload.discount),
                         (split.payload.tax, split.payload.discount))


class ImportRangeTests(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 22, 9, 30, tzinfo=dt.timezone.utc)

    def test_no_choice_keeps_the_historical_default(self):
        self.assertEqual(loyverse_oauth.import_start(None, None, now=self.NOW),
                         "2026-11-22T09:30:00.000Z")

    def test_a_chosen_number_of_months_reaches_back_at_least_that_far(self):
        """A month counts as 31 days, so a choice never falls short of what it says."""
        self.assertEqual(loyverse_oauth.import_start(1, None, now=self.NOW), "2026-11-21T09:30:00.000Z")
        self.assertEqual(loyverse_oauth.import_start(12, None, now=self.NOW), "2025-12-15T09:30:00.000Z")
        a_year_ago = self.NOW - dt.timedelta(days=365)
        self.assertLess(loyverse_oauth.import_start(12, None, now=self.NOW),
                        a_year_ago.strftime("%Y-%m-%dT%H:%M:%S.000Z"))

    def test_an_explicit_date_wins_and_keeps_the_documented_format(self):
        self.assertEqual(loyverse_oauth.import_start(1, "2026-06-01T00:00:00Z", now=self.NOW),
                         "2026-06-01T00:00:00.000Z")
        self.assertEqual(loyverse_oauth.import_start(None, "2026-06-01", now=self.NOW),
                         "2026-06-01T00:00:00.000Z", "a bare date is read as UTC")

    def test_a_future_start_is_clamped_to_now_not_accepted(self):
        self.assertEqual(loyverse_oauth.import_start(None, "2030-01-01T00:00:00Z", now=self.NOW),
                         "2026-12-22T09:30:00.000Z")

    def test_an_unreasonable_range_is_clamped_to_the_ceiling(self):
        far = loyverse_oauth.import_start(999, None, now=self.NOW)
        self.assertEqual(far, loyverse_oauth.import_start(loyverse_oauth.IMPORT_MONTHS_MAX, None, now=self.NOW))
        self.assertEqual(loyverse_oauth.import_start(None, "1999-01-01T00:00:00Z", now=self.NOW), far)

    def test_a_nonsense_range_is_refused_rather_than_guessed(self):
        for bad in (0, -3, "twelve", 1.5, True):
            with self.assertRaises(HTTPException, msg=repr(bad)):
                loyverse_oauth.import_start(bad, None, now=self.NOW)
        with self.assertRaises(HTTPException):
            loyverse_oauth.import_start(None, "not a date", now=self.NOW)

    def test_the_wizard_offers_only_ranges_the_server_accepts(self):
        for months in loyverse_oauth.IMPORT_MONTHS_CHOICES:
            self.assertLessEqual(months, loyverse_oauth.IMPORT_MONTHS_MAX)
            self.assertEqual(loyverse_oauth.import_start(months, None, now=self.NOW)[-1], "Z")


if __name__ == "__main__":
    unittest.main()
