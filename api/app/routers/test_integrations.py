"""HTTP regressions; mocked DB only, no lifespan/background sync or credentials."""
import inspect
from decimal import Decimal
import unittest
import os
from unittest.mock import AsyncMock, patch

from asyncpg import UndefinedTableError, UndefinedColumnError, InvalidColumnReferenceError
from fastapi.testclient import TestClient

from app import db
from app.auth import Ctx, User, org_ctx
from app.main import app
from app.config import settings
from app.routers import integrations as integrations_mod
from app.routers.integrations import _config_for
from app.services.pos.pipeline import build_adapter


class ConnectReadTests(unittest.TestCase):
    def setUp(self):
        self.ctx = Ctx(User("user", "user@example.org", None, False), "org", "cashier")
        app.dependency_overrides[org_ctx] = lambda: self.ctx
        self.pool_patch = patch.object(db, "init_pool", new_callable=AsyncMock)
        self.pool_patch.start()
        self.origin = settings.cors_origins[0]
        # Build middleware afresh with the test origin. Do not enter lifespan.
        app.middleware_stack = None
        self.client = TestClient(app, raise_server_exceptions=False)

    def tearDown(self):
        self.client.close()
        app.dependency_overrides.clear()
        self.pool_patch.stop()
        app.middleware_stack = None

    def test_schema_errors_are_readable_through_cors_without_sql_leak(self):
        for path in ("/integrations/providers", "/integrations/connections"):
            for error in (UndefinedTableError, UndefinedColumnError, InvalidColumnReferenceError):
                with self.subTest(path=path, error=error):
                    with patch.object(db, "fetch", new=AsyncMock(side_effect=error("private SQL"))):
                        response = self.client.get(path, headers={"Origin": self.origin})
                    self.assertEqual(response.status_code, 503)
                    self.assertEqual(response.headers["access-control-allow-origin"], self.origin)
                    self.assertEqual(response.json()["code"], "schema_not_ready")
                    self.assertIn("ar", response.json()["detail"])
                    self.assertNotIn("private SQL", response.text)

    def test_connections_query_is_tenant_scoped_and_empty_is_success(self):
        with patch.object(db, "fetch", new=AsyncMock(return_value=[])) as fetch:
            response = self.client.get("/integrations/connections")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])
        sql, org = fetch.call_args.args
        self.assertIn("c.org_id=$1", sql)
        self.assertEqual(org, self.ctx.org_id)

    def test_unauthenticated_read_still_rejected(self):
        app.dependency_overrides.clear()
        with patch.object(db, "fetch", new=AsyncMock()) as fetch:
            self.assertEqual(self.client.get("/integrations/connections").status_code, 401)
        fetch.assert_not_awaited()

    def test_cashier_cannot_start_sync(self):
        with patch.object(db, "fetchrow", new=AsyncMock()) as fetch:
            self.assertEqual(self.client.post("/integrations/connections/id/sync").status_code, 403)
        fetch.assert_not_awaited()

    def test_cashier_cannot_issue_or_redeem_pairing(self):
        from app.services.pos import pairing
        with patch.object(pairing, 'exchange_remote', new=AsyncMock()) as exchange:
            for path in ('/integrations/lab/pairing-intents', '/integrations/lab/pair', '/integrations/lab/authorize'):
                self.assertEqual(self.client.post(path, json={}).status_code, 403)
        exchange.assert_not_awaited()

    def test_remote_lab_configuration_requires_staging(self):
        env = {"IDRAK_LAB_BASE_URL": "https://isolated-lab.example.test",
               "IDRAK_LAB_ACCESS_PASSWORD": "temporary-password"}
        with patch.dict(os.environ, {**env, "IDRAK_ENVIRONMENT": "production"}):
            self.assertEqual(_config_for("lab_pos")["base_url"], "http://127.0.0.1:8765")
            adapter = build_adapter({"provider_code": "lab_pos", "config": {}}, "org")
            self.assertIsNone(adapter.authorization)
        with patch.dict(os.environ, {**env, "IDRAK_ENVIRONMENT": "staging"}):
            self.assertEqual(_config_for("lab_web")["base_url"], env["IDRAK_LAB_BASE_URL"])
            adapter = build_adapter({"provider_code": "lab_web", "config": {}}, "org")
            self.assertTrue(adapter.authorization.startswith("Basic "))


class ConnectGuardTests(unittest.TestCase):
    """Disconnected connections and unpaired Lab URLs must never reach a source."""
    def setUp(self):
        self.ctx = Ctx(User("user", "user@example.org", None, False), "org", "manager")
        app.dependency_overrides[org_ctx] = lambda: self.ctx
        self.pool_patch = patch.object(db, "init_pool", new_callable=AsyncMock)
        self.pool_patch.start()
        app.middleware_stack = None
        self.client = TestClient(app, raise_server_exceptions=False)

    def tearDown(self):
        self.client.close()
        app.dependency_overrides.clear()
        self.pool_patch.stop()
        app.middleware_stack = None

    def test_lab_authorize_returns_fragment_only_url_and_pair_accepts_state(self):
        from cryptography.fernet import Fernet
        from app.services.pos import pairing
        keys = {'IDRAK_LAB_PAIRING_KEY': 'unit-test-pairing-only-' + 'a' * 40, 'IDRAK_CONNECT_ENCRYPTION_KEY': Fernet.generate_key().decode()}
        with patch.dict(os.environ, keys), patch.object(db, "fetchrow", new=AsyncMock(return_value={"name": "Org", "name_ar": "مؤسسة"})):
            r = self.client.post("/integrations/lab/authorize", json={"locale": "ar"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["cache-control"], "no-store")
        body = r.json()
        self.assertTrue(body["authorize_url"].startswith(pairing.LAB_ORIGIN + "/connect#request="))
        self.assertEqual(set(body), {"authorize_url", "intent", "state", "expires_at"})
        with patch.object(pairing, "redeem", new=AsyncMock(return_value={"shop_id": "s", "name": "", "connections": []})) as redeem:
            ok = self.client.post("/integrations/lab/pair", json={"code": "c" * 43, "intent": "i", "state": "s" * 43})
            bad = self.client.post("/integrations/lab/pair", json={"code": "c" * 43, "intent": "i", "state": "s", "shop_id": "x"})
        self.assertEqual((ok.status_code, bad.status_code), (200, 400))
        self.assertEqual(redeem.await_args.args[3], "s" * 43)

    def test_test_connection_refuses_disconnected(self):
        from app.services.pos import pipeline
        row = {"id": "c1", "org_id": "org", "provider_code": "lab_pos", "status": "disconnected",
               "config": {"base_url": "https://idrak-connect-lab.vercel.app"}, "account_ref": "default"}
        with patch.object(db, "fetchrow", new=AsyncMock(return_value=row)), \
                patch.object(pipeline, "test_connection", new=AsyncMock()) as probe:
            response = self.client.post("/integrations/connections/c1/test")
        self.assertEqual(response.status_code, 409)
        probe.assert_not_awaited()

    def test_lab_connection_never_created_or_reactivated_without_approval_on_hosted(self):
        for env in ({"VERCEL": "1", "IDRAK_ENVIRONMENT": "staging", "IDRAK_LAB_BASE_URL": "https://idrak-connect-lab.vercel.app"},
                    {"VERCEL": "1"}):
            for code in ("lab_pos", "lab_web"):
                with patch.dict(os.environ, env), \
                        patch.object(db, "fetchrow", new=AsyncMock(return_value={"code": code, "is_implemented": True})) as read, \
                        patch.object(db, "execute", new=AsyncMock()) as write, patch.object(db, "fetchval", new=AsyncMock()) as insert:
                    response = self.client.post("/integrations/connections", json={"provider_code": code})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(read.await_count, 1, "no lookup of an existing connection to reactivate")
                write.assert_not_awaited(); insert.assert_not_awaited()

    def test_demo_pos_still_connects_and_reconnects_on_hosted(self):
        from app.routers import integrations
        provider = {"code": "demo", "is_implemented": True, "name": "Demo POS"}
        existing = {"id": "d1", "status": "disconnected"}
        conn = {"id": "d1", "provider_code": "demo", "status": "connected", "config": {"channel": "in_store", "auto_sync": False}}
        with patch.dict(os.environ, {"VERCEL": "1"}), \
                patch.object(db, "fetchrow", new=AsyncMock(side_effect=[provider, existing, conn])), \
                patch.object(db, "execute", new=AsyncMock()) as write, patch.object(db, "audit", new=AsyncMock()), \
                patch.object(integrations.pipeline, "run_sync", new=AsyncMock(return_value={"imported": 0})), \
                patch.object(integrations, "_detail", new=AsyncMock(return_value=conn)):
            response = self.client.post("/integrations/connections", json={"provider_code": "demo"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["reconnected"])
        self.assertIn("status='connected'", write.await_args.args[0])

    def test_status_reports_lab_linking_only_when_configured(self):
        from cryptography.fernet import Fernet
        keys = {"IDRAK_LAB_PAIRING_KEY": "unit-test-pairing-only-" + "a" * 40, "IDRAK_CONNECT_ENCRYPTION_KEY": Fernet.generate_key().decode()}
        with patch.dict(os.environ, keys):
            self.assertTrue(self.client.get("/integrations/status").json()["lab_linking"])
        with patch.dict(os.environ, {**keys, "IDRAK_LAB_PAIRING_KEY": ""}):
            self.assertFalse(self.client.get("/integrations/status").json()["lab_linking"])
        with patch.dict(os.environ, {**keys, "IDRAK_LAB_ORIGIN": "https://not-allowed.example.org"}):
            self.assertFalse(self.client.get("/integrations/status").json()["lab_linking"])

    def test_unpaired_lab_connection_refused_on_serverless(self):
        provider = {"code": "lab_pos", "is_implemented": True}
        with patch.dict(os.environ, {"VERCEL": "1", "IDRAK_ENVIRONMENT": "staging", "IDRAK_LAB_BASE_URL": ""}), \
                patch.object(db, "fetchrow", new=AsyncMock(return_value=provider)), \
                patch.object(db, "execute", new=AsyncMock()) as write:
            response = self.client.post("/integrations/connections", json={"provider_code": "lab_pos"})
        self.assertEqual(response.status_code, 400)
        write.assert_not_awaited()


class ConnectUiApiTests(unittest.TestCase):
    """Status reflects the real scheduler; responses hide internals; rename is scoped."""
    def setUp(self):
        self.pool_patch = patch.object(db, "init_pool", new_callable=AsyncMock)
        self.pool_patch.start()
        app.middleware_stack = None
        self.client = TestClient(app, raise_server_exceptions=False)
        self.row = {"id": "c1", "provider_code": "lab_pos", "account_ref": "shop-abc", "display_name": "Paired Lab lab_pos",
                    "status": "connected", "cursor": {"after": 5},
                    "config": {"paired_lab": True, "channel": "in_store", "auto_sync": True, "base_url": "https://lab.example.org",
                               "sales_adjust_inventory": False},
                    "provider_name": "IDRAK Lab", "provider_name_ar": None, "provider_category": "cloud_api", "open_errors": 0}

    def tearDown(self):
        self.client.close()
        app.dependency_overrides.clear()
        self.pool_patch.stop()
        app.middleware_stack = None

    def as_role(self, role, support=False):
        app.dependency_overrides[org_ctx] = lambda: Ctx(User("user", "user@example.org", None, support), "org", role)

    def _auto_sync_active(self):
        return self.client.get("/integrations/status").json()["auto_sync_active"]

    def test_status_reports_real_scheduler_state(self):
        self.as_role("cashier")
        from app.routers import integrations
        secret = "c" * 32
        # Serverless with nothing to drive the queue: the claim must stay false.
        with patch.object(integrations.db, "SERVERLESS", True), \
                patch.dict(os.environ, {"POS_AUTOSYNC": "1", "CRON_SECRET": ""}):
            self.assertFalse(self._auto_sync_active())
        with patch.object(integrations.db, "SERVERLESS", False), \
                patch.dict(os.environ, {"POS_AUTOSYNC": "0", "CRON_SECRET": ""}):
            self.assertFalse(self._auto_sync_active())
        with patch.object(integrations.db, "SERVERLESS", False), \
                patch.dict(os.environ, {"POS_AUTOSYNC": "1", "CRON_SECRET": ""}):
            self.assertTrue(self._auto_sync_active())

    def test_a_secret_alone_never_promises_automatic_sync(self):
        """A CRON_SECRET says an external scheduler COULD call in, not that one
        does. Until a run is observed, the UI must not promise automatic sync:
        a merchant who believes it stops checking, and stale data looks fine."""
        self.as_role("cashier")
        from app.routers import integrations
        with patch.object(integrations.db, "SERVERLESS", True), \
                patch.dict(os.environ, {"POS_AUTOSYNC": "1", "CRON_SECRET": "c" * 32}):
            self.assertFalse(self._auto_sync_active())

    def test_list_hides_internals_and_account_ref_for_non_managers(self):
        for role, sees_ref in (("cashier", False), ("manager", True)):
            self.as_role(role, support=True)
            with patch.object(db, "fetch", new=AsyncMock(return_value=[dict(self.row)])):
                # A Lab connection: asked for explicitly by support, because the merchant
                # list now leaves IDRAK's own test connectors out. What this
                # test is about — the cursor and account_ref — is unchanged.
                item = self.client.get("/integrations/connections?include_internal=1").json()[0]
            self.assertNotIn("cursor", item)
            self.assertEqual(item["config"], {"paired_lab": True, "channel": "in_store", "auto_sync": True})
            self.assertNotIn("lab.example.org", str(item))
            self.assertEqual("account_ref" in item, sees_ref, role)
            self.assertEqual(len(item["group_key"]), 16)
            self.assertNotIn("shop-abc", item["group_key"])

    def test_the_merchant_list_leaves_out_idraks_own_test_systems(self):
        """A commercial product does not offer a practice cashier beside a real till.

        The central organization's list showed Demo POS and the Connect Lab as
        though they were sales systems. They are left out now — and nothing is
        deleted: the row is still there, still syncs, still counts in every
        figure IDRAK reports, and an operator can still ask for it.
        """
        self.as_role("manager")
        rows = [dict(self.row, provider_code=code, id=f"c-{code}")
                for code in ("demo", "lab_pos", "lab_web", "loyverse", "woocommerce")]
        from app.services.pos import loyverse_oauth
        scopes = AsyncMock(return_value={"granted": [], "missing": [], "capabilities": {},
                                         "needs_reconsent": False})
        with patch.object(loyverse_oauth, "connection_scopes", new=scopes):
            with patch.object(db, "fetch", new=AsyncMock(return_value=[dict(r) for r in rows])):
                shown = {c["provider_code"] for c in self.client.get("/integrations/connections").json()}
            self.assertEqual(shown, {"loyverse", "woocommerce"})
            self.as_role("manager", support=True)
            with patch.object(db, "fetch", new=AsyncMock(return_value=[dict(r) for r in rows])):
                all_of_them = {c["provider_code"]
                               for c in self.client.get("/integrations/connections?include_internal=1").json()}
        self.assertEqual(len(all_of_them), 5)

    def test_rename_requires_manager_valid_name_and_own_org(self):
        self.as_role("cashier")
        self.assertEqual(self.client.patch("/integrations/connections/c1", json={"display_name": "Shop"}).status_code, 403)
        self.as_role("manager")
        for bad in ("", "   ", "x" * 61, "bad\x07name"):
            with patch.object(db, "fetchval", new=AsyncMock()) as write:
                self.assertEqual(self.client.patch("/integrations/connections/c1", json={"display_name": bad}).status_code, 400, repr(bad))
            write.assert_not_awaited()
        with patch.object(db, "fetchval", new=AsyncMock(return_value=None)):
            self.assertEqual(self.client.patch("/integrations/connections/other", json={"display_name": "Shop"}).status_code, 404)
        from app.routers import integrations
        with patch.object(db, "fetchval", new=AsyncMock(return_value="c1")) as write, patch.object(db, "audit", new=AsyncMock()), \
                patch.object(integrations, "_detail", new=AsyncMock(return_value=dict(self.row, display_name="محل وسط البلد"))):
            r = self.client.patch("/integrations/connections/c1", json={"display_name": "  محل   وسط البلد "})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(write.call_args.args[1:], ("c1", "org", "محل وسط البلد"))
        self.assertIn("org_id=$2", write.call_args.args[0])
        self.assertNotIn("base_url", r.text)


class ConflictReviewApiTests(unittest.TestCase):
    """The review surface (T4.1) and the stock authority (T4.2).

    What matters here is who may decide and whose data they can reach: reading is
    a dashboard right, deciding is a manager's, and every query is bounded to the
    caller's own organization.
    """

    def setUp(self):
        self.pool_patch = patch.object(db, "init_pool", new_callable=AsyncMock)
        self.pool_patch.start()
        app.middleware_stack = None
        self.client = TestClient(app, raise_server_exceptions=False)

    def tearDown(self):
        self.client.close()
        app.dependency_overrides.clear()
        self.pool_patch.stop()
        app.middleware_stack = None

    def as_role(self, role):
        app.dependency_overrides[org_ctx] = lambda: Ctx(User("user", "user@example.org", None, False), "org", role)

    def test_conflicts_are_read_for_the_callers_own_organization_only(self):
        self.as_role("cashier")
        with patch.object(db, "fetch", new=AsyncMock(return_value=[])) as read:
            r = self.client.get("/integrations/conflicts")
        self.assertEqual(r.status_code, 200)
        # The open questions, and the failed records that raised none: both are
        # read for this organization alone.
        self.assertEqual([c.args[1] for c in read.await_args_list], ["org", "org"])
        self.assertIn("k.org_id=$1", read.await_args_list[0].args[0])
        self.assertIn("e.org_id=$1", read.await_args_list[1].args[0])

    def test_an_unknown_status_is_refused_before_any_query(self):
        self.as_role("cashier")
        with patch.object(db, "fetch", new=AsyncMock()) as read:
            r = self.client.get("/integrations/conflicts?status=everything")
        self.assertEqual(r.status_code, 400)
        read.assert_not_awaited()

    def test_the_list_length_is_bounded_however_large_the_request(self):
        self.as_role("cashier")
        with patch.object(db, "fetch", new=AsyncMock(return_value=[])) as read:
            self.client.get("/integrations/conflicts?limit=100000")
        self.assertEqual([c.args[-1] for c in read.await_args_list], [500, 500])

    def test_deciding_a_conflict_needs_a_manager(self):
        self.as_role("cashier")
        with patch.object(db, "fetchrow", new=AsyncMock()) as write:
            r = self.client.post("/integrations/conflicts/k1", json={"action": "resolve"})
        self.assertEqual(r.status_code, 403)
        write.assert_not_awaited()

    def test_an_unknown_action_changes_nothing(self):
        self.as_role("manager")
        with patch.object(db, "fetchrow", new=AsyncMock()) as write:
            r = self.client.post("/integrations/conflicts/k1", json={"action": "merge"})
        self.assertEqual(r.status_code, 400)
        write.assert_not_awaited()

    def test_a_decision_is_scoped_and_audited(self):
        self.as_role("manager")
        row = {"id": "k1", "kind": "sale", "reason": "possible_cross_source_duplicate",
               "connection_id": "c1"}
        with patch.object(db, "fetchrow", new=AsyncMock(return_value=row)) as write, \
                patch.object(db, "audit", new=AsyncMock()) as audit:
            r = self.client.post("/integrations/conflicts/k1", json={"action": "resolve"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "resolved")
        self.assertEqual(write.await_args.args[1:], ("k1", "org"))
        self.assertIn("org_id=$2", write.await_args.args[0])
        self.assertEqual(audit.await_args.args[2], "pos.conflict_resolved")

    def test_leaving_a_record_out_is_scoped_to_the_callers_business(self):
        from app.services.pos import review
        self.as_role("manager")
        with patch.object(review, "set_aside", new=AsyncMock(return_value=False)) as aside:
            r = self.client.post("/integrations/conflicts/k1", json={"action": "dismiss"})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(aside.await_args.args[:3], ("org", "user", "k1"))

    def test_matching_a_product_needs_a_manager(self):
        from app.services.pos import review
        self.as_role("cashier")
        with patch.object(review, "match", new=AsyncMock()) as match:
            r = self.client.post("/integrations/conflicts/k1/product", json={"create": True})
        self.assertEqual(r.status_code, 403)
        match.assert_not_awaited()

    def test_a_conflict_of_another_business_is_not_found(self):
        self.as_role("manager")
        with patch.object(db, "fetchrow", new=AsyncMock(return_value=None)):
            r = self.client.post("/integrations/conflicts/k1", json={"action": "resolve"})
        self.assertEqual(r.status_code, 404)

    def test_setting_the_stock_authority_needs_a_manager_and_a_branch_of_this_org(self):
        self.as_role("cashier")
        with patch.object(db, "fetchval", new=AsyncMock()) as read:
            r = self.client.post("/integrations/inventory-authority",
                                 json={"branch_id": "b1", "connection_id": "c1"})
        self.assertEqual(r.status_code, 403)
        read.assert_not_awaited()

        self.as_role("manager")
        with patch.object(db, "fetchval", new=AsyncMock(return_value=None)), \
                patch.object(db, "execute", new=AsyncMock()) as write:
            r = self.client.post("/integrations/inventory-authority",
                                 json={"branch_id": "other", "connection_id": "c1"})
        self.assertEqual(r.status_code, 404)
        write.assert_not_awaited()

    def test_an_authority_is_written_once_per_branch_and_audited(self):
        self.as_role("manager")
        with patch.object(db, "fetchval", new=AsyncMock(return_value="b1")), \
                patch.object(db, "execute", new=AsyncMock()) as write, \
                patch.object(db, "audit", new=AsyncMock()) as audit:
            r = self.client.post("/integrations/inventory-authority",
                                 json={"branch_id": "b1", "connection_id": "c1"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("on conflict (org_id, branch_id)", write.await_args.args[0])
        self.assertEqual(write.await_args.args[1:4], ("org", "b1", "c1"))
        self.assertEqual(audit.await_args.args[2], "pos.inventory_authority_set")

    def test_clearing_the_authority_returns_the_branch_to_its_previous_behaviour(self):
        self.as_role("manager")
        with patch.object(db, "fetchval", new=AsyncMock(return_value="b1")), \
                patch.object(db, "execute", new=AsyncMock()) as write, \
                patch.object(db, "audit", new=AsyncMock()) as audit:
            r = self.client.post("/integrations/inventory-authority",
                                 json={"branch_id": "b1", "connection_id": None})
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json()["authority"])
        self.assertIn("delete from pos_inventory_authority", write.await_args.args[0])
        self.assertEqual(audit.await_args.args[2], "pos.inventory_authority_cleared")

    def test_a_disconnected_connection_cannot_be_made_the_authority(self):
        self.as_role("manager")
        self.assertIn("status<>'disconnected'", inspect.getsource(integrations_mod.set_authority))

    def test_observed_stock_is_only_for_a_connection_of_this_org(self):
        self.as_role("cashier")
        with patch.object(db, "fetchval", new=AsyncMock(return_value=None)), \
                patch.object(db, "fetch", new=AsyncMock()) as read:
            r = self.client.get("/integrations/connections/c1/observed-stock")
        self.assertEqual(r.status_code, 404)
        read.assert_not_awaited()


class HonestStateApiTests(unittest.TestCase):
    """T5.2 at the boundary: what a browser is actually handed per connection."""

    def setUp(self):
        self.pool_patch = patch.object(db, "init_pool", new_callable=AsyncMock)
        self.pool_patch.start()
        app.middleware_stack = None
        self.client = TestClient(app, raise_server_exceptions=False)

    def tearDown(self):
        self.client.close()
        app.dependency_overrides.clear()
        self.pool_patch.stop()
        app.middleware_stack = None

    def as_role(self, role):
        app.dependency_overrides[org_ctx] = lambda: Ctx(User("user", "user@example.org", None, False), "org", role)

    def _row(self, **over):
        row = {"id": "c1", "provider_code": "woocommerce", "display_name": "Shop",
               "status": "connected", "last_error": None, "last_success_at": None,
               "sync_count": 3, "open_errors": 0, "account_ref": "https://shop.example.test",
               "created_at": None, "cursor": "secret-cursor",
               "config": {"auto_sync": True, "access_token": "never-show-me"},
               "permissions": {"capabilities": {"sales": True}, "needs_reconsent": True},
               "running": False}
        return {**row, **over}

    def test_each_connection_carries_its_state_and_coverage(self):
        self.as_role("owner")
        with patch.object(db, "fetch", new=AsyncMock(return_value=[self._row()])):
            r = self.client.get("/integrations/connections")
        detail = r.json()[0]["status_detail"]
        self.assertIn(detail["state"], ("connected", "syncing", "update_delayed",
                                        "needs_reconnection", "disconnected"))
        # A shop keeps a cost only once its owner turns that on: partly there, not absent.
        self.assertIn("cost", detail["partial"])
        self.assertIn("employees", detail["unavailable"])
        self.assertEqual(detail["updates_by"], "polling")

    def test_a_plan_that_shares_only_recent_sales_says_from_when(self):
        self.as_role("owner")
        row = {**self._row(), "cursor": {"history_from": "2026-11-23T00:00:00Z", "updated_at_min": "kept-private"}}
        with patch.object(db, "fetch", new=AsyncMock(return_value=[row])):
            r = self.client.get("/integrations/connections")
        self.assertEqual(r.json()[0]["history_from"], "2026-11-23T00:00:00Z")
        self.assertNotIn("kept-private", r.text)

    def test_the_browser_is_never_handed_a_token_a_cursor_or_a_percentage(self):
        self.as_role("owner")
        with patch.object(db, "fetch", new=AsyncMock(return_value=[self._row()])):
            body = self.client.get("/integrations/connections").text
        for secret in ("never-show-me", "secret-cursor"):
            self.assertNotIn(secret, body)
        self.assertNotIn("percent", body.lower())

    def test_a_leased_job_makes_the_state_say_syncing(self):
        self.as_role("owner")
        row = self._row(running=True, last_success_at=None,
                        permissions={"capabilities": {"sales": True}, "needs_reconsent": False})
        with patch.object(db, "fetch", new=AsyncMock(return_value=[row])):
            r = self.client.get("/integrations/connections")
        self.assertEqual(r.json()[0]["status_detail"]["state"], "syncing")

    def test_the_live_job_probe_is_fenced_on_the_lease_not_merely_on_the_row(self):
        self.as_role("owner")
        with patch.object(db, "fetch", new=AsyncMock(return_value=[])) as read:
            self.client.get("/integrations/connections")
        sql = read.await_args.args[0]
        self.assertIn("state='leased'", sql)
        self.assertIn("lease_until > clock_timestamp()", sql)

    def test_a_cashier_sees_the_state_but_not_the_granted_scope_list(self):
        self.as_role("cashier")
        with patch.object(db, "fetch", new=AsyncMock(return_value=[self._row()])):
            row = self.client.get("/integrations/connections").json()[0]
        self.assertIn("status_detail", row)
        self.assertNotIn("permissions", row)
        self.assertNotIn("account_ref", row)


class ConnectingAShopStartsItsImport(unittest.TestCase):
    """A shop that has just connected must not sit in the queue waiting for a
    global caller.

    Production: a WooCommerce store authorised at 22:28, its Test Connection
    green, three jobs queued — incremental, catalogue, inventory — none ever
    claimed, and the screen reading "never synchronised", which was the truth.
    The Loyverse flow has always started its own first pass from this endpoint;
    the WooCommerce flow queued the work and started nothing. A WooCommerce shop
    has no second path: a read-only key cannot register a webhook in the
    merchant's store, so polling is the only way its orders ever arrive.
    """

    def setUp(self):
        self.ctx = Ctx(User("user", "user@example.org", None, False), "org", "manager")
        app.dependency_overrides[org_ctx] = lambda: self.ctx
        self.pool_patch = patch.object(db, "init_pool", new_callable=AsyncMock)
        self.pool_patch.start()
        app.middleware_stack = None
        self.client = TestClient(app, raise_server_exceptions=False)

    def tearDown(self):
        self.client.close()
        app.dependency_overrides.clear()
        self.pool_patch.stop()
        app.middleware_stack = None

    def _connect(self, finish_result):
        from app.services.pos import woocommerce_auth
        with patch.object(woocommerce_auth, "finish", new=AsyncMock(return_value=finish_result)), \
             patch.object(integrations_mod.jobs, "run_one", new=AsyncMock(return_value={"status": "success"})) as one, \
             patch.object(integrations_mod.jobs, "run_maintenance", new=AsyncMock(return_value={"processed": 2})) as streams:
            response = self.client.post("/integrations/woocommerce/connect", json={"intent": "signed-intent"})
        return response, one, streams

    def test_the_first_sales_pass_is_started_for_this_connection(self):
        response, one, _ = self._connect({"connection_id": "conn-1", "currency": "JOD"})
        self.assertEqual(response.status_code, 200)
        one.assert_awaited_once_with("org", "conn-1")

    def test_the_catalogue_and_stock_are_started_too_and_go_first(self):
        """Otherwise they wait for the daily maintenance pass — a day of a new
        shop showing none of its own products."""
        response, one, streams = self._connect({"connection_id": "conn-1", "currency": "JOD"})
        self.assertEqual(response.status_code, 200)
        # The products before the sales that name them, the stock after the
        # sales that moved it.
        self.assertEqual([c.args[2] for c in streams.await_args_list], [("catalog",), ("inventory",)])
        for call in streams.await_args_list:
            self.assertEqual(call.args[3:], ("org", "conn-1"), "streams are scoped, never global")

    def test_the_work_is_scoped_to_the_shop_that_just_connected(self):
        """A connect must never drain another tenant's queue."""
        _, one, streams = self._connect({"connection_id": "conn-1", "currency": "JOD"})
        self.assertEqual(one.await_args.args[0], "org")
        self.assertEqual(streams.await_args.args[3], "org")

    def test_a_connect_that_returned_no_connection_starts_nothing(self):
        response, one, streams = self._connect({"error": "something"})
        self.assertEqual(response.status_code, 200)
        one.assert_not_awaited()
        streams.assert_not_awaited()


def _described(row):
    from app.services.pos import review
    return review._describe({'kind': 'sale', 'event_type': 'sale', 'reference_id': None, '_config': None, **row})


class ReviewShowsWhatItIsAsking(unittest.TestCase):
    """A conflict a person is asked to resolve has to say how much and when.

    The record itself only ever carried a reason code and the hour IDRAK read
    it. Production held two refunds in review for a day, and the screen could
    not tell their owner that one was JD 4.500 and the other JD 5.220, or that
    the store had dated them the previous afternoon. Both facts were sitting in
    the refused event the whole time.
    """

    def test_an_amount_only_refund_arrives_with_its_amount_and_the_stores_date(self):
        out = _described({
            'id': '1', 'reason': 'refund_without_lines', 'created_at': 'imported-at',
            '_payload': {'payload': {
                'invoice_number': '23-R35', 'occurred_at': '2026-12-22T13:23:36+00:00',
                'adjustment': '4.500', 'lines': [], 'tax': '0.000', 'discount': '0.000'}}})
        self.assertEqual(out['amount'], '4.500')
        self.assertEqual(out['occurred_at'], '2026-12-22T13:23:36+00:00')
        self.assertEqual(out['source_reference'], '23-R35')

    def test_a_sale_with_lines_is_worth_its_lines_less_discount_plus_tax(self):
        out = _described({
            'id': '2', 'reason': 'unmapped_store', 'created_at': 'x',
            '_payload': {'payload': {
                'invoice_number': '1-0007', 'occurred_at': '2026-12-22T15:00:00+00:00',
                'lines': [{'line_total': '2.500'}, {'line_total': '1.000'}],
                'discount': '0.500', 'tax': '0.200'}}})
        self.assertEqual(Decimal(out['amount']), Decimal('3.200'))

    def test_nothing_of_the_sources_payload_leaks_through(self):
        out = _described({
            'id': '3', 'reason': 'x', 'created_at': 'x',
            '_payload': {'payload': {'invoice_number': 'A', 'customer_phone': '+962...',
                                     'lines': [], 'adjustment': '1.000'}}})
        self.assertNotIn('_payload', out)
        self.assertEqual(set(out) - {'id', 'reason', 'created_at', 'kind', 'event_type', 'reference_id'},
                         {'source_reference', 'occurred_at', 'amount'})

    def test_a_conflict_whose_event_was_not_kept_still_renders(self):
        out = _described({'id': '4', 'reason': 'x', 'created_at': 'x', '_payload': None})
        self.assertIsNone(out['amount'])
        self.assertIsNone(out['occurred_at'])
