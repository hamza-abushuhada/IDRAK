import io
import pathlib
import unittest
import uuid
from decimal import Decimal
from unittest import mock

D = Decimal
ORG = str(uuid.uuid4())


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
        start = src.find(" end margin,")
        self.assertGreater(start, 0, "the margin column was renamed; update this guard")
        col = src[max(0, start - 400):start]
        self.assertIn("margin30", col,
                      "the products list computes margin from the price list again; realised "
                      "profit and revenue are already in the same query (salesnet.LINE_PROFIT).")
