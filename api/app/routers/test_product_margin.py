"""A product's margin is what it actually earned, not what the price list says.

Run from api/:  python -m unittest app.routers.test_product_margin

The products list showed (price − cost) / price from the catalogue. Both of
those are today's figures: `cost` is overwritten by every purchase import
(data.py updates products.cost), and `price` is the current shelf price. So the
column described a sale that may never have happened, while the revenue and
profit columns beside it — fixed by A1 and A2 — described the real ones. In
semifinal a top-ten product read 25.9% next to a realised 30.5%.

A product that has not sold in the window has no realised margin. There the
catalogue figure is the only one available and is still worth showing, so it
stays as a labelled fallback rather than a blank: the API says which of the two
it returned.
"""

import io
import pathlib
import unittest
import uuid
from decimal import Decimal
from unittest import mock

from app.services import salesnet as N

D = Decimal
ORG = str(uuid.uuid4())


class TheRealisedMargin(unittest.TestCase):
    def test_it_is_profit_over_revenue_as_a_percentage(self):
        self.assertEqual(N.realised_margin_pct(D("30.500"), D("100.000")), D("30.5"))

    def test_a_product_that_did_not_sell_has_no_realised_margin(self):
        """Not zero, not a guess — absent. The caller falls back to the catalogue."""
        self.assertIsNone(N.realised_margin_pct(D("0"), D("0")))
        self.assertIsNone(N.realised_margin_pct(None, None))

    def test_revenue_wiped_out_by_returns_gives_no_margin_either(self):
        """Net revenue of zero or less cannot carry a percentage."""
        self.assertIsNone(N.realised_margin_pct(D("-5.000"), D("0.000")))
        self.assertIsNone(N.realised_margin_pct(D("-5.000"), D("-2.000")))

    def test_a_loss_is_reported_as_a_negative_margin(self):
        self.assertEqual(N.realised_margin_pct(D("-25.000"), D("100.000")), D("-25.0"))

    def test_it_rounds_half_up_to_one_decimal_like_the_page(self):
        self.assertEqual(N.realised_margin_pct(D("12.345"), D("100.000")), D("12.3"))
        self.assertEqual(N.realised_margin_pct(D("12.350"), D("100.000")), D("12.4"))


class TheCatalogueMargin(unittest.TestCase):
    def test_it_is_price_minus_cost_over_price(self):
        self.assertEqual(N.catalogue_margin_pct(D("2.077"), D("1.689")), D("18.7"))

    def test_a_product_with_no_selling_price_has_none(self):
        """A raw material or an ingredient is not sold, so it has no margin."""
        self.assertIsNone(N.catalogue_margin_pct(D("0"), D("1.500")))
        self.assertIsNone(N.catalogue_margin_pct(None, D("1.500")))


class TheTwoDisagreeWhenCostMoved(unittest.TestCase):
    """The defect, in numbers. 100 units sold at 10.000 when the cost was 7.000;
    then the supplier raised it and a purchase import wrote 8.500 onto the
    product. The catalogue now says 15.0%; the sales earned 30.0%."""

    SOLD_QTY, SOLD_PRICE, COST_THEN = D("100"), D("10.000"), D("7.000")
    COST_NOW, PRICE_NOW = D("8.500"), D("10.000")

    def setUp(self):
        self.revenue = self.SOLD_QTY * self.SOLD_PRICE
        self.profit = self.revenue - self.SOLD_QTY * self.COST_THEN

    def test_the_realised_margin_reads_the_cost_on_the_sale(self):
        self.assertEqual(N.realised_margin_pct(self.profit, self.revenue), D("30.0"))

    def test_the_catalogue_margin_reads_todays_cost(self):
        self.assertEqual(N.catalogue_margin_pct(self.PRICE_NOW, self.COST_NOW), D("15.0"))

    def test_so_the_catalogue_understates_what_the_product_earned(self):
        self.assertLess(N.catalogue_margin_pct(self.PRICE_NOW, self.COST_NOW),
                        N.realised_margin_pct(self.profit, self.revenue))


class TheProductsQueryFollowsIt(unittest.IsolatedAsyncioTestCase):
    async def _sql(self):
        import types
        from app import db
        from app.routers import workspace
        ctx = types.SimpleNamespace(org_id=ORG, role="owner",
                                    user=types.SimpleNamespace(id=str(uuid.uuid4())), can=lambda p: True)
        seen: list[str] = []

        async def grab(sql, *a):
            seen.append(sql)
            return []

        async def grab_one(sql, *a):
            seen.append(sql)
            return None

        with mock.patch.object(db, "fetch", grab), mock.patch.object(db, "fetchrow", grab_one), \
                mock.patch.object(db, "fetchval", grab_one), mock.patch.object(db, "cache_get", lambda *a: None), \
                mock.patch.object(db, "cache_set", lambda k, v: v):
            try:
                await workspace.products(ctx=ctx)
            except Exception:
                pass
        return next(s for s in seen if " margin" in s)

    async def test_the_margin_comes_from_the_realised_profit_and_revenue(self):
        sql = await self._sql()
        self.assertIn("sold.margin30", sql.split(" end margin,")[0].rsplit("case when", 1)[-1],
                      "the margin column still ignores the realised profit")

    async def test_it_says_which_of_the_two_it_returned(self):
        sql = await self._sql()
        self.assertIn("margin_realised", sql,
                      "the API must say whether the margin is measured or from the price list")

    async def test_the_sql_is_balanced(self):
        sql = await self._sql()
        self.assertEqual(sql.count("("), sql.count(")"), f"unbalanced parentheses:\n{sql}")


class NobodyPutsTheCatalogueBack(unittest.TestCase):
    def test_the_catalogue_margin_is_only_a_fallback(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        with io.open(root / "app/routers/workspace.py", encoding="utf-8") as f:
            src = f.read().replace("\n", " ")
        # The old column: price/cost with nothing in front of it deciding when.
        start = src.find(" end margin,")
        self.assertGreater(start, 0, "the margin column was renamed; update this guard")
        col = src[max(0, start - 400):start]
        self.assertIn("margin30", col,
                      "the products list computes margin from the price list again; realised "
                      "profit and revenue are already in the same query (salesnet.LINE_PROFIT).")
