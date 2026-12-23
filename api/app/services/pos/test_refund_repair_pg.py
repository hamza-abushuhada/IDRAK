"""The repair for the rows the refund defects already wrote (migration 029).

It corrects no figure by hand. It rewinds each affected connection's sales
cursor to the floor its owner chose, so the fixed code re-reads that history
from the store and the pipeline replaces the stored documents through its
ordinary update path. What is tested here is the part a migration can get
wrong: who it touches, what it remembers, and whether running it twice does
anything the second time.
"""

import json
import pathlib
import uuid

from app.services.pos.pg_support import ConnectPostgresCase

MIGRATION = pathlib.Path(__file__).resolve().parents[3] / 'db' / 'migrations' / \
    '029_woocommerce_refund_repair.sql'
NAME = '029_woocommerce_refund_repair.sql'
FLOOR = '2026-11-22T22:28:48+00:00'
MOVED_ON = '2026-12-22T23:58:57'


class RepairCase(ConnectPostgresCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.sql = MIGRATION.read_text(encoding='utf-8')
        await self.pool.execute('delete from pos_repair_journal where migration=$1', NAME)
        self.addAsyncCleanup(self.pool.execute,
                             'delete from pos_repair_journal where migration=$1', NAME)

    async def a_shop(self, *, ref=None) -> str:
        """A WooCommerce connection with a floor and a cursor that has moved on."""
        return await self.pool.fetchval(
            """insert into pos_connections(org_id, provider_code, account_ref, display_name,
                                           status, config, cursor)
               values($1,'woocommerce',$2,'Shop','connected',$3::jsonb,$4::jsonb) returning id""",
            self.org, ref or f'{uuid.uuid4()}.example', {'import_since': FLOOR},
            {'updated_at_min': MOVED_ON, 'window_seconds': 604800})

    async def a_sale(self, conn_id, *, invoice, status, subtotal, tax='0.000') -> str:
        return await self.pool.fetchval(
            """insert into sales(org_id, pos_connection_id, invoice_number, status,
                                 subtotal, discount, tax, total, sold_at)
               values($1,$2,$3,$4,$5::numeric,0,$6::numeric,
                      ($5::numeric + $6::numeric), now()) returning id""",
            self.org, conn_id, invoice, status, subtotal, tax)

    async def a_refused_refund(self, conn_id, external_id='32-r33'):
        await self.pool.execute(
            """insert into pos_sync_errors(org_id, connection_id, event_type, external_id,
                                           payload, error, status)
               values($1,$2,'sale',$3,'{}'::jsonb,'refund_without_lines','open')""",
            self.org, conn_id, external_id)

    async def cursor_of(self, conn_id) -> dict:
        return await self.pool.fetchval(
            'select cursor from pos_connections where id=$1', conn_id) or {}

    async def run_repair(self):
        await self.pool.execute(self.sql)


class WhoItTouches(RepairCase):
    async def test_a_shop_with_a_negative_return_document_is_rewound_to_its_floor(self):
        shop = await self.a_shop()
        await self.a_sale(shop, invoice='21-R37', status='returned', subtotal='-12.500',
                          tax='-2.000')
        await self.a_sale(shop, invoice='21', status='completed', subtotal='12.500')
        await self.run_repair()
        self.assertEqual((await self.cursor_of(shop))['updated_at_min'],
                         '2026-11-22T22:28:48')
        self.assertEqual((await self.cursor_of(shop))['window_seconds'], 604800,
                         'only the sales checkpoint moves; the rest of the cursor stays')

    async def test_a_shop_whose_return_has_no_sale_of_its_own_is_rewound(self):
        shop = await self.a_shop()
        await self.a_sale(shop, invoice='32', status='returned', subtotal='4.500', tax='0.720')
        await self.run_repair()
        self.assertEqual((await self.cursor_of(shop))['updated_at_min'], '2026-11-22T22:28:48')

    async def test_a_shop_with_a_refund_it_refused_is_rewound(self):
        shop = await self.a_shop()
        await self.a_refused_refund(shop)
        await self.run_repair()
        self.assertEqual((await self.cursor_of(shop))['updated_at_min'], '2026-11-22T22:28:48')

    async def test_a_healthy_shop_is_left_exactly_as_it_was(self):
        """The repair has to be narrow, or it re-reads history for merchants who
        never had the defect and spends their request budget doing it."""
        shop = await self.a_shop()
        await self.a_sale(shop, invoice='40', status='completed', subtotal='10.000')
        await self.a_sale(shop, invoice='40-R9', status='returned', subtotal='3.000')
        await self.run_repair()
        self.assertEqual((await self.cursor_of(shop))['updated_at_min'], MOVED_ON)
        self.assertIsNone(await self.pool.fetchval(
            'select 1 from pos_repair_journal where migration=$1 and connection_id=$2',
            NAME, shop))

    async def test_a_loyverse_shop_is_never_touched(self):
        """Loyverse has always normalised a refund with abs(); the defect was
        WooCommerce's alone, and this must not disturb the provider that was
        right."""
        await self.pool.execute(
            """update pos_connections set cursor='{"updated_at_min": "2026-12-22T23:58:57"}'::jsonb
                where id=$1""", self.connection_id)
        await self.a_sale(self.connection_id, invoice='1-0005', status='returned',
                          subtotal='-2.500')
        await self.run_repair()
        self.assertEqual((await self.cursor_of(self.connection_id))['updated_at_min'], MOVED_ON)

    async def test_a_shop_with_no_floor_falls_back_to_when_it_was_connected(self):
        shop = await self.pool.fetchval(
            """insert into pos_connections(org_id, provider_code, account_ref, display_name,
                                           status, config, cursor, created_at)
               values($1,'woocommerce',$2,'Shop','connected','{}'::jsonb,$3::jsonb,
                      '2026-10-01T08:00:00+00:00') returning id""",
            self.org, f'{uuid.uuid4()}.example', {'updated_at_min': MOVED_ON})
        await self.a_refused_refund(shop, '7-r1')
        await self.run_repair()
        self.assertEqual((await self.cursor_of(shop))['updated_at_min'], '2026-10-01T08:00:00')


class WhatItRemembers(RepairCase):
    async def test_the_books_and_the_cursor_are_journaled_before_anything_moves(self):
        shop = await self.a_shop()
        await self.a_sale(shop, invoice='21', status='completed', subtotal='12.500', tax='2.000')
        await self.a_sale(shop, invoice='21-R37', status='returned', subtotal='-12.500',
                          tax='-2.000')
        await self.a_refused_refund(shop)
        await self.run_repair()
        before = await self.pool.fetchval(
            'select before from pos_repair_journal where migration=$1 and connection_id=$2',
            NAME, shop)
        self.assertEqual(before['cursor']['updated_at_min'], MOVED_ON)
        self.assertEqual(float(before['books']['gross']), 14.500)
        self.assertEqual(float(before['books']['returns']), -14.500)
        self.assertEqual(before['books']['completed'], 1)
        self.assertEqual(before['books']['returned'], 1)
        self.assertEqual(before['open_refund_errors'], 1)

    async def test_the_journal_is_enough_to_put_the_cursor_back(self):
        """Reversible means reversible with what was written down, not with a
        memory of what it used to be."""
        shop = await self.a_shop()
        await self.a_refused_refund(shop)
        await self.run_repair()
        await self.pool.execute(
            """update pos_connections c
                  set cursor = coalesce(c.cursor,'{}'::jsonb) || jsonb_build_object(
                        'updated_at_min', j.before->'cursor'->>'updated_at_min')
                 from pos_repair_journal j
                where j.migration=$1 and j.connection_id=c.id and c.id=$2""", NAME, shop)
        self.assertEqual((await self.cursor_of(shop))['updated_at_min'], MOVED_ON)


class RunningItTwice(RepairCase):
    async def test_the_second_run_changes_nothing(self):
        shop = await self.a_shop()
        await self.a_refused_refund(shop)
        await self.run_repair()
        # The shop re-reads, and its cursor walks forward again, as it would in
        # ordinary use. A second run must not drag it back.
        await self.pool.execute(
            """update pos_connections set cursor = cursor || '{"updated_at_min": "2026-12-23T10:00:00"}'::jsonb
                where id=$1""", shop)
        await self.run_repair()
        self.assertEqual((await self.cursor_of(shop))['updated_at_min'], '2026-12-23T10:00:00')
        self.assertEqual(await self.pool.fetchval(
            'select count(*) from pos_repair_journal where migration=$1 and connection_id=$2',
            NAME, shop), 1, 'one journal row per connection, however often it runs')

    async def test_it_deletes_nothing(self):
        shop = await self.a_shop()
        sale = await self.a_sale(shop, invoice='21-R37', status='returned', subtotal='-12.500')
        await self.a_refused_refund(shop)
        await self.run_repair()
        await self.run_repair()
        self.assertIsNotNone(await self.pool.fetchval('select 1 from sales where id=$1', sale))
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_sync_errors where connection_id=$1 and status='open'",
            shop), 1, 'an unresolved conflict stays unresolved until the refund imports')
