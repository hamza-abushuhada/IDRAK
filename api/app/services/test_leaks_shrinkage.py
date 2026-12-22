"""The "missing stock" leak must not reach a merchant until it can be measured.

Run from api/:  python -m unittest app.services.test_leaks_shrinkage

The finding compared (every purchase ever received − every sale ever made)
against inventory_levels, a single stock count. Three things make that figure
meaningless on imported data:

  * the stock file IS the opening balance, and the formula assumes it is zero,
    so every unit the merchant already owned is reported as stolen;
  * inventory_levels never moves with a file-imported sale or purchase
    (data.py has the only write on that path), so "counted" is the same number
    the import wrote — there is no second count to compare against;
  * the amount was divided by 12 in the service and multiplied by 12 again in
    the page, so a cumulative figure was presented as an annual rate.

Measuring shrinkage needs two counts at two moments. The schema stores one
level per (branch, product) with no history, so it cannot be done at all yet.
These tests pin that the finding is off, and that the data — not an empty
fixture — is what would otherwise produce it.
"""

import io
import pathlib
import re
import unittest
import uuid
from unittest import mock

from app import db
from app.services import insights


ORG = str(uuid.uuid4())

# One branch, two items, 300 JD "missing" — comfortably over the 50 JD floor
# the finding uses, and over the 300 JD "high severity" line.
SHRINKAGE_ROWS = [
    {"branch_id": "b1", "branch": "Khalda", "branch_ar": "خلدا", "name": "Tea", "name_ar": "شاي",
     "category": "Grocery", "category_ar": "بقالة", "expected": 120, "actual": 20, "loss": 200.0},
    {"branch_id": "b1", "branch": "Khalda", "branch_ar": "خلدا", "name": "Soap", "name_ar": "صابون",
     "category": "Care", "category_ar": "عناية", "expected": 60, "actual": 10, "loss": 150.0},
]


async def run_leaks(shrinkage_rows=()):
    """Drive the real leaks() with empty data everywhere except, optionally, the
    shrinkage query. Returns (findings, every SQL statement it issued)."""
    seen: list[str] = []

    async def fetch(sql, *a):
        seen.append(sql)
        if "recv as" in sql and shrinkage_rows:
            return list(shrinkage_rows)
        return []

    async def fetchval(sql, *a):
        seen.append(sql)
        return "2026-12-16"

    async def fetchrow(sql, *a):
        # The returns detector asks for one row of totals. Nothing sold and
        # nothing returned, so it stays quiet and these tests keep measuring
        # only the shrinkage gate.
        seen.append(sql)
        return {"sold": 0, "refunded": 0, "recovered": 0, "tx": 0, "ret_tx": 0}

    with mock.patch.object(db, "fetch", fetch), mock.patch.object(db, "fetchval", fetchval), \
            mock.patch.object(db, "fetchrow", fetchrow), \
            mock.patch.object(db, "cache_get", lambda *a: None), \
            mock.patch.object(db, "cache_set", lambda k, v: v):
        out = await insights.leaks.__wrapped__(ORG)
    return out, seen


class TheFindingIsOff(unittest.IsolatedAsyncioTestCase):
    async def test_no_shrinkage_finding_is_returned(self):
        out, _ = await run_leaks()
        self.assertEqual([f for f in out if f["kind"] == "shrinkage"], [])

    async def test_the_query_is_not_even_issued(self):
        """Off means off: no cost to run it, and no chance of it leaking through
        another consumer (the weekly digest, the assistant, the dashboard)."""
        _, seen = await run_leaks()
        self.assertEqual([s for s in seen if "recv as" in s], [],
                         "the purchases-minus-sales query still runs while the finding is off")

    async def test_real_rows_still_produce_nothing(self):
        """Not vacuous: the same rows that used to accuse a branch of theft are
        fed in, and still nothing comes out."""
        out, _ = await run_leaks(SHRINKAGE_ROWS)
        self.assertEqual([f for f in out if f["kind"] == "shrinkage"], [])


class TheGateIsWhatHoldsItBack(unittest.IsolatedAsyncioTestCase):
    """Proves the fixture above is capable of producing the finding, so the
    three tests are measuring the gate and not an empty table."""

    async def test_with_the_gate_open_the_rows_do_accuse_the_branch(self):
        with mock.patch.object(insights, "SHRINKAGE_ENABLED", True):
            out, seen = await run_leaks(SHRINKAGE_ROWS)
        self.assertTrue([s for s in seen if "recv as" in s], "the query did not run with the gate open")
        found = [f for f in out if f["kind"] == "shrinkage"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["amount_jod"], 350.0)
        self.assertIn("Khalda", found[0]["title"])


class TheFormulaDoubleCountsTheOpeningBalance(unittest.TestCase):
    """Why no amount of tuning saves this query, in one identity.

    Write O for the units the stock file recorded, R for units received and S
    for units sold. The query calls (R − S) "expected" and inventory_levels
    "counted" — but on a file import inventory_levels never moved, so it still
    holds O. The opening balance is therefore dropped from one side of the
    comparison and sitting alone on the other:

        reported missing = (R − S) − O = (O + R − S) − 2·O

    i.e. the true closing stock less TWICE what the merchant started with. It is
    not a loss figure at all, and no floor or threshold changes that.

    The numbers below are the QA dataset's own, counted from the source CSVs
    (opening from 02_products_stock, received from 12_purchases, sold from the
    eight sales parts net of 11_returns).
    """

    OPENING, RECEIVED, SOLD = 63477, 452570, 117107

    def test_the_identity_holds_on_the_real_dataset(self):
        reported = (self.RECEIVED - self.SOLD) - self.OPENING
        true_closing = self.OPENING + self.RECEIVED - self.SOLD
        self.assertEqual(reported, 271986)
        self.assertEqual(true_closing, 398940)
        self.assertEqual(reported, true_closing - 2 * self.OPENING)

    def test_what_the_query_called_expected_is_just_unrecorded_movement(self):
        """335,463 units "expected" against a 63,477-unit count. The gap is
        every purchase and sale that inventory_levels never saw — the whole
        trading history — not stock that went missing."""
        self.assertEqual(self.RECEIVED - self.SOLD, 335463)
        self.assertGreater(self.RECEIVED - self.SOLD, self.OPENING * 5)

    def test_a_merchant_with_no_opening_stock_is_the_only_safe_case(self):
        """The one world where the old formula is right: a shop that started
        from zero and recorded every movement since. Nobody importing a stock
        file is in it — the file IS the opening balance."""
        o = 0
        self.assertEqual((self.RECEIVED - self.SOLD) - o, o + self.RECEIVED - self.SOLD)


class NobodyReintroducesIt(unittest.TestCase):
    def _source(self, rel):
        root = pathlib.Path(__file__).resolve().parents[2]
        with io.open(root / rel, encoding="utf-8") as f:
            return f.read()

    def test_the_query_stays_behind_the_gate(self):
        src = self._source("app/services/insights.py")
        self.assertIn("SHRINKAGE_ENABLED = False", src,
                      "the gate was removed or turned on; shrinkage still cannot be measured")
        # The fetch that builds it must be conditional on the gate, on its own line.
        assign = re.search(r"\n\s*shr\s*=\s*(.+)", src)
        self.assertIsNotNone(assign, "the shrinkage fetch was renamed; update this guard")
        self.assertIn("SHRINKAGE_ENABLED", assign.group(1),
                      "the shrinkage query is no longer gated")

    def test_the_amount_is_not_annualised_in_a_circle(self):
        """The service divided by 12 and the page multiplied by 12. Whichever
        way it is reported, only one of those may exist."""
        src = self._source("app/services/insights.py")
        self.assertNotIn("loss / 12", src,
                         "the service still spreads a cumulative loss over 12 months while "
                         "the page multiplies the monthly total by 12")
