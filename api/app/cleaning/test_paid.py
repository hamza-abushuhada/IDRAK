import unittest
from decimal import Decimal as D

from app.cleaning.paid import Line, Receipt, read


def receipt(goods, *lines, shared=False):
    return Receipt(D(goods), [Line(D(g), None if t is None else D(t)) for g, t in lines], shared)


class WhatWasPaid(unittest.TestCase):
    def paid(self, *receipts):
        return [str(a) for a in read(list(receipts))]

    def test_the_goods_when_the_file_writes_no_total(self):
        self.assertEqual(self.paid(receipt("11.6", ("11.6", None))), ["11.6"])

    def test_a_total_that_adds_something_at_the_till_is_what_was_paid(self):
        self.assertEqual(self.paid(receipt("10", ("10", "11.6")), receipt("9", ("10", "10.44"))), ["11.6", "10.44"])

    def test_the_receipt_total_repeated_on_each_line_is_counted_once(self):
        self.assertEqual(self.paid(receipt("30", ("10", "34.8"), ("20", "34.8"))), ["34.8"])

    def test_two_equal_line_totals_are_two_amounts(self):
        self.assertEqual(self.paid(receipt("20", ("10", "11.6"), ("10", "11.6"))), ["23.2"])

    def test_a_total_from_before_the_discount_is_not_what_was_paid(self):
        self.assertEqual(self.paid(receipt("9", ("10", "10"))), ["9"])

    def test_a_total_far_from_the_goods_is_not_believed(self):
        self.assertEqual(self.paid(receipt("10", ("10", "100")), receipt("10", ("10", "3"))), ["10", "10"])

    def test_a_receipt_with_a_return_in_it_never_takes_the_shared_total(self):
        self.assertEqual(self.paid(receipt("20", ("10", "14"), ("10", "14"), shared=True)), ["20"])


if __name__ == "__main__":
    unittest.main()
