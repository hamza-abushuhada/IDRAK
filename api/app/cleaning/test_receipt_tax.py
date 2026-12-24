"""The Tax column of a sales file. Run from api/: python -m unittest app.cleaning.test_receipt_tax"""
import unittest
from decimal import Decimal as D

from app.cleaning.receipt_tax import Line, Receipt, gap, has_tax, read


def one(goods, tax, total=None, gross=None):
    return Receipt(D(goods), [Line(D(gross or goods), tax, D(total) if total else None)])


class Reading(unittest.TestCase):
    def test_tax_added_on_top(self):
        self.assertEqual(read([one("9.000", "1.440", "10.440", gross="10.000")]), [(D("1.440"), "added")])

    def test_tax_inside_the_price(self):
        self.assertEqual(read([one("11.600", "1.600", "11.600")]), [(D("1.600"), "included")])

    def test_tax_inside_the_price_after_a_discount(self):
        self.assertEqual(read([one("10.440", "1.440", "10.440", gross="11.600")]), [(D("1.440"), "included")])

    def test_a_total_before_tax_is_still_tax_added(self):
        self.assertEqual(read([one("10.000", "1.600", "10.000")]), [(D("1.600"), "added")])

    def test_no_total_column_uses_the_rate(self):
        self.assertEqual(read([one("10.000", "1.600"), one("11.600", "1.600")]),
                         [(D("1.600"), "added"), (D("1.600"), "included")])

    def test_a_return_writes_its_tax_negative(self):
        self.assertEqual(read([one("5.800", "-0.800", "-5.800")]), [(D("0.800"), "included")])

    def test_rounded_to_piastres(self):
        # 3.35 with 16% inside is 0.46207; the till wrote 0.46.
        self.assertEqual(read([one("3.350", "0.46", "3.35")]), [(D("0.460"), "included")])

    def test_tax_on_each_line_is_summed(self):
        rc = Receipt(D("15.000"), [Line(D("10.000"), "1.600", D("11.600")), Line(D("5.000"), "0.800", D("5.800"))])
        self.assertEqual(read([rc]), [(D("2.400"), "added")])

    def test_the_receipts_tax_repeated_on_each_line_counts_once(self):
        rc = Receipt(D("17.400"), [Line(D("11.600"), "2.400", D("17.400")), Line(D("5.800"), "2.400", D("17.400"))])
        self.assertEqual(read([rc]), [(D("2.400"), "included")])

    def test_exempt_and_taxed_goods_together_follow_the_file(self):
        mixed = Receipt(D("13.600"), [Line(D("11.600"), "1.600", D("11.600")), Line(D("2.000"), "0", D("2.000"))])
        self.assertEqual(read([mixed]), [(D("1.600"), "included")])
        odd = one("13.600", "1.600", "13.600")  # the same basket on one summary row: no rate fits
        self.assertEqual(read([odd]), [None])
        self.assertEqual(read([odd, one("11.600", "1.600", "11.600")])[0], (D("1.600"), "included"))

    def test_a_file_that_disagrees_with_itself_decides_nothing(self):
        odd = one("13.600", "1.600", "13.600")
        self.assertIsNone(read([odd, one("11.600", "1.600", "11.600"), one("10.000", "1.600", "11.600")])[0])

    def test_equal_lines_are_unclear_alone_and_follow_the_file(self):
        def twins():  # 16% on each line, or 8% of the receipt written twice
            return Receipt(D("20.000"), [Line(D("10.000"), "1.600", D("10.000"))] * 2)
        clear = Receipt(D("15.000"), [Line(D("10.000"), "1.600", D("10.000")), Line(D("5.000"), "0.800", D("5.000"))])
        self.assertEqual(read([twins()]), [None])
        self.assertEqual(read([twins(), clear])[0], (D("3.200"), "added"))

    def test_a_total_nothing_explains_is_not_guessed(self):
        self.assertEqual(read([one("10.000", "1.600", "25.000")]), [None])

    def test_tax_as_a_rate_needs_the_total(self):
        self.assertEqual(read([one("10.000", "16%", "11.600")]), [(D("1.600"), "added")])
        self.assertEqual(read([one("11.600", "16%", "11.600")]), [(D("1.600"), "included")])
        self.assertEqual(read([one("11.600", "16%")]), [None])

    def test_tax_can_never_be_all_of_the_sale(self):
        self.assertEqual(read([one("1.000", "5.000", "6.000")]), [None])

    def test_zero_is_an_answer_and_an_empty_cell_is_not(self):
        lines = lambda *cells: [Line(D("5.000"), c, D("5.000")) for c in cells]
        self.assertIsNone(gap(lines("0")))
        self.assertIsNone(gap(lines("16%")))
        self.assertIsNone(gap(lines("-0.800")), "a return's tax is an amount")
        self.assertIsNone(gap(lines("0.800", None)), "one line of the receipt carries its tax")
        self.assertEqual(gap(lines(None, "", " - ")), "blank")
        self.assertEqual(gap(lines("0.800", "abc")), "garbled")
        self.assertEqual(gap(lines("160%")), "garbled")

    def test_no_tax_written(self):
        self.assertFalse(has_tax([Line(D("1"), None), Line(D("1"), "0"), Line(D("1"), "0%"), Line(D("1"), "n/a")]))


if __name__ == "__main__":
    unittest.main()
