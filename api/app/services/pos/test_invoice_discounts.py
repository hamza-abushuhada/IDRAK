import datetime as dt
import unittest
from decimal import Decimal as D

from app.services.pos.incoming import _sale
from app.services.pos.invoice_files import File, _group

COLUMNS = {"Invoice": "invoice_number", "Date": "date", "Item": "product", "Qty": "quantity", "Price": "unit_price",
           "Discount": "discount", "Total": "total"}


def read(*lines, total=True):
    """Each line is item, quantity, price, discount and the total the file writes."""
    headers = [h for h in COLUMNS if total or h != "Total"]
    file = File("day.csv", b"", dt.datetime(2026, 12, 29, tzinfo=dt.timezone.utc))
    rows = [["P-1", "2026-12-29", *line][:len(headers)] for line in lines]
    _group(file, {h: COLUMNS[h] for h in headers}, headers, rows, set())
    assert not file.problems, file.problems
    return file.invoices


def paid(invoice):
    return str(_sale(invoice, invoice.created_at, returned=invoice.returned).total())


def off(invoice):
    return [f"{i.discount:.3f}" for i in invoice.items], f"{invoice.discount:.3f}"


class LineDiscounts(unittest.TestCase):
    def test_a_discount_on_a_later_line_is_not_lost(self):
        sale, = read(["Rice", "2", "1.250", "0.000", "2.500"], ["Milk", "2", "1.100", "0.300", "1.900"])
        self.assertEqual((paid(sale), off(sale)), ("4.400", (["0.000", "0.300"], "0.000")))

    def test_a_discount_on_the_first_line_stays_on_its_own_item(self):
        sale, = read(["Milk", "3", "1.100", "0.200", "3.100"], ["Bread", "4", "0.350", "0.000", "1.400"])
        self.assertEqual((paid(sale), off(sale)), ("4.500", (["0.200", "0.000"], "0.000")))

    def test_every_line_has_its_own_discount(self):
        sale, = read(["Milk", "3", "1.100", "0.200", "3.100"], ["Rice", "2", "1.250", "0.500", "2.000"])
        self.assertEqual((paid(sale), off(sale)), ("5.100", (["0.200", "0.500"], "0.000")))

    def test_the_same_discount_on_two_lines_counts_twice_when_the_totals_say_so(self):
        sale, = read(["Milk", "1", "3.000", "0.500", "2.500"], ["Rice", "1", "4.000", "0.500", "3.500"])
        self.assertEqual((paid(sale), off(sale)), ("6.000", (["0.500", "0.500"], "0.000")))

    def test_a_file_without_totals_still_keeps_every_discount(self):
        sale, = read(["Rice", "2", "1.250", ""], ["Milk", "2", "1.100", "0.300"], total=False)
        self.assertEqual(paid(sale), "4.400")

    def test_a_discount_written_as_a_minus_is_taken_off(self):
        sale, = read(["Rice", "2", "1.250", "0", "2.500"], ["Milk", "2", "1.100", "-0.300", "1.900"])
        self.assertEqual(paid(sale), "4.400")

    def test_an_amount_added_after_the_discount_is_kept(self):
        sale, = read(["Rice", "1", "10", "0", "11.600"], ["Milk", "1", "10", "1", "10.440"])
        self.assertEqual((paid(sale), off(sale)), ("22.040", (["0.000", "1.000"], "0.000")))

    def test_a_percent_is_still_taken_off_its_own_line(self):
        sale, = read(["Rice", "1", "10", "0%", "10"], ["Milk", "1", "10", "10%", "9"])
        self.assertEqual((paid(sale), off(sale)), ("19.000", (["0.000", "1.000"], "0.000")))

    def test_goods_brought_back_are_refunded_at_what_was_paid_for_them(self):
        back, = read(["Milk", "-2", "1.100", "0.300", "-1.900"])
        self.assertEqual((back.returned, paid(back)), (True, "1.900"))


class InvoiceDiscounts(unittest.TestCase):
    def test_one_discount_repeated_on_every_line_is_taken_once(self):
        for totals in (("10", "20"), ("27", "27"), ("9", "18")):
            sale, = read(["Rice", "1", "10", "3", totals[0]], ["Oil", "1", "20", "3", totals[1]])
            self.assertEqual((paid(sale), off(sale)), ("27.000", (["0.000", "0.000"], "3.000")), totals)

    def test_one_discount_repeated_in_a_file_without_totals_is_taken_once(self):
        sale, = read(["Rice", "1", "10", "3"], ["Oil", "1", "20", "3"], total=False)
        self.assertEqual(paid(sale), "27.000")

    def test_one_discount_written_on_the_first_line_covers_the_invoice(self):
        sale, = read(["Rice", "1", "10", "3", "10"], ["Oil", "1", "20", "", "20"])
        self.assertEqual((paid(sale), off(sale)), ("27.000", (["0.000", "0.000"], "3.000")))

    def test_a_discount_larger_than_its_line_covers_the_invoice(self):
        sale, = read(["Oil", "1", "20", "", "20"], ["Bread", "1", "1", "3", "1"])
        self.assertEqual((paid(sale), off(sale)), ("18.000", (["0.000", "0.000"], "3.000")))

    def test_a_discount_never_makes_an_invoice_negative(self):
        sale, = read(["Rice", "1", "10", "30", "10"])
        self.assertEqual(paid(sale), "0.000")

    def test_a_refund_is_not_lowered_by_a_discount_its_total_does_not_show(self):
        back, = read(["Rice", "-1", "10", "3", "-10"])
        self.assertEqual(paid(back), "10.000")


if __name__ == "__main__":
    unittest.main()
