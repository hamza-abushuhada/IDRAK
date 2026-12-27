import hashlib
import hmac
import json
import os
import unittest
from decimal import Decimal
from unittest import mock

from cryptography.fernet import Fernet

from app.services import orders as O
from app.services import whatsapp as W

P = [{"id": "p1", "name": "Tomatoes", "name_ar": "بندورة", "size": "1kg", "sku": None, "price": 0.65},
     {"id": "p2", "name": "Bread", "name_ar": "خبز", "size": None, "sku": None, "price": 0.4}]


def payload(**m):
    return {"entry": [{"changes": [{"field": "messages", "value": {
        "metadata": {"phone_number_id": "111"}, "contacts": [{"wa_id": "962791234567", "profile": {"name": "Sara"}}],
        "messages": [{"from": "962791234567", "id": "wamid.1", "timestamp": "1790000000", "type": "text", "text": {"body": "بدي 2 بندورة"}, **m}]}}]}]}


class Numbers(unittest.TestCase):
    def test_a_number_is_written_as_whatsapp_wants_it(self):
        for raw in ("0791234567", "+962 79 123 4567", "00962791234567", "٠٧٩١٢٣٤٥٦٧"):
            self.assertEqual(W.number(raw), "962791234567", raw)
        for bad in (None, "", "123", "079123"):
            self.assertIsNone(W.number(bad), bad)

    def test_a_link_escapes_the_message(self):
        self.assertEqual(W.link("a & b\n?", "0791234567"), "https://wa.me/962791234567?text=a%20%26%20b%0A%3F")


class Incoming(unittest.TestCase):
    def test_a_text_message_is_kept_with_who_sent_it(self):
        [m] = W.incoming(payload(), "111")
        self.assertEqual((m["wa_id"], m["body"], m["name"], m["kind"], m["at"]), ("wamid.1", "بدي 2 بندورة", "Sara", "text", 1790000000))
        self.assertTrue(m["sender_key"])

    def test_another_numbers_messages_and_odd_payloads_are_left_alone(self):
        self.assertEqual(list(W.incoming(payload(), "222")), [])
        for odd in ({}, {"entry": None}, {"entry": [{}]}, {"entry": [{"changes": [{"value": None}]}]}, {"entry": "x"}, {"entry": [{"changes": [{"field": "messages", "value": {"messages": ["x", {}]}}]}]}):
            self.assertEqual(list(W.incoming(odd, "111")), [], odd)

    def test_a_voice_note_is_noted_without_words(self):
        [m] = W.incoming(payload(type="audio", text=None, audio={"id": "9"}), "111")
        self.assertEqual((m["kind"], m["body"]), ("audio", None))

    def news(self, *statuses, line="111"):
        return W.news({"entry": [{"changes": [{"field": "messages", "value": {"metadata": {"phone_number_id": line}, "statuses": list(statuses)}}]}]}, "111")

    def test_what_became_of_an_answer_is_read_with_the_reason(self):
        failed = {"id": "w1", "status": "failed", "errors": [{"code": 131030, "title": "t", "error_data": {"details": "Not in allowed list"}}]}
        self.assertEqual(self.news({"id": "w0", "status": "delivered"}, failed),
                         [{"wa_id": "w0", "state": "delivered", "code": None, "note": None},
                          {"wa_id": "w1", "state": "failed", "code": 131030, "note": "Not in allowed list"}])
        self.assertEqual(self.news({"id": "w2", "status": "played"})[0]["state"], "read")
        self.assertEqual(self.news({"id": "w0", "status": "sent"}, line="222"), [])
        for odd in ({}, {"id": "x"}, {"id": "x", "status": "new kind"}, {"status": "sent"}, "x", None):
            self.assertEqual(self.news(odd), [], odd)
        self.assertEqual(self.news({"id": "x", "status": "failed", "errors": "x"}), [{"wa_id": "x", "state": "failed", "code": None, "note": None}])

    def test_every_failure_has_a_reason_in_both_languages(self):
        self.assertIn("test number", W.why_failed(131030, "x")["en"])
        self.assertIn("24", W.why_failed(131047, None)["ar"])
        self.assertIn("Something new", W.why_failed(999999, "Something new")["ar"])
        self.assertTrue(all(W.why_failed(None, None).values()))

    def test_a_failure_keeps_metas_own_words_and_code(self):
        why = W.why_failed(131031, "Business Account locked")
        for said in why.values():
            self.assertTrue(said.endswith("Business Account locked (131031)"), said)
        self.assertEqual(W.why_failed(999999, "Something new")["en"].count("Something new"), 1)
        self.assertNotIn("Meta says", W.why_failed(131026, None)["en"])

    def test_only_metas_signature_is_trusted(self):
        with mock.patch.dict(os.environ, {"IDRAK_CONNECT_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            conn = {"credentials_encrypted": W.seal("t" * 50, "a" * 32)}
            raw = json.dumps(payload()).encode()
            good = "sha256=" + hmac.new(b"a" * 32, raw, hashlib.sha256).hexdigest()
            self.assertTrue(W.signed(conn, raw, good))
            for bad in (None, "", "sha256=", good[:-1] + "x", "é"):
                self.assertFalse(W.signed(conn, raw, bad), bad)
            self.assertFalse(W.signed(conn, raw + b" ", good))


class Understood(unittest.TestCase):
    def answer(self, *items, **more):
        return {"is_order": True, "customer_name": None, "address": None, "wanted_at": None, "notes": None, "items": list(items), **more}

    def test_a_named_product_brings_its_price(self):
        got = O.understood(self.answer({"said": "بندورة", "product": 1, "quantity": 2, "sure": True}, address="خلدا"), P)
        self.assertEqual(got["items"], [{"said": "بندورة", "product_id": "p1", "unit_price": 0.65, "quantity": Decimal("2.000"), "sure": True}])
        self.assertTrue(got["is_order"])
        self.assertEqual(got["address"], "خلدا")

    def test_a_product_outside_the_list_or_an_odd_quantity_waits_for_a_person(self):
        got = O.understood(self.answer({"said": "x", "product": 9, "quantity": 1, "sure": True}, {"said": "y", "product": 0, "quantity": 1, "sure": True},
                                       {"said": "z", "product": True, "quantity": 1, "sure": True},
                                       {"said": "b", "product": 2, "quantity": -4, "sure": True}, {"said": "c", "product": 2, "quantity": "NaN", "sure": True},
                                       {"said": "d", "product": 2, "quantity": 1e9, "sure": True}), P)
        self.assertEqual([i["product_id"] for i in got["items"]], [None, None, None, "p2", "p2", "p2"])
        self.assertFalse(any(i["sure"] for i in got["items"]))
        self.assertTrue(all(i["quantity"] == 1 for i in got["items"]))

    def test_an_order_with_nothing_in_it_is_not_an_order(self):
        self.assertFalse(O.understood(self.answer(), P)["is_order"])
        self.assertFalse(O.understood({"is_order": "yes", "items": [{"said": "a", "product": 1, "quantity": 1, "sure": True}]}, P)["is_order"])

    def test_a_big_shop_sends_only_the_products_that_can_be_meant(self):
        many = [{"id": str(n), "name": f"Item {n}", "name_ar": None, "size": None, "sku": None, "price": 1} for n in range(900)] + P
        short = O.candidates("بدي كيلو بندورة وخبز", many)
        self.assertLessEqual(len(short), O.MOST_PRODUCTS)
        self.assertTrue({"p1", "p2"} <= {p["id"] for p in short})
        self.assertIs(O.candidates("x", P), P)


if __name__ == "__main__":
    unittest.main()
