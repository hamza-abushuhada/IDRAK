"""The customers screen says how many customers segments need, before there are any.

Run from api/:  python -m unittest app.services.test_customer_segments
"""

import datetime as dt
import unittest
from unittest import mock

from app.services import insights


class NoCustomersYet(unittest.IsolatedAsyncioTestCase):
    async def test_the_minimum_is_stated_for_an_empty_shop(self):
        with mock.patch.object(insights, "data_end", mock.AsyncMock(return_value=dt.date(2026, 12, 23))), \
                mock.patch.object(insights.db, "fetch", mock.AsyncMock(return_value=[])):
            res = await insights.rfm("empty-shop")
        self.assertEqual(res["coverage"]["min_customers_for_segments"], insights.MIN_FOR_SEGMENTS)
        self.assertFalse(res["coverage"]["qualifies_for_segments"])


if __name__ == "__main__":
    unittest.main()
