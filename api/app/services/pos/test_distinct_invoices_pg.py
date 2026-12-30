"""Two different invoices are both kept, even when they share a number, a day, a branch and a price before discounts."""
import datetime as dt
import types
import unittest
import uuid
from decimal import Decimal as D

from app.services.pos import incoming, model, pipeline
from app.services.pos.pg_support import ConnectPostgresCase

FULL = [("Rice", 2, "1.250", "0"), ("Milk", 2, "1.100", "0")]
LESS = [("Rice", 2, "1.250", "0"), ("Milk", 2, "1.100", "0.300")]
OTHER = [("Oil", 1, "4.700", "0.300")]
SOURCES = ("file_export", "loyverse", "woocommerce")
AT = dt.datetime(2026, 5, 1, 10, 15, tzinfo=model.AMMAN)
LATER = AT + dt.timedelta(hours=4)


class DifferentInvoices(ConnectPostgresCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.branch = await self.pool.fetchval("insert into branches(org_id,name) values($1,'Main') returning id", self.org)

    async def send(self, source, lines, at=AT):
        row = await self.pool.fetchrow(
            """insert into pos_connections(org_id,provider_code,account_ref,display_name,status,config) values($1,$2,$3,'Till','connected',$4) returning *""",
            self.org, source, str(uuid.uuid4()), {"branch_map": {"main": str(self.branch)}})
        sale = model.Sale(external_id="1001", invoice_number="1001", occurred_at=at, store_id="main", lines=[
            model.SaleLine(product=incoming.reference(types.SimpleNamespace(name=n, sku=None, barcode=None, id=None, category=None, price=D(p))),
                           quantity=D(q), unit_price=D(p), discount=D(off)) for n, q, p, off in lines])
        done = await pipeline.apply_events(str(self.org), dict(row), [
            model.Event(type=model.EVENT_SALE, external_id="1001", occurred_at=at, payload=sale, version="1")], catalogue=True)
        self.assertEqual(done["failed"], 0, done)

    async def kept(self, *sent):
        await self.pool.execute("delete from sales where org_id=$1", self.org)
        for one in sent:
            await self.send(*one)
        return await self.pool.fetchval("select count(*) from sales where org_id=$1", self.org)

    async def test_a_discount_on_the_new_one_does_not_hide_it(self):
        for first in SOURCES:
            for second in SOURCES:
                with self.subTest(first=first, second=second):
                    self.assertEqual(await self.kept((first, FULL), (second, OTHER)), 2, "other items")
                    self.assertEqual(await self.kept((first, FULL), (second, LESS, LATER)), 2, "another time")

    async def test_the_same_invoice_is_kept_once(self):
        for first in SOURCES:
            for second in SOURCES:
                with self.subTest(first=first, second=second):
                    self.assertEqual(await self.kept((first, LESS), (second, LESS)), 1)

    async def test_only_a_folder_repairs_what_a_folder_saved_at_full_price(self):
        self.assertEqual(await self.kept(("file_export", FULL), ("file_export", LESS)), 1)
        self.assertEqual(await self.kept(("loyverse", FULL), ("file_export", LESS)), 2)
        self.assertEqual(await self.kept(("file_export", FULL), ("loyverse", LESS)), 2)


if __name__ == "__main__":
    unittest.main()
