"""Identity and event atomicity checks against real PostgreSQL."""

import datetime as dt
from decimal import Decimal

from . import identity, model, pipeline, sync_logic
from .pg_support import ConnectPostgresCase


WHEN = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)


def receipt(*products, number="r1", version="1", **fields):
    lines = [model.SaleLine(p, Decimal(1), Decimal(10), Decimal(3)) for p in products]
    sale = model.Sale(number, number, WHEN, lines, store_id="store", **fields)
    return model.Event(model.EVENT_SALE, number, WHEN, sale, version=version)


class IdentityTests(ConnectPostgresCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Shop') returning id", self.org)
        self.connection = dict(await self.pool.fetchrow(
            "select * from pos_connections where id=$1", self.connection_id))
        self.connection["config"] = {"branch_map": {"store": str(self.branch)}}

    async def product(self, sku=None, barcode=None, *, owner=None):
        return await self.pool.fetchval(
            """insert into products(org_id,name,sku,barcode,cost,price,pos_connection_id)
               values($1,'Same name',$2,$3,4,10,$4) returning id""", self.org, sku, barcode, owner)

    async def process(self, *events):
        counts = sync_logic.SyncCounts()
        ctx = pipeline._proc_ctx(self.connection, str(self.org))
        async with self.pool.acquire() as conn, conn.transaction():
            for event in events:
                await pipeline._process_event(conn, ctx, event, counts, None)
        return counts

    async def test_external_id_then_barcode_then_unique_sku(self):
        a = await self.product("A", "11112222")
        b = await self.product("B", "22223333")
        first = model.ProductRef("Same name", external_id="v1", barcode="11112222", sku="B")
        second = model.ProductRef("Same name", external_id="v2", barcode="22223333")
        third = model.ProductRef("New label", external_id="v3", sku="b")
        self.assertEqual((await self.process(receipt(first, second, third))).imported, 1)
        changed = model.ProductRef("Renamed", external_id="v1", barcode="22223333", sku="B")
        self.assertEqual((await self.process(receipt(changed, number="r2"))).imported, 1)
        mapping = await self.pool.fetch(
            "select external_id,internal_id from pos_entity_map where org_id=$1", self.org)
        self.assertEqual(dict(mapping), {"v1": a, "v2": b, "v3": b})
        self.assertEqual(await self.pool.fetchval(
            """select i.product_id from sales s join sale_items i on i.sale_id=s.id
               where s.org_id=$1 and s.invoice_number='r2'""", self.org), a)

    async def test_name_only_unmatched_and_ambiguous_codes_go_to_review(self):
        await self.product("abc", "12345678")
        await self.product("ABC", "12345678")
        for i, (reason, fields) in enumerate([
            ("unmatched_product", {}), ("unmatched_product", {"sku": "missing"}),
            ("ambiguous_barcode", {"barcode": "12345678"}), ("ambiguous_sku", {"sku": "abc"}),
        ]):
            number = f"{reason}-{i}"
            event = receipt(model.ProductRef("Same name", **fields), number=number)
            # Seen twice, asked once: the second reading is the same question.
            self.assertEqual((await self.process(event, event)).failed, 1)
            conflicts = await self.pool.fetch(
                "select reason from pos_conflicts where org_id=$1 and external_id=$2 and status='open'",
                self.org, number)
            self.assertEqual([r["reason"] for r in conflicts], [reason])
        self.assertEqual(await self.pool.fetchval("select count(*) from products where org_id=$1", self.org), 2)
        self.assertEqual(await self.pool.fetchval("select count(*) from sales where org_id=$1", self.org), 0)
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_source_records where org_id=$1", self.org), 0)

    async def test_conflicted_update_rolls_back_sale_inventory_and_new_links(self):
        await self.product("good")
        first = model.ProductRef("First", sku="good", external_id="first")
        self.assertEqual((await self.process(receipt(first))).imported, 1)
        original = await self.pool.fetchval("select id from sales where org_id=$1", self.org)
        second = model.ProductRef("Second", sku="available", external_id="second")
        third = model.ProductRef("Third", sku="missing", external_id="third")
        await self.product("available")
        replacement = receipt(second, third, version="2")
        self.assertEqual((await self.process(replacement)).failed, 1)
        self.assertEqual(await self.pool.fetchval("select id from sales where org_id=$1", self.org), original)
        self.assertEqual(await self.pool.fetchval(
            "select quantity from inventory_levels where org_id=$1", self.org), -1)
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_entity_map where org_id=$1", self.org), 1)
        await self.product("missing")
        self.assertEqual((await self.process(replacement)).updated, 1)
        self.assertEqual(await self.pool.fetchval(
            "select status from pos_conflicts where org_id=$1", self.org), "resolved")
        self.assertEqual(await self.pool.fetchval(
            "select sum(quantity) from inventory_levels where org_id=$1", self.org), -2)

    async def test_store_rename_and_legacy_replay_keep_existing_branch_and_sale(self):
        await self.product("A")
        ref = model.ProductRef("A", sku="A", external_id="id-a")
        event = receipt(ref, branch="Old label")
        self.assertEqual((await self.process(event)).imported, 1)
        await self.pool.execute(
            "update pos_source_records set content_hash=$2 where org_id=$1",
            self.org, event.content_hash(legacy_receipt=True))
        self.assertEqual((await self.process(event)).skipped, 1)
        self.assertEqual((await self.process(receipt(ref, number="r2", branch="Renamed"))).imported, 1)
        self.assertEqual(await self.pool.fetchval(
            "select array_agg(distinct branch_id) from sales where org_id=$1", self.org), [self.branch])
        self.connection["config"] = {}
        self.assertEqual((await self.process(receipt(ref, number="r3", branch="Shop"))).failed, 1)
        self.assertEqual(await self.pool.fetchval(
            "select reason from pos_conflicts where org_id=$1", self.org), "unmapped_store")

    async def test_cross_tenant_targets_are_refused_and_maps_are_per_connection(self):
        other = await self.pool.fetchval("insert into organizations(name) values('Other') returning id")
        self.addAsyncCleanup(self.pool.execute, "delete from organizations where id=$1", other)
        foreign = await self.pool.fetchval(
            "insert into products(org_id,name,sku) values($1,'Other','S') returning id", other)
        await self.pool.execute(
            """insert into pos_entity_map(org_id,connection_id,kind,external_id,internal_id)
               values($1,$2,'product','same',$3)""", self.org, self.connection_id, foreign)
        local = await self.product("S")
        ref = model.ProductRef("Same name", sku="S", external_id="same")
        self.assertEqual((await self.process(receipt(ref))).failed, 1)
        second = await self.pool.fetchval(
            """insert into pos_connections(org_id,provider_code,account_ref,display_name)
               values($1,'loyverse','another','Another') returning id""", self.org)
        resolver = identity.Resolver(self.org, dict(self.connection, id=second))
        self.assertEqual(await resolver.product(self.pool, ref), local)
        foreign_branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Shop') returning id", other)
        self.connection["config"]["branch_map"]["store"] = str(foreign_branch)
        self.assertEqual((await self.process(receipt(ref, number="r2"))).failed, 1)
        self.assertEqual(await self.pool.fetchval(
            "select reason from pos_conflicts where org_id=$1 and external_id='r2'", self.org), "invalid_branch")

    async def test_customer_mapping_and_ambiguity(self):
        await self.product("A")
        ref = model.ProductRef("A", sku="A")
        customer = await self.pool.fetchval(
            "insert into customers(org_id,full_name,phone) values($1,'A','555') returning id", self.org)
        linked = receipt(ref, customer_phone="555", customer_external_id="member")
        self.assertEqual((await self.process(linked)).imported, 1)
        await self.pool.execute("insert into customers(org_id,full_name,phone) values($1,'B','555')", self.org)
        duplicate = receipt(ref, number="r2", customer_phone="555")
        mapped = receipt(ref, number="r3", customer_external_id="member")
        self.assertEqual((await self.process(duplicate, mapped)).status(), "partial")
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from sales where org_id=$1 and customer_id=$2", self.org, customer), 2)

    async def test_cashier_attribution_survives_for_real_providers(self):
        await self.product("A")
        ref = model.ProductRef("A", sku="A", external_id="id-a")
        known = await self.pool.fetchval(
            """insert into employees(org_id,branch_id,full_name) values($1,$2,'Noor') returning id""",
            self.org, self.branch)
        other_org = await self.pool.fetchval("insert into organizations(name) values('Other') returning id")
        self.addAsyncCleanup(self.pool.execute, "delete from organizations where id=$1", other_org)
        other_branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Shop') returning id", other_org)
        await self.pool.execute("insert into employees(org_id,branch_id,full_name) values($1,$2,'Noor')",
                                other_org, other_branch)

        self.assertEqual((await self.process(receipt(ref, cashier="Noor"))).imported, 1)
        self.assertEqual(await self.pool.fetchval(
            "select employee_id from sales where org_id=$1 and invoice_number='r1'", self.org), known,
            "an existing cashier in this branch is reused, never another tenant's namesake")
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from employees where org_id=$1", self.org), 1)

        self.assertEqual((await self.process(receipt(ref, number="r2"))).imported, 1)
        self.assertIsNone(await self.pool.fetchval(
            "select employee_id from sales where org_id=$1 and invoice_number='r2'", self.org),
            "a source that names nobody leaves the sale unattributed")

        second = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Annex') returning id", self.org)
        self.connection["config"]["branch_map"]["annex"] = str(second)
        annex = model.Sale("r3", "r3", WHEN, [model.SaleLine(ref, Decimal(1), Decimal(10), Decimal(3))],
                           cashier="Noor", store_id="annex")
        self.assertEqual((await self.process(model.Event(model.EVENT_SALE, "r3", WHEN, annex, version="1"))).imported, 1)
        self.assertEqual(await self.pool.fetchval(
            """select count(distinct employee_id) from sales where org_id=$1 and employee_id is not null""",
            self.org), 2, "the same name in another branch is that branch's own cashier")

    async def test_mapped_branch_target_is_checked_rather_than_raising(self):
        resolver = identity.Resolver(self.org, self.connection)
        self.assertIsNone(await resolver._mapped(self.pool, "branch", "shop-1"))
        await self.pool.execute(
            """insert into pos_entity_map(org_id,connection_id,kind,external_id,internal_id)
               values($1,$2,'branch','shop-1',$3)""", self.org, self.connection_id, self.branch)
        self.assertEqual(await resolver._mapped(self.pool, "branch", "shop-1"), self.branch)
        await self.pool.execute("delete from branches where id=$1", self.branch)
        with self.assertRaises(identity.Conflict) as refused:
            await resolver._mapped(self.pool, "branch", "shop-1")
        self.assertEqual(refused.exception.kind, "branch")
        self.assertEqual(str(refused.exception), "invalid_target")

    async def test_catalogue_links_excel_and_preserves_historical_cost(self):
        excel = await self.product("excel")
        own = await self.product("own", owner=self.connection_id)
        self.assertEqual((await self.process(receipt(model.ProductRef("Sale", sku="own")))).imported, 1)
        for sku in ("excel", "own"):
            update = model.ProductUpdate(sku, model.ProductRef("Sale", sku=sku), cost=Decimal(8))
            event = model.Event(model.EVENT_PRODUCT, sku, WHEN, update)
            self.assertEqual((await self.process(event)).imported, 1)
        self.assertEqual(await self.pool.fetchval(
            "select internal_id from pos_entity_map where org_id=$1 and external_id='excel'", self.org), excel)
        self.assertEqual(await self.pool.fetchval("select cost from products where id=$1", excel), 4)
        self.assertEqual(await self.pool.fetchval("select cost from products where id=$1", own), 8)
        self.assertEqual(await self.pool.fetchval(
            "select unit_cost from sale_items where org_id=$1", self.org), 3)
