"""Every action the API records has a name on the Audit log screen.

Without one the screen prints the code itself ("pos.catalog_sync"), which means nothing to a shop owner.
"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
PAGE = ROOT / "web/src/app/[locale]/app/settings/audit/page.tsx"


class AuditLabels(unittest.TestCase):
    def test_recorded_actions_are_named_in_both_languages(self):
        actions = {"pos.catalog_sync", "pos.inventory_sync"}   # built from the stream name in pos/pipeline.py
        for f in (ROOT / "api/app").rglob("*.py"):
            if not f.name.startswith("test_"):
                actions |= set(re.findall(r"""audit\([^"']*["']([a-z_]+\.[a-z_]+)["']""", f.read_text(encoding="utf-8")))
        self.assertGreater(len(actions), 30)
        named = {k for k, en, ar in re.findall(r'"([a-z_]+\.[a-z_]+)": \["([^"]+)", "([^"]+)"\]', PAGE.read_text(encoding="utf-8")) if en and ar}
        self.assertEqual(sorted(actions - named), [])

    def test_what_changed_is_named_in_both_languages_too(self):
        words = PAGE.read_text(encoding="utf-8").split("const WORDS", 1)[1].split("};", 1)[0]
        named = {k for k, en, ar in re.findall(r'(\w+): \["([^"]+)", "([^"]+)"\]', words)}
        seen = {"from", "to", "sales", "employees", "goals", "file", "rows", "role", "price", "cost", "imported", "updated", "skipped", "failed"}
        for f in (ROOT / "api/app").rglob("*.py"):
            if not f.name.startswith("test_"):
                seen |= set(re.findall(r"""audit\([^"']*["'][a-z_]+\.[a-z_]+["'],\s*["']([a-z_]+)["']""", f.read_text(encoding="utf-8")))
        self.assertGreater(len(seen), 24)
        self.assertEqual(sorted(seen - named), [])


if __name__ == "__main__":
    unittest.main()
