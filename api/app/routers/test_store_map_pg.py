"""The store mapping, against a real PostgreSQL server.

The unit tests beside this file mocked the database and asserted the *shape* of
the SQL, which is why the defect they were written for survived them: they
checked that the statement said `jsonb_set`, and `jsonb_set` was the bug.
Postgres will not create a missing intermediate object for a two-element path,
whatever `create_missing` says, so on a connection with no `branch_map` the
update returned the config unchanged — and the endpoint still answered ok,
closed the open conflicts, wrote a successful audit entry and queued a sync.
In production that happened to receipts 1-0007 and 1-0008: the owner answered
the question three times, each time was told it worked, and each following sync
refused the same two sales with unmapped_store.

So these tests run the statement, and then read the row back.
"""

import unittest
import uuid
from unittest import mock

from fastapi import BackgroundTasks
from app.routers import integrations as mod
from app.routers.integrations import StoreMapIn
from app.services.pos import jobs
from app.services.pos.pg_support import ConnectPostgresCase

STORE = "bdc40fba-8970-409f-a17b-ea5ecd0d0dae"


class _Ctx:
    class _User:
        id = None

    def __init__(self, org, user):
        self.org_id = org
        self.user = self._User()
        self.user.id = user
        self.role = "owner"


class TheMappingIsActuallyWritten(ConnectPostgresCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.user = await self.pool.fetchval("INSERT INTO auth.users(id) VALUES($1) RETURNING id",
                                             uuid.uuid4())
        await self.pool.execute("INSERT INTO profiles(id, full_name) VALUES($1,'Owner')", self.user)
        self.branch = await self.pool.fetchval(
            "INSERT INTO branches(org_id, name) VALUES($1,'central') RETURNING id", self.org)
        self.other = await self.pool.fetchval(
            "INSERT INTO branches(org_id, name) VALUES($1,'jabal amman') RETURNING id", self.org)
        # A connection exactly as Loyverse leaves one: stores known, no branch_map.
        await self.pool.execute(
            """update pos_connections set config = $2 where id=$1""",
            self.connection_id,
            {"channel": "in_store", "currency": "JOD", "store_names": {STORE: "central"},
             "allowed_store_ids": [STORE], "import_since": "2026-10-28T15:12:22.000Z"})
        self.ctx = _Ctx(self.org, self.user)

    async def _config(self):
        return await self.pool.fetchval("select config from pos_connections where id=$1",
                                        self.connection_id)

    async def _map(self, branch):
        async def _enqueue(*a, **k):
            return "job"
        self.enterContext(mock.patch.object(jobs, "enqueue", _enqueue))
        return await mod.map_store(str(self.connection_id),
                                   StoreMapIn(store_id=STORE, branch_id=str(branch)), BackgroundTasks(), self.ctx)

    async def test_the_first_mapping_on_a_connection_persists(self):
        """The whole defect in one assertion: read the row back, not the SQL."""
        out = await self._map(self.branch)
        self.assertTrue(out["ok"])
        config = await self._config()
        self.assertEqual(config.get("branch_map"), {STORE: str(self.branch)},
                         "branch_map was not written: the owner's answer was dropped")

    async def test_it_keeps_every_other_key(self):
        """A mapping must not cost the import window, the currency or the cursor."""
        await self._map(self.branch)
        config = await self._config()
        self.assertEqual(config["currency"], "JOD")
        self.assertEqual(config["import_since"], "2026-10-28T15:12:22.000Z")
        self.assertEqual(config["store_names"], {STORE: "central"})
        self.assertEqual(config["allowed_store_ids"], [STORE])

    async def test_remapping_to_another_branch_is_refused(self):
        """The 409 guard could never fire while the first write did nothing."""
        await self._map(self.branch)
        with self.assertRaises(Exception) as e:
            await self._map(self.other)
        self.assertEqual(getattr(e.exception, "status_code", None), 409)
        config = await self._config()
        self.assertEqual(config["branch_map"], {STORE: str(self.branch)},
                         "a refused remapping must leave the first answer standing")

    async def test_a_store_whose_branch_was_deleted_can_be_given_another(self):
        await self._map(self.branch)
        await self.pool.execute("delete from branches where id=$1", self.branch)
        await self.pool.execute(
            """insert into pos_conflicts(org_id,connection_id,event_type,external_id,kind,reference_id,reason)
               values($1,$2,'sale','r-9','branch',$3,'invalid_branch')""", self.org, self.connection_id, STORE)
        out = await self._map(self.other)
        self.assertEqual(out["conflicts_closed"], 1)
        self.assertEqual((await self._config())["branch_map"], {STORE: str(self.other)})

    async def test_a_second_store_is_added_beside_the_first(self):
        """Two tills in one Loyverse account: mapping one must not erase the other."""
        second = "c27d49db-ed64-40b4-852b-79a35de8d224"
        await self.pool.execute(
            """update pos_connections
                  set config = config || jsonb_build_object('store_names',
                        (config->'store_names') || jsonb_build_object($2::text, 'second'))
                where id=$1""", self.connection_id, second)
        await self._map(self.branch)
        await mod.map_store(str(self.connection_id),
                            StoreMapIn(store_id=second, branch_id=str(self.other)), BackgroundTasks(), self.ctx)
        config = await self._config()
        self.assertEqual(config["branch_map"],
                         {STORE: str(self.branch), second: str(self.other)})


if __name__ == "__main__":
    unittest.main()
