import json
import unittest
from types import SimpleNamespace

from app import main


class AQueryThatRunsOutOfTime(unittest.IsolatedAsyncioTestCase):
    async def test_the_person_is_told_what_happened_in_their_language(self):
        handler = main.app.exception_handlers[TimeoutError]
        request = SimpleNamespace(method="GET", url=SimpleNamespace(path="/insights/leaks"))
        with self.assertLogs("app.main", "ERROR"):
            reply = await handler(request, TimeoutError())
        self.assertEqual(reply.status_code, 504)
        self.assertEqual(set(json.loads(reply.body)["detail"]), {"en", "ar"})
