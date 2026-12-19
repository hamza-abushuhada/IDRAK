"""Which screen a path means, after the sidebar was cut to twelve entries.

Several screens became a tab of a merged page. navigate_to checks a path before
the browser ever sees it, so the check has to understand both spellings: the new
"?tab=" one, and the old path a model may still produce from habit. These tests
pin that down, and pin down that an arbitrary query is still dropped.
"""

import unittest

from app.services.assistant import MOVED_SCREENS, SCREENS, elements_for, valid_path


class ValidPath(unittest.TestCase):
    def test_a_tab_of_a_merged_page_keeps_its_tab(self):
        for path in ("/app/insights?tab=leaks", "/app/products?tab=reorder",
                     "/app/customers?tab=insights", "/app/operations?tab=employees"):
            with self.subTest(path=path):
                self.assertEqual(valid_path(path), path)

    def test_a_merged_page_without_a_tab_is_its_default_tab(self):
        self.assertEqual(valid_path("/app/insights"), "/app/insights")
        self.assertEqual(valid_path("/app/operations"), "/app/operations")

    def test_an_old_path_lands_on_the_screen_it_moved_to(self):
        # The same destinations web/next.config.ts redirects these to.
        self.assertEqual(valid_path("/app/goals"), "/app/insights?tab=goals")
        self.assertEqual(valid_path("/app/alerts"), "/app/insights?tab=alerts")
        # Branches is Operations' default tab, so no "?tab=" is needed.
        self.assertEqual(valid_path("/app/branches"), "/app/operations")
        self.assertEqual(valid_path("/app/employees"), "/app/operations?tab=employees")
        self.assertEqual(valid_path("/app/compliance"), "/app/settings/compliance")
        self.assertEqual(valid_path("/app/insights/leaks"), "/app/insights?tab=leaks")
        self.assertEqual(valid_path("/app/insights/reorder"), "/app/products?tab=reorder")
        self.assertEqual(valid_path("/app/insights/customers"), "/app/customers?tab=insights")

    def test_every_moved_screen_points_at_a_real_screen(self):
        for old, new in MOVED_SCREENS.items():
            with self.subTest(old=old):
                self.assertIn(new, SCREENS)
                self.assertNotIn(old, SCREENS, "a moved path must not also be a live screen")

    def test_a_query_that_is_not_a_known_tab_is_dropped(self):
        # Only the "?tab=" values listed in SCREENS survive, so nothing else in a
        # model's output reaches the browser's address bar.
        self.assertEqual(valid_path("/app/products?evil=1"), "/app/products")
        self.assertEqual(valid_path("/app/insights?tab=nope"), "/app/insights")

    def test_an_unknown_screen_is_still_refused(self):
        self.assertIsNone(valid_path("/app/nowhere"))
        self.assertIsNone(valid_path("/app/settings/secrets"))

    def test_a_product_id_still_resolves(self):
        p = "/app/products/0192f0aa-1111-4222-8333-444455556666"
        self.assertEqual(valid_path(p), p)


class Elements(unittest.TestCase):
    def test_a_tab_offers_its_own_fields(self):
        self.assertIn("reorder-suppliers", elements_for("/app/products?tab=reorder"))
        self.assertIn("send-po-button", elements_for("/app/products?tab=reorder"))
        self.assertIn("leaks-total", elements_for("/app/insights?tab=leaks"))
        self.assertIn("employees-table", elements_for("/app/operations?tab=employees"))

    def test_the_price_simulator_is_on_the_product_page(self):
        # It stopped being a screen of its own: it is a tool inside one product.
        fields = elements_for("/app/products/0192f0aa-1111-4222-8333-444455556666")
        self.assertIn("sim-price", fields)
        self.assertIn("sim-result", fields)

    def test_an_old_path_offers_the_new_screen_s_fields(self):
        self.assertIn("goals-list", elements_for("/app/goals"))
        self.assertIn("compliance-score", elements_for("/app/compliance"))


if __name__ == "__main__":
    unittest.main()
