import unittest

from app.cleaning.arabic import place_key
from app.services import branches as B

MAIN = {"id": "main", "name": "Main branch", "name_ar": "الفرع الرئيسي"}
KHALDA = {"id": "k", "name": "خلدا", "name_ar": None}
ABDOUN = {"id": "a", "name": "عبدون", "name_ar": None}


class Conn:
    def __init__(self, rows, used=False, stocked=False):
        self.rows, self.flags, self.ran = rows, {"sales": used, "inventory_levels": stocked}, []

    async def fetch(self, sql, *args):
        return self.rows

    async def fetchval(self, sql, *args):
        if "returning id" in sql:
            self.ran.append(("insert", args))
            return "new"
        return self.flags["inventory_levels" if "inventory_levels" in sql else "sales"]

    async def execute(self, sql, *args):
        self.ran.append((" ".join(sql.split()), args))

    def did(self, start):
        return any(sql.startswith(start) for sql, _ in self.ran)


class Placeholder(unittest.IsolatedAsyncioTestCase):
    async def test_it_goes_once_the_files_bring_branches(self):
        c = Conn([MAIN, KHALDA, ABDOUN])
        await B.retire_placeholder(c, "o")
        self.assertTrue(c.did("delete from branches"))

    async def test_it_stays_when_it_is_the_only_branch_or_has_sales(self):
        for c in (Conn([MAIN]), Conn([MAIN, KHALDA], used=True)):
            await B.retire_placeholder(c, "o")
            self.assertEqual(c.ran, [])

    async def test_its_stock_follows_the_only_real_branch(self):
        c = Conn([MAIN, KHALDA], stocked=True)
        await B.retire_placeholder(c, "o")
        self.assertTrue(c.did("insert into inventory_levels"))
        self.assertTrue(c.did("delete from branches"))

    async def test_stock_between_several_branches_is_labelled_not_guessed(self):
        c = Conn([MAIN, KHALDA, ABDOUN], stocked=True)
        await B.retire_placeholder(c, "o")
        self.assertTrue(c.did("update branches set name"))
        self.assertFalse(c.did("delete from branches"))


class StockWithoutABranch(unittest.IsolatedAsyncioTestCase):
    async def test_the_only_branch_takes_it(self):
        self.assertEqual(await B.stock_branch(Conn([MAIN]), "o"), "main")
        self.assertEqual(await B.stock_branch(Conn([MAIN, KHALDA]), "o"), "k")

    async def test_several_branches_get_a_bucket_of_their_own(self):
        self.assertEqual(await B.stock_branch(Conn([KHALDA, ABDOUN]), "o"), "new")


class Weibdeh(unittest.TestCase):
    def test_both_languages_are_one_branch(self):
        self.assertEqual(place_key("Al-Weibdeh"), place_key("اللويبدة"))
        self.assertEqual(place_key("فرع اللويبده"), place_key("Weibdeh"))


if __name__ == "__main__":
    unittest.main()
