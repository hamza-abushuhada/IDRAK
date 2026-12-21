"""Pure reconciliation decisions: the trailing window and what counts as stale.

No database, no network: `python -m unittest app.services.pos.test_reconcile`.
The wired behaviour is covered by test_reconcile_pg.
"""

import datetime as dt
import unittest
from decimal import Decimal

from . import model, reconcile

NOW = dt.datetime(2026, 6, 24, 12, tzinfo=dt.timezone.utc)


def _event(version="2"):
    sale = model.Sale("r1", "2-1008", NOW,
                      [model.SaleLine(model.ProductRef("Ice cream", external_id="p1"),
                                      Decimal(2), Decimal("8.76"))],
                      store_id="store")
    return model.Event(model.EVENT_SALE, "r1", NOW, sale, version=version)


class WindowTests(unittest.TestCase):
    def test_default_window_is_the_trailing_48_hours_in_utc(self):
        start, end = reconcile.window_for({}, NOW)
        self.assertEqual(end, NOW)
        self.assertEqual(start, NOW - dt.timedelta(hours=reconcile.DEFAULT_WINDOW_HOURS))
        self.assertEqual((start.tzinfo, end.tzinfo), (dt.timezone.utc, dt.timezone.utc))

    def test_window_is_configurable_and_bounded(self):
        self.assertEqual(reconcile.window_for({"reconcile_window_hours": 6}, NOW)[0],
                         NOW - dt.timedelta(hours=6))
        self.assertEqual(reconcile.window_for({"reconcile_window_hours": 10 ** 6}, NOW)[0],
                         NOW - dt.timedelta(hours=reconcile.MAX_WINDOW_HOURS))
        for bad in ("many", None, "", {}, 0):
            self.assertEqual(reconcile.window_for({"reconcile_window_hours": bad}, NOW)[0],
                             NOW - dt.timedelta(hours=reconcile.DEFAULT_WINDOW_HOURS),
                             "an unreadable or empty setting falls back to the default")
        self.assertEqual(reconcile.window_for({"reconcile_window_hours": -5}, NOW)[0],
                         NOW - dt.timedelta(hours=1), "a negative setting cannot invert the window")

    def test_window_never_reaches_before_the_import_floor(self):
        start, end = reconcile.window_for({"import_since": "2026-06-24T06:00:00.000Z"}, NOW)
        self.assertEqual((start.isoformat(), end), ("2026-06-24T06:00:00+00:00", NOW))
        # A floor older than the window does not widen it.
        self.assertEqual(reconcile.window_for({"import_since": "2020-01-01T00:00:00.000Z"}, NOW)[0],
                         NOW - dt.timedelta(hours=reconcile.DEFAULT_WINDOW_HOURS))
        self.assertEqual(reconcile.window_for({"import_since": "not a date"}, NOW)[0],
                         NOW - dt.timedelta(hours=reconcile.DEFAULT_WINDOW_HOURS))

    def test_a_naive_clock_is_read_as_utc(self):
        start, end = reconcile.window_for({}, dt.datetime(2026, 6, 24, 12).astimezone(dt.timezone.utc))
        self.assertEqual((end - start), dt.timedelta(hours=reconcile.DEFAULT_WINDOW_HOURS))


class StaleTests(unittest.TestCase):
    def test_the_same_fingerprint_is_current(self):
        ev = _event()
        self.assertFalse(reconcile._is_stale((ev.version_key(), ev.content_hash()), ev))

    def test_a_newer_version_with_a_different_fingerprint_is_stale(self):
        ev = _event(version="3")
        self.assertTrue(reconcile._is_stale(("2", "some-older-hash"), ev))

    def test_an_older_version_arriving_late_is_not_a_gap(self):
        ev = _event(version="2")
        self.assertFalse(reconcile._is_stale(("7", "some-other-hash"), ev))

    def test_a_receipt_stored_before_identifiers_existed_is_current(self):
        """The import skips these, so reconciliation must not report them forever."""
        ev = _event()
        self.assertFalse(reconcile._is_stale((ev.version_key(), ev.content_hash(legacy_receipt=True)), ev))


if __name__ == "__main__":
    unittest.main()
