import uuid
from decimal import Decimal as D

from app.routers.test_team_pg import Members

ORDER = {"id": "1001", "created_at": "2026-05-01T10:00:00+03:00", "payment": "card", "shipping": 2, "discount": "0.500",
         "customer": {"name": "سارة", "phone": "0791234567"},
         "items": [{"sku": "TOM", "name": "Tomatoes", "quantity": 2, "price": 0.65}, {"name": "Honey jar", "quantity": 1, "price": 7}]}


class Store(Members):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tomato = await self.pool.fetchval("insert into products(org_id,name,name_ar,sku,cost,price) values($1,'Fresh tomatoes','بندورة','TOM',0.4,0.65) returning id", self.shop)
        await self.pool.execute("insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,10)", self.shop, self.branch, self.tomato)
        made = await self.ask("POST", "/integrations/store-api", json={"name": "My website", "branch_id": str(self.branch)})
        self.assertEqual(made.status_code, 200, made.text)
        self.link, self.key = made.json()["connection_id"], made.json()["key"]

    async def send(self, path, body=None, key=None, **kw):
        return await self.http.request("GET" if body is None else "POST", f"/v1/{path}", json=body,
                                        headers={"Authorization": f"Bearer {key or self.key}"}, **kw)

    async def stock(self):
        return await self.pool.fetchval("select quantity from inventory_levels where product_id=$1", self.tomato)

    async def sale(self, number="1001"):
        return await self.pool.fetchrow("select * from sales where org_id=$1 and invoice_number=$2", self.org, number)


KEPT = {"memberships", "branches", "audit_log", "pos_connections", "store_api_keys", "pos_sync_jobs", "pos_jobs", "alert_rules", "folder_files",
        "pos_wc_credentials", "pos_wc_intents"}


class TheSameInvoice(Store):
    """One invoice is one sale, wherever it came from first, and a delete leaves no trace of it."""

    async def from_a_file(self, branch=None, at="2026-05-01 10:00+03", total="7.800"):
        upload = await self.pool.fetchval("insert into uploads(org_id,file_name,status) values($1,'may.csv','imported') returning id", self.shop)
        await self.pool.execute("""insert into sales(org_id,branch_id,invoice_number,sold_at,subtotal,total,status,upload_id)
                                   values($1,$2,'1001',$3::text::timestamptz,$4,$4,'completed',$5)""", self.shop, branch or self.branch, at, D(total), upload)
        return str(upload)

    async def many(self):
        return await self.pool.fetchval("select count(*) from sales where org_id=$1", self.org)

    async def test_what_a_file_brought_is_not_added_by_a_connected_system(self):
        await self.from_a_file()
        for _ in range(2):
            r = (await self.send("orders", ORDER)).json()
            self.assertEqual((r["ok"], r["new"], await self.many(), await self.stock()), (True, 0, 1, 10), r)
        r = (await self.send("orders", {"orders": [{**ORDER, "id": "1002"}, {**ORDER, "id": "x", "number": "1001", "created_at": "2026-05-02T10:00:00+03:00"}]})).json()
        self.assertEqual((r["new"], await self.many()), (2, 3), r)

    async def test_the_minute_tells_when_the_branch_is_named_differently(self):
        other = await self.pool.fetchval("insert into branches(org_id,name) values($1,'Second') returning id", self.shop)
        await self.from_a_file(other)
        self.assertEqual(((await self.send("orders", ORDER)).json()["new"], await self.many()), (0, 1))
        await self.pool.execute("update sales set sold_at=sold_at + interval '2 hours' where org_id=$1", self.shop)
        self.assertEqual((await self.send("orders", {**ORDER, "id": "again", "number": "1001"})).json()["new"], 1)

    async def test_a_deleted_file_lets_the_system_send_its_invoice(self):
        upload = await self.from_a_file()
        await self.send("orders", ORDER)
        r = await self.ask("DELETE", f"/data/uploads/{upload}")
        self.assertEqual((r.status_code, await self.many()), (200, 0), r.text)
        self.assertEqual(((await self.send("orders", ORDER)).json()["new"], await self.many()), (1, 1))

    async def test_clearing_leaves_nothing_behind(self):
        await self.from_a_file()
        await self.send("orders", {**ORDER, "id": "1002"})
        await self.pool.execute("insert into cleaning_rules(org_id,column_kind,match_value,replace_value) values($1,'branch','Aqaba','Gone')", self.shop)
        await self.pool.execute("insert into chat_sessions(org_id,user_id,title) values($1,$2,'May')", self.shop, self.owner.id)
        name = await self.pool.fetchval("select name from organizations where id=$1", self.shop)
        r = await self.ask("POST", "/data/clear-all", json={"shop_name": name})
        self.assertEqual(r.status_code, 200, r.text)
        left = set()
        for t in await self.pool.fetch("""select c.table_name t from information_schema.columns c join information_schema.tables k using (table_schema, table_name)
                                          where c.table_schema='public' and c.column_name='org_id' and k.table_type='BASE TABLE'"""):
            if await self.pool.fetchval(f'select exists(select 1 from "{t["t"]}" where org_id=$1)', self.shop):
                left.add(t["t"])
        self.assertLessEqual(left, KEPT)
        r = (await self.send("orders", {"orders": [ORDER, {**ORDER, "id": "1002"}]})).json()
        self.assertEqual((r["new"], r["problems"], await self.many()), (2, [], 2))


class Orders(Store):
    async def test_an_order_becomes_a_sale_once(self):
        first = await self.send("orders", ORDER)
        self.assertEqual((first.status_code, first.json()["ok"], first.json()["new"]), (200, True, 1), first.text)
        again = await self.send("orders", {"orders": [ORDER]})
        self.assertEqual((again.json()["new"], again.json()["unchanged"]), (0, 1), again.text)
        s = await self.sale()
        self.assertEqual((s["total"], s["shipping"], s["payment_method"], s["channel"], s["status"], s["branch_id"]),
                         (D("7.800"), D("2.000"), "card", "online", "completed", self.branch))
        lines = {r["name"]: r for r in await self.pool.fetch("select p.name, i.* from sale_items i join products p on p.id=i.product_id where i.sale_id=$1", s["id"])}
        self.assertEqual((lines["Fresh tomatoes"]["unit_cost"], lines["Fresh tomatoes"]["cost_known"]), (D("0.400"), True))
        self.assertFalse(lines["Honey jar"]["cost_known"])
        self.assertEqual(await self.stock(), 8)
        buyer = await self.pool.fetchrow("select * from customers where id=$1", s["customer_id"])
        self.assertEqual((buyer["full_name"], buyer["phone"]), ("سارة", "+962791234567"))

    async def test_a_buyer_already_known_is_not_added_twice(self):
        known = await self.pool.fetchval("insert into customers(org_id,full_name,phone) values($1,'Sara K','079 123 4567') returning id", self.shop)
        await self.send("orders", {"orders": [ORDER, {**ORDER, "id": "1002"}]})
        self.assertEqual({r["customer_id"] for r in await self.pool.fetch("select customer_id from sales where org_id=$1", self.org)}, {known})

    async def test_a_product_known_by_name_alone_is_used(self):
        await self.send("orders", {**ORDER, "items": [{"name": "بندورة", "quantity": 1, "price": 1}]})
        self.assertEqual(await self.stock(), 9)
        self.assertEqual(await self.pool.fetchval("select count(*) from products where org_id=$1", self.org), 1)

    async def test_a_cancelled_order_gives_back_and_a_refund_is_a_return(self):
        await self.send("orders", ORDER)
        await self.send("orders", {**ORDER, "status": "cancelled"})
        self.assertEqual(((await self.sale())["status"], await self.stock()), ("void", 10))
        second = {**ORDER, "id": "1002"}
        await self.send("orders", second)
        r = await self.send("orders", {**second, "status": "refunded", "refunded_at": "2026-05-03T10:00:00+03:00"})
        self.assertTrue(r.json()["ok"], r.text)
        self.assertEqual(((await self.sale("1002"))["status"], (await self.sale("1002-R"))["status"], await self.stock()), ("completed", "returned", 10))

    async def test_without_a_date_a_repeat_keeps_the_first_moment(self):
        undated = {k: v for k, v in ORDER.items() if k != "created_at"}
        await self.send("orders", undated)
        self.assertEqual((await self.send("orders", undated)).json()["unchanged"], 1)

    async def test_what_is_wrong_is_said(self):
        for body, says in (({**ORDER, "items": []}, "items"), ({**ORDER, "items": [{"name": "x", "quantity": -1, "price": 1}]}, "quantity"),
                           ({**ORDER, "items": [{"name": "x", "quantity": "NaN", "price": 1}]}, "quantity"), ({**ORDER, "discount": 900}, "discount"),
                           ({**ORDER, "created_at": "2090-01-01"}, "created_at"), ({"orders": []}, "between 1")):
            r = await self.send("orders", body)
            self.assertEqual(r.status_code, 422, r.text)
            self.assertIn(says, r.json()["detail"])
        self.assertEqual(await self.pool.fetchval("select count(*) from sales where org_id=$1", self.org), 0)


class Products(Store):
    async def test_products_prices_and_stock_follow_the_store(self):
        rows = [{"id": "p1", "sku": "TOM", "name": "Tomatoes", "price": 0.9, "stock": 40}, {"id": "p2", "name": "Honey jar", "category": "Pantry", "price": 7, "cost": 4, "stock": 3}]
        r = await self.send("products", {"products": rows})
        self.assertTrue(r.json()["ok"], r.text)
        self.assertEqual(await self.stock(), 40)
        new = await self.pool.fetchrow("select p.cost, p.price, k.name category from products p join categories k on k.id=p.category_id where p.org_id=$1 and p.name='Honey jar'", self.org)
        self.assertEqual(tuple(new), (D("4.000"), D("7.000"), "Pantry"))
        await self.send("orders", ORDER)
        self.assertEqual(await self.stock(), 40)
        await self.send("products", {"products": [{**rows[0], "stock": 38}]})
        self.assertEqual(await self.stock(), 38)


class Keys(Store):
    async def test_the_key_is_shown_once_and_kept_only_as_a_fingerprint(self):
        self.assertEqual((await self.send("ping")).json(), {"ok": True, "store": "My website"})
        row = await self.pool.fetchrow("select * from store_api_keys where connection_id=$1", uuid.UUID(self.link))
        self.assertNotIn(self.key, str(dict(row)))
        for path in (f"/integrations/store-api/{self.link}", "/integrations/connections", f"/integrations/connections/{self.link}"):
            r = await self.ask("GET", path)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn(self.key, r.text)

    async def test_a_new_key_ends_the_old_one_and_disconnecting_ends_both(self):
        new = (await self.ask("POST", f"/integrations/store-api/{self.link}/key")).json()["key"]
        self.assertEqual((await self.send("ping")).status_code, 401)
        self.assertEqual((await self.send("ping", key=new)).status_code, 200)
        self.assertEqual((await self.ask("DELETE", f"/integrations/connections/{self.link}")).status_code, 200)
        self.assertEqual((await self.send("orders", ORDER, key=new)).status_code, 401)
        self.assertEqual((await self.send("ping", key="idk_" + "x" * 43)).status_code, 401)
        self.assertEqual((await self.http.get("/v1/ping")).status_code, 401)

    async def test_removing_and_connecting_again_repeats_no_order(self):
        await self.send("orders", ORDER)
        await self.ask("POST", f"/integrations/connections/{self.link}/remove")
        made = (await self.ask("POST", "/integrations/store-api", json={"name": "Again", "branch_id": str(self.branch)})).json()
        self.assertEqual(made["connection_id"], self.link)
        self.assertEqual((await self.send("orders", ORDER, key=made["key"])).json()["unchanged"], 1)

    async def test_only_a_manager_of_this_business_may_make_or_replace_a_key(self):
        cashier = await self.member("cashier")
        body = {"name": "x", "branch_id": str(self.branch)}
        self.assertEqual((await self.ask("POST", "/integrations/store-api", cashier, json=body)).status_code, 403)
        self.assertEqual((await self.ask("POST", f"/integrations/store-api/{self.link}/key", cashier)).status_code, 403)
        boss = await self.person("boss@example.org", self.other, "owner")
        self.assertEqual((await self.ask("POST", "/integrations/store-api", boss, self.other, json=body)).status_code, 422)
        self.assertEqual((await self.ask("GET", f"/integrations/store-api/{self.link}", boss, self.other)).status_code, 404)
        self.assertEqual((await self.ask("POST", f"/integrations/store-api/{self.link}/key", boss, self.other)).status_code, 404)

    async def test_the_connection_reads_as_connected(self):
        c = (await self.ask("GET", "/integrations/connections")).json()[0]
        self.assertEqual((c["provider_code"], c["status_detail"]["state"], c["status_detail"]["updates_by"], c["auto_sync_effective"]), ("store_api", "connected", "webhook", True))
        self.assertIn("store_api", {p["code"] for p in (await self.ask("GET", "/integrations/providers")).json() if p["status"] == "available"})
