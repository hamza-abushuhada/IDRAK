"""What the connector catalogue is allowed to claim.

A merchant inspecting production found both real connectors reported as
`status: coming_soon`, `is_implemented: false`, `inventory: false`, and a wizard
that said online stores could not be connected from this deployment — while the
connectors were built, configured and working. Every one of those claims came
from a column somebody had to remember to update, and the migrations that
introduced Loyverse and WooCommerce could not update them, because they wrote
ON CONFLICT DO NOTHING against rows that already existed.

These tests fix the shape of the answer, not the contents of a table: the
catalogue is derived, so a stale row cannot hide a working connector and a
seeded flag cannot promise one this deployment is not configured for.
"""

import unittest
from unittest.mock import AsyncMock, patch

from app import db
from app.routers import integrations as mod
from app.services.pos import loyverse_oauth, pairing, registry, woocommerce_auth


def ctx(org="org-1", support=False):
    class C:
        org_id = org

        class user:
            id = "user-1"
            email = "someone@example.org"
            is_super_admin = support
    return C()


ROWS = [
    {"code": "demo", "name": "Demo POS", "name_ar": None, "category": "demo", "status": "demo",
     "is_implemented": True, "capabilities": {}, "description": None, "description_ar": None, "sort": 1},
    {"code": "lab_pos", "name": "Lab POS", "name_ar": None, "category": "cloud_api", "status": "available",
     "is_implemented": True, "capabilities": {}, "description": None, "description_ar": None, "sort": 5},
    {"code": "cloud_api", "name": "Cloud POS", "name_ar": None, "category": "cloud_api",
     "status": "coming_soon", "is_implemented": False, "capabilities": {}, "description": None,
     "description_ar": None, "sort": 10},
    # Exactly as production had them: stale, and wrong in three ways at once.
    {"code": "loyverse", "name": "Loyverse POS", "name_ar": None, "category": "cloud_api",
     "status": "coming_soon", "is_implemented": False,
     "capabilities": {"inventory": False, "initial_import": True}, "description": None,
     "description_ar": None, "sort": 40},
    {"code": "woocommerce", "name": "WooCommerce", "name_ar": None, "category": "cloud_api",
     "status": "coming_soon", "is_implemented": False,
     "capabilities": {"inventory": False, "webhook": False}, "description": None,
     "description_ar": None, "sort": 50},
]


def _catalog(*, loyverse=True, woo=True, lab=True, support=False, **kw):
    with patch.object(db, "fetch", AsyncMock(return_value=[dict(r) for r in ROWS])), \
            patch.object(loyverse_oauth, "available", lambda: loyverse), \
            patch.object(woocommerce_auth, "available", lambda: woo), \
            patch.object(pairing, "linking_available", lambda: lab):
        import asyncio
        return asyncio.run(mod.providers(ctx=ctx(support=support), **kw))


class AStaleRowCannotHideAWorkingConnector(unittest.TestCase):

    def test_an_implemented_and_configured_provider_is_available(self):
        by_code = {p["code"]: p for p in _catalog()}
        for code in ("loyverse", "woocommerce"):
            self.assertEqual(by_code[code]["status"], "available", code)
            self.assertTrue(by_code[code]["is_implemented"], code)

    def test_capabilities_come_from_the_adapter_not_the_row(self):
        """The row said Loyverse keeps no stock; migration 025 gave it authority over stock."""
        by_code = {p["code"]: p for p in _catalog()}
        self.assertTrue(by_code["loyverse"]["capabilities"]["inventory"])
        self.assertTrue(by_code["woocommerce"]["capabilities"]["webhook"])
        self.assertEqual(by_code["loyverse"]["capabilities"],
                         registry.capabilities("loyverse"))


class ASeededFlagCannotPromiseWhatTheBuildCannotDo(unittest.TestCase):

    def test_an_unconfigured_deployment_reports_coming_soon(self):
        """Honest in the other direction: no credentials here, so no promise here."""
        by_code = {p["code"]: p for p in _catalog(loyverse=False, woo=False)}
        self.assertEqual(by_code["loyverse"]["status"], "coming_soon")
        self.assertEqual(by_code["woocommerce"]["status"], "coming_soon")
        # Still implemented — the code exists; it is this server that is not set up.
        self.assertTrue(by_code["loyverse"]["is_implemented"])

    def test_a_provider_with_no_adapter_stays_coming_soon(self):
        by_code = {p["code"]: p for p in _catalog()}
        self.assertEqual(by_code["cloud_api"]["status"], "coming_soon")
        self.assertFalse(by_code["cloud_api"]["is_implemented"])


class InternalToolingDoesNotReachAMerchant(unittest.TestCase):

    def test_test_connectors_are_left_out_by_default(self):
        codes = {p["code"] for p in _catalog()}
        self.assertNotIn("demo", codes)
        self.assertNotIn("lab_pos", codes)
        self.assertIn("loyverse", codes)

    def test_an_operator_can_ask_for_them_and_they_are_marked(self):
        by_code = {p["code"]: p for p in _catalog(include_internal=True, support=True)}
        self.assertTrue(by_code["demo"]["internal"])
        self.assertTrue(by_code["lab_pos"]["internal"])
        self.assertFalse(by_code["loyverse"]["internal"])

    def test_the_set_is_a_property_of_the_connector_not_of_an_organization(self):
        """No organization id anywhere near it, so every tenant gets one answer."""
        self.assertEqual(registry.INTERNAL, frozenset({"demo", "lab_pos", "lab_web"}))
        for code in registry.INTERNAL:
            self.assertTrue(registry.is_internal(code))
        self.assertFalse(registry.is_internal("loyverse"))
        self.assertFalse(registry.is_internal("woocommerce"))


class TheTwoSurfacesCannotDisagree(unittest.TestCase):
    """/status said available while /providers said coming soon. One function now."""

    def test_status_and_the_catalogue_read_the_same_gate(self):
        import asyncio
        for loyverse, woo in ((True, True), (True, False), (False, True), (False, False)):
            with patch.object(db, "fetch", AsyncMock(return_value=[dict(r) for r in ROWS])), \
                    patch.object(loyverse_oauth, "available", lambda v=loyverse: v), \
                    patch.object(woocommerce_auth, "available", lambda v=woo: v), \
                    patch.object(pairing, "linking_available", lambda: False), \
                    patch.object(mod.store_key, "available_for", lambda _org: False), \
                    patch.object(mod, "auto_sync_active", lambda: False):
                status = asyncio.run(mod.integration_status(ctx=ctx()))
                catalog = {p["code"]: p for p in asyncio.run(mod.providers(ctx=ctx()))}
            self.assertEqual(status["loyverse_available"],
                             catalog["loyverse"]["status"] == "available")
            self.assertEqual(status["woocommerce_available"],
                             catalog["woocommerce"]["status"] == "available")


if __name__ == "__main__":
    unittest.main()
