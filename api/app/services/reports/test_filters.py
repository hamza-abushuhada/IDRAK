"""The period vocabulary: the dates a report says it covers.

Every figure in the Reports Centre is scoped by what `resolve()` returns, and
the same three dates are printed on the screen, in the PDF header and in the
first rows of the CSV. If a preset resolves to the wrong window, nothing else
in the centre can be right, so these run with no database at all.
"""

import asyncio
import datetime as dt
import unittest
from unittest import mock

from fastapi import HTTPException

from . import filters as F

ANCHOR = dt.date(2026, 12, 18)       # a Friday


def resolve(**kw):
    with mock.patch.object(F.I, "window_end", lambda org_id: _val(ANCHOR)):
        return asyncio.run(F.resolve("org", **kw))


async def _val(v):
    return v


class Presets(unittest.TestCase):
    def test_today_and_yesterday_are_single_days(self):
        f = resolve(preset="today")
        self.assertEqual((f.period.start, f.period.end, f.period.days), (ANCHOR, ANCHOR, 1))
        f = resolve(preset="yesterday")
        y = ANCHOR - dt.timedelta(days=1)
        self.assertEqual((f.period.start, f.period.end, f.period.days), (y, y, 1))

    def test_last_7_includes_today(self):
        """"Last 7 days" is 7 days, today among them — not 7 days before today."""
        f = resolve(preset="last_7")
        self.assertEqual(f.period.days, 7)
        self.assertEqual(f.period.end, ANCHOR)
        self.assertEqual(f.period.start, dt.date(2026, 12, 12))

    def test_last_30_includes_today(self):
        f = resolve(preset="last_30")
        self.assertEqual(f.period.days, 30)
        self.assertEqual((f.period.start, f.period.end), (dt.date(2026, 11, 19), ANCHOR))

    def test_this_month_runs_to_the_anchor_not_the_month_end(self):
        """A month in progress must not claim days that have not happened."""
        f = resolve(preset="this_month")
        self.assertEqual((f.period.start, f.period.end), (dt.date(2026, 12, 1), ANCHOR))

    def test_last_month_is_the_whole_previous_month(self):
        f = resolve(preset="last_month")
        self.assertEqual((f.period.start, f.period.end), (dt.date(2026, 11, 1), dt.date(2026, 11, 30)))

    def test_this_year_starts_in_january(self):
        f = resolve(preset="this_year")
        self.assertEqual((f.period.start, f.period.end), (dt.date(2026, 1, 1), ANCHOR))

    def test_custom_needs_both_ends(self):
        with self.assertRaises(HTTPException):
            resolve(preset="custom", start=dt.date(2026, 1, 1))

    def test_custom_dates_are_put_in_order(self):
        f = resolve(preset="custom", start=dt.date(2026, 3, 1), end=dt.date(2026, 2, 1))
        self.assertEqual((f.period.start, f.period.end), (dt.date(2026, 2, 1), dt.date(2026, 3, 1)))

    def test_an_unbounded_period_is_refused(self):
        with self.assertRaises(HTTPException):
            resolve(preset="custom", start=dt.date(1990, 1, 1), end=ANCHOR)

    def test_an_unknown_preset_is_refused(self):
        with self.assertRaises(HTTPException):
            resolve(preset="since_the_beginning")


class Comparison(unittest.TestCase):
    def test_previous_period_is_the_same_length_and_abuts(self):
        f = resolve(preset="last_30", compare="previous")
        self.assertEqual(f.prev.days, f.period.days)
        self.assertEqual(f.prev.end, f.period.start - dt.timedelta(days=1))

    def test_last_year_keeps_the_calendar_dates(self):
        f = resolve(preset="last_30", compare="year")
        self.assertEqual(f.prev.start, dt.date(2025, 11, 19))
        self.assertEqual(f.prev.end, dt.date(2025, 12, 18))

    def test_29_february_falls_back_to_the_28th(self):
        """Comparing a leap day against a year with none must not raise."""
        f = resolve(preset="custom", start=dt.date(2028, 2, 29), end=dt.date(2028, 3, 5), compare="year")
        self.assertEqual(f.prev.start, dt.date(2027, 2, 28))

    def test_no_comparison_resolves_to_nothing(self):
        self.assertIsNone(resolve(preset="last_7", compare="none").prev)


class Delta(unittest.TestCase):
    def test_a_zero_basis_has_no_percentage(self):
        """Growth from nothing is not 100% and not infinite — it is unanswerable."""
        self.assertIsNone(F.delta_pct(500, 0))
        self.assertIsNone(F.delta_pct(500, None))
        self.assertIsNone(F.delta_pct(None, 500))

    def test_a_fall_is_negative_and_a_rise_positive(self):
        self.assertEqual(F.delta_pct(80, 100), -20.0)
        self.assertEqual(F.delta_pct(120, 100), 20.0)

    def test_a_negative_basis_keeps_the_direction_of_the_change(self):
        """Returns can push a figure below zero; improving from -100 to -50 is a rise."""
        self.assertEqual(F.delta_pct(-50, -100), 50.0)

    def test_no_change_is_never_minus_zero(self):
        self.assertEqual(str(F.delta_pct(100.0001, 100)), "0.0")


if __name__ == "__main__":
    unittest.main()
