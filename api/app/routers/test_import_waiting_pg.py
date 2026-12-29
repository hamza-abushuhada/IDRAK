"""A customer list with every kind of repeat, and files that wait for each other."""
import asyncio
from unittest import mock

import asyncpg
from fastapi import HTTPException

from app import db
from app.routers.test_repeated_files_pg import SALES, Case
from app.services.imports import apply

C_H = ["Name", "Phone", "Email", "City", "Area"]
C_F = {"Name": "customer_name", "Phone": "phone", "Email": "email", "City": "city", "Area": "area"}
A, B, C, D, E = (f"+96279000000{i}" for i in range(1, 6))


class ACustomerList(Case):
    async def people(self):
        return [tuple(r.values()) for r in await self.many(
            """select full_name, phone, email, city, area, first_seen = current_date today, upload_id is not null ours
               from customers where org_id=$1 order by phone nulls last, full_name, email""", self.org)]

    async def test_repeats_blanks_and_a_shared_phone(self):
        done, _ = await self.bring([
            ["Lina Haddad", A, "", "Amman", ""], ["Lina Haddad", A, "lina@example.com", "Zarqa", "Center"],
            ["", B, "", "", ""], ["Omar Saleh", B, "omar@example.com", "", ""],
            ["Rami Odeh", "", "", "Irbid", ""], ["Rami Odeh", "", "rami@example.com", "", "North"],
            ["Huda Nasser", C, "", "", ""], ["Khaled Zaid", C, "", "", ""], ["", "", "nobody@example.com", "", ""],
        ], C_H, C_F, "customers")
        self.assertEqual(await self.people(), [
            ("Lina Haddad", A, "lina@example.com", "Amman", "Center", True, True),
            ("Omar Saleh", B, "omar@example.com", None, None, True, True),
            ("Huda Nasser", C, None, None, None, True, True), ("Khaled Zaid", C, None, None, None, True, True),
            ("Rami Odeh", None, "rami@example.com", "Irbid", "North", True, True)])
        self.assertEqual((done["customers"], done["customers_updated"], done["customer_conflicts"]), (5, 3, 1))

    async def test_a_second_list_adds_only_who_is_new(self):
        await self.bring([["Lina Haddad", A, "", "", ""], ["Rami Odeh", "", "", "", ""]], C_H, C_F, "customers")
        done, _ = await self.bring([["Lina Haddad", A, "", "Amman", ""], ["Rami Odeh", "", "", "Irbid", ""], ["Dina Issa", D, "", "", ""],
                                    ["Dina Issa", D, "", "Salt", ""]], C_H, C_F, "customers", name="more.csv")
        self.assertEqual((done["customers"], done["customers_updated"]), (1, 3))
        self.assertEqual([(p[0], p[3]) for p in await self.people()], [("Lina Haddad", "Amman"), ("Dina Issa", "Salt"), ("Rami Odeh", "Irbid")])


class WaitingForAnotherFile(Case):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.other = await asyncpg.connect(self.url)
        self.addAsyncCleanup(self.other.close)

    async def busy(self):
        turn = self.other.transaction()
        await turn.start()
        await self.other.execute("select pg_advisory_xact_lock(hashtextextended($1, 0))", f"{self.org}:imports")
        return turn

    async def test_it_goes_in_once_the_other_file_is_done(self):
        run = await self.clean(await self.upload(*self.sales_file()))
        turn = await self.busy()
        work, held = asyncio.create_task(self.apply(run)), []
        await asyncio.sleep(0.5)
        for _ in range(20):
            await asyncio.sleep(0.05)
            held.append(self.pool.get_size() - self.pool.get_idle_size())
        self.assertFalse(work.done())
        self.assertLess(sum(held), 5, "waiting keeps no connection from everybody else")
        await turn.rollback()
        self.assertEqual((await work)["imported"]["sales"], 3)
        self.assertEqual(await self.count("sales"), 3)

    async def test_it_gives_up_with_the_same_words(self):
        run = await self.clean(await self.upload(*self.sales_file()))
        turn = await self.busy()
        with mock.patch.object(apply, "WAIT_FOR_ANOTHER", 1), self.assertRaises(HTTPException) as cm:
            await self.apply(run)
        self.assertEqual((cm.exception.status_code, cm.exception.detail["code"]), (409, "import_running"))
        self.assertIn("Another file is being imported", cm.exception.detail["en"])
        await turn.rollback()
        self.assertEqual(await self.count("sales"), 0)

    async def test_the_same_file_pressed_twice_while_waiting_goes_in_once(self):
        run = await self.clean(await self.upload(*self.sales_file()))
        turn = await self.busy()
        work = [asyncio.create_task(self.apply(run)) for _ in range(2)]
        await asyncio.sleep(1.5)
        await turn.rollback()
        done = await asyncio.gather(*work, return_exceptions=True)
        refused = [d for d in done if isinstance(d, HTTPException)]
        self.assertEqual((len(refused), refused[0].status_code), (1, 409))
        self.assertEqual(await self.count("sales"), 3)

    @staticmethod
    def sales_file():
        from app.routers.test_repeated_files_pg import F, H
        return H, SALES, F, "sales", "file.csv"


del Case
