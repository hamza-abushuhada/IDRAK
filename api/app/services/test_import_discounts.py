"""Discounts in an imported sales file: an item's discount comes off that item, and an invoice's comes off once."""
import unittest
from decimal import Decimal as D

from app.services.test_sales_money import import_sales, net_of

COLUMNS = {"Invoice": "invoice_number", "Date": "date", "Item": "product", "Qty": "quantity", "Price": "unit_price", "Cost": "cost",
           "Discount": "discount", "Total": "total"}
COSTS = {"Rice": "0.800", "Milk": "0.700", "Bread": "0.200", "Oil": "5.000"}


class Case(unittest.IsolatedAsyncioTestCase):
    async def bring(self, *lines, without=()):
        """Each line is item, quantity, price, discount and the total the file writes."""
        keep = [i for i, h in enumerate(COLUMNS) if h not in without]
        headers = [list(COLUMNS)[i] for i in keep]
        rows = [["X-1", "2026-12-28", item, qty, price, COSTS.get(item, "1.000"), off, total] for item, qty, price, off, total in lines]
        self.sales, self.items = await import_sales(headers, [[r[i] for i in keep] for r in rows], {h: COLUMNS[h] for h in headers})
        return self.sales

    def is_paid(self, total, discount, lines=None, sale=None):
        sale = sale or self.sales[0]
        self.assertEqual((sale["total"], sale["discount"]), (D(total), D(discount)))
        if lines:
            self.assertEqual([i["line_total"] for i in self.items if i["sale_id"] == sale["id"]], [D(x) for x in lines])

    def profit(self, sale):
        return sale["total"] - sum(D(str(i["unit_cost"])) * i["quantity"] for i in self.items if i["sale_id"] == sale["id"])


class AnItemsOwnDiscount(Case):
    async def test_on_a_later_line_is_not_lost(self):
        sale, = await self.bring(["Rice", "2", "1.250", "0", "2.500"], ["Milk", "2", "1.100", "0.300", "1.900"])
        self.is_paid("4.400", "0.300", ["2.500", "1.900"])
        self.assertEqual((sale["subtotal"], self.profit(sale)), (D("4.700"), D("1.400")))

    async def test_on_the_first_line_is_not_shared_with_the_others(self):
        await self.bring(["Milk", "3", "1.100", "0.200", "3.100"], ["Bread", "4", "0.350", "0", "1.400"])
        self.is_paid("4.500", "0.200", ["3.100", "1.400"])

    async def test_on_every_line(self):
        await self.bring(["Milk", "3", "1.100", "0.200", "3.100"], ["Rice", "2", "1.250", "0.500", "2.000"])
        self.is_paid("5.100", "0.700", ["3.100", "2.000"])

    async def test_the_same_amount_on_two_lines_counts_twice_when_the_totals_say_so(self):
        for totals in (("2.500", "3.500"), ("6.000", "6.000")):
            with self.subTest(totals):
                await self.bring(["Milk", "1", "3.000", "0.500", totals[0]], ["Rice", "1", "4.000", "0.500", totals[1]])
                self.is_paid("6.000", "1.000", ["2.500", "3.500"])

    async def test_with_the_receipts_total_on_every_line_or_no_total_at_all(self):
        for total, without in (("4.400", ()), ("", ("Total",))):
            with self.subTest(total):
                await self.bring(["Rice", "2", "1.250", "", total], ["Milk", "2", "1.100", "0.300", total], without=without)
                self.is_paid("4.400", "0.300", ["2.500", "1.900"])

    async def test_written_as_a_minus(self):
        await self.bring(["Rice", "2", "1.250", "0", "2.500"], ["Milk", "2", "1.100", "-0.300", "1.900"])
        self.is_paid("4.400", "0.300", ["2.500", "1.900"])

    async def test_tax_is_added_after_it(self):
        await self.bring(["Rice", "1", "10", "0", "11.600"], ["Milk", "1", "10", "1", "10.440"])
        self.is_paid("22.040", "1.000", ["10.000", "9.000"])

    async def test_each_line_has_its_own_tax_rate(self):
        await self.bring(["Rice", "1", "10", "0", "11.600"], ["Milk", "1", "10", "1", "9.360"])
        self.is_paid("20.960", "1.000", ["10.000", "9.000"])

    async def test_an_item_given_free(self):
        await self.bring(["Rice", "2", "1.250", "0", "2.500"], ["Milk", "2", "1.100", "2.200", "0"])
        self.is_paid("2.500", "2.200", ["2.500", "0.000"])

    async def test_the_parts_still_add_up_to_the_sale(self):
        sale, = await self.bring(["Milk", "3", "1.100", "0.200", "3.100"], ["Rice", "2", "1.250", "0.500", "2.000"])
        header, lines, _ = net_of(sale, self.items)
        self.assertEqual((header, lines), (D("5.100"), D("5.100")))


class TheInvoicesDiscount(Case):
    async def test_on_the_first_line_or_on_every_line_comes_off_once(self):
        for off in ("1.000", ""), ("1.000", "1.000"):
            for totals in (("6.500", "2.500"), ("8.000", "8.000"), ("", "")):
                with self.subTest(off=off, totals=totals):
                    await self.bring(["Oil", "1", "6.500", off[0], totals[0]], ["Rice", "2", "1.250", off[1], totals[1]])
                    self.is_paid("8.000", "1.000", ["6.500", "2.500"])

    async def test_on_the_last_line_and_larger_than_that_item(self):
        await self.bring(["Oil", "1", "6.500", "", "6.500"], ["Bread", "1", "0.350", "1.000", "0.350"])
        self.is_paid("5.850", "1.000", ["6.500", "0.350"])

    async def test_repeated_on_some_lines_when_the_total_shows_it_came_off_once(self):
        await self.bring(["Oil", "1", "6.500", "1.000", "8.350"], ["Rice", "2", "1.250", "1.000", "8.350"], ["Bread", "1", "0.350", "", "8.350"])
        self.is_paid("8.350", "1.000", ["6.500", "2.500", "0.350"])

    async def test_with_no_unit_price_only_the_first_line_is_read(self):
        await self.bring(["Rice", "2", "", "0", "2.500"], ["Milk", "2", "", "0.300", "1.900"], without=("Price",))
        self.is_paid("4.400", "0", ["2.500", "1.900"])


class APercentage(Case):
    async def test_comes_off_the_sale_as_before(self):
        await self.bring(["Rice", "1", "10", "5%", "9.500"], ["Milk", "1", "10", "10%", "9.000"])
        self.is_paid("18.500", "1.500", ["10.000", "10.000"])


class AReturn(Case):
    async def test_gives_back_what_was_paid(self):
        for off in ("0.300", "-0.300"):
            sale, = await self.bring(["Milk", "-2", "1.100", off, "-1.900"])
            self.is_paid("1.900", "0.300", ["1.900"])
            self.assertEqual((sale["status"], self.items[0]["quantity"], self.profit(sale)), ("returned", D("2"), D("0.500")))

    async def test_of_a_percentage(self):
        await self.bring(["Milk", "-2", "1.100", "10%", "-1.980"])
        self.is_paid("1.980", "0.220", ["1.980"])

    async def test_a_discount_its_total_does_not_show_is_not_taken_off(self):
        await self.bring(["Milk", "-2", "1.100", "0.300", "-2.200"])
        self.is_paid("2.200", "0", ["2.200"])

    async def test_beside_a_sale_each_keeps_its_own(self):
        sales = await self.bring(["Milk", "-1", "1.100", "0.100", "-1.000"], ["Rice", "2", "1.250", "0", "2.500"], ["Oil", "1", "6.500", "0.500", "6.000"])
        self.is_paid("1.000", "0.100", ["1.000"], next(s for s in sales if s["status"] == "returned"))
        self.is_paid("8.500", "0.500", ["2.500", "6.000"], next(s for s in sales if s["status"] == "completed"))
