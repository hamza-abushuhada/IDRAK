"""Two passes reading the same receipt in the same instant must not both sell it.

Production proved this is not theoretical. On 2026-12-22 two webhook-triggered
pulls overlapped — job 6d3db6da began 3.5s after 33e3d236 and wrote its sale 3.1s
before that one committed — and both imported receipt 1-0005: two sale rows, one
source record pointing at the second, JD 2.500 counted twice in every total from
that moment on. The orphaned sale is invisible to every later pass, because the
record it left behind says the receipt is already imported.

What holds the line is `_lock_paired_source`: every path that applies events —
the pull, the webhook and reconciliation recovery — takes an advisory lock on
`pos-events:{org}:{provider}:{account}` for the life of its transaction, which is
exactly the namespace a receipt's identity lives in, so the read/decide/write
sequence of two overlapping passes cannot interleave. A read alone could never
have prevented this, and the unique index alone would not either: the sale is
written before the source record, so the loser's duplicate is already in the
books by the time the index refuses its record.

These tests run two real transactions against real PostgreSQL at once — the same
pipeline, the same pool, nothing about the race stubbed out — and assert that one
pass sells the receipt and the other recognises it as already sold. They pass on
the deployed code: the duplicate above was written by a build older than any
deployment Vercel still lists, and this is the cover that keeps the guarantee
from being lost again.
"""

import asyncio

from app.services.pos import pipeline
from app.services.pos.test_dedup_pg import TILL_STORE, TwoSourceCase, line, sale_event
from app.services.pos.test_loyverse import synthetic
from app.services.pos.test_reconcile_pg import ReconcileCase


class TwoPassesOneReceipt(TwoSourceCase):
    shares_orders = False

    async def _apply(self, event):
        return await pipeline.apply_events(str(self.org), await self.row(self.till), [event])

    async def sales_for(self, invoice) -> list[dict]:
        return [dict(r) for r in await self.pool.fetch(
            """select id, invoice_number, total, status from sales
               where org_id=$1 and invoice_number=$2""", self.org, invoice)]

    async def test_the_same_receipt_arriving_twice_at_once_is_sold_once(self):
        event = sale_event('R-5', store=TILL_STORE, invoice='1-0005')
        first, second = await asyncio.gather(self._apply(event), self._apply(event))

        rows = await self.sales_for('1-0005')
        self.assertEqual(len(rows), 1, f"the receipt was written {len(rows)} times")
        self.assertEqual({first['imported'], second['imported']}, {0, 1},
                         "exactly one pass may import it")
        self.assertEqual(first['failed'] + second['failed'], 0,
                         "the loser recognises a duplicate; it does not fail")
        self.assertEqual(first['skipped'] + second['skipped'], 1)

    async def test_the_books_hold_the_receipt_once(self):
        """The money, not just the row count."""
        event = sale_event('R-6', store=TILL_STORE, invoice='1-0006',
                           lines=[line(qty='2', price='9.000')])
        await asyncio.gather(self._apply(event), self._apply(event))

        self.assertEqual(
            await self.pool.fetchval(
                "select coalesce(sum(total),0) from sales where org_id=$1 and invoice_number=$2",
                self.org, '1-0006'),
            await self.pool.fetchval(
                "select total from sales where org_id=$1 and invoice_number=$2 limit 1",
                self.org, '1-0006'),
            "the receipt's total is counted once")
        self.assertEqual(
            await self.pool.fetchval(
                """select count(*) from sale_items
                   where sale_id in (select id from sales where org_id=$1 and invoice_number=$2)""",
                self.org, '1-0006'), 1)

    async def test_one_source_record_and_it_points_at_the_sale_that_exists(self):
        """The orphan is what made production's duplicate invisible."""
        event = sale_event('R-7', store=TILL_STORE, invoice='1-0007')
        await asyncio.gather(self._apply(event), self._apply(event))

        records = await self.pool.fetch(
            "select internal_id, content_hash from pos_source_records where org_id=$1 and external_id=$2",
            self.org, 'R-7')
        self.assertEqual(len(records), 1)
        self.assertNotEqual(records[0]['content_hash'], '', "the claim was rewritten with the real hash")
        self.assertEqual(
            str(records[0]['internal_id']),
            str((await self.sales_for('1-0007'))[0]['id']),
            "the record points at the one sale in the books")

    async def test_stock_moves_once(self):
        event = sale_event('R-8', store=TILL_STORE, invoice='1-0008',
                           lines=[line(qty='3', price='9.000')])
        await asyncio.gather(self._apply(event), self._apply(event))

        self.assertEqual(
            await self.pool.fetchval(
                """select quantity from inventory_levels
                   where org_id=$1 and branch_id=$2 and product_id=$3""",
                self.org, self.branch, self.product),
            97, "100 less the three sold, once")

    async def test_a_second_receipt_still_imports_normally(self):
        """The claim must not make the pipeline refuse ordinary new sales."""
        await self._apply(sale_event('R-9', store=TILL_STORE, invoice='1-0009'))
        result = await self._apply(sale_event('R-10', store=TILL_STORE, invoice='1-0010'))
        self.assertEqual(result['imported'], 1)
        self.assertEqual(len(await self.sales_for('1-0010')), 1)

    async def test_a_failed_receipt_leaves_no_claim_behind(self):
        """A rolled-back receipt must import cleanly later, not look imported."""
        bad = sale_event('R-11', store='a-store-this-connection-does-not-have', invoice='1-0011')
        result = await self._apply(bad)
        self.assertEqual(result['imported'], 0)
        self.assertEqual(
            await self.pool.fetchval(
                "select count(*) from pos_source_records where org_id=$1 and external_id=$2",
                self.org, 'R-11'), 0,
            "no claim survives a receipt that did not apply")


class TwoPullsOneReceipt(ReconcileCase):
    """The path production actually took: two webhook-triggered pulls at once.

    Jobs 33e3d236 and 6d3db6da overlapped — the second began 3.5 seconds after
    the first and wrote its sale 3.1 seconds before the first committed — and
    receipt 1-0005 was written by both.
    """

    async def _pull(self):
        return await pipeline.run_sync(str(self.org), None, await self.connection(), trigger="webhook")

    async def test_two_overlapping_pulls_sell_each_receipt_once(self):
        self.receipts = [synthetic(receipt_number="1-0005"),
                         synthetic(receipt_number="1-0006")]
        first, second = await asyncio.gather(self._pull(), self._pull())

        rows = await self.sales()
        self.assertEqual([r["invoice_number"] for r in rows], ["1-0005", "1-0006"],
                         f"each receipt once; got {[r['invoice_number'] for r in rows]}")
        self.assertEqual(first["imported"] + second["imported"], 2)
        self.assertEqual(first["failed"] + second["failed"], 0)

    async def test_the_second_pull_records_them_as_already_imported(self):
        self.receipts = [synthetic(receipt_number="1-0005")]
        first, second = await asyncio.gather(self._pull(), self._pull())
        loser = second if first["imported"] else first
        self.assertEqual(loser["skipped"], 1, "the duplicate is recognised, not re-sold")
