"""Pages that read many things at once leave a connection for everybody else."""
import asyncio
import os
import unittest
from unittest import mock

import asyncpg
from fastapi import Depends, FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from app import db
from app.auth import many_reads, org_ctx

URL = os.getenv("IDRAK_TEST_DATABASE_URL")
SLOW = "select pg_sleep(0.4)"


@unittest.skipUnless(URL, "needs a database")
class OneConnectionStaysFree(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        pool = await asyncpg.create_pool(URL, min_size=4, max_size=4)
        self.addAsyncCleanup(pool.close)
        swap = mock.patch.object(db, "_pool", pool)
        swap.start()
        self.addCleanup(swap.stop)
        self.pool = pool

    async def others_wait(self, page) -> float:
        work = asyncio.create_task(page())
        await asyncio.sleep(0.05)
        since = asyncio.get_running_loop().time()
        await db.fetchval("select 1")
        waited = asyncio.get_running_loop().time() - since
        await work
        return waited

    async def test_a_page_with_eight_reads(self):
        async def page():
            db.many_reads()
            await asyncio.gather(*(db.fetch(SLOW) for _ in range(6)), db.fetchrow(SLOW), db.fetchval(SLOW))
        self.assertLess(await self.others_wait(page), 0.2)

    async def test_reads_that_start_reads_never_block_each_other(self):
        async def inner():
            return await asyncio.gather(*(db.fetchval("select 1") for _ in range(4)))

        async def page():
            db.many_reads()
            return await asyncio.gather(inner(), inner(), inner(), db.fetchval("select 1"))
        async with asyncio.timeout(10):
            await asyncio.gather(*(page() for _ in range(8)))

    async def test_a_failed_read_gives_its_place_back(self):
        async def page():
            db.many_reads()
            for _ in range(6):
                with self.assertRaises(asyncpg.PostgresError):
                    await db.fetch("select 1/0")
            return await db.fetchval("select 7")
        async with asyncio.timeout(10):
            self.assertEqual(await asyncio.create_task(page()), 7)
        self.assertEqual(self.pool.get_idle_size(), 4)

    async def test_asking_whether_the_data_changed_does_not_queue(self):
        async with self.pool.acquire() as c:
            await c.execute("create table if not exists audit_log(org_id text, created_at timestamptz)")
            await c.execute("create table if not exists pos_connections(org_id text, updated_at timestamptz)")

        async def page():
            db.many_reads()
            slow = [asyncio.create_task(db.fetch(SLOW)) for _ in range(6)]
            await asyncio.sleep(0.05)
            since = asyncio.get_running_loop().time()
            await db.data_version("nobody")
            waited = asyncio.get_running_loop().time() - since
            self.assertTrue(db._many_reads.get(), "the page stays marked afterwards")
            await asyncio.gather(*slow)
            return waited
        self.assertLess(await asyncio.create_task(page()), 0.2)

    async def test_only_that_page_is_marked(self):
        async def page():
            db.many_reads()
        await asyncio.create_task(page())
        self.assertFalse(db._many_reads.get())


class WhereItApplies(unittest.TestCase):
    def test_the_mark_reaches_the_endpoint(self):
        app = FastAPI()
        app.dependency_overrides[org_ctx] = lambda: None

        @app.get("/heavy", dependencies=[Depends(many_reads)])
        async def heavy():
            return db._many_reads.get()

        @app.get("/light")
        async def light():
            return db._many_reads.get()
        with TestClient(app) as c:
            self.assertEqual([c.get(p).json() for p in ("/heavy", "/light", "/heavy", "/light")], [True, False, True, False])

    def test_insights_and_reports_are_marked_and_nothing_else(self):
        from app.main import app
        marked = {r.path.split("/")[1] for r in iter_route_contexts(app.routes) if any(d.call is many_reads for d in getattr(getattr(r, "dependant", None), "dependencies", []))}
        self.assertLessEqual({"insights", "reports"}, marked)
        self.assertFalse(marked & {"me", "ws", "data", "org", "public"})
