"""Files that repeat, overlap or miss something: what is new goes in once, and nothing is refused for being known."""
import unittest
from decimal import Decimal as D

import asyncpg

from app.routers.test_import_integration import MIGRATIONS, PRODUCTS_F, PRODUCTS_H, RealDatabase
from app.services.imports import editing

H = ["Invoice", "Date", "Branch", "Item", "Qty", "Price", "Total"]
F = {"Invoice": "invoice_number", "Date": "date", "Branch": "branch", "Item": "product", "Qty": "quantity", "Price": "unit_price", "Total": "total"}
SALES = [["1", "2026-01-05", "Main", "Rice", "2", "3.000", "6.000"], ["1", "2026-01-05", "Main", "Milk", "1", "1.250", "1.250"],
         ["2", "2026-01-05", "Main", "Milk", "4", "1.250", "5.000"], ["3", "2026-01-06", "Main", "Rice", "1", "3.000", "3.000"]]
BUY_H = ["PO", "Date", "Supplier", "Item", "Qty", "Cost", "Total"]
BUY_F = {"PO": "invoice_number", "Date": "date", "Supplier": "supplier", "Item": "product", "Qty": "quantity", "Cost": "unit_price", "Total": "total"}
BUYS = [["P1", "2026-01-02", "Acme", "Rice", "10", "2.000", "20.000"], ["P2", "2026-01-03", "Acme", "Milk", "20", "0.900", "18.000"],
        ["", "2026-01-04", "Acme", "Milk", "5", "0.900", "4.500"]]


class Case(RealDatabase):
    upto: str | None = None

    @classmethod
    async def _build(cls):
        await super()._build()
        conn = await asyncpg.connect(cls.url)
        try:
            await cls._migrate(conn, cls.upto)
        finally:
            await conn.close()

    async def bring(self, rows, headers=H, fields=F, entity="sales", name="file.csv"):
        res = await self.apply(await self.clean(await self.upload(headers, rows, fields, entity, name)))
        self.assertTrue(res["ok"])
        return res["imported"], res["skipped"]

    async def books(self):
        r = (await self.many("select count(*) n, coalesce(sum(case when status='returned' then -total else total end),0) t from sales where org_id=$1", self.org))[0]
        return r["n"], r["t"]

    async def count(self, table):
        return await self.one(f"select count(*) from {table} where org_id=$1", self.org)


class TheSameSalesAgain(Case):
    async def test_twice_and_renamed(self):
        await self.bring(SALES)
        for name in ("file.csv", "copy.csv"):
            done, skipped = await self.bring(SALES, name=name)
            self.assertEqual((done["sales"], done["already_imported"], skipped["count"]), (0, 3, 0))
        self.assertEqual(await self.books(), (3, D("15.250")))

    async def test_overlapping_and_out_of_order(self):
        await self.bring(SALES[2:])
        done, skipped = await self.bring(list(reversed(SALES)))
        self.assertEqual((done["sales"], done["already_imported"], skipped["count"]), (1, 2, 0))
        self.assertEqual(await self.books(), (3, D("15.250")))

    async def test_with_no_branch_column_and_with_other_columns(self):
        await self.bring(SALES)
        done, _ = await self.bring([[r[0], r[1], r[3], r[4], r[5]] for r in SALES], ["Invoice", "Date", "Item", "Qty", "Price"],
                                   {"Invoice": "invoice_number", "Date": "date", "Item": "product", "Qty": "quantity", "Price": "unit_price"})
        self.assertEqual((done["sales"], done["already_imported"]), (0, 3))
        self.assertEqual(await self.books(), (3, D("15.250")))

    async def test_the_same_number_at_another_branch_or_day_is_another_sale(self):
        await self.bring(SALES)
        done, _ = await self.bring([["2", "2026-01-05", "Airport", "Milk", "4", "1.250", "5.000"], ["2", "2026-02-05", "Main", "Milk", "4", "1.250", "5.000"]])
        self.assertEqual((done["sales"], await self.count("sales")), (2, 5))

    async def test_a_connected_system_that_names_the_branch_differently(self):
        headers, fields = ["Invoice", "Date", "Time", *H[2:]], {**F, "Time": "sale_time"}
        rows = lambda branch, clock: [[r[0], r[1], clock, branch, *r[3:]] for r in SALES]
        await self.bring(rows("Main", "10:15"), headers, fields)
        await self.many("""with p as (insert into pos_connections(org_id,provider_code,account_ref,display_name) values($1,'loyverse','t','Till') returning id)
                              update sales set pos_connection_id=p.id from p where org_id=$1""", self.org)
        done, _ = await self.bring(rows("Till one", "10:15"), headers, fields)
        self.assertEqual((done["sales"], done["already_imported"]), (0, 3))
        self.assertEqual((await self.bring(rows("Airport", "18:40"), headers, fields))[0]["sales"], 3)

    async def test_a_folder_sale_with_a_discount_on_one_item(self):
        await self.many("""with p as (insert into pos_connections(org_id,provider_code,account_ref,display_name) values($1,'file_export','t','Till') returning id),
                                b as (insert into branches(org_id,name) values($1,'Main') returning id),
                                s as (insert into sales(org_id,branch_id,pos_connection_id,invoice_number,sold_at,subtotal,total,payment_method,status)
                                      select $1,b.id,p.id,'9','2026-01-05 10:15+03',4.4,4.4,'cash','completed' from b, p returning id)
                           insert into sale_items(org_id,sale_id,quantity,unit_price,unit_cost,discount,line_total) select $1,id,q,pr,0,off,t
                             from s, (values (2,1.25,0,2.5),(2,1.1,0.3,1.9)) v(q,pr,off,t)""", self.org)
        headers = ["Invoice", "Date", "Time", "Branch", "Item", "Qty", "Price", "Discount", "Total"]
        fields = {**F, "Time": "sale_time", "Discount": "discount"}
        done, _ = await self.bring([["9", "2026-01-05", "10:15", "Till one", "Rice", "2", "1.250", "0", "2.500"],
                                    ["9", "2026-01-05", "10:15", "Till one", "Milk", "2", "1.100", "0.300", "1.900"]], headers, fields)
        self.assertEqual((done["sales"], done["already_imported"]), (0, 1))
        done, _ = await self.bring([["9", "2026-01-05", "10:15", "Till two", "Oil", "1", "4.700", "0", "4.700"]], headers, fields)
        self.assertEqual(done["sales"], 1, "another invoice that only shares the price before discounts")

    async def test_a_discount_on_one_item_goes_in_once_and_leaves_stock_alone(self):
        headers, fields = [*H[:6], "Discount", "Total"], {**F, "Discount": "discount"}
        rows = [["9", "2026-01-05", "Main", "Rice", "2", "1.250", "0", "2.500"], ["9", "2026-01-05", "Main", "Milk", "2", "1.100", "0.300", "1.900"],
                ["9", "2026-01-05", "Main", "Milk", "-1", "1.100", "0.150", "-0.950"]]
        for name, new in (("a.csv", 1), ("b.csv", 0)):
            done, skipped = await self.bring(rows, headers, fields, name=name)
            self.assertEqual((done["sales"], skipped["count"]), (new, 0), skipped)
            self.assertEqual(await self.books(), (2, D("3.450")))
        sold = await self.many("""select p.name, sum(i.quantity) q, sum(i.line_total) t from sale_items i join products p on p.id=i.product_id
                                  join sales s on s.id=i.sale_id where i.org_id=$1 and s.status='completed' group by 1 order by 1""", self.org)
        self.assertEqual([(r["name"], r["q"], r["t"]) for r in sold], [("Milk", 2, D("1.900")), ("Rice", 2, D("2.500"))])
        self.assertEqual(await self.count("inventory_levels"), 0)

    async def test_an_invoice_saved_before_its_items_discounts_were_read(self):
        """It is known again, and stays as it was."""
        await self.many("""with b as (insert into branches(org_id,name) values($1,'Main') returning id),
                                s as (insert into sales(org_id,branch_id,invoice_number,sold_at,subtotal,total,payment_method,status)
                                      select $1,id,'9','2026-01-05 00:00+03',4.7,4.7,'cash','completed' from b returning id)
                           insert into sale_items(org_id,sale_id,quantity,unit_price,unit_cost,discount,line_total) select $1,id,q,pr,0,off,q*pr
                             from s, (values (2,1.25,0),(2,1.1,0.3)) v(q,pr,off)""", self.org)
        done, skipped = await self.bring([["9", "2026-01-05", "Main", "Rice", "2", "1.250", "0", "2.500"], ["9", "2026-01-05", "Main", "Milk", "2", "1.100", "0.300", "1.900"]],
                                         [*H[:6], "Discount", "Total"], {**F, "Discount": "discount"})
        self.assertEqual((done["sales"], done["already_imported"], skipped["count"]), (0, 1, 0))
        self.assertEqual(await self.books(), (1, D("4.700")))

    async def test_another_amount_is_named_and_the_first_stays(self):
        await self.bring(SALES)
        done, skipped = await self.bring(SALES[:3] + [["3", "2026-01-06", "Main", "Rice", "5", "3.000", "15.000"]])
        self.assertEqual((done["sales"], done["already_imported"], done["changed_invoices"], skipped["count"]), (0, 2, 1, 1), skipped)
        self.assertIn("15.000", skipped["sample"][0]["reason_ar"])
        self.assertEqual(await self.books(), (3, D("15.250")))

    async def test_a_return_of_a_known_invoice_is_new_once(self):
        await self.bring(SALES)
        back = SALES + [["3", "2026-01-06", "Main", "Rice", "-1", "3.000", "-3.000"]]
        for _ in range(2):
            await self.bring(back)
            self.assertEqual(await self.books(), (4, D("12.250")))

    async def test_a_corrected_file_then_the_first_one_again(self):
        wrong = SALES[:3] + [["3", "31/13/2026", "Main", "Rice", "1", "3.000", "3.000"]]
        done, skipped = await self.bring(wrong)
        self.assertEqual((done["sales"], skipped["count"]), (2, 1))
        await self.bring(SALES[3:], name="fixed.csv")
        done, skipped = await self.bring(wrong)
        self.assertEqual((done["sales"], skipped["count"]), (0, 0), skipped)
        self.assertEqual(await self.books(), (3, D("15.250")))

    async def test_every_kind_of_wrong_row_is_quiet_once_it_was_fixed(self):
        for wrong in (["3", "2027-11-06", "Main", "Rice", "1", "3.000", "3.000"], ["3", "2026-01-06", "Main", "Rice", "999", "3.000", "3.000"],
                      ["3", "2026-01-06", "Main", "Rice", "abc", "3.000", "3.000"]):
            with self.subTest(wrong):
                self.org = await self._org()
                self.ctx.org_id, self.ctx.user.id = str(self.org), str(self.user)
                for counts in ((2, 1), None, (0, 0)):
                    done, skipped = await self.bring(SALES[:3] + [wrong] if counts else SALES[3:])
                    if counts:
                        self.assertEqual((done["sales"], skipped["count"]), counts, skipped)
                self.assertEqual(await self.books(), (3, D("15.250")))


class ABranchThatIsGone(Case):
    OLD = "العقبة - وسط البلد"

    async def branches(self):
        return sorted(r["name"] for r in await self.many("select b.name from branches b where org_id=$1 and exists (select 1 from sales s where s.branch_id=b.id)", self.org))

    async def remember(self, said, name):
        await self.many("insert into cleaning_rules(org_id,column_kind,match_value,replace_value,created_at) values($1,'branch',$2,$3,now()-interval '9 days') returning id",
                        self.org, said, name)

    @staticmethod
    def rows(*places):
        return [[str(i), "2026-01-05", p, "Rice", "2", "3.000", "6.000"] for i, p in enumerate(places, 1)]

    async def test_its_remembered_name_does_not_bring_it_back(self):
        await self.remember("Aqaba", self.OLD)
        run = await self.clean(await self.upload(H, self.rows("العقبة", "العقبة", "Aqaba"), F, "sales", "file.csv"))
        await self.many("update cleaning_changes set status='approved' where run_id=$1 returning id", run)
        await self.apply(run)
        self.assertEqual(await self.branches(), ["العقبة"])
        self.assertEqual(await self.one("select replace_value from cleaning_rules where org_id=$1 and match_value='Aqaba'", self.org), "العقبة")
        done, skipped = await self.bring(self.rows("العقبة", "العقبة", "Aqaba"), name="again.csv")
        self.assertEqual((done["sales"], done["already_imported"], skipped["count"]), (0, 3, 0))

    async def test_a_name_for_a_branch_that_is_there_is_still_used(self):
        await self.bring(self.rows(self.OLD))
        await self.remember("The port shop", self.OLD)
        await self.bring([["9", "2026-01-06", "The port shop", "Rice", "1", "3.000", "3.000"]])
        self.assertEqual(await self.branches(), [self.OLD])

    async def test_a_name_remembered_as_no_branch_stays_empty(self):
        await self.remember("Head office", "")
        run = await self.clean(await self.upload(H, self.rows("Main", "Head office"), F, "sales", "file.csv"))
        self.assertEqual([r["new_value"] for r in await self.many("select new_value from cleaning_changes where run_id=$1 and column_name='Branch'", run)], [""])

    async def test_a_new_branch_named_while_checking_the_file_is_kept(self):
        upload = await self.upload(H, self.rows("Main", "The port shop"), F, "sales", "file.csv")
        run = await self.clean(upload)
        await editing.edit_cell(run, 1, "Branch", "Aqaba Port", True, self.ctx)
        await self.apply(await self.clean(upload))
        self.assertEqual(await self.branches(), ["Aqaba Port", "Main"])


class SalesThatMissSomething(Case):
    async def test_no_invoice_numbers(self):
        rows = [["", *r[1:]] for r in SALES] + [["", *SALES[2][1:]]]
        for again in (False, True):
            done, skipped = await self.bring(rows, name=f"{again}.csv")
            self.assertEqual((skipped["count"], done.get("unnumbered")), (0, 5))
            self.assertEqual(await self.books(), (5, D("20.250")))

    async def test_no_numbers_in_a_longer_file_adds_only_the_new_days(self):
        rows = [["", *r[1:]] for r in SALES]
        await self.bring(rows)
        done, _ = await self.bring(rows + [["", "2026-01-09", "Main", "Rice", "1", "3.000", "3.000"]])
        self.assertEqual((done["sales"], await self.books()), (1, (5, D("18.250"))))

    async def test_a_large_quantity_its_total_confirms(self):
        done, skipped = await self.bring([["9", "2026-01-05", "Main", "Rice", "500", "3.000", "1500.000"], ["10", "2026-01-05", "Main", "Rice", "500", "3.000", "3.000"]])
        self.assertEqual((done["sales"], skipped["count"], await self.books()), (1, 1, (1, D("1500.000"))))

    async def test_no_price_but_a_total(self):
        done, _ = await self.bring([["9", "2026-01-05", "Main", "Rice", "2", "", "6.000"]])
        self.assertEqual((done["sales"], await self.books()), (1, (1, D("6.000"))))

    async def test_one_bad_row_never_holds_the_rest(self):
        done, skipped = await self.bring(SALES + [["8", "never", "Main", "Rice", "1", "3.000", "3.000"]])
        self.assertEqual((done["sales"], skipped["count"]), (3, 1))


class OtherListsAgain(Case):
    async def test_purchases(self):
        await self.bring(BUYS, BUY_H, BUY_F, "purchases")
        done, skipped = await self.bring(BUYS + [["P3", "2026-01-09", "Acme", "Rice", "1", "2.000", "2.000"]], BUY_H, BUY_F, "purchases")
        self.assertEqual((done["purchases"], done["already_imported"], skipped["count"]), (1, 3, 0))
        self.assertEqual((await self.count("purchases"), await self.one("select sum(total) from purchases where org_id=$1", self.org)), (4, D("44.500")))

    async def test_an_old_purchase_does_not_bring_back_its_cost(self):
        await self.bring(BUYS[:1], BUY_H, BUY_F, "purchases")
        await self.bring([["P9", "2026-02-02", "Acme", "Rice", "10", "2.500", "25.000"]], BUY_H, BUY_F, "purchases")
        await self.bring(BUYS[:1], BUY_H, BUY_F, "purchases", "again.csv")
        self.assertEqual(await self.one("select cost from products where org_id=$1 and name='Rice'", self.org), D("2.500"))

    async def test_customers_with_and_without_a_phone(self):
        rows = [["Sara", "0791234567"], ["Omar", ""], ["Lina", "0781234567"]]
        for more in ([], [["Huda", "0771234567"]]):
            await self.bring(rows + more, ["Name", "Phone"], {"Name": "customer_name", "Phone": "phone"}, "customers")
        self.assertEqual(await self.count("customers"), 4)

    async def test_an_old_item_list_does_not_put_back_its_stock(self):
        rows = [["Rice", "", "R1", "2.000", "3.000", "40", "5", "Main"]]
        await self.bring(rows, PRODUCTS_H, PRODUCTS_F, "products")
        await self.one("update inventory_levels set quantity=12 where org_id=$1", self.org)
        done, _ = await self.bring(rows, PRODUCTS_H, PRODUCTS_F, "products", "again.csv")
        self.assertEqual((done["already_imported"], done["same_as"]["file_name"]), (1, "file.csv"))
        self.assertEqual((await self.one("select quantity from inventory_levels where org_id=$1", self.org), await self.count("products")), (12, 1))


class BeforeTheTaxColumnsGo(Case):
    upto = "037"

    async def test_the_import_works_before_and_after_and_no_amount_moves(self):
        await self.bring(SALES)
        await self.one("update sales set tax=1, fees=2, charges_tax=0.500, buyer_tax_number='1' where org_id=$1 and invoice_number='1'", self.org)
        before = await self.books()
        sql = (MIGRATIONS / "038_no_sales_tax.sql").read_text(encoding="utf-8")
        for _ in range(2):
            async with self.pool.acquire() as c, c.transaction():
                await c.execute(sql)
        self.assertEqual(await self.books(), before)
        self.assertEqual(await self.one("select fees from sales where org_id=$1 and invoice_number='1'", self.org), D("2.500"))
        self.assertEqual(await self.many("select table_name, column_name from information_schema.columns where table_schema='public' and column_name ~ '(^|_)tax(_|$)'"), [])
        self.assertEqual(await self.one("select sum(total) from v_sales where org_id=$1", self.org), D("15.250"))
        self.assertTrue(await self.one("select has_table_privilege('basira_ai_reader','v_sales','select') and not has_table_privilege('anon','v_sales','select')"))
        await self.pool.expire_connections()
        done, _ = await self.bring(SALES + [["4", "2026-01-07", "Main", "Rice", "1", "3.000", "3.000"]])
        self.assertEqual((done["sales"], done["already_imported"]), (1, 3))


if __name__ == "__main__":
    unittest.main()
