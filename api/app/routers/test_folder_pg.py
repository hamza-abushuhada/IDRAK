import base64
import datetime as dt
from decimal import Decimal as D
from unittest import mock

from app.routers.test_team_pg import Members
from app.services import ai

DAY = """رقم الفاتورة,التاريخ,الصنف,الكمية,سعر الوحدة,الإجمالي,طريقة الدفع
501,2026-05-01,بندورة,2,0.65,1.30,كاش
501,2026-05-01,عسل,1,7.00,7.00,كاش
502,2026-05-01,بندورة,4,0.65,2.60,فيزا
"""
SEEN = {"number": "A-77", "date": "2026-05-02", "time": "14:30", "returned": False, "payment": "cash", "customer_name": None, "customer_phone": None, "cashier": "Lina",
        "items": [{"name": "بندورة", "code": None, "quantity": 2, "price": 1.16, "discount": None}], "discount": None, "tax": 0.32, "tax_included": True, "total": 2.32}


class Folder(Members):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tomato = await self.pool.fetchval("insert into products(org_id,name,name_ar,cost,price) values($1,'Tomatoes','بندورة',0.4,0.65) returning id", self.shop)
        await self.pool.execute("insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,10)", self.shop, self.branch, self.tomato)
        self.cashier = await self.member("cashier")
        self.link = await self.connect()

    async def connect(self, **more):
        r = await self.ask("POST", "/integrations/folder", json={"folder": "Invoices", "branch_id": str(self.branch), **more})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["connection_id"]

    def file(self, name, content, modified="2026-05-01T18:00:00Z"):
        data = content if isinstance(content, bytes) else content.encode()
        return {"name": name, "size": len(data), "modified": modified, "data": base64.b64encode(data).decode()}

    async def send(self, *files, who=None):
        r = await self.ask("POST", f"/integrations/folder/{self.link}/files", who or self.cashier, json={"files": list(files)})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["files"]

    def seeing(self, *invoices):
        return mock.patch.multiple(ai, available=lambda: True, budget_reserve=mock.AsyncMock(return_value=True), budget_release=mock.AsyncMock(),
                                   generate_json=mock.AsyncMock(return_value={"invoices": list(invoices)} if invoices != (None,) else None))

    async def sales(self):
        return {r["invoice_number"]: r for r in await self.pool.fetch("select * from sales where org_id=$1", self.shop)}

    async def stock(self):
        return await self.pool.fetchval("select quantity from inventory_levels where product_id=$1", self.tomato)


class Tables(Folder):
    async def test_a_days_file_becomes_its_invoices_once_even_as_it_grows(self):
        self.assertEqual([(f["status"], f["new"]) for f in await self.send(self.file("day.csv", DAY))], [("read", 2)])
        s = await self.sales()
        self.assertEqual((s["501"]["total"], s["501"]["payment_method"], s["502"]["payment_method"], s["501"]["channel"], s["501"]["branch_id"]),
                         (D("8.300"), "cash", "card", "in_store", self.branch))
        self.assertEqual(await self.stock(), 4)
        grown = await self.send(self.file("day.csv", DAY + "503,2026-05-01,بندورة,1,0.65,0.65,كاش\n", "2026-05-01T19:00:00Z"))
        self.assertEqual((grown[0]["new"], grown[0]["updated"], len(await self.sales()), await self.stock()), (1, 0, 3, 3))

    async def test_a_corrected_invoice_replaces_the_first_and_an_older_file_never_wins(self):
        await self.send(self.file("a.csv", DAY))
        fixed = DAY.replace("502,2026-05-01,بندورة,4,0.65,2.60", "502,2026-05-01,بندورة,1,0.65,0.65")
        self.assertEqual((await self.send(self.file("b.csv", fixed, "2026-05-02T18:00:00Z")))[0]["updated"], 1)
        self.assertEqual(await self.stock(), 7)
        await self.send(self.file("a.csv", DAY, "2026-05-01T18:00:01Z"))
        self.assertEqual(((await self.sales())["502"]["total"], await self.stock()), (D("0.650"), 7))

    async def test_a_return_brings_the_goods_back(self):
        await self.send(self.file("day.csv", DAY + "504,2026-05-01,بندورة,-2,0.65,-1.30,كاش\n"))
        self.assertEqual(((await self.sales())["504"]["status"], await self.stock()), ("returned", 6))

    async def test_a_file_for_each_invoice_takes_its_number_and_day_from_the_file(self):
        out = await self.send(self.file("2026/inv-9.csv", "الصنف,الكمية,السعر\nبندورة,3,0.65\nعسل,1,7\nالمجموع,,8.95\n"))
        self.assertEqual(out[0]["status"], "read", out)
        s = (await self.sales())["INV-9"]
        self.assertEqual((s["total"], s["sold_at"]), (D("8.950"), dt.datetime(2026, 5, 1, 18, tzinfo=dt.timezone.utc)))

    async def test_tax_already_in_the_price_is_not_added_again(self):
        await self.send(self.file("t.csv", "invoice,date,item,qty,price,tax,total\n1,2026-05-01,Honey,1,11.6,1.6,11.6\n2,2026-05-01,Honey,2,11.6,3.2,23.2\n"))
        s = await self.sales()
        self.assertEqual((s["1"]["total"], s["1"]["tax"], s["2"]["total"]), (D("11.600"), D("1.600"), D("23.200")))

    async def test_an_invoice_that_cannot_be_read_is_named_and_the_rest_is_saved(self):
        out = await self.send(self.file("day.csv", DAY + "505,2090-05-01,بندورة,1,0.65,0.65,كاش\n"))
        self.assertEqual((out[0]["status"], out[0]["new"], [p["number"] for p in out[0]["problems"]]), ("problem", 2, ["505"]))
        st = (await self.ask("GET", f"/integrations/folder/{self.link}")).json()
        self.assertEqual((st["problem_count"], st["invoices"], st["problems"][0]["name"]), (1, 2, "day.csv"))

    async def test_what_was_already_imported_from_excel_is_not_repeated(self):
        await self.pool.execute("""insert into sales(org_id,branch_id,invoice_number,sold_at,subtotal,total,payment_method,status)
                                   values($1,$2,'501','2026-05-01 09:00+03',8.3,8.3,'cash','completed')""", self.shop, self.branch)
        self.assertEqual((await self.send(self.file("day.csv", DAY)))[0]["new"], 1)

    async def test_a_purchase_or_an_unclear_table_is_never_counted_as_sales(self):
        with self.seeing():
            for text in ("supplier,date,invoice,item,qty,price\nAcme,2026-05-01,9,بندورة,5,1\n", "name,phone\nSara,0791234567\n"):
                self.assertEqual((await self.send(self.file("x.csv", text)))[0]["status"], "problem", text)
        self.assertEqual(await self.sales(), {})

    async def test_a_long_file_is_saved_in_parts(self):
        rows = "".join(f"{n},2026-05-01,Honey,1,1,1,cash\n" for n in range(1, 171))
        f = self.file("long.csv", "invoice,date,item,qty,price,total,payment\n" + rows)
        self.assertEqual([(x["status"], x["left"]) for x in await self.send(f)], [("more", 20)])
        self.assertEqual([(x["status"], x["new"]) for x in await self.send(f)], [("read", 20)])
        self.assertEqual(len(await self.sales()), 170)


class Documents(Folder):
    PDF = b"%PDF-1.4 invoice"

    async def test_a_pdf_is_read_and_its_numbers_must_add_up(self):
        with self.seeing(SEEN):
            self.assertEqual((await self.send(self.file("77.pdf", self.PDF)))[0]["status"], "read")
        s = (await self.sales())["A-77"]
        self.assertEqual((s["total"], s["tax"], s["sold_at"], await self.stock()), (D("2.320"), D("0.320"), dt.datetime(2026, 5, 2, 11, 30, tzinfo=dt.timezone.utc), 8))
        with self.seeing({**SEEN, "number": "A-78", "total": 9}):
            out = await self.send(self.file("78.pdf", self.PDF))
        self.assertEqual((out[0]["status"], out[0]["problems"][0]["number"]), ("problem", "A-78"))
        self.assertNotIn("A-78", await self.sales())

    async def test_without_ai_a_pdf_waits_and_a_table_does_not(self):
        with mock.patch.object(ai, "available", return_value=False):
            out = await self.send(self.file("77.pdf", self.PDF), self.file("day.csv", DAY))
        self.assertEqual([f["status"] for f in out], ["later", "read"])
        self.assertEqual(await self.pool.fetchval("select count(*) from folder_files"), 1)

    async def test_a_file_with_no_invoice_says_so(self):
        with self.seeing():
            self.assertEqual((await self.send(self.file("a.pdf", self.PDF)))[0]["problems"][0]["reason"]["en"], "No invoices were found in this file.")


class WhichFiles(Folder):
    async def check(self, *files):
        r = await self.ask("POST", f"/integrations/folder/{self.link}/check", self.cashier, json={"files": [{k: f[k] for k in ("name", "size", "modified")} for f in files]})
        return r.json()["send"]

    async def test_only_new_and_changed_files_are_asked_for(self):
        a, b = self.file("a.csv", DAY), self.file("b.csv", DAY)
        await self.send(a)
        self.assertEqual(await self.check(a, b), ["b.csv"])
        self.assertEqual(await self.check({**a, "size": 1}), ["a.csv"])
        self.link = await self.connect(read_from="2026-05-02T00:00:00Z")
        self.assertEqual(await self.check(b, self.file("c.csv", DAY, "2026-05-02T01:00:00Z")), ["c.csv"])

    async def test_problem_files_can_be_read_again(self):
        bad = self.file("a.csv", DAY + "505,2090-05-01,بندورة,1,0.65,0.65,كاش\n")
        await self.send(bad)
        self.assertEqual(await self.check(bad), [])
        await self.ask("POST", f"/integrations/folder/{self.link}/retry", self.cashier)
        self.assertEqual(await self.check(bad), ["a.csv"])


class WhoMay(Folder):
    async def test_a_manager_connects_and_nobody_else_reaches_it(self):
        body = {"folder": "x", "branch_id": str(self.branch)}
        self.assertEqual((await self.ask("POST", "/integrations/folder", self.cashier, json=body)).status_code, 403)
        boss = await self.person("boss@example.org", self.other, "owner")
        self.assertEqual((await self.ask("POST", "/integrations/folder", boss, self.other, json=body)).status_code, 422)
        self.assertEqual((await self.ask("GET", f"/integrations/folder/{self.link}", boss, self.other)).status_code, 404)
        self.assertEqual((await self.ask("POST", f"/integrations/folder/{self.link}/files", boss, self.other, json={"files": [self.file("a.csv", DAY)]})).status_code, 404)

    async def test_a_disconnected_folder_takes_nothing_and_connecting_again_repeats_nothing(self):
        await self.send(self.file("day.csv", DAY))
        await self.ask("DELETE", f"/integrations/connections/{self.link}")
        r = await self.ask("POST", f"/integrations/folder/{self.link}/files", self.cashier, json={"files": [self.file("a.csv", DAY)]})
        self.assertEqual(r.status_code, 409)
        await self.ask("POST", f"/integrations/connections/{self.link}/remove")
        self.assertEqual(await self.connect(), self.link)
        self.assertEqual((await self.send(self.file("copy.csv", DAY)))[0]["new"], 0)
        self.assertEqual(len(await self.sales()), 2)
