import importlib.util
from pathlib import Path
from unittest import mock

from app.services.pos import pipeline, woocommerce as woo
from app.services.pos.test_store_identity_pg import MOVED, OTHER_UID, IdentityCase
from app.services.pos.test_woocommerce import DOC_ORDER

_spec = importlib.util.spec_from_file_location(
    'duplicate_books', Path(__file__).resolve().parents[4] / 'tools' / 'repair' / 'duplicate_books.py')
books = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(books)


class Repairing(IdentityCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.orders = [DOC_ORDER, {**DOC_ORDER, 'id': 728, 'number': '728'}]
        self.first = self.connection['connection_id']
        await self.fill(self.first)
        self.sites[MOVED] = {'uid': OTHER_UID, 'home': f'https://{MOVED}'}
        self.second = (await self.link_at(MOVED))['connection_id']
        await self.fill(self.second)
        await self.pool.execute("update pos_connections set status='disconnected' where id=$1", self.first)

    async def conn(self, cid):
        return dict(await self.pool.fetchrow('select * from pos_connections where id=$1', cid))

    async def fill(self, cid):
        with self.patched():
            for stream in ('catalog', 'inventory'):
                await pipeline.run_stream(str(self.org), await self.conn(cid), stream)
            row = await self.conn(cid)
            # Two copies as they were saved before the same invoice was recognised across connections.
            with mock.patch.object(pipeline, '_same_invoice', mock.AsyncMock(return_value=None)):
                await pipeline.apply_events(str(self.org), row, [
                    woo.map_order(o, branch='x', store_id=row['account_ref']) for o in self.orders])

    async def test_a_store_connected_twice_is_counted_once(self):
        await self.pool.execute('delete from sales where pos_connection_id=$1', self.second)
        await self.pool.execute("delete from pos_source_records where connection_id=$1 and entity='sales'", self.second)
        row = await self.conn(self.second)
        with self.patched():
            await pipeline.apply_events(str(self.org), row, [
                woo.map_order(o, branch='x', store_id=row['account_ref']) for o in self.orders])
        self.assertEqual((await self.shape())['sales'], 2)

    async def test_one_copy_stays_and_undo_puts_everything_back(self):
        self.assertEqual((await self.shape())['sales'], 4)
        async with self.pool.acquire() as c:
            before = await books.fingerprint(c, self.org)
            async with c.transaction():
                repair = await books.store(c, self.first, self.second)
            after = await self.shape()
            self.assertEqual((after['sales'], after['branches']), (2, 1))
            self.assertEqual(await self.pool.fetchval(
                'select count(*) from sales where pos_connection_id=$1', self.second), 2)
            self.assertEqual(await self.pool.fetchval(
                'select count(*) from products where pos_connection_id=$1', self.first), 0)
            self.assertIsNotNone((await self.conn(self.first))['removed_at'])
            async with c.transaction():
                await books.undo(c, repair)
            self.assertEqual(await books.fingerprint(c, self.org), before)

    async def test_a_sale_only_the_duplicate_has_stops_it_before_anything_changes(self):
        await self.pool.execute("update sales set total=total+1 where id=(select id from sales "
                                "where pos_connection_id=$1 limit 1)", self.first)
        async with self.pool.acquire() as c:
            before = await books.fingerprint(c, self.org)
            with self.assertRaises(books.Refused):
                async with c.transaction():
                    await books.store(c, self.first, self.second)
            self.assertEqual(await books.fingerprint(c, self.org), before)

    async def test_a_live_connection_is_never_the_duplicate(self):
        async with self.pool.acquire() as c:
            with self.assertRaises(books.Refused):
                await books.store(c, self.second, self.first)

    async def test_an_orphan_goes_and_the_sale_the_source_knows_stays(self):
        async with self.pool.acquire() as c:
            known = await c.fetchrow('select * from sales where pos_connection_id=$1 limit 1', self.second)
            orphan = await c.fetchval(
                """insert into sales(org_id,branch_id,invoice_number,sold_at,subtotal,discount,total,payment_method,status,pos_connection_id)
                   select org_id,branch_id,invoice_number,sold_at,subtotal,discount,total,payment_method,status,pos_connection_id
                     from sales where id=$1 returning id""", known['id'])
            before = await books.fingerprint(c, self.org)
            async with c.transaction():
                repair = await books.orphan(c, self.second)
            self.assertIsNone(await c.fetchval('select 1 from sales where id=$1', orphan))
            self.assertEqual(await c.fetchval('select 1 from sales where id=$1', known['id']), 1)
            async with c.transaction():
                await books.undo(c, repair)
            self.assertEqual(await books.fingerprint(c, self.org), before)
