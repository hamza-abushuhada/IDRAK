import asyncio
import contextvars
import threading
import time
import unittest

from app import heavy

WHO = contextvars.ContextVar("who", default=None)


def _busy(seconds: float) -> str:
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        sum(range(100))
    return threading.current_thread().name


class LongWork(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)  # debug mode, on in tests, needs many turns for each step

    async def _answers_during(self, job) -> int:
        task, answers = asyncio.ensure_future(job), 0
        while not task.done():
            await asyncio.sleep(0.005)
            answers += 1
        await task
        return answers

    async def test_others_are_answered_while_a_file_is_worked_on(self):
        for large in (True, False):
            self.assertGreater(await self._answers_during(heavy.run(large, _busy, 0.5)), 10)

    async def test_others_are_answered_during_a_long_loop(self):
        async def loop():
            turns = heavy.Turns()
            for _ in range(100):
                _busy(0.005)
                await turns.rest()
        self.assertGreater(await self._answers_during(loop()), 5)

    async def test_large_files_take_turns(self):
        now, most = 0, 0

        def one():
            nonlocal now, most
            now += 1
            most = max(most, now)
            time.sleep(0.02)
            now -= 1
        await asyncio.gather(*(heavy.run(True, one) for _ in range(5)))
        self.assertEqual(most, 1)

    async def test_the_result_the_error_and_the_context_come_through(self):
        WHO.set("me")

        def bad(x, *, y):
            raise ValueError(f"{x}{y}{WHO.get()}")
        for large in (True, False):
            self.assertEqual(await heavy.run(large, lambda: WHO.get()), "me")
            with self.assertRaisesRegex(ValueError, "12me"):
                await heavy.run(large, bad, 1, y=2)

    def test_it_works_again_under_a_new_loop(self):
        for _ in range(2):
            self.assertEqual(asyncio.run(heavy.run(True, lambda: 1)), 1)
