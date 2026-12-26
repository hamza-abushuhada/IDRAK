import io
import pathlib
import re
import unittest
import uuid
from unittest import mock

from app import db
from app.services import insights


ORG = str(uuid.uuid4())

SHRINKAGE_ROWS = [
    {"branch_id": "b1", "branch": "Khalda", "branch_ar": "خلدا", "name": "Tea", "name_ar": "شاي",
     "category": "Grocery", "category_ar": "بقالة", "expected": 120, "actual": 20, "loss": 200.0},
    {"branch_id": "b1", "branch": "Khalda", "branch_ar": "خلدا", "name": "Soap", "name_ar": "صابون",
     "category": "Care", "category_ar": "عناية", "expected": 60, "actual": 10, "loss": 150.0},
]


async def run_leaks(shrinkage_rows=()):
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
        _, seen = await run_leaks()
        self.assertEqual([s for s in seen if "recv as" in s], [],
                         "the purchases-minus-sales query still runs while the finding is off")

    async def test_real_rows_still_produce_nothing(self):
        out, _ = await run_leaks(SHRINKAGE_ROWS)
        self.assertEqual([f for f in out if f["kind"] == "shrinkage"], [])


class TheGateIsWhatHoldsItBack(unittest.IsolatedAsyncioTestCase):
    async def test_with_the_gate_open_the_rows_do_accuse_the_branch(self):
        with mock.patch.object(insights, "SHRINKAGE_ENABLED", True):
            out, seen = await run_leaks(SHRINKAGE_ROWS)
        self.assertTrue([s for s in seen if "recv as" in s], "the query did not run with the gate open")
        found = [f for f in out if f["kind"] == "shrinkage"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["amount_jod"], 350.0)
        self.assertIn("Khalda", found[0]["title"])


class TheFormulaDoubleCountsTheOpeningBalance(unittest.TestCase):
    OPENING, RECEIVED, SOLD = 63477, 452570, 117107

    def test_the_identity_holds_on_the_real_dataset(self):
        reported = (self.RECEIVED - self.SOLD) - self.OPENING
        true_closing = self.OPENING + self.RECEIVED - self.SOLD
        self.assertEqual(reported, 271986)
        self.assertEqual(true_closing, 398940)
        self.assertEqual(reported, true_closing - 2 * self.OPENING)

    def test_what_the_query_called_expected_is_just_unrecorded_movement(self):
        self.assertEqual(self.RECEIVED - self.SOLD, 335463)
        self.assertGreater(self.RECEIVED - self.SOLD, self.OPENING * 5)

    def test_a_merchant_with_no_opening_stock_is_the_only_safe_case(self):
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
        assign = re.search(r"\n\s*shr\s*=\s*(.+)", src)
        self.assertIsNotNone(assign, "the shrinkage fetch was renamed; update this guard")
        self.assertIn("SHRINKAGE_ENABLED", assign.group(1),
                      "the shrinkage query is no longer gated")

    def test_the_amount_is_not_annualised_in_a_circle(self):
        src = self._source("app/services/insights.py")
        self.assertNotIn("loss / 12", src,
                         "the service still spreads a cumulative loss over 12 months while "
                         "the page multiplies the monthly total by 12")
