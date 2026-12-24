"""Mapping a store to a branch: the question IDRAK asks, and could not be answered.

Before this, `branch_map` was written only while connecting, and connecting
deliberately skips a store that already has history under the older name-matching
scheme. A connection made that way raised `unmapped_store` for every sale and had
no way to ever stop. Production had two such connections; one of them refused
every receipt it fetched.

These tests pin the three refusals, because each one protects something a merchant
would not get back: a typo that maps nothing, another organization's branch, and a
remap that would split one shop's history across two branches.
"""
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import BackgroundTasks, HTTPException

from app import db
from app.auth import Ctx, User
from app.routers import integrations as mod
from app.routers.integrations import StoreMapIn
from app.services.pos import jobs

STORE = "bdc40fba-8970-409f-a17b-ea5ecd0d0dae"
BRANCH = "a14d8bf1-0000-4000-8000-000000000001"


class FakeConn:
    def __init__(self, closed=0):
        self.executed = []
        self._closed = closed

    async def execute(self, sql, *a):
        self.executed.append((sql, a))

    async def fetchval(self, sql, *a):
        self.executed.append((sql, a))
        return self._closed


class FakeTx:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *a):
        return False


def ctx():
    return Ctx(User("u1", "owner@example.org", None, False), "org-1", "owner")


class MappingRefusesWhatCannotBeUndone(unittest.IsolatedAsyncioTestCase):

    async def _call(self, *, connection, branch, store=STORE, branch_id=BRANCH, closed=0):
        conn = FakeConn(closed)
        fetchrow = AsyncMock(side_effect=[connection, branch])
        with patch.object(db, "fetchrow", fetchrow), \
                patch.object(db, "transaction", lambda: FakeTx(conn)), \
                patch.object(db, "fetchval", new=AsyncMock(return_value=1)), \
                patch.object(db, "audit", new=AsyncMock()) as audit, \
                patch.object(jobs, "enqueue", new=AsyncMock(return_value="job-1")) as enq:
            out = await mod.map_store(
                "conn-1", StoreMapIn(store_id=store, branch_id=branch_id), BackgroundTasks(), ctx())
        return out, conn, audit, enq

    async def test_a_store_the_connection_never_reported_is_refused(self):
        """A typo must not create a mapping that silently matches nothing."""
        connection = {"id": "conn-1", "status": "connected",
                      "config": {"store_names": {STORE: "central"},
                                 "allowed_store_ids": [STORE]}}
        with self.assertRaises(HTTPException) as e:
            await self._call(connection=connection, branch={"id": BRANCH, "name": "central"},
                             store="not-a-store")
        self.assertEqual(e.exception.status_code, 404)
        self.assertIn("never reported", e.exception.detail)

    async def test_a_branch_outside_this_organization_is_refused(self):
        """The branch lookup is scoped by org_id, so another tenant's id reads as missing."""
        connection = {"id": "conn-1", "status": "connected",
                      "config": {"store_names": {STORE: "central"}}}
        with self.assertRaises(HTTPException) as e:
            await self._call(connection=connection, branch=None)
        self.assertEqual(e.exception.status_code, 404)

    async def test_remapping_a_mapped_store_is_refused(self):
        """Moving a store would split its history and restate totals already shown."""
        connection = {"id": "conn-1", "status": "connected",
                      "config": {"store_names": {STORE: "central"},
                                 "branch_map": {STORE: "some-other-branch"}}}
        with self.assertRaises(HTTPException) as e:
            await self._call(connection=connection, branch={"id": BRANCH, "name": "central"})
        self.assertEqual(e.exception.status_code, 409)
        self.assertIn("split its history", e.exception.detail["en"])
        self.assertIn("مربوط من قبل", e.exception.detail["ar"])

    async def test_mapping_a_store_to_the_branch_it_already_has_is_not_an_error(self):
        """Pressing the same button twice is not a history-splitting remap."""
        connection = {"id": "conn-1", "status": "connected",
                      "config": {"store_names": {STORE: "central"},
                                 "branch_map": {STORE: BRANCH}}}
        out, *_ = await self._call(connection=connection,
                                   branch={"id": BRANCH, "name": "central"})
        self.assertTrue(out["ok"])

    async def test_a_disconnected_connection_is_refused(self):
        """The query that finds it excludes disconnected, so there is nothing to map."""
        with self.assertRaises(HTTPException) as e:
            await self._call(connection=None, branch=None)
        self.assertEqual(e.exception.status_code, 404)


class MappingLetsTheHeldSalesIn(unittest.IsolatedAsyncioTestCase):

    async def test_it_writes_the_map_closes_the_conflicts_and_queues_a_sync(self):
        conn = FakeConn(closed=2)
        connection = {"id": "conn-1", "status": "connected",
                      "config": {"store_names": {STORE: "central"},
                                 "allowed_store_ids": [STORE]}}
        fetchrow = AsyncMock(side_effect=[connection, {"id": BRANCH, "name": "central"}])
        with patch.object(db, "fetchrow", fetchrow), \
                patch.object(db, "transaction", lambda: FakeTx(conn)), \
                patch.object(db, "fetchval", new=AsyncMock(return_value=1)), \
                patch.object(db, "audit", new=AsyncMock()) as audit, \
                patch.object(jobs, "enqueue", new=AsyncMock(return_value="job-1")) as enq:
            out = await mod.map_store("conn-1", StoreMapIn(store_id=STORE, branch_id=BRANCH), BackgroundTasks(), ctx())

        sql = " ".join(s for s, _ in conn.executed)
        # The map is written into the existing config, never over it, and the
        # branch_map object is *created* when it is absent — jsonb_set could not,
        # which is what test_store_map_pg.py now proves against a real server.
        # Asserting the function name here is what let that defect through, so
        # this asserts the merge and leaves the behaviour to the Postgres tests.
        self.assertIn("branch_map", sql)
        self.assertIn("coalesce(config -> 'branch_map'", sql)
        self.assertNotIn("set config = $", sql)
        # The conflicts this store raised are closed, and only this store's.
        self.assertIn("unmapped_store", sql)
        self.assertIn("reference_id=$3", sql)
        self.assertEqual(out["conflicts_closed"], 2)
        # The held sales come in without anyone pressing anything.
        enq.assert_awaited_once()
        self.assertEqual(enq.await_args.kwargs["trigger"], "manual")
        self.assertEqual(out["job_id"], "job-1")
        # The decision is auditable, like every other owner decision.
        audit.assert_awaited_once()
        self.assertEqual(audit.await_args.args[2], "pos.store_mapped")

    async def test_the_stale_failure_message_is_cleared(self):
        """last_error still reading '2 record(s) failed' after the fix is a lie."""
        conn = FakeConn()
        connection = {"id": "conn-1", "status": "connected", "config": {"store_names": {STORE: "x"}}}
        with patch.object(db, "fetchrow", AsyncMock(side_effect=[connection, {"id": BRANCH, "name": "x"}])), \
                patch.object(db, "transaction", lambda: FakeTx(conn)), \
                patch.object(db, "audit", new=AsyncMock()), \
                patch.object(jobs, "enqueue", new=AsyncMock(return_value="j")):
            await mod.map_store("conn-1", StoreMapIn(store_id=STORE, branch_id=BRANCH), BackgroundTasks(), ctx())
        self.assertIn("last_error = null", " ".join(s for s, _ in conn.executed))


class TheListShowsWhatIsWaiting(unittest.IsolatedAsyncioTestCase):

    async def test_an_unmapped_store_is_named_with_the_sales_it_is_holding(self):
        row = {"id": "conn-1", "provider_code": "loyverse", "display_name": "central",
               "config": {"store_names": {STORE: "central"}, "allowed_store_ids": [STORE]}}
        fetch = AsyncMock(side_effect=[[{"id": BRANCH, "name": "central"}],
                                       [{"reference_id": STORE, "n": 2}]])
        with patch.object(db, "fetchrow", AsyncMock(return_value=row)), \
                patch.object(db, "fetch", fetch):
            out = await mod.list_stores("conn-1", ctx())
        store = out["stores"][0]
        self.assertEqual(store["store_id"], STORE)
        self.assertEqual(store["name"], "central")
        self.assertIsNone(store["branch_id"])
        self.assertEqual(store["sales_waiting"], 2)
        # The branches are offered alongside, so the answer can be given in one step.
        self.assertEqual(out["branches"], [{"id": BRANCH, "name": "central"}])


if __name__ == "__main__":
    unittest.main()
