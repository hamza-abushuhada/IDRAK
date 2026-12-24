"""A connected store takes the branch the shop already named, or one of its own.

A shop that listed Jubaiha, Khalda and Sweifieh while signing up and then connected
its till was left with six branches: every store made a second one. These run the
matching and the merge against a real database.
"""

import asyncio
import datetime as dt
import types
import unittest.mock as mock
import uuid

from fastapi import HTTPException

from app import db
from app.routers import me
from app.services import branches
from app.services.pos import pipeline
from app.services.pos.pg_support import ConnectPostgresCase


class StoreBranchCase(ConnectPostgresCase):
    async def branch(self, name, name_ar=None):
        return str(await self.pool.fetchval(
            "insert into branches(org_id,name,name_ar) values($1,$2,$3) returning id", self.org, name, name_ar))

    async def map(self, stores, known=None):
        async with db.transaction() as c:
            return await branches.map_stores(c, str(self.org), stores, known or {})

    async def names(self):
        return sorted(r["name"] for r in await self.pool.fetch("select name from branches where org_id=$1", self.org))

    async def link(self, branch_map, connection=None):
        await self.pool.execute("update pos_connections set config=$2 where id=$1", connection or self.connection_id,
                                {"branch_map": branch_map, "store_names": {}, "allowed_store_ids": sorted(branch_map)})

    async def config(self):
        return await self.pool.fetchval("select config from pos_connections where id=$1", self.connection_id)

    async def sale(self, branch):
        await self.pool.execute("insert into sales(org_id,branch_id,invoice_number,sold_at,subtotal,total) values($1,$2,$3,$4,5,5)",
                                self.org, uuid.UUID(branch), uuid.uuid4().hex, dt.datetime.now(dt.timezone.utc))


class AStoreFindsItsBranch(StoreBranchCase):
    async def test_the_branches_named_at_sign_up_are_used_not_doubled(self):
        khalda, jubaiha = await self.branch("Khalda", "خلدا"), await self.branch("Jubaiha", "الجبيهة")
        self.assertEqual(await self.map({"s1": "Khalda", "s2": "Jubaiha"}), {"s1": khalda, "s2": jubaiha})
        self.assertEqual(await self.names(), ["Jubaiha", "Khalda"])

    async def test_the_arabic_name_is_the_same_place_and_stays(self):
        khalda = await self.branch("Khalda", "خلدا")
        self.assertEqual(await self.map({"s1": "فرع خلدا"}), {"s1": khalda})
        self.assertEqual(await self.pool.fetchval("select name_ar from branches where id=$1", uuid.UUID(khalda)), "خلدا")

    async def test_a_similar_name_is_another_branch(self):
        khalda = await self.branch("Khalda")
        got = await self.map({"s1": "Khalda 2"})
        self.assertNotEqual(got["s1"], khalda)
        self.assertEqual(await self.names(), ["Khalda", "Khalda 2"])

    async def test_a_branch_with_history_is_left_for_the_owner_to_join(self):
        khalda = await self.branch("Khalda")
        await self.sale(khalda)
        self.assertNotEqual((await self.map({"s1": "Khalda"}))["s1"], khalda)

    async def test_two_stores_or_two_branches_of_one_name_are_not_guessed_between(self):
        khalda = await self.branch("Khalda")
        got = await self.map({"s1": "Khalda", "s2": "خلدا"})
        self.assertEqual(len({khalda, *got.values()}), 3)
        await self.branch("Sweifieh")
        await self.branch("Sweifieh")
        before = await self.names()
        await self.map({"s3": "Sweifieh"})
        self.assertEqual(len(await self.names()), len(before) + 1)

    async def test_a_branch_another_connection_writes_to_is_not_shared(self):
        khalda = await self.branch("Khalda")
        await self.link({"other": khalda})
        self.assertNotEqual((await self.map({"s1": "Khalda"}))["s1"], khalda)

    async def test_another_shops_branch_is_never_found(self):
        other = await self.pool.fetchval("insert into organizations(name) values('Other') returning id")
        self.addAsyncCleanup(self.pool.execute, "delete from organizations where id=$1", other)
        theirs = await self.pool.fetchval("insert into branches(org_id,name) values($1,'Khalda') returning id", other)
        self.assertNotEqual((await self.map({"s1": "Khalda"}))["s1"], str(theirs))

    async def test_a_connection_with_no_map_yet_is_not_an_error(self):
        khalda = await self.branch("Khalda")
        for config in ({"branch_map": None}, {"branch_map": []}, {}):
            await self.pool.execute("update pos_connections set config=$2 where id=$1", self.connection_id, config)
            async with db.transaction() as c:
                self.assertEqual(await branches.linked_stores(c, str(self.org), khalda), 0)
                await branches.move_links(c, str(self.org), khalda, await self.branch("Away"))
        self.assertEqual(await self.map({"s1": "Khalda"}), {"s1": khalda})

    async def test_two_systems_connecting_at_once_do_not_take_the_same_branch(self):
        khalda = await self.branch("Khalda")
        other = await self.pool.fetchval("""insert into pos_connections(org_id,provider_code,account_ref,display_name,status)
                                            values($1,'loyverse','second','Second till','connected') returning id""", self.org)
        async def connect(connection, store):
            adp = types.SimpleNamespace(fetch_stores=lambda: {store: "Khalda"})
            return await pipeline.refresh_stores(str(self.org), {"id": connection}, adp)
        await asyncio.gather(*(self.pool.fetchval("select 1") for _ in range(4)))     # connections ready, so both start together
        await asyncio.gather(connect(self.connection_id, "s1"), connect(other, "s2"))
        used = [b for r in await self.pool.fetch("select config from pos_connections where org_id=$1", self.org)
                for b in r["config"]["branch_map"].values()]
        self.assertEqual(len(set(used)), 2)
        self.assertIn(khalda, used)

    async def test_a_store_already_linked_never_moves(self):
        """What every connection live today looks like: its links stay exactly as they are."""
        first, copy = await self.branch("Khalda", "خلدا"), await self.branch("Khalda")
        await self.link({"s1": copy})
        adp = types.SimpleNamespace(fetch_stores=lambda: {"s1": "Khalda"})
        await pipeline.refresh_stores(str(self.org), {"id": self.connection_id}, adp)
        self.assertEqual((await self.config())["branch_map"], {"s1": copy})
        self.assertEqual(len(await self.names()), 2)

    async def test_a_sync_that_repeats_adds_nothing(self):
        await self.branch("Khalda", "خلدا")
        await self.link({})
        adp = types.SimpleNamespace(fetch_stores=lambda: {"s1": "Khalda"})
        first = await pipeline.refresh_stores(str(self.org), {"id": self.connection_id}, adp)
        again = await pipeline.refresh_stores(str(self.org), {"id": self.connection_id}, adp)
        self.assertEqual((first["mapped"], again["mapped"]), (1, 0))
        self.assertEqual(await self.names(), ["Khalda"])


class MergingKeepsTheLink(StoreBranchCase):
    async def merge(self, source, target):
        ctx = types.SimpleNamespace(org_id=str(self.org), user=types.SimpleNamespace(id=None))
        with mock.patch.object(db, "audit", mock.AsyncMock()):
            return await me.merge_branch(source, me.MergeBranchIn(into=target), ctx)

    async def test_the_store_writes_to_the_branch_that_stays(self):
        kept, copy = await self.branch("Khalda", "خلدا"), await self.branch("Khalda", "Khalda")
        away = await self.branch("Jubaiha")
        await self.sale(kept)
        await self.sale(copy)
        await self.link({"s1": copy, "s2": away})
        await self.pool.execute("insert into pos_inventory_authority(org_id,branch_id,connection_id) values($1,$2,$3)",
                                self.org, uuid.UUID(copy), self.connection_id)
        await self.pool.execute("insert into alert_rules(org_id,name,metric,operator,threshold,branch_id) values($1,'Low','revenue','<',1,$2)",
                                self.org, uuid.UUID(copy))
        await self.merge(copy, kept)
        self.assertEqual((await self.config())["branch_map"], {"s1": kept, "s2": away})
        for table in ("sales", "alert_rules", "pos_inventory_authority"):
            got = {str(r["branch_id"]) for r in await self.pool.fetch(f"select branch_id from {table} where org_id=$1", self.org)}
            self.assertEqual(got, {kept}, table)
        self.assertEqual(await self.pool.fetchval("select name_ar from branches where id=$1", uuid.UUID(kept)), "خلدا")

    async def test_two_linked_stores_are_not_poured_into_one_branch(self):
        one, two = await self.branch("Khalda"), await self.branch("Khalda West")
        await self.link({"s1": one, "s2": two})
        with self.assertRaises(HTTPException) as refused:
            await self.merge(two, one)
        self.assertEqual(refused.exception.status_code, 409)
        self.assertEqual(len(await self.names()), 2)

    async def test_a_branch_a_store_writes_to_is_never_cleared_away_as_unused(self):
        linked, spare = await self.branch("Khalda"), await self.branch("Spare")
        await self.link({"s1": linked})
        async with db.transaction() as c:
            self.assertEqual(await branches.remove_unused(c, str(self.org), [linked, spare]), 1)
        self.assertEqual(await self.names(), ["Khalda"])
