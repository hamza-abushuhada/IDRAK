"""Migration 027, against a real server: what it heals and what it refuses to guess.

054aab5 made config.branch_map authoritative for resolving a source store to a
branch. Every connection made before it had none — branch_map is written while
connecting, and connecting skips a store with history under the older
name-matching scheme so as not to split it — so a connection that had been
importing for weeks began refusing every sale with unmapped_store. That is what
happened to the Loyverse connection in "central": eight receipts already in the
branch named central, and the next two refused.

Where a connection reports one store and its whole history sits in one branch,
the answer is in the shop's own books. Where it does not, this migration leaves
the question for the owner, which is the whole point of asking.
"""

import unittest
import uuid

from app.services.pos.pg_support import ConnectPostgresCase

STORE = "bdc40fba-8970-409f-a17b-ea5ecd0d0dae"
OTHER = "c27d49db-ed64-40b4-852b-79a35de8d224"
def _sql():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    return (root / "db" / "migrations" / "027_connect_branch_map_backfill.sql").read_text(encoding="utf-8")


class TheBackfillReadsHistoryAndNeverGuesses(ConnectPostgresCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.branch = await self.pool.fetchval(
            "INSERT INTO branches(org_id, name) VALUES($1,'central') RETURNING id", self.org)
        self.annex = await self.pool.fetchval(
            "INSERT INTO branches(org_id, name) VALUES($1,'annex') RETURNING id", self.org)
        # The migration has already run once against this database, as part of
        # building it. Re-running it is what these tests do, so the fixtures are
        # built first and the statement applied after.
        await self.pool.execute(
            "delete from connect_repair.branch_map_backfill_027 where org_id=$1", self.org)

    async def _connection(self, stores, *, branch_map=None):
        config = {"channel": "in_store", "currency": "JOD",
                  "store_names": {s: n for s, n in stores},
                  "allowed_store_ids": [s for s, _ in stores]}
        if branch_map is not None:
            config["branch_map"] = branch_map
        cid = await self.pool.fetchval(
            """insert into pos_connections(org_id, provider_code, account_ref, display_name, status, config)
               values($1,'loyverse',$2,'Shop','connected',$3) returning id""",
            self.org, str(uuid.uuid4()), config)
        return cid

    async def _sale(self, cid, branch):
        await self.pool.execute(
            """insert into sales(org_id, branch_id, sold_at, total, status, pos_connection_id)
               values($1,$2, now(), 5.000, 'completed', $3)""", self.org, branch, cid)

    async def _apply(self):
        await self.pool.execute(_sql())

    async def _map_of(self, cid):
        config = await self.pool.fetchval("select config from pos_connections where id=$1", cid)
        return (config or {}).get("branch_map")

    async def test_one_store_and_one_branch_of_history_is_recorded(self):
        cid = await self._connection([(STORE, "central")])
        for _ in range(3):
            await self._sale(cid, self.branch)
        await self._apply()
        self.assertEqual(await self._map_of(cid), {STORE: str(self.branch)})
        row = await self.pool.fetchrow(
            "select * from connect_repair.branch_map_backfill_027 where connection_id=$1", cid)
        self.assertEqual(row["sales_seen"], 3, "what it read is recorded, so it can be undone")
        self.assertEqual(str(row["branch_id"]), str(self.branch))

    async def test_history_across_two_branches_is_left_for_the_owner(self):
        """Two branches cannot say which one this store's sales belong to."""
        cid = await self._connection([(STORE, "central")])
        await self._sale(cid, self.branch)
        await self._sale(cid, self.annex)
        await self._apply()
        self.assertIsNone(await self._map_of(cid))

    async def test_two_stores_are_left_for_the_owner(self):
        """One branch of history cannot say which of two stores belongs to it."""
        cid = await self._connection([(STORE, "central"), (OTHER, "annex")])
        await self._sale(cid, self.branch)
        await self._apply()
        self.assertIsNone(await self._map_of(cid))

    async def test_a_connection_with_no_history_is_left_for_the_owner(self):
        """Nothing to read. The mapping screen exists for exactly this case."""
        cid = await self._connection([(STORE, "central")])
        await self._apply()
        self.assertIsNone(await self._map_of(cid))

    async def test_an_existing_answer_is_never_overwritten(self):
        cid = await self._connection([(STORE, "central")], branch_map={STORE: str(self.annex)})
        await self._sale(cid, self.branch)
        await self._apply()
        self.assertEqual(await self._map_of(cid), {STORE: str(self.annex)})

    async def test_it_keeps_the_rest_of_the_config(self):
        cid = await self._connection([(STORE, "central")])
        await self._sale(cid, self.branch)
        await self._apply()
        config = await self.pool.fetchval("select config from pos_connections where id=$1", cid)
        self.assertEqual(config["currency"], "JOD")
        self.assertEqual(config["store_names"], {STORE: "central"})
        self.assertEqual(config["allowed_store_ids"], [STORE])

    async def test_it_writes_nothing_to_the_books(self):
        cid = await self._connection([(STORE, "central")])
        await self._sale(cid, self.branch)
        before = {t: await self.pool.fetchval(f"select count(*) from {t}")
                  for t in ("sales", "sale_items", "products", "inventory_levels",
                            "pos_source_records", "branches")}
        await self._apply()
        after = {t: await self.pool.fetchval(f"select count(*) from {t}") for t in before}
        self.assertEqual(before, after)

    async def test_running_it_twice_changes_nothing_more(self):
        cid = await self._connection([(STORE, "central")])
        await self._sale(cid, self.branch)
        await self._apply()
        first = await self._map_of(cid)
        await self._apply()
        self.assertEqual(await self._map_of(cid), first)
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from connect_repair.branch_map_backfill_027 where connection_id=$1", cid), 1)

    async def test_it_closes_the_conflicts_that_store_raised(self):
        cid = await self._connection([(STORE, "central")])
        await self._sale(cid, self.branch)
        await self.pool.execute(
            """insert into pos_conflicts(org_id, connection_id, kind, reason, reference_id,
                                          status, event_type, external_id)
               values($1,$2,'branch','unmapped_store',$3,'open','sale','1-0007')""", self.org, cid, STORE)
        await self._apply()
        self.assertEqual(await self.pool.fetchval(
            """select status from pos_conflicts where connection_id=$1""", cid), "resolved")


if __name__ == "__main__":
    unittest.main()
