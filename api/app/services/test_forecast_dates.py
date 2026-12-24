"""Every "in N days" and "next 30 days" is counted from today, not from the last uploaded sale."""
import datetime as dt
import unittest
from unittest.mock import AsyncMock, patch

from app import db
from app.services import insights as I

TODAY = dt.date(2026, 12, 12)
LAST_SALE = dt.date(2026, 11, 30)


async def forecast(today=TODAY, horizon=90):
    db.cache_clear()
    rows = [{"d": (LAST_SALE - dt.timedelta(days=i)).isoformat(), "q": 10, "rev": 50} for i in range(60)]
    with patch.object(I, "today", return_value=today), patch.object(I, "data_end", new=AsyncMock(return_value=LAST_SALE)), \
            patch.object(db, "fetch", new=AsyncMock(return_value=rows)):
        return await I.forecast("org-dates", horizon=horizon)


class ForecastDates(unittest.IsolatedAsyncioTestCase):
    async def test_countdowns_start_today(self):
        r = await forecast()
        days = {e["d"]: e["in_days"] for e in r["events"]}
        self.assertEqual(days["2026-12-25"], 13)
        self.assertEqual(days["2027-02-08"], 58)
        self.assertEqual(r["ramadan_in_days"], 58)

    async def test_next_30_days_are_in_the_future_and_the_gap_is_not_skipped(self):
        r = await forecast()
        self.assertEqual(r["forecast"][0]["d"], "2026-12-01")
        self.assertEqual(r["forecast"][-1]["d"], (TODAY + dt.timedelta(days=90)).isoformat())
        ahead = [x["q"] for x in r["forecast"] if x["d"] > "2026-12-12"][:30]
        self.assertAlmostEqual(r["next30_qty"], sum(ahead), 0)
        self.assertEqual((r["today"], r["data_end"]), ("2026-12-12", "2026-11-30"))

    async def test_ramadan_is_now_while_it_lasts(self):
        self.assertEqual(I.ramadan_in_days(dt.date(2027, 2, 20)), 0)
        self.assertEqual(I.ramadan_in_days(dt.date(2027, 3, 10)), 324)

    async def test_more_returned_than_sold_is_nothing_selling_not_less_than_nothing(self):
        db.cache_clear()
        rows = [{"d": (LAST_SALE - dt.timedelta(days=i)).isoformat(), "q": -1 if i < 28 else 2, "rev": 5} for i in range(60)]
        with patch.object(I, "today", return_value=TODAY), patch.object(I, "data_end", new=AsyncMock(return_value=LAST_SALE)), \
                patch.object(db, "fetch", new=AsyncMock(return_value=rows)):
            r = await I.forecast("org-returns")
        self.assertTrue(r["sufficient"])
        self.assertEqual((r["avg_daily"], r["next30_qty"]), (0, 0))


    async def test_ramadan_uplift_ignores_the_weeks_before_the_next_ramadan(self):
        """10 a day before Ramadan 2026 and 20 during it is double, however quiet December is."""
        db.cache_clear()
        end, start = dt.date(2027, 1, 20), dt.date(2025, 12, 20)
        rows = []
        for i in range((end - start).days + 1):
            d = start + dt.timedelta(i)
            q = 20 if I.in_ramadan(d) else 10 if d < dt.date(2026, 2, 18) else 4
            rows.append({"d": d.isoformat(), "q": q, "rev": q})
        with patch.object(I, "today", return_value=end), patch.object(I, "data_end", new=AsyncMock(return_value=end)), \
                patch.object(db, "fetch", new=AsyncMock(return_value=rows)):
            r = await I.forecast("org-ramadan")
        self.assertEqual(r["uplift_ramadan"], 2.0)

    def test_a_month_lands_where_its_finished_days_point(self):
        day = dt.date(2026, 12, 24)
        with patch.object(I, "today", return_value=day):
            self.assertEqual(I.month_pace(2300, 0, day), 3100)          # 23 finished days, 100 a day
            self.assertEqual(I.month_pace(2350, 50, day), 3100)         # this morning's sales do not lift it
            self.assertEqual(I.month_pace(5000, 4000, day), 5000)       # never less than is already in
            self.assertAlmostEqual(I.month_pace(2000, 0, dt.date(2026, 12, 20)), 3100)   # an old import that stops on the 20th
        with patch.object(I, "today", return_value=dt.date(2026, 12, 1)):
            self.assertEqual(I.month_pace(100, 100, dt.date(2026, 12, 1)), 3100)

if __name__ == "__main__":
    unittest.main()
