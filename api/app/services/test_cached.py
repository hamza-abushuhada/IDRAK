import asyncio
import unittest

from app import db


class OneCalculationForEveryoneAsking(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db.cache_clear()
        self.addCleanup(db.cache_clear)
        self.runs = 0

    def slow(self, fail=False):
        @db.cached(60)
        async def figures(org):
            self.runs += 1
            await asyncio.sleep(0.02)
            if fail:
                raise ValueError("no")
            return {"n": self.runs}
        return figures

    async def test_two_at_once_share_it(self):
        f = self.slow()
        self.assertEqual(await asyncio.gather(f("a"), f("a"), f("b")), [{"n": 2}, {"n": 2}, {"n": 2}])
        self.assertEqual(self.runs, 2)

    async def test_one_leaving_does_not_stop_the_other(self):
        f = self.slow()
        gone, stays = asyncio.create_task(f("a")), asyncio.create_task(f("a"))
        await asyncio.sleep(0.005)
        gone.cancel()
        self.assertEqual(await stays, {"n": 1})

    async def test_a_failure_is_not_kept(self):
        f = self.slow(fail=True)
        for _ in range(2):
            with self.assertRaises(ValueError):
                await f("a")
        self.assertEqual((self.runs, db._working), (2, {}))


if __name__ == "__main__":
    unittest.main()
