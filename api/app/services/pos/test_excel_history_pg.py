"""T4.3 — Excel history and historical cost, on a disposable PostgreSQL.

Excel remains the owner of what it imported: a Connect sync may add to the
ledger but never rewrite a sale it does not own, and a catalogue change never
reaches back into a sale that has already happened. `unit_cost` is the cost at
the moment of sale and is recorded once; changing a product's cost afterwards
leaves every historical line exactly as it was, because the reports read the
line, not the catalogue.
"""

import datetime as dt
import unittest.mock as mock
import uuid
from decimal import Decimal

import httpx

from app.services.pos import identity, jobs, loyverse, loyverse_oauth, model, pipeline
from app.services.pos.pg_support import ConnectPostgresCase
from app.services.pos.test_loyverse import DOC_RECEIPT, STORE, STORES, synthetic

IMPORT_SINCE = "2020-06-23T00:00:00.000Z"
NOW = dt.datetime(2020, 6, 24, 12, tzinfo=dt.timezone.utc)
SOLD_AT = dt.datetime(2020, 6, 23, 8, 34, 45, tzinfo=dt.timezone.utc)


def _at(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


class ExcelHistoryCase(ConnectPostgresCase):
    """One Excel-imported sale (no owning connection) and one Loyverse connection."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.receipts = [DOC_RECEIPT]
        self.branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Main store') returning id", self.org)
        self.product_id = await self.pool.fetchval(
            """insert into products(org_id,name,sku,cost,price) values($1,'Ice cream','10010',5,10)
               returning id""", self.org)
        # The history Excel owns: same invoice number the source will serve.
        self.excel_sale = uuid.uuid4()
        await self.pool.execute(
            """insert into sales(id,org_id,branch_id,invoice_number,sold_at,subtotal,discount,tax,total,
                                 payment_method,status)
               values($1,$2,$3,'2-1008',$4,100,10,5,95,'cash','completed')""",
            self.excel_sale, self.org, self.branch, SOLD_AT)
        await self.pool.execute(
            """insert into sale_items(id,org_id,sale_id,product_id,quantity,unit_price,unit_cost,discount,line_total)
               values($1,$2,$3,$4,4,25,3,10,90)""",
            uuid.uuid4(), self.org, self.excel_sale, self.product_id)
        await self.pool.execute("update pos_connections set config=$2 where id=$1", self.connection_id,
                                {"channel": "in_store", "auto_sync": True, "store_names": {STORE: "Main store"},
                                 "allowed_store_ids": [STORE], "branch_map": {STORE: str(self.branch)},
                                 "import_since": IMPORT_SINCE})
        real_adapter = loyverse.LoyverseAdapter

        def build(*args, **kwargs):
            kwargs.setdefault("transport", httpx.MockTransport(self.handle))
            kwargs.setdefault("now", lambda: NOW)
            return real_adapter(*args, **kwargs)

        self.enterContext(mock.patch.object(loyverse, "LoyverseAdapter", build))
        self.enterContext(mock.patch.object(loyverse_oauth, "access_token",
                                            mock.AsyncMock(return_value="synthetic-access-token")))

    def handle(self, request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/receipts"):
            return httpx.Response(200, json={})
        low, high = _at(request.url.params["updated_at_min"]), _at(request.url.params["updated_at_max"])
        return httpx.Response(200, json={"receipts": [r for r in self.receipts
                                                      if low <= _at(r["updated_at"]) < high], "cursor": None})

    async def excel_row(self) -> dict:
        return dict(await self.pool.fetchrow(
            """select invoice_number, subtotal, discount, tax, total, status, pos_connection_id, sold_at
               from sales where id=$1""", self.excel_sale))

    async def excel_items(self) -> list[dict]:
        return [dict(r) for r in await self.pool.fetch(
            """select quantity, unit_price, unit_cost, discount, line_total from sale_items
               where sale_id=$1 order by unit_cost""", self.excel_sale)]

    async def connection(self) -> dict:
        return dict(await self.pool.fetchrow(
            "select * from pos_connections where id=$1 and org_id=$2", self.connection_id, self.org))

    async def sync(self):
        await jobs.enqueue(self.org, self.connection_id, kind="incremental", trigger="manual")
        return await jobs.run_one()


class ExcelOwnedSaleTests(ExcelHistoryCase):
    async def test_a_sync_over_the_same_invoice_leaves_the_excel_sale_untouched(self):
        before, items_before = await self.excel_row(), await self.excel_items()
        self.assertIsNone(before["pos_connection_id"], "Excel history has no owning connection")

        self.assertEqual((await self.sync())["status"], "success")

        self.assertEqual(await self.excel_row(), before, "every figure is as Excel left it")
        self.assertEqual(await self.excel_items(), items_before)
        owned = await self.pool.fetch(
            "select id from sales where org_id=$1 and pos_connection_id is not null", self.org)
        self.assertEqual(len(owned), 1, "the imported receipt is a row of its own, under its connection")

    async def test_connect_refuses_to_replace_a_sale_it_does_not_own(self):
        """The source record points at Excel's row: the event is reviewed, not applied."""
        await self.pool.execute(
            """insert into pos_source_records(org_id,provider_code,account_ref,entity,event_type,
                   external_id,internal_id,content_hash,connection_id)
               values($1,'loyverse',$2,'sales','sale','2-1008',$3,'a-different-fingerprint',$4)""",
            self.org, (await self.connection())["account_ref"], str(self.excel_sale), self.connection_id)
        before, items_before = await self.excel_row(), await self.excel_items()

        await self.sync()

        self.assertEqual(await self.excel_row(), before)
        self.assertEqual(await self.excel_items(), items_before)
        error = await self.pool.fetchrow(
            "select event_type, external_id, error from pos_sync_errors where org_id=$1", self.org)
        self.assertEqual(error["external_id"], "2-1008")
        self.assertIn("excel", error["error"].lower())
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from sales where org_id=$1", self.org), 1, "nothing was inserted beside it")

    async def test_a_void_cannot_void_an_excel_sale(self):
        await self.pool.execute(
            """insert into pos_source_records(org_id,provider_code,account_ref,entity,event_type,
                   external_id,internal_id,content_hash,connection_id)
               values($1,'loyverse',$2,'sales','sale','2-1008',$3,'a-different-fingerprint',$4)""",
            self.org, (await self.connection())["account_ref"], str(self.excel_sale), self.connection_id)
        self.receipts = [synthetic(cancelled_at="2020-06-23T09:00:00.000Z")]

        await self.sync()

        self.assertEqual((await self.excel_row())["status"], "completed",
                         "Excel's sale is not voided by a source that does not own it")

    async def test_the_guard_holds_even_without_the_owner_check(self):
        """Defence in depth: the sale writer itself refuses an unowned row."""
        connection = await self.connection()
        event = loyverse.map_receipt(dict(DOC_RECEIPT), STORES)
        resolver = identity.Resolver(str(self.org), connection)
        async with self.pool.acquire() as c, c.transaction():
            with self.assertRaises(identity.Conflict) as caught:
                await pipeline._apply_sale(c, str(self.org), str(self.connection_id), event,
                                           str(self.excel_sale), resolver, channel="in_store",
                                           adjust_inventory=True)
        self.assertEqual(str(caught.exception), "excel_owned_sale")
        self.assertEqual(await self.excel_items(), [
            {"quantity": Decimal("4.000"), "unit_price": Decimal("25.000"), "unit_cost": Decimal("3.000"),
             "discount": Decimal("10.000"), "line_total": Decimal("90.000")}])


class HistoricalCostTests(ExcelHistoryCase):
    async def test_a_catalogue_change_never_recomputes_a_historical_unit_cost(self):
        """products.cost is today's cost; sale_items.unit_cost is the cost at the sale."""
        await self.sync()
        imported = dict(await self.pool.fetchrow(
            """select si.unit_cost, si.unit_price from sale_items si join sales s on s.id=si.sale_id
               where s.org_id=$1 and s.pos_connection_id is not null""", self.org))
        self.assertEqual(imported["unit_cost"], Decimal("5.000"))

        # The merchant reprices the item at the source; the catalogue follows.
        await self.pool.execute("update products set pos_connection_id=$2 where id=$1",
                                self.product_id, self.connection_id)
        connection = await self.connection()
        resolver = identity.Resolver(str(self.org), connection)
        update = model.Event(model.EVENT_PRODUCT, "p-10010", NOW, model.ProductUpdate(
            external_id="p-10010", product=model.ProductRef("Ice cream", sku="10010"),
            cost=Decimal("9"), price=Decimal("20")))
        async with self.pool.acquire() as c, c.transaction():
            await pipeline._apply_product(c, str(self.org), str(self.connection_id), update, resolver)

        self.assertEqual(tuple(await self.pool.fetchrow(
            "select cost, price from products where id=$1", self.product_id)),
            (Decimal("9.000"), Decimal("20.000")), "the catalogue follows the source")
        after = dict(await self.pool.fetchrow(
            """select si.unit_cost, si.unit_price from sale_items si join sales s on s.id=si.sale_id
               where s.org_id=$1 and s.pos_connection_id is not null""", self.org))
        self.assertEqual(after, imported, "the line that already happened is untouched")
        self.assertEqual((await self.excel_items())[0]["unit_cost"], Decimal("3.000"),
                         "Excel's historical cost is untouched too")

    async def test_connect_cannot_reprice_a_product_it_does_not_own(self):
        connection = await self.connection()
        resolver = identity.Resolver(str(self.org), connection)
        update = model.Event(model.EVENT_PRODUCT, "p-10010", NOW, model.ProductUpdate(
            external_id="p-10010", product=model.ProductRef("Ice cream", sku="10010"),
            cost=Decimal("9"), price=Decimal("20")))
        async with self.pool.acquire() as c, c.transaction():
            await pipeline._apply_product(c, str(self.org), str(self.connection_id), update, resolver)

        row = await self.pool.fetchrow("select cost, price, pos_connection_id from products where id=$1",
                                       self.product_id)
        self.assertEqual((row["cost"], row["price"]), (Decimal("5.000"), Decimal("10.000")),
                         "an Excel-owned product keeps its own cost and price")
        self.assertIsNone(row["pos_connection_id"])

    async def test_a_replayed_receipt_does_not_restate_its_own_cost(self):
        await self.sync()
        before = await self.pool.fetch(
            """select si.unit_cost, si.unit_price, si.line_total from sale_items si
               join sales s on s.id=si.sale_id where s.pos_connection_id is not null and s.org_id=$1""",
            self.org)
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1",
                                self.connection_id)
        await self.sync()
        self.assertEqual(await self.pool.fetch(
            """select si.unit_cost, si.unit_price, si.line_total from sale_items si
               join sales s on s.id=si.sale_id where s.pos_connection_id is not null and s.org_id=$1""",
            self.org), before)
