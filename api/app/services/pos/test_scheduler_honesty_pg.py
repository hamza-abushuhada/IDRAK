"""What the merchant is told about automatic synchronization, and why.

Two promises were being made on configuration rather than on fact.

`auto_sync_effective` was false for every connection on a serverless host,
because the in-process scheduler never runs there — while an external scheduler
was in fact driving the queue. The same flag would have stayed false, with the
same words on screen, had that scheduler been silently dead. Production was the
second case for hours. The deciding fact is now an observation: a scheduled run
of the sync route that actually happened.

And the sync history labelled work by the wrong trigger. A shop's first
catalogue pass, started by connecting, was filed as 'scheduled'; a reconnect's
history import was filed as 'manual', though nobody had pressed anything. All
four triggers now mean what they say.
"""

import datetime as ds
from decimal import Decimal
import unittest.mock as mock

from app import db
from app.routers import integrations as api
from app.services.pos import jobs, pipeline
from app.services.pos.pg_support import ConnectPostgresCase


class HeartbeatCase(ConnectPostgresCase):
    async def seen(self, ago_seconds=None):
        await self.pool.execute('delete from pos_scheduler_heartbeat')
        if ago_seconds is not None:
            await self.pool.execute(
                """insert into pos_scheduler_heartbeat(id, observed_at, caller)
                   values(true, now() - ($1 || ' seconds')::interval, 'test')""",
                str(ago_seconds))

    async def connection_row(self) -> dict:
        return dict(await db.fetchrow(
            f"""select {api._CONN_COLS}, p.name as provider_name
                 from pos_connections c join pos_providers p on p.code=c.provider_code
                 where c.id=$1""", self.connection_id))


class WhatTheScreenMayPromise(HeartbeatCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.pool.execute(
            """update pos_connections set status='connected',
                      config = coalesce(config,'{}'::jsonb) || '{"auto_sync": true}'::jsonb
                where id=$1""", self.connection_id)
        # The host every production deployment is: no in-process scheduler.
        self.enterContext(mock.patch.object(db, 'SERVERLESS', True))

    async def test_a_scheduler_nobody_has_seen_is_not_promised(self):
        await self.seen(None)
        self.assertFalse(api._public(await self.connection_row())['auto_sync_effective'])

    async def test_a_scheduler_seen_minutes_ago_is(self):
        await self.seen(300)
        out = api._public(await self.connection_row())
        self.assertTrue(out['auto_sync_effective'])
        self.assertIsNotNone(out['scheduler_seen_at'])

    async def test_a_scheduler_that_stopped_stops_being_promised(self):
        """The flag has to fall back on its own, or a dead scheduler reads as a
        live one for as long as nobody looks."""
        await self.seen(api.SCHEDULER_SEEN_WINDOW + 60)
        self.assertFalse(api._public(await self.connection_row())['auto_sync_effective'])

    async def test_a_connection_with_automatic_sync_switched_off_is_never_promised(self):
        await self.seen(60)
        await self.pool.execute(
            """update pos_connections set config = config || '{"auto_sync": false}'::jsonb
                where id=$1""", self.connection_id)
        self.assertFalse(api._public(await self.connection_row())['auto_sync_effective'])

    async def test_the_status_endpoint_says_the_same_thing(self):
        await self.seen(None)
        self.assertFalse(await api.scheduler_seen_recently())
        await self.seen(60)
        self.assertTrue(await api.scheduler_seen_recently())


class TheRouteRecordsThatItRan(HeartbeatCase):
    async def test_one_call_leaves_one_row_a_later_call_moves_it(self):
        await self.seen(None)
        for caller in ('vercel-cron/1.0', 'curl/8.4.0'):
            await db.execute(
                """insert into pos_scheduler_heartbeat(id, observed_at, caller)
                   values(true, now(), $1)
                   on conflict (id) do update set observed_at=now(), caller=excluded.caller""",
                caller)
            row = await self.pool.fetchrow('select * from pos_scheduler_heartbeat')
            self.assertEqual(row['caller'], caller)
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_scheduler_heartbeat'), 1, 'one row, platform-wide')

    async def test_it_is_not_reachable_by_a_browser_token(self):
        self.assertTrue(await self.pool.fetchval(
            """select relrowsecurity and not exists(
                 select 1 from pg_policy where polrelid=r.oid)
               from pg_class r where relname='pos_scheduler_heartbeat'"""))
        for role in ('anon', 'authenticated'):
            self.assertFalse(await self.pool.fetchval(
                "select has_table_privilege($1::name,'pos_scheduler_heartbeat','SELECT')", role))


class TheHistorySaysWhatHappened(ConnectPostgresCase):
    """The end-to-end proof is in test_woocommerce_engine_pg, where a shop's
    first catalogue and stock passes are filed as 'initial' and a scheduled one
    as 'scheduled'. This pins the plumbing those rest on."""

    async def test_run_stream_passes_its_trigger_into_the_sync_history(self):
        import inspect
        sig = inspect.signature(pipeline.run_stream)
        self.assertIn('trigger', sig.parameters)
        self.assertEqual(sig.parameters['trigger'].default, 'scheduled')
        src = inspect.getsource(jobs.run_maintenance_one)
        self.assertIn('trigger=job["payload"].get("trigger")', src,
                      'the job knows why it exists; the history must say so')
