import unittest.mock as mock

from app.services.pos import jobs, pipeline
from app.services.pos.pg_support import ConnectPostgresCase


class DrainCase(ConnectPostgresCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Main store') returning id", self.org)

    async def a_shop(self, provider, account_ref) -> str:
        return await self.pool.fetchval(
            """insert into pos_connections(org_id, provider_code, account_ref, display_name,
                                           status, config)
               values($1,$2,$3,$3,'connected',$4) returning id""",
            self.org, provider, account_ref,
            {"auto_sync": True, "channel": "online",
             "branch_map": {account_ref: str(self.branch)},
             "store_names": {account_ref: "Main store"}})

    async def queued(self, kind=None) -> int:
        if kind:
            return await self.pool.fetchval(
                "select count(*) from pos_jobs where org_id=$1 and kind=$2 and state='queued'",
                self.org, kind)
        return await self.pool.fetchval(
            "select count(*) from pos_jobs where org_id=$1 and state='queued'", self.org)

    async def enqueue_stream(self, connection_id, kind):
        await self.pool.execute(
            """insert into pos_jobs(org_id, connection_id, kind, payload)
               values($1,$2,$3,'{"trigger":"initial"}'::jsonb)""", self.org, connection_id, kind)


class OneInvocationEmptiesTheQueue(DrainCase):
    async def test_every_waiting_shop_is_worked_not_just_the_oldest(self):
        shops = [self.connection_id]
        for n in range(3):
            shops.append(await self.a_shop("woocommerce", f"shop-{n}.example.test"))
        for shop in shops:
            await jobs.enqueue(self.org, shop)
        self.assertEqual(await self.queued(), 4)

        with mock.patch.object(pipeline, "run_sync", return_value={"status": "success"}) as sync:
            outcome = await jobs.run_due()

        self.assertEqual(outcome["processed"], 4, "one invocation, every shop")
        self.assertEqual(sync.await_count, 4)
        self.assertEqual(await self.queued(), 0)
        self.assertEqual(outcome["status"], "success")

    async def test_the_newest_shop_is_not_left_behind_the_oldest_job(self):
        newcomer = await self.a_shop("woocommerce", "newcomer.example.test")
        await jobs.enqueue(self.org, self.connection_id)
        await jobs.enqueue(self.org, newcomer)

        worked = []
        async def record(org_id, user_id, connection, **kw):
            worked.append(str(connection["id"]))
            return {"status": "success"}

        with mock.patch.object(pipeline, "run_sync", side_effect=record):
            await jobs.run_due()

        self.assertIn(str(newcomer), worked, "the shop that just connected was imported")
        self.assertEqual(len(worked), 2)

    async def test_an_empty_queue_is_idle_and_costs_one_claim(self):
        with mock.patch.object(pipeline, "run_sync") as sync:
            outcome = await jobs.run_due()
        self.assertEqual((outcome["processed"], outcome["status"]), (0, "idle"))
        sync.assert_not_awaited()

    async def test_the_budget_stops_the_loop_and_leaves_the_rest_queued(self):
        for n in range(3):
            await jobs.enqueue(self.org, await self.a_shop("woocommerce", f"slow-{n}.example.test"))
        with mock.patch.object(pipeline, "run_sync", return_value={"status": "success"}):
            outcome = await jobs.run_due(limit=1)
        self.assertEqual(outcome["processed"], 1)
        self.assertEqual(await self.queued(), 2, "the rest wait for the next invocation")

    async def test_a_shop_that_refused_records_is_not_hidden_by_the_others(self):
        bad = await self.a_shop("woocommerce", "bad.example.test")
        await jobs.enqueue(self.org, bad)
        await jobs.enqueue(self.org, self.connection_id)

        async def one_refuses(org_id, user_id, connection, **kw):
            if str(connection["id"]) == str(bad):
                return {"status": "failed", "imported": 0, "failed": 2}
            return {"status": "success"}

        with mock.patch.object(pipeline, "run_sync", side_effect=one_refuses):
            outcome = await jobs.run_due()

        self.assertEqual(outcome["processed"], 2, "the healthy shop is still synced")
        self.assertEqual(outcome["failed"], 1)
        self.assertEqual(outcome["status"], "failed", "the window reports the refusal")

    async def test_a_shop_whose_source_blinked_is_retried_not_called_a_success(self):
        await jobs.enqueue(self.org, self.connection_id)
        with mock.patch.object(pipeline, "run_sync", side_effect=jobs.SourceTemporaryError("blink")):
            outcome = await jobs.run_due()
        self.assertEqual((outcome["processed"], outcome["retried"], outcome["failed"]), (1, 1, 0))
        self.assertEqual(outcome["status"], "retry")


class ANewShopsProductsAndStockDoNotWaitADay(DrainCase):
    async def test_the_sync_route_works_the_streams_it_is_given(self):
        shop = await self.a_shop("woocommerce", "fresh.example.test")
        await self.enqueue_stream(shop, "catalog")
        await self.enqueue_stream(shop, "inventory")

        with mock.patch.object(pipeline, "run_stream", return_value={"status": "success"}) as stream:
            outcome = await jobs.run_maintenance(limit=4, budget_seconds=60, kinds=jobs.STREAM_KINDS)

        self.assertEqual(outcome["processed"], 2)
        self.assertCountEqual([call.args[2] for call in stream.await_args_list],
                              ["catalog", "inventory"])
        self.assertEqual(await self.queued(), 0)

    async def test_it_never_takes_the_daily_passes(self):
        shop = await self.a_shop("loyverse", "till.example.test")
        await self.enqueue_stream(shop, "reconcile")
        await self.enqueue_stream(shop, "webhook_health")

        with mock.patch.object(pipeline, "run_stream", return_value={"status": "success"}) as stream:
            outcome = await jobs.run_maintenance(limit=4, budget_seconds=60, kinds=jobs.STREAM_KINDS)

        self.assertEqual(outcome["processed"], 0, "not this caller's work")
        stream.assert_not_awaited()
        self.assertEqual(await self.queued("reconcile"), 1)
        self.assertEqual(await self.queued("webhook_health"), 1)

    async def test_the_daily_pass_still_takes_all_four(self):
        shop = await self.a_shop("loyverse", "till2.example.test")
        await self.enqueue_stream(shop, "reconcile")
        await self.enqueue_stream(shop, "catalog")
        with mock.patch.object(pipeline, "run_stream", return_value={"status": "success"}), \
             mock.patch("app.services.pos.reconcile.run", return_value={"status": "success"}):
            outcome = await jobs.run_maintenance(limit=4, budget_seconds=60)
        self.assertEqual(outcome["processed"], 2)

    async def test_one_shops_streams_are_worked_without_touching_anothers(self):
        mine = await self.a_shop("woocommerce", "mine.example.test")
        theirs = await self.a_shop("woocommerce", "theirs.example.test")
        await self.enqueue_stream(mine, "catalog")
        await self.enqueue_stream(theirs, "catalog")

        with mock.patch.object(pipeline, "run_stream", return_value={"status": "success"}) as stream:
            outcome = await jobs.run_maintenance(2, 60, jobs.STREAM_KINDS, self.org, mine)

        self.assertEqual(outcome["processed"], 1)
        self.assertEqual(str(stream.await_args.args[1]["id"]), str(mine))
        self.assertEqual(await self.queued("catalog"), 1, "the other shop's work is untouched")
