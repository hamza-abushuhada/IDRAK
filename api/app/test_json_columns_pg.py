"""JSON columns read back exactly what was written, and COPY can fill them."""
import json
import unittest
import uuid

from app import db
from app.services.test_money_truth_pg import MoneyCase

VALUES = [{"size": "XL", "اللون": "أزرق"}, {}, [], [1, 2.5, None, True], "نص", "", 0, 12.75, True, {"a": {"b": [{"c": None}]}},
          {"quote": "\"\\/\n\t", "emoji": "👕"}, {"big": 12345678901234567890}, list(range(3000))]


class JsonColumns(MoneyCase):
    async def test_every_kind_of_value_comes_back_the_same(self):
        async with self.pool.acquire() as c:
            for v in VALUES:
                self.assertEqual(await c.fetchval("select $1::jsonb", v), v)
                self.assertEqual(await c.fetchval("select $1::jsonb::text::jsonb", v), v)
            self.assertIsNone(await c.fetchval("select $1::jsonb", None))
            self.assertEqual(await c.fetchval("select $1::jsonb[]", [VALUES[0], {}]), [VALUES[0], {}])
            self.assertEqual(await c.fetchval("select $1::jsonb ->> 'اللون'", VALUES[0]), "أزرق")
            self.assertEqual(await c.fetchval("select $1::text::jsonb", json.dumps(VALUES[0], ensure_ascii=False)), VALUES[0])
            self.assertEqual(await c.fetchval("select $1::json", VALUES[0]), VALUES[0])

    async def test_copy_fills_a_json_column_and_leaves_an_absent_value_empty(self):
        a, b = uuid.uuid4(), uuid.uuid4()
        async with self.pool.acquire() as c:
            await c.execute("create temp table j(id uuid, v jsonb)")
            await c.copy_records_to_table("j", records=[(a, VALUES[0]), (b, None)], columns=["id", "v"])
            self.assertEqual(await c.fetchval("select v from j where id=$1", a), VALUES[0])
            self.assertTrue(await c.fetchval("select v is null from j where id=$1", b))
            await c.execute("drop table j")


class UnknownForm(unittest.TestCase):
    def test_a_form_we_do_not_know_is_refused(self):
        self.assertEqual(db._jsonb_in(db._jsonb_out({"a": 1})), {"a": 1})
        for bad in (b"", b'{"a":1}', b'\x02{"a":1}'):
            with self.assertRaises(ValueError):
                db._jsonb_in(bad)
