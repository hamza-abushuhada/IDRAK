import re
import unittest
from pathlib import Path

from app.services.assistant import MOVED_SCREENS, SCREENS, elements_for, valid_path


class ValidPath(unittest.TestCase):
    def test_a_tab_of_a_merged_page_keeps_its_tab(self):
        for path in ("/app/insights?tab=forecast", "/app/sales?tab=whatsapp",
                     "/app/data?tab=connect", "/app/insights?tab=employees"):
            with self.subTest(path=path):
                self.assertEqual(valid_path(path), path)

    def test_a_merged_page_without_a_tab_is_its_default_tab(self):
        self.assertEqual(valid_path("/app/insights"), "/app/insights")
        self.assertEqual(valid_path("/app/insights?tab=leaks"), "/app/insights")

    def test_an_old_path_lands_on_the_screen_it_moved_to(self):
        for old, new in (("/app/goals", "/app"), ("/app/insights?tab=goals", "/app"),
                         ("/app/alerts", "/app/notifications?tab=rules"), ("/app/insights?tab=alerts", "/app/notifications?tab=rules"),
                         ("/app/operations", "/app/insights?tab=branches"), ("/app/branches", "/app/insights?tab=branches"),
                         ("/app/operations?tab=employees", "/app/insights?tab=employees"), ("/app/employees", "/app/insights?tab=employees"),
                         ("/app/products?tab=suppliers", "/app/suppliers"), ("/app/products?tab=reorder", "/app/reorder"), ("/app/integrations", "/app/data?tab=connect"),
                         ("/app/compliance", "/app/settings"), ("/app/insights/leaks", "/app/insights"),
                         ("/app/insights/reorder", "/app/reorder"), ("/app/insights/customers", "/app/customers"),
                         ("/app/products?tab=inventory", "/app/products"), ("/app/products?tab=basket", "/app/products")):
            with self.subTest(old=old):
                self.assertEqual(valid_path(old), new)

    def test_every_moved_screen_points_at_a_real_screen(self):
        for old, new in MOVED_SCREENS.items():
            with self.subTest(old=old):
                self.assertIn(new, SCREENS)
                self.assertNotIn(old, SCREENS, "a moved path must not also be a live screen")

    def test_a_query_that_is_not_a_known_tab_is_dropped(self):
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
        self.assertIn("reorder-suppliers", elements_for("/app/reorder"))
        self.assertIn("send-po-button", elements_for("/app/reorder"))
        self.assertIn("leaks-total", elements_for("/app/insights"))
        self.assertIn("employees-table", elements_for("/app/insights?tab=employees"))

    def test_a_screen_that_was_taken_away_is_not_offered(self):
        offered = {e for _, fields in SCREENS.values() for e in fields}
        for gone in ("sim-price", "sim-result", "basket-pairs", "heatmap", "category-mix", "compliance-score"):
            self.assertNotIn(gone, offered)

    def test_an_old_path_offers_the_new_screen_s_fields(self):
        self.assertIn("goal-progress", elements_for("/app/goals"))
        self.assertIn("suppliers-table", elements_for("/app/suppliers"))

    def test_the_reports_centre_offers_a_card_for_every_report(self):
        fields = elements_for("/app/reports")
        from .reports import SPECS
        for spec in SPECS:
            self.assertIn(f"report-card-{spec.id}", fields)
        self.assertIn("digest-button", fields)

    def test_an_open_report_offers_its_filters_and_its_export_menu(self):
        fields = elements_for("/app/reports?report=business_overview")
        self.assertIn("screen-filters", fields)
        self.assertIn("report-export", fields)


class ElementsExistInTheApp(unittest.TestCase):
    WEB = Path(__file__).resolve().parents[3] / "web" / "src"

    def _hooks(self) -> set[str]:
        found = set()
        for f in self.WEB.rglob("*.tsx"):
            for m in re.finditer(r'data-basira=(?:"([^"]+)"|\{`([^`$]*))', f.read_text(encoding="utf-8")):
                found.add(m.group(1) or m.group(2))
        return found

    def test_every_element_the_reports_centre_promises_is_in_the_page(self):
        hooks = self._hooks()
        if not hooks:
            self.skipTest("the web source is not beside the api in this checkout")
        promised = set(elements_for("/app/reports")) | set(
            elements_for("/app/reports?report=business_overview"))
        missing = {e for e in promised
                   if e not in hooks and not (e.startswith("report-card-") and "report-card-" in hooks)}
        self.assertFalse(missing, f"the assistant points at elements the page does not have: {missing}")


if __name__ == "__main__":
    unittest.main()
