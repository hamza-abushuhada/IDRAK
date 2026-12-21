"""Exercise the offline identity review against a disposable PostgreSQL copy."""
from db.backfill_connect_identity import backfill

from .pg_support import ConnectPostgresCase


class IdentityBackfillTests(ConnectPostgresCase):
    async def product(self, owner):
        return await self.pool.fetchval(
            """insert into products(org_id, name, pos_connection_id)
               values ($1,'Same name',$2) returning id""", self.org, owner)

    async def source(self, external_id, product_id):
        await self.pool.execute(
            """insert into pos_source_records(org_id,connection_id,provider_code,account_ref,
                                              event_type,external_id,entity,internal_id,content_hash)
               select org_id,id,provider_code,account_ref,'product',$2,'products',$3,'test'
               from pos_connections where id=$1""", self.connection_id, external_id, product_id)

    async def test_dry_run_review_and_repeat(self):
        target = await self.product(self.connection_id)
        await self.source("item1", target)
        await self.product(self.connection_id)  # only name evidence
        await self.source("item2", await self.product(None))  # manual upload
        merged = await self.product(self.connection_id)
        await self.source("item3", merged)
        await self.source("item4", merged)

        async with self.pool.acquire() as conn:
            dry = await backfill(conn, self.org)
            self.assertEqual(dry["counts"], {"eligible": 1, "wrong_owner": 1,
                                             "no_product_event": 1, "ambiguous": 2})
            self.assertEqual(dry["inserted"], 0)
            self.assertFalse(await conn.fetchval("select exists(select 1 from pos_entity_map)"))
            applied = await backfill(conn, self.org, dry["digest"])
            self.assertEqual(applied["inserted"], 1)
            row = await conn.fetchrow("select external_id,internal_id from pos_entity_map where org_id=$1",
                                      self.org)
            self.assertEqual(tuple(row), ("item1", target))
            repeat = await backfill(conn, self.org)
            self.assertEqual(repeat["counts"]["already_linked"], 1)
            self.assertEqual(repeat["counts"]["eligible"], 0)

    async def test_changed_proposal_aborts_and_existing_link_wins(self):
        original = await self.product(self.connection_id)
        await self.source("item", original)
        async with self.pool.acquire() as conn:
            dry = await backfill(conn, self.org)
            replacement = await self.product(self.connection_id)
            await conn.execute(
                """insert into pos_entity_map(org_id,connection_id,kind,external_id,internal_id)
                   values ($1,$2,'product','item',$3)""", self.org, self.connection_id, replacement)
            await self.source("additional", await self.product(self.connection_id))
            with self.assertRaisesRegex(ValueError, "reviewed digest"):
                await backfill(conn, self.org, dry["digest"])
            self.assertEqual(await conn.fetchval("select count(*) from pos_entity_map"), 1)
            revised = await backfill(conn, self.org)
            self.assertEqual(revised["counts"]["conflicting_link"], 1)
            await backfill(conn, self.org, revised["digest"])
            self.assertEqual(await conn.fetchval(
                "select internal_id from pos_entity_map where org_id=$1 and external_id='item'",
                self.org), replacement)

    async def test_source_account_must_agree_with_connection(self):
        await self.source("stale", await self.product(self.connection_id))
        await self.pool.execute(
            "update pos_source_records set account_ref='different' where org_id=$1", self.org)
        async with self.pool.acquire() as conn:
            dry = await backfill(conn, self.org)
            self.assertEqual(dry["counts"], {"invalid_source": 1})
            applied = await backfill(conn, self.org, dry["digest"])
            self.assertEqual(applied["inserted"], 0)
