"""Every question reserves part of the shop's daily AI budget and gives it back.

Run from api/:  python -m unittest app.routers.test_assistant_budget
"""
import asyncio
import json
import types
import unittest
from unittest import mock

from app.routers import assistant

CTX = types.SimpleNamespace(org_id="org", user=types.SimpleNamespace(id="user"), role="owner")


class BudgetRelease(unittest.IsolatedAsyncioTestCase):
    async def ask(self, chat, stop_after=None):
        self.released = 0

        async def release(org_id):
            await asyncio.sleep(0.01)  # the database round trip
            self.released += 1

        events = []
        with mock.patch.object(assistant._ai, "budget_reserve", mock.AsyncMock(return_value=True)), \
                mock.patch.object(assistant._ai, "budget_release", release), \
                mock.patch.object(assistant.A, "chat", chat):
            response = await assistant.chat(assistant.ChatIn(message="hi"), CTX)
            stream = response.body_iterator
            async for chunk in stream:
                events.append(json.loads(chunk.removeprefix("data: ")))
                if stop_after and len(events) == stop_after:
                    break
            await stream.aclose()
            await asyncio.sleep(0.05)
        return [e["type"] for e in events]

    async def test_released_after_an_answer(self):
        async def chat(*args):
            emit = args[-1]
            await emit({"type": "text", "delta": "ok"})
            await emit({"type": "done"})

        self.assertEqual(await self.ask(chat), ["text", "done"])
        self.assertEqual(self.released, 1)

    async def test_released_after_a_crash(self):
        async def chat(*args):
            raise RuntimeError("boom")

        self.assertEqual(await self.ask(chat), ["error", "done"])
        self.assertEqual(self.released, 1)

    async def test_released_when_the_reader_leaves(self):
        async def chat(*args):
            await args[-1]({"type": "text", "delta": "ok"})
            await asyncio.sleep(60)

        self.assertEqual(await self.ask(chat, stop_after=1), ["text"])
        self.assertEqual(self.released, 1)


if __name__ == "__main__":
    unittest.main()
