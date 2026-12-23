"""Two things a merchant was shown that were not useful, and are now.

Run from api/:  python -m unittest app.services.test_returns_and_growth

The clothes shop in the acceptance set sends back 16% of gross sales. That is
its single largest money problem, and Money Leaks said nothing about it: there
was no returns detector at all. The figure was on the dashboard, so nothing was
hidden, but nothing turned it into a finding either.

The second is smaller and louder. A business whose history starts exactly one
year ago compares its year against a previous year that is nearly empty, and
the dashboard reported "+21,730%". That is arithmetically correct and tells the
merchant nothing; worse, it reads like an alarm.

Neither change touches a money formula. The returns detector is built from
salesnet's own expressions, and the growth guard only withholds a label.
"""

import io
import pathlib
import unittest

from . import insights

SRC = pathlib.Path(__file__).resolve().parent / "insights.py"


class GrowthRefusesAnEmptyComparison(unittest.TestCase):
    """_growth answers only when the two periods can honestly be compared."""

    def test_ordinary_growth_is_reported(self):
        self.assertEqual(insights._growth(150, 100), 50.0)
        self.assertEqual(insights._growth(80, 100), -20.0)

    def test_a_zero_base_has_no_percentage(self):
        self.assertIsNone(insights._growth(500, 0))

    def test_the_acceptance_case_is_no_longer_a_number(self):
        """792,900 against a two-day sliver of a previous year was +21,730%."""
        self.assertIsNone(insights._growth(792_900, 3_632))

    def test_a_hundredfold_jump_is_withheld(self):
        self.assertIsNone(insights._growth(10_000, 99))

    def test_just_under_a_hundredfold_still_answers(self):
        """The line has to fall somewhere, and it falls where it is documented."""
        self.assertEqual(insights._growth(10_000, 101), 9801.0)

    def test_a_negative_base_has_no_percentage(self):
        """"Profit rose 400%" from a loss is a sentence with no meaning."""
        self.assertIsNone(insights._growth(300, -100))

    def test_missing_current_value_is_not_invented(self):
        self.assertIsNone(insights._growth(None, 100))

    def test_a_fall_to_nothing_is_still_reported(self):
        """Suppression is only about an empty BASE. Collapsing to zero is real news."""
        self.assertEqual(insights._growth(0, 500), -100.0)


class BothDashboardComparisonsUseIt(unittest.TestCase):
    """The KPI deltas and the per-branch growth had the same flaw, so both move."""

    def setUp(self):
        self.src = io.open(SRC, encoding="utf-8").read()

    def test_no_raw_percentage_change_is_left_in_the_dashboard(self):
        self.assertNotIn("if prev[k] else None", self.src)
        self.assertNotIn('if b["prev_revenue"] else None', self.src)

    def test_both_call_the_guard(self):
        self.assertIn("return _growth(cur[k], prev[k])", self.src)
        self.assertIn('b["growth"] = _growth(b["revenue"], b["prev_revenue"])', self.src)


class ReturnsAreDetectedWithoutCallingThemATotalLoss(unittest.TestCase):
    """The detector exists, and it is built from the approved money contract."""

    def setUp(self):
        self.src = io.open(SRC, encoding="utf-8").read()
        start = self.src.index('ret = f"(s.status=')
        self.block = self.src[start:self.src.index("out.sort(", start)]

    def test_there_is_a_returns_finding(self):
        self.assertIn('_finding("returns"', self.block)

    def test_the_headline_is_profit_not_the_refund(self):
        """amount_jod drives severity and sorting. Refunded revenue there would
        rank a recoverable return above a genuine loss of the same size."""
        self.assertIn("profit_lost = r[\"profit_lost\"]", self.block)
        self.assertIn("sum(sm.profit)", self.block)
        self.assertIn("monthly = profit_lost / 3", self.block)
        self.assertIn('_finding("returns", "high" if monthly > 300 else "medium", monthly', self.block)

    def test_recovered_stock_is_measured_not_assumed(self):
        """The cost of what came back is read from the sale's own lines."""
        self.assertIn("{N.SALE_COGS}", self.block)

    def test_it_uses_the_approved_expressions(self):
        for expr in ("{N.NET_SALE}", "{N.COUNTED}", "{N.NET_LINE}", "{N.LINE_PROFIT}", "{N.LAB_FLIP}"):
            self.assertIn(expr, self.block)

    def test_the_merchant_is_told_both_numbers(self):
        """A merchant told only "JD 34,000 of returns" prices for a disaster
        that did not happen, so the refund and the recovery are both named."""
        self.assertIn("came back as stock you can sell again", self.block)
        self.assertIn("مش قيمة المرتجع", self.block)

    def test_products_and_branches_are_named(self):
        self.assertIn("from sale_items si join sales s", self.block)
        self.assertIn("join branches b on b.id=s.branch_id", self.block)

    def test_a_handful_of_returns_is_not_a_pattern(self):
        self.assertIn('r["ret_tx"] >= 5', self.block)

    def test_the_floor_is_a_named_constant(self):
        self.assertIn("rate >= RETURNS_FLOOR", self.block)
        self.assertEqual(insights.RETURNS_FLOOR, 0.05)

    def test_it_links_to_a_filter_the_page_really_has(self):
        """web sales/page.tsx reads `status` from the query string."""
        self.assertIn('"/app/sales?status=returned"', self.block)
        page = SRC.parents[3] / "web" / "src" / "app" / "[locale]" / "app" / "sales" / "page.tsx"
        if page.exists():
            self.assertIn('get("status")', io.open(page, encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()
