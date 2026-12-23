"""Who may use IDRAK's support tools, decided by the server.

The Connect page reveals them behind ?internal=1. An address anyone can type is
not a permission, so these ask the server directly, as a merchant would who had
read the page's source: with the parameter, without the button, and across
businesses.
"""

import os
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import db
from app.auth import Ctx, User, current_user, is_support, org_ctx
from app.main import app
from app.routers import integrations
from app.services.pos import jobs, pairing, store_key

ROW = {"id": "c1", "org_id": "org", "provider_code": "woocommerce", "account_ref": "shop.example.org", "display_name": "Shop",
       "status": "connected", "cursor": {}, "config": {"auto_sync": True}, "last_error": None}


def person(*, support=False, email="user@example.org", role="owner"):
    return Ctx(User("user", email, None, support), "org", role)


class SupportCase(unittest.TestCase):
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

    def signed_in(self, ctx):
        app.dependency_overrides[org_ctx] = lambda: ctx


class WhoSupportIs(unittest.TestCase):
    def test_only_the_profile_flag_and_never_a_shared_demo_account(self):
        self.assertTrue(is_support(User("u", "staff@idrak.test", None, True)))
        self.assertFalse(is_support(User("u", "owner@shop.test", None, False)))
        self.assertFalse(is_support(User("u", "Demo@Shop.Example.com ", None, True)))


class TheParameterAloneOpensNothing(SupportCase):
    def test_a_merchant_asking_for_internal_systems_gets_the_merchant_list(self):
        rows = [dict(ROW, id=f"c-{p}", provider_code=p) for p in ("demo", "lab_pos", "woocommerce")]
        for ctx, expected in ((person(), {"woocommerce"}), (person(role="manager"), {"woocommerce"}),
                              (person(support=True), {"demo", "lab_pos", "woocommerce"})):
            self.signed_in(ctx)
            with patch.object(db, "fetch", new=AsyncMock(return_value=[dict(r) for r in rows])):
                shown = self.client.get("/integrations/connections?include_internal=1").json()
            self.assertEqual({c["provider_code"] for c in shown}, expected)

    def test_nor_the_internal_connectors_in_the_wizard(self):
        rows = [{"code": c, "name": c, "name_ar": None, "category": "x", "status": "available", "is_implemented": True,
                 "capabilities": {}, "description": None, "description_ar": None, "sort": 1} for c in ("demo", "lab_pos", "loyverse")]
        for ctx, expected in ((person(), {"loyverse"}), (person(support=True), {"demo", "lab_pos", "loyverse"})):
            self.signed_in(ctx)
            with patch.object(db, "fetch", new=AsyncMock(return_value=[dict(r) for r in rows])):
                shown = self.client.get("/integrations/providers?include_internal=true").json()
            self.assertEqual({p["code"] for p in shown}, expected)


class SyncNowIsDecidedByTheServer(SupportCase):
    def press(self, ctx, *, current=True, path="/integrations/connections/c1/sync?internal=1&include_internal=1",
              asked=None):
        self.signed_in(ctx)
        seen = integrations._now().isoformat() if current else None
        with patch.object(db, "fetchrow", new=AsyncMock(return_value=dict(ROW, scheduler_seen_at=seen))) as read, \
                patch.object(db, "SERVERLESS", True), patch.object(db, "audit", new=AsyncMock()) as audit, \
                patch.object(jobs, "request_sync", new=AsyncMock(return_value=asked or {"status": "queued", "job_id": "j"})) as ask, \
                patch.object(jobs, "refresh", new=AsyncMock()) as work:
            response = self.client.post(path)
        return response, ask, work, audit, read

    def test_a_merchant_is_refused_while_the_connection_updates_by_itself(self):
        for role in ("owner", "manager"):
            response, ask, work, _audit, _ = self.press(person(role=role))
            self.assertEqual(response.status_code, 403)
            ask.assert_not_awaited(); work.assert_not_awaited()

    def test_support_may_always_recover_a_business_they_belong_to(self):
        response, ask, work, audit, _ = self.press(person(support=True))
        self.assertEqual(response.status_code, 202)
        ask.assert_awaited_once(); work.assert_awaited_once()
        self.assertTrue(audit.await_args.args[-1]["support"], "and it is on the record")

    def test_a_manager_may_when_the_scheduler_has_stopped(self):
        response, ask, *_ = self.press(person(role="manager"), current=False)
        self.assertEqual(response.status_code, 202)
        ask.assert_awaited_once()

    def test_a_cashier_never_may(self):
        for support in (False, True):
            response, ask, *_ = self.press(person(role="cashier", support=support), current=False)
            self.assertEqual(response.status_code, 403)
            ask.assert_not_awaited()

    def test_a_connection_already_being_read_starts_no_second_worker(self):
        response, _ask, work, audit, _ = self.press(
            person(support=True), asked={"status": "already_running", "job_id": "j"})
        self.assertEqual((response.status_code, response.json()["sync"]["status"]), (202, "already_running"))
        work.assert_not_awaited(); audit.assert_not_awaited()

    def test_the_connection_is_looked_up_inside_the_callers_business(self):
        *_, read = self.press(person(support=True))
        self.assertIn("c.org_id=$2", read.await_args.args[0])
        self.assertEqual(read.await_args.args[1:], ("c1", "org"))


class SupportIsNotAMemberOfEveryBusiness(SupportCase):
    def test_support_is_refused_in_a_business_that_has_not_added_them(self):
        app.dependency_overrides[current_user] = lambda: User("staff", "staff@idrak.test", None, True)
        db.cache_clear()
        org = {"X-Org-Id": "00000000-0000-0000-0000-0000000000aa"}
        with patch.object(db, "fetchrow", new=AsyncMock(return_value=None)) as read, \
                patch.object(db, "fetch", new=AsyncMock()) as listing, \
                patch.object(jobs, "request_sync", new=AsyncMock()) as ask:
            for method, path in (("get", "/integrations/connections?include_internal=1"),
                                 ("post", "/integrations/connections/c1/sync?internal=1"),
                                 ("delete", "/integrations/connections/c1"),
                                 ("post", "/integrations/connections/c1/remove")):
                self.assertEqual(getattr(self.client, method)(path, headers=org).status_code, 403, path)
        listing.assert_not_awaited(); ask.assert_not_awaited()
        self.assertIn("memberships", read.await_args.args[0])


class LinkingIdraksOwnTestSystems(SupportCase):
    CALLS = (("/integrations/lab/pairing-intents", {}), ("/integrations/lab/authorize", {}),
             ("/integrations/lab/pair", {"code": "c" * 43, "intent": "i"}),
             ("/integrations/store-key/test", {"store_url": "https://s.example.org", "api_key": "k"}),
             ("/integrations/store-key/connect", {"store_url": "https://s.example.org", "api_key": "k"}))

    def call(self, ctx, *, linked_before=None, env=None):
        self.signed_in(ctx)
        reached = AsyncMock(return_value={"ok": True, "connection_id": "c1", "reconnected": True, "notifications": True})
        with patch.dict(os.environ, {"VERCEL": "1", "IDRAK_ENVIRONMENT": "production", **(env or {})}), \
                patch.object(db, "fetchval", new=AsyncMock(return_value=linked_before)), \
                patch.object(db, "fetchrow", new=AsyncMock(return_value=dict(ROW, name="Org", name_ar="Org"))), \
                patch.object(pairing, "new_intent", lambda *a: {"ok": True}), \
                patch.object(pairing, "new_authorization", lambda *a: {"ok": True}), \
                patch.object(pairing, "redeem", new=reached), patch.object(store_key, "test", new=reached), \
                patch.object(store_key, "connect", new=reached), \
                patch.object(store_key, "available_for", lambda org: True), \
                patch.object(integrations.pipeline, "run_sync", new=AsyncMock(return_value={})), \
                patch.object(integrations, "_detail", new=AsyncMock(return_value=dict(ROW))):
            return [self.client.post(path + "?internal=1", json=body).status_code for path, body in self.CALLS]

    def test_a_merchant_cannot_start_one_on_the_live_server(self):
        self.assertEqual(self.call(person()), [403] * 5)

    def test_support_can(self):
        self.assertEqual(self.call(person(support=True)), [200] * 5)

    def test_a_business_that_already_has_one_keeps_its_way_back(self):
        self.assertEqual(self.call(person(), linked_before=1), [200] * 5)

    def test_staging_is_not_restricted(self):
        self.assertEqual(self.call(person(), env={"IDRAK_ENVIRONMENT": "staging"}), [200] * 5)
