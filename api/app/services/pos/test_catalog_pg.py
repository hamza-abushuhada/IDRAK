"""Catalogue, inventory and attribution end to end on a disposable PostgreSQL.

The real LoyverseAdapter runs over a mocked HTTP transport through the ordinary
queue and pipeline, so pagination, product identity, absolute stock, replay
safety, lease fencing, the rate budget and the permission gate are observed
against real transactions. Fixtures follow the documented response shapes of
`GET /items`, `/categories`, `/inventory` and `/employees` (see test_catalog).
"""

import datetime as dt
import json
import os
import unittest.mock as mock
import uuid
from decimal import Decimal

import httpx
from cryptography.fernet import Fernet

from app import db
from app.services.pos import jobs, loyverse, loyverse_oauth, pipeline
from app.services.pos.pg_support import ConnectPostgresCase
from app.services.pos.test_catalog import DOC_ITEM, STORE, variant
from app.services.pos.test_loyverse import DOC_RECEIPT

NOW = dt.datetime(2020, 12, 1, 12, tzinfo=dt.timezone.utc)
CATEGORY = DOC_ITEM["category_id"]
VARIANT = DOC_ITEM["variants"][0]["variant_id"]
EMPLOYEE = DOC_RECEIPT["employee_id"]
FULL_SCOPE = " ".join(loyverse_oauth.SCOPES)
OLD_SCOPE = " ".join(loyverse_oauth.CORE_SCOPES)


def item(variant_overrides=None, **over) -> dict:
    out = {**DOC_ITEM, **over}
    out["variants"] = [variant(**(variant_overrides or {}))]
    return out


class CatalogCase(ConnectPostgresCase):
    scope = FULL_SCOPE

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # A key for this test process only: the stored consent is encrypted at rest.
        self.enterContext(mock.patch.dict(os.environ, {
            "IDRAK_CONNECT_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "POS_AUTOSYNC_WEBHOOKS": "on"}))
        self.calls = []
        self.items = [item()]
        self.levels = []
        self.employees = [{"id": EMPLOYEE, "name": "Noor", "email": None, "phone_number": None,
                           "stores": [STORE], "is_owner": False, "created_at": "2020-01-01T00:00:00.000Z",
                           "updated_at": "2020-01-01T00:00:00.000Z", "deleted_at": None}]
        self.branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Main store') returning id", self.org)
        await self.pool.execute("update pos_connections set config=$2 where id=$1", self.connection_id,
                                {"channel": "in_store", "auto_sync": True, "autosync": "webhook",
                                 "store_names": {STORE: "Main store"},
                                 "allowed_store_ids": [STORE], "branch_map": {STORE: str(self.branch)},
                                 "import_since": "2020-06-23T00:00:00.000Z"})
        await self.grant(self.scope)
        real_adapter = loyverse.LoyverseAdapter

        def build(*args, **kwargs):
            kwargs.setdefault("transport", httpx.MockTransport(self.handle))
            kwargs.setdefault("now", lambda: NOW)
            return real_adapter(*args, **kwargs)

        self.enterContext(mock.patch.object(loyverse, "LoyverseAdapter", build))
        self.enterContext(mock.patch.object(loyverse_oauth, "access_token",
                                            mock.AsyncMock(return_value="synthetic-access-token")))

    async def grant(self, scope: str | None) -> None:
        """Record what this account's consent granted, as the token response reports it."""
        account = (await self.connection())["account_ref"]
        await self.pool.execute("delete from pos_oauth_credentials where account_ref=$1", account)
        if scope is None:
            return
        self.addAsyncCleanup(self.pool.execute,
                             "delete from pos_oauth_credentials where account_ref=$1", account)
        await self.pool.execute(
            """insert into pos_oauth_credentials(provider_code, account_ref, org_id, credentials_encrypted)
               values('loyverse', $1, $2, $3)""", account, self.org,
            loyverse_oauth._encrypt({"access_token": "synthetic-access-token", "scope": scope}))

    def page(self, request: httpx.Request, key: str, rows: list) -> httpx.Response:
        """Cursor pagination as documented: two rows a page, no cursor on the last."""
        cursor = request.url.params.get("cursor")
        start = int(cursor) if cursor else 0
        page, nxt = rows[start:start + 2], start + 2
        body = {key: page}
        if nxt < len(rows):
            body["cursor"] = str(nxt)
        return httpx.Response(200, json=body)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path, dict(request.url.params)))
        if path.endswith("/items"):
            since = request.url.params.get("updated_at_min")
            rows = [i for i in self.items if not since or str(i.get("updated_at") or "") >= since]
            return self.page(request, "items", rows)
        if path.endswith("/categories"):
            return httpx.Response(200, json={"categories": [
                {"id": CATEGORY, "name": "Apparel"}, {"id": "summer", "name": "Summer"}]})
        if path.endswith("/inventory"):
            since = request.url.params.get("updated_at_min")
            rows = [l for l in self.levels if not since or str(l.get("updated_at") or "") >= since]
            return self.page(request, "inventory_levels", rows)
        if path.endswith("/employees"):
            return self.page(request, "employees", self.employees)
        if path.endswith("/receipts"):
            return httpx.Response(200, json={"receipts": [], "cursor": None})
        return httpx.Response(200, json={})

    async def connection(self) -> dict:
        return dict(await self.pool.fetchrow(
            "select * from pos_connections where id=$1 and org_id=$2", self.connection_id, self.org))

    async def products(self) -> list[dict]:
        return [dict(r) for r in await self.pool.fetch(
            """select name, sku, barcode, cost, price, pos_connection_id from products
               where org_id=$1 order by name""", self.org)]

    async def stock(self) -> list[dict]:
        return [dict(r) for r in await self.pool.fetch(
            """select p.sku, i.quantity from inventory_levels i join products p on p.id=i.product_id
               where i.org_id=$1 order by p.sku""", self.org)]

    async def run_stream(self, stream="catalog") -> dict:
        return await pipeline.run_stream(str(self.org), await self.connection(), stream)

    def requested(self, suffix: str) -> list[dict]:
        return [params for _, path, params in self.calls if path.endswith(suffix)]


class CatalogueImportTests(CatalogCase):
    async def test_a_catalogue_pass_imports_variants_and_pages_completely(self):
        self.items = [item(),
                      item({"variant_id": "v2", "sku": "10011", "barcode": None, "option1_value": "Small",
                            "option2_value": None, "cost": 3, "default_price": 15, "stores": []},
                           id="i2", item_name="Cap", category_id=None),
                      item({"variant_id": "v3", "sku": "10012", "barcode": "6291041500220"},
                           id="i3", item_name="Mug")]

        result = await self.run_stream()

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["imported"], 3)
        rows = await self.products()
        self.assertEqual([r["name"] for r in rows],
                         ["Cap / Small", "Mug / Large / Green", "T-shirt / Large / Green"])
        shirt = rows[2]
        self.assertEqual((shirt["sku"], shirt["barcode"], shirt["cost"], shirt["price"]),
                         ("10010", "6291041500213", Decimal("5.000"), Decimal("22.000")))
        self.assertEqual(str(shirt["pos_connection_id"]), str(self.connection_id),
                         "a product this connection created is owned by it")
        self.assertEqual(rows[0]["price"], Decimal("15.000"), "the variant default, no authorized store price")
        # Three items over two-row pages: two requests, the second carrying the cursor.
        self.assertEqual(len(self.requested("/items")), 2)
        self.assertEqual(self.requested("/items")[1]["cursor"], "2")

    async def test_the_catalogue_cursor_advances_without_touching_the_sales_checkpoint(self):
        await self.pool.execute(
            """update pos_connections set cursor='{"updated_at_min":"2020-06-24T00:00:00.000Z"}'::jsonb
               where id=$1""", self.connection_id)

        await self.run_stream()

        cursor = (await self.connection())["cursor"]
        self.assertEqual(cursor["updated_at_min"], "2020-06-24T00:00:00.000Z", "sales are untouched")
        self.assertEqual(cursor["catalog_updated_at_min"], "2020-12-01T12:00:00.000Z")
        self.assertTrue(cursor["catalog_checked_at"])
        self.assertIsNone(self.requested("/items")[0].get("updated_at_min"), "first pass reads everything")

        await self.run_stream()
        self.assertEqual(self.requested("/items")[-1]["updated_at_min"], "2020-12-01T12:00:00.000Z",
                         "the second pass asks only for what changed")

    async def test_a_replayed_catalogue_pass_changes_nothing(self):
        await self.run_stream()
        before = await self.products()
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)

        again = await self.run_stream()

        self.assertEqual((again["imported"], again["updated"], again["skipped"]), (0, 0, 1))
        self.assertEqual(await self.products(), before, "no second product, no changed figure")

    async def test_a_price_change_at_the_source_appears_on_the_next_pass(self):
        await self.run_stream()
        self.items = [item({"cost": 6, "updated_at": "2020-12-02T00:00:00.000Z",
                            "stores": [{"store_id": STORE, "pricing_type": "FIXED", "price": 25}]})]
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)

        result = await self.run_stream()

        self.assertEqual((result["imported"], result["updated"]), (0, 1))
        shirt = (await self.products())[0]
        self.assertEqual((shirt["cost"], shirt["price"]), (Decimal("6.000"), Decimal("25.000")))

    async def test_a_variant_that_matches_an_existing_product_links_instead_of_duplicating(self):
        existing = await self.pool.fetchval(
            """insert into products(org_id,name,sku,cost,price) values($1,'Excel shirt','10010',4,18)
               returning id""", self.org)

        result = await self.run_stream()

        self.assertEqual(result["imported"], 1)
        rows = await self.products()
        self.assertEqual(len(rows), 1, "matched by SKU, not duplicated")
        self.assertEqual(rows[0]["name"], "Excel shirt", "an Excel product keeps its own name")
        self.assertEqual((rows[0]["cost"], rows[0]["price"]), (Decimal("4.000"), Decimal("18.000")),
                         "and its own cost and price: this connection does not own it")
        self.assertIsNone(rows[0]["pos_connection_id"])
        self.assertEqual(str(await self.pool.fetchval(
            "select internal_id from pos_source_records where org_id=$1 and entity='products'", self.org)),
            str(existing), "the link is recorded, so the next pass finds it by id")

    async def shelves(self) -> dict:
        """Product name -> category name, for every product of the business."""
        return {r["name"]: r["category"] for r in await self.pool.fetch(
            """select p.name, k.name as category from products p
               left join categories k on k.id=p.category_id where p.org_id=$1""", self.org)}

    async def categories(self) -> int:
        return await self.pool.fetchval("select count(*) from categories where org_id=$1", self.org)

    async def test_a_new_product_is_filed_under_the_category_its_source_gives_it(self):
        self.items = [item(),
                      item({"variant_id": "v2", "sku": "10011", "barcode": None}, id="i2", item_name="Cap"),
                      item({"variant_id": "v3", "sku": "10012", "barcode": None}, id="i3", item_name="Mug",
                           category_id=None)]

        await self.run_stream()

        self.assertEqual(await self.shelves(), {"T-shirt / Large / Green": "Apparel",
                                                "Cap / Large / Green": "Apparel", "Mug / Large / Green": None})
        self.assertEqual(await self.categories(), 1, "one category for both items, none invented for the third")

    async def test_a_category_the_business_already_has_is_used_in_either_language(self):
        for name, arabic in (("  APPAREL ", None), ("ملابس", "apparel")):
            with self.subTest(name=name):
                await self.pool.execute("delete from products where org_id=$1", self.org)
                await self.pool.execute("delete from pos_source_records where org_id=$1", self.org)
                await self.pool.execute("delete from pos_entity_map where org_id=$1", self.org)
                await self.pool.execute("delete from categories where org_id=$1", self.org)
                await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)
                await self.pool.execute("insert into categories(org_id,name,name_ar) values($1,$2,$3)",
                                        self.org, name, arabic)

                await self.run_stream()

                self.assertEqual(await self.shelves(), {"T-shirt / Large / Green": name})
                self.assertEqual(await self.categories(), 1)

    async def test_a_category_chosen_here_or_brought_by_a_file_is_left_alone(self):
        mine = await self.pool.fetchval(
            "insert into categories(org_id,name) values($1,'Summer') returning id", self.org)
        await self.pool.execute("insert into products(org_id,name,sku) values($1,'File shirt','10010')", self.org)
        self.items = [item(), item({"variant_id": "v2", "sku": "10011", "barcode": None}, id="i2", item_name="Cap")]
        await self.run_stream()
        await self.pool.execute("update products set category_id=$2 where org_id=$1 and sku='10011'", self.org, mine)
        self.items = [item({"variant_id": "v2", "sku": "10011", "barcode": None, "cost": 9}, id="i2",
                           item_name="Cap", updated_at="2020-12-02T00:00:00.000Z")]
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)

        result = await self.run_stream()

        self.assertEqual(result["updated"], 1)
        self.assertEqual(await self.shelves(), {"File shirt": None, "Cap / Large / Green": "Summer"})

    async def resend(self, day: int, **fields) -> dict:
        """The source sends the same item again, changed, on a later day of December."""
        self.items = [item(updated_at=f"2020-12-{day:02d}T00:00:00.000Z", **fields)]
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)
        result = await self.run_stream()
        self.assertEqual(result["failed"], 0)
        return result

    async def test_a_product_moved_in_its_source_moves_here_and_back(self):
        self.items = [item()]
        await self.run_stream()

        await self.resend(2, category_id="summer")
        self.assertEqual(await self.shelves(), {"T-shirt / Large / Green": "Summer"})
        await self.resend(3, category_id=CATEGORY)
        self.assertEqual(await self.shelves(), {"T-shirt / Large / Green": "Apparel"})

        self.assertEqual((await self.categories(), len(await self.products())), (2, 1), "nothing is doubled")
        await self.resend(4, category_id=None)
        self.assertEqual(await self.shelves(), {"T-shirt / Large / Green": "Apparel"}, "no category is not a move")

    async def test_a_category_given_by_something_else_survives_a_move_in_the_source(self):
        self.items = [item()]
        await self.run_stream()
        mine = await self.pool.fetchval(
            "insert into categories(org_id,name) values($1,'Clearance') returning id", self.org)
        await self.pool.execute("update products set category_id=$2 where org_id=$1", self.org, mine)

        await self.resend(2, category_id="summer")

        self.assertEqual(await self.shelves(), {"T-shirt / Large / Green": "Clearance"})

    async def test_a_product_filed_before_the_source_was_remembered_follows_a_plain_move(self):
        self.items = [item()]
        await self.run_stream()
        forget = "delete from pos_source_records where org_id=$1 and entity='categories'"
        await self.pool.execute(forget, self.org)
        await self.resend(2, category_id="summer")
        self.assertEqual(await self.shelves(), {"T-shirt / Large / Green": "Summer"},
                         "the last message proves where the category came from")

        await self.pool.execute(forget, self.org)
        mine = await self.pool.fetchval(
            "insert into categories(org_id,name) values($1,'Clearance') returning id", self.org)
        await self.pool.execute("update products set category_id=$2 where org_id=$1", self.org, mine)
        await self.resend(3, category_id=CATEGORY)
        self.assertEqual(await self.shelves(), {"T-shirt / Large / Green": "Clearance"},
                         "and without that proof the category stays")

    async def test_an_item_without_a_category_is_filed_when_the_source_next_sends_it(self):
        self.items = [item(category_id=None)]
        await self.run_stream()
        self.assertEqual(await self.shelves(), {"T-shirt / Large / Green": None})
        self.items = [item({"cost": 6}, updated_at="2020-12-02T00:00:00.000Z")]
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)

        await self.run_stream()

        self.assertEqual(await self.shelves(), {"T-shirt / Large / Green": "Apparel"})

    async def test_an_item_with_no_codes_is_still_the_merchants_own_item(self):
        """The catalogue is the authority on what exists; a receipt line is not."""
        self.items = [item({"sku": None, "barcode": None, "variant_id": "codeless-variant"})]

        result = await self.run_stream()

        self.assertEqual((result["imported"], result["failed"]), (1, 0))
        rows = await self.products()
        self.assertEqual((rows[0]["name"], rows[0]["sku"], rows[0]["barcode"]),
                         ("T-shirt / Large / Green", None, None))
        self.assertEqual(str(rows[0]["pos_connection_id"]), str(self.connection_id))

    async def test_an_ambiguous_match_is_parked_for_review(self):
        for name in ("Excel shirt A", "Excel shirt B"):
            await self.pool.execute(
                "insert into products(org_id,name,sku,cost,price) values($1,$2,'10010',1,2)", self.org, name)

        result = await self.run_stream()

        self.assertEqual((result["imported"], result["failed"]), (0, 1))
        conflict = await self.pool.fetchrow(
            "select kind, reason, external_id from pos_conflicts where org_id=$1 and status='open'", self.org)
        self.assertEqual((conflict["kind"], conflict["external_id"]),
                         ("product", "8a2d415d-59aa-4132-bef3-011f97c4a0f6"))
        self.assertIn("ambiguous", conflict["reason"])
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from products where org_id=$1", self.org), 2, "no silent third product")


class InventoryImportTests(CatalogCase):
    def level(self, **over) -> dict:
        return {"variant_id": VARIANT, "store_id": STORE, "in_stock": 7,
                "updated_at": "2020-12-01T09:00:00.000Z", **over}

    async def test_stock_equals_the_source_balance_after_a_pass(self):
        await self.run_stream("catalog")
        self.levels = [self.level()]

        result = await self.run_stream("inventory")

        self.assertEqual(result["status"], "success")
        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("7.000")}])
        cursor = (await self.connection())["cursor"]
        self.assertEqual(cursor["inventory_updated_at_min"], "2020-12-01T12:00:00.000Z")
        self.assertIn("inventory_checked_at", cursor)

    async def test_a_balance_sets_the_level_and_a_replay_adds_nothing(self):
        await self.run_stream("catalog")
        self.levels = [self.level()]
        await self.run_stream("inventory")
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)

        replay = await self.run_stream("inventory")

        self.assertEqual((replay["imported"], replay["updated"], replay["skipped"]), (0, 0, 1))
        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("7.000")}],
                         "the same balance twice is one balance, never 14")

    async def test_a_new_balance_replaces_the_old_one_rather_than_adding_to_it(self):
        await self.run_stream("catalog")
        self.levels = [self.level()]
        await self.run_stream("inventory")
        self.levels = [self.level(in_stock=4, updated_at="2020-12-01T10:00:00.000Z")]
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)

        await self.run_stream("inventory")

        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("4.000")}])

    async def test_an_older_balance_arriving_late_does_not_overwrite_a_newer_one(self):
        await self.run_stream("catalog")
        self.levels = [self.level(in_stock=4, updated_at="2020-12-01T10:00:00.000Z")]
        await self.run_stream("inventory")
        self.levels = [self.level(in_stock=99, updated_at="2020-12-01T08:00:00.000Z")]
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)

        result = await self.run_stream("inventory")

        self.assertEqual(result["skipped"], 1)
        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("4.000")}])

    async def test_a_sale_and_a_balance_do_not_double_count(self):
        """The balance is the truth at its moment; a later balance supersedes the
        movement a sale derived, rather than adding to it."""
        await self.run_stream("catalog")
        product = await self.pool.fetchval("select id from products where org_id=$1", self.org)
        await self.pool.execute(
            """insert into inventory_levels(org_id,branch_id,product_id,quantity,updated_at)
               values($1,$2,$3,-2,now())""", self.org, self.branch, product)
        self.levels = [self.level(in_stock=5)]

        await self.run_stream("inventory")

        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("5.000")}])

    async def test_a_level_for_a_product_that_is_not_in_the_catalogue_yet_is_parked(self):
        self.levels = [self.level(variant_id="never-seen")]

        result = await self.run_stream("inventory")

        self.assertEqual(result["failed"], 1)
        self.assertEqual(await self.stock(), [])
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from pos_conflicts where org_id=$1 and status='open'", self.org), 1)

    async def test_levels_page_completely_and_only_for_authorized_stores(self):
        await self.run_stream("catalog")
        self.levels = [self.level(), self.level(store_id="other-store", in_stock=99),
                       self.level(variant_id="v-other", in_stock=1)]

        await self.run_stream("inventory")

        self.assertEqual(len(self.requested("/inventory")), 2, "two pages")
        self.assertEqual(self.requested("/inventory")[0].get("store_ids"), STORE,
                         "the source is asked only for stores IDRAK imports")
        self.assertEqual(await self.stock(), [{"sku": "10010", "quantity": Decimal("7.000")}])


class AttributionTests(CatalogCase):
    async def test_the_employee_map_is_refreshed_and_attributes_a_sale(self):
        await self.run_stream("catalog")

        names = (await self.connection())["config"]["employee_names"]
        self.assertEqual(names, {EMPLOYEE: "Noor"})

        # A receipt for that employee now resolves to a real person in this branch.
        adapter_cfg = (await self.connection())["config"]
        built = loyverse.LoyverseAdapter("synthetic-access-token", adapter_cfg)
        self.assertEqual(built.employees, {EMPLOYEE: "Noor"})
        event = loyverse.map_receipt(dict(DOC_RECEIPT), built.stores, built.allowed, built.employees)
        self.assertEqual(event.payload.cashier, "Noor")
        await pipeline.apply_events(str(self.org), await self.connection(), [event])
        sale = await self.pool.fetchrow(
            """select s.invoice_number, e.full_name, e.branch_id from sales s
               join employees e on e.id=s.employee_id where s.org_id=$1""", self.org)
        self.assertEqual((sale["invoice_number"], sale["full_name"]), ("2-1008", "Noor"))
        self.assertEqual(str(sale["branch_id"]), str(self.branch), "scoped to the resolved branch")

    async def test_an_unknown_employee_id_leaves_the_sale_unattributed(self):
        self.employees = [{"id": "someone-else", "name": "Other"}]
        await self.run_stream("catalog")
        config = (await self.connection())["config"]
        built = loyverse.LoyverseAdapter("synthetic-access-token", config)
        event = loyverse.map_receipt(dict(DOC_RECEIPT), built.stores, built.allowed, built.employees)
        self.assertIsNone(event.payload.cashier)

        await pipeline.apply_events(str(self.org), await self.connection(), [event])

        self.assertIsNone(await self.pool.fetchval(
            "select employee_id from sales where org_id=$1", self.org), "no guess from the receipt")
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from employees where org_id=$1", self.org), 0)

    async def test_an_employee_of_another_tenant_is_never_used(self):
        other_org = await self.pool.fetchval(
            "insert into organizations(name) values('Other shop') returning id")
        self.addAsyncCleanup(self.pool.execute, "delete from organizations where id=$1", other_org)
        other_branch = await self.pool.fetchval(
            "insert into branches(org_id,name) values($1,'Theirs') returning id", other_org)
        theirs = await self.pool.fetchval(
            """insert into employees(org_id,branch_id,full_name,full_name_ar,job_title)
               values($1,$2,'Noor','Noor','cashier') returning id""", other_org, other_branch)

        await self.run_stream("catalog")
        config = (await self.connection())["config"]
        built = loyverse.LoyverseAdapter("synthetic-access-token", config)
        event = loyverse.map_receipt(dict(DOC_RECEIPT), built.stores, built.allowed, built.employees)
        await pipeline.apply_events(str(self.org), await self.connection(), [event])

        mine = await self.pool.fetchval("select employee_id from sales where org_id=$1", self.org)
        self.assertIsNotNone(mine)
        self.assertNotEqual(str(mine), str(theirs), "a namesake in another organization is a different person")


class PermissionTests(CatalogCase):
    scope = OLD_SCOPE

    async def test_an_old_consent_is_reported_rather_than_called(self):
        for stream in ("catalog", "inventory"):
            result = await self.run_stream(stream)
            self.assertEqual(result["status"], "skipped")
            self.assertEqual(result["error"], "reconsent_required")
        self.assertEqual(result["missing"], ["INVENTORY_READ"])
        self.assertEqual(self.calls, [], "not one request was spent on a consent that cannot serve it")
        self.assertEqual(await self.products(), [])

    async def test_the_status_payload_names_what_is_missing(self):
        payload = await loyverse_oauth.connection_scopes(await self.connection())
        self.assertTrue(payload["needs_reconsent"])
        self.assertEqual(payload["capabilities"],
                         {"sales": True, "catalog": False, "inventory": False, "employees": False})
        self.assertEqual(payload["missing"], list(loyverse_oauth.WIDER_SCOPES))
        self.assertEqual(payload["granted"], sorted(loyverse_oauth.CORE_SCOPES))

    async def test_sales_keep_importing_on_the_old_consent(self):
        """Backward compatibility: widening the scopes must not stop what works."""
        job_id = await jobs.enqueue(self.org, self.connection_id, kind="incremental", trigger="manual")
        self.assertIsNotNone(job_id)
        outcome = await jobs.run_one()
        self.assertEqual(outcome["status"], "success")
        self.assertEqual(await self.pool.fetchval(
            "select last_error from pos_connections where id=$1", self.connection_id), None)

    async def test_a_skipped_stream_does_not_park_the_job(self):
        await jobs.enqueue_stream(self.org, self.connection_id, "catalog")
        outcome = await jobs.run_maintenance_one()
        self.assertEqual(outcome["report"], {"kind": "catalog", "state": "skipped",
                                            "missing": ["ITEMS_READ"]})
        self.assertEqual(await self.pool.fetchval(
            "select state from pos_jobs where org_id=$1 and kind='catalog'", self.org), "success")

    async def test_a_consent_we_cannot_read_grants_nothing(self):
        await self.grant(None)
        result = await self.run_stream("catalog")
        self.assertEqual(result["error"], "reconsent_required")


class StreamQueueTests(CatalogCase):
    async def test_a_burst_of_notifications_costs_one_pass(self):
        first = await jobs.enqueue_stream(self.org, self.connection_id, "catalog")
        self.assertIsNotNone(first)
        self.assertEqual(await jobs.enqueue_stream(self.org, self.connection_id, "catalog"), first)
        self.assertEqual(await self.pool.fetchval("select count(*) from pos_jobs where org_id=$1", self.org), 1)
        self.assertIsNotNone(await jobs.enqueue_stream(self.org, self.connection_id, "inventory"),
                             "a different stream is its own work")
        with self.assertRaises(ValueError):
            await jobs.enqueue_stream(self.org, self.connection_id, "reconcile")

    async def test_streams_sync_and_maintenance_never_claim_each_other(self):
        await jobs.enqueue(self.org, self.connection_id, kind="incremental", trigger="manual")
        await jobs.enqueue_stream(self.org, self.connection_id, "catalog")
        await jobs.enqueue_maintenance(self.org, self.connection_id, "reconcile")
        self.assertEqual((await jobs.claim())["kind"], "incremental")
        claimed = {(await jobs.claim(kinds=jobs.BACKGROUND_KINDS))["kind"],
                   (await jobs.claim(kinds=jobs.BACKGROUND_KINDS))["kind"]}
        self.assertEqual(claimed, {"catalog", "reconcile"})
        self.assertIsNone(await jobs.claim(kinds=jobs.BACKGROUND_KINDS))

    async def test_the_scheduler_queues_a_stream_once_a_day(self):
        self.assertEqual(await jobs.schedule_streams_due("catalog"), 1)
        await self.pool.execute("delete from pos_jobs where org_id=$1", self.org)
        await self.run_stream("catalog")
        # The pass records its own completion; the fixtures' clock is 2020, so
        # assert against a checkpoint taken now.
        await self.pool.execute(
            """update pos_connections set cursor = cursor || jsonb_build_object(
                   'catalog_checked_at', to_char(now() at time zone 'utc','YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'))
               where id=$1""", self.connection_id)
        self.assertEqual(await jobs.schedule_streams_due("catalog"), 0, "checked within the day")
        self.assertEqual(await jobs.schedule_streams_due("catalog", every="0 hours"), 1)
        with self.assertRaises(ValueError):
            await jobs.schedule_streams_due("webhook_health")

    async def test_revoked_access_is_never_queued_a_stream(self):
        await self.pool.execute(
            "update pos_connections set status='error', last_error='reconnect_required' where id=$1",
            self.connection_id)
        self.assertIsNone(await jobs.enqueue_stream(self.org, self.connection_id, "catalog"))
        self.assertEqual(await jobs.schedule_streams_due("catalog"), 0)

    async def test_another_tenants_connection_is_invisible(self):
        other_org = await self.pool.fetchval(
            "insert into organizations(name) values('Other shop') returning id")
        self.addAsyncCleanup(self.pool.execute, "delete from organizations where id=$1", other_org)
        other_conn = await self.pool.fetchval(
            """insert into pos_connections(org_id,provider_code,account_ref,display_name,status)
               values($1,'loyverse',$2,'Other merchant','connected') returning id""",
            other_org, str(uuid.uuid4()))
        self.assertIsNone(await jobs.enqueue_stream(self.org, other_conn, "catalog"))
        self.assertIsNotNone(await jobs.enqueue_stream(other_org, other_conn, "catalog"))

    async def test_a_stolen_lease_writes_no_catalogue(self):
        await jobs.enqueue_stream(self.org, self.connection_id, "catalog")
        job = await jobs.claim(kinds=("catalog",))
        await self.pool.execute("update pos_jobs set lease_token=$2 where org_id=$1", self.org, uuid.uuid4())
        with self.assertRaises(jobs.LostLease):
            await pipeline.run_stream(str(self.org), job["connection"], "catalog")
        self.assertEqual(await self.products(), [])

    async def test_an_exhausted_rate_budget_defers_the_pass(self):
        account = (await self.connection())["account_ref"]
        await self.pool.execute(
            """insert into pos_loyverse_budget(account_ref, org_id, requests)
               select $1, $2, array_agg(clock_timestamp()) from generate_series(1,300)""",
            account, self.org)
        await jobs.enqueue_stream(self.org, self.connection_id, "catalog")

        outcome = await jobs.run_maintenance_one()

        self.assertEqual(outcome["status"], "retry")
        row = await self.pool.fetchrow(
            "select state, attempts, last_error from pos_jobs where org_id=$1 and kind='catalog'", self.org)
        self.assertEqual((row["state"], row["attempts"], row["last_error"]),
                         ("queued", 1, "temporarily_unavailable"))
        self.assertEqual(await self.products(), [])

    async def test_a_temporary_source_failure_is_retried_and_an_auth_failure_is_not(self):
        self.enterContext(mock.patch.object(
            self, "handle", lambda request: httpx.Response(503, json={})))
        await jobs.enqueue_stream(self.org, self.connection_id, "catalog")
        self.assertEqual((await jobs.run_maintenance_one())["status"], "retry")
        self.assertEqual(await self.pool.fetchval(
            "select last_error from pos_jobs where org_id=$1 and kind='catalog'", self.org),
            "temporarily_unavailable")

        await self.pool.execute("delete from pos_jobs where org_id=$1", self.org)
        self.enterContext(mock.patch.object(
            self, "handle", lambda request: httpx.Response(403, json={})))
        await jobs.enqueue_stream(self.org, self.connection_id, "catalog")
        self.assertEqual((await jobs.run_maintenance_one())["status"], "failed")
        self.assertEqual(await self.pool.fetchval(
            "select last_error from pos_connections where id=$1", self.connection_id), "reconnect_required")

    async def test_two_workers_cannot_both_import_the_catalogue(self):
        """Concurrency: the fenced lease admits one, and nothing is imported twice."""
        await jobs.enqueue_stream(self.org, self.connection_id, "catalog")
        first = await jobs.claim(kinds=("catalog",))
        self.assertIsNotNone(first)
        self.assertIsNone(await jobs.claim(kinds=("catalog",)), "the lease is not available")
        await pipeline.run_stream(str(self.org), first["connection"], "catalog")
        self.assertEqual(len(await self.products()), 1)


class ExcelProtectionTests(CatalogCase):
    async def test_a_catalogue_import_never_recomputes_a_historical_cost(self):
        product = await self.pool.fetchval(
            """insert into products(org_id,name,sku,cost,price) values($1,'Excel shirt','10010',4,18)
               returning id""", self.org)
        sale = uuid.uuid4()
        await self.pool.execute(
            """insert into sales(id,org_id,branch_id,invoice_number,sold_at,subtotal,discount,tax,total,
                                 payment_method,status)
               values($1,$2,$3,'E-1',now(),100,0,0,100,'cash','completed')""", sale, self.org, self.branch)
        await self.pool.execute(
            """insert into sale_items(id,org_id,sale_id,product_id,quantity,unit_price,unit_cost,discount,line_total)
               values($1,$2,$3,$4,2,50,3,0,100)""", uuid.uuid4(), self.org, sale, product)

        await self.run_stream("catalog")
        self.items = [item({"cost": 11, "updated_at": "2020-12-05T00:00:00.000Z"})]
        await self.pool.execute("update pos_connections set cursor='{}'::jsonb where id=$1", self.connection_id)
        await self.run_stream("catalog")

        row = await self.pool.fetchrow(
            "select cost, price, pos_connection_id from products where id=$1", product)
        self.assertEqual((row["cost"], row["price"]), (Decimal("4.000"), Decimal("18.000")),
                         "an Excel-owned product keeps its own cost and price")
        self.assertIsNone(row["pos_connection_id"])
        self.assertEqual(await self.pool.fetchval(
            "select unit_cost from sale_items where sale_id=$1", sale), Decimal("3.000"),
            "the cost at the moment of sale is history")

    async def test_an_inventory_balance_does_not_touch_sales_or_costs(self):
        await self.run_stream("catalog")
        self.levels = [{"variant_id": VARIANT, "store_id": STORE, "in_stock": 2,
                        "updated_at": "2020-12-01T09:00:00.000Z"}]
        await self.run_stream("inventory")
        self.assertEqual(await self.pool.fetchval(
            "select count(*) from sales where org_id=$1", self.org), 0)
        self.assertEqual(await self.pool.fetchval(
            "select cost from products where org_id=$1", self.org), Decimal("5.000"))


class WebhookTriggerTests(CatalogCase):
    async def test_an_items_notification_queues_a_catalogue_pass(self):
        cfg = {"client_id": "cid", "client_secret": "synthetic-client-secret-xyz",
               "redirect_uri": "https://api.example.test/cb", "webhook_url": "https://api.example.test/hook"}
        self.enterContext(mock.patch.object(loyverse_oauth, "config", lambda: cfg))
        account = (await self.connection())["account_ref"]
        for kind, expected in (("items.update", "catalog"), ("inventory_levels.update", "inventory")):
            raw = json.dumps({"merchant_id": account, "type": kind}).encode()
            import hashlib
            import hmac
            signature = hmac.new(cfg["client_secret"].encode(), raw, hashlib.sha1).hexdigest()

            self.assertEqual(await loyverse_oauth.handle_webhook(raw, signature),
                             {"status": "queued", "stream": expected})
            self.assertEqual(await db.fetchval(
                "select count(*) from pos_jobs where org_id=$1 and kind=$2 and state='queued'",
                self.org, expected), 1)
            # A second notification coalesces into the pass already queued.
            await loyverse_oauth.handle_webhook(raw, signature)
            self.assertEqual(await db.fetchval(
                "select count(*) from pos_jobs where org_id=$1 and kind=$2", self.org, expected), 1)
            # The very same one twice is recorded once.
            self.assertEqual(await db.fetchval(
                "select count(*) from pos_webhook_deliveries where connection_id=$1 and stream=$2",
                self.connection_id, expected), 1)


class Migration025RemovesOnlyWhatItInvented(ConnectPostgresCase):
    """025 deletes stock IDRAK invented from sales — and nothing else.

    `snapshot_at` only exists from 022, and the Excel/import path still writes
    inventory_levels without it, so "snapshot_at is null" alone would also match
    a figure a human counted for a product Loyverse happens to own. Each row
    below is one way that could happen; only the invented one may disappear, and
    even that one has to be recoverable.
    """

    MIGRATION = os.path.join(os.path.dirname(__file__), "..", "..", "..",
                             "db", "migrations", "025_loyverse_inventory_authority.sql")

    async def _branch(self, name):
        return await db.fetchval(
            "insert into branches(org_id, name) values($1,$2) returning id", self.org, name)

    async def _product(self, name, connection_id):
        return await db.fetchval(
            """insert into products(org_id, name, sku, pos_connection_id)
               values($1,$2,$3,$4) returning id""", self.org, name, name, connection_id)

    async def _level(self, branch, product, quantity, snapshot_at=None):
        await db.execute(
            """insert into inventory_levels(org_id, branch_id, product_id, quantity, snapshot_at)
               values($1,$2,$3,$4,$5)""", self.org, branch, product, Decimal(quantity), snapshot_at)

    async def _apply_025(self):
        with open(os.path.abspath(self.MIGRATION), encoding="utf-8") as handle:
            sql = handle.read()
        async with db.pool().acquire() as conn:
            async with conn.transaction():
                await conn.execute(sql)

    async def test_an_excel_stock_count_survives_the_cleanup(self):
        branch = await self._branch("Main")
        counted = await self._product("counted-by-hand", self.connection_id)
        # The import path writes no snapshot_at (routers/data.py), so this row is
        # indistinguishable from a pre-022 row by that column alone.
        await self._level(branch, counted, "12.000")

        await self._apply_025()

        self.assertEqual(
            await db.fetchval("select quantity from inventory_levels where product_id=$1", counted),
            Decimal("12.000"),
            "025 deleted an Excel-owned stock count")

    async def test_a_balance_invented_from_sales_is_removed_and_kept(self):
        branch = await self._branch("Main")
        untracked = await self._product("untracked-latte", self.connection_id)
        await self._level(branch, untracked, "-9.000")

        await self._apply_025()

        self.assertIsNone(
            await db.fetchval("select quantity from inventory_levels where product_id=$1", untracked))
        self.assertEqual(
            await db.fetchval("""select quantity from connect_repair.inventory_levels_025_backup
                                  where product_id=$1""", untracked),
            Decimal("-9.000"),
            "the removed row was not preserved, so the cleanup cannot be undone")

    async def test_a_level_the_source_reported_survives(self):
        branch = await self._branch("Main")
        tracked = await self._product("tracked-beans", self.connection_id)
        await self._level(branch, tracked, "-2.000", dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc))

        await self._apply_025()

        self.assertEqual(
            await db.fetchval("select quantity from inventory_levels where product_id=$1", tracked),
            Decimal("-2.000"),
            "025 deleted a balance the source itself stated")

    async def test_a_branch_another_connection_owns_is_left_alone(self):
        branch = await self._branch("Main")
        other = await db.fetchval(
            """insert into pos_connections(org_id, provider_code, account_ref, display_name, status)
               values($1,'woocommerce',$2,'Shop','connected') returning id""", self.org, str(uuid.uuid4()))
        await db.execute(
            """insert into pos_inventory_authority(org_id, branch_id, connection_id)
               values($1,$2,$3)""", self.org, branch, other)
        product = await self._product("owned-elsewhere", self.connection_id)
        await self._level(branch, product, "-4.000")

        await self._apply_025()

        self.assertEqual(
            await db.fetchval("select quantity from inventory_levels where product_id=$1", product),
            Decimal("-4.000"),
            "025 wrote into a branch whose stock authority is another connection")

    async def test_a_product_no_loyverse_connection_owns_is_never_touched(self):
        branch = await self._branch("Main")
        product = await db.fetchval(
            "insert into products(org_id, name, sku) values($1,'spreadsheet-only','SS-1') returning id",
            self.org)
        await self._level(branch, product, "-3.000")

        await self._apply_025()

        self.assertEqual(
            await db.fetchval("select quantity from inventory_levels where product_id=$1", product),
            Decimal("-3.000"))
