"""Connecting WhatsApp: the box that is wrong is the one that gets blamed, and a right one never is."""
import unittest
from unittest.mock import AsyncMock, patch

from app.services import whatsapp as W

GOOD = {"phone_number_id": "106540352242922", "waba_id": "102290129340398", "token": "EAAG" + "x" * 120, "app_secret": "0123456789abcdef" * 2}


async def connect(answers=None, **changed):
    """Runs connect with Meta answering from `answers` (a Problem is raised). Returns (row, problem)."""
    async def call(method, path, creds, **kw):
        for start, answer in (answers or {}).items():
            if path.startswith(start):
                raise answer
        return {"display_phone_number": "+962 7 0000 0000", "verified_name": "Shop"}
    with patch.object(W, "call", new=call), patch.object(W, "seal", return_value="sealed"), \
            patch.object(W.db, "fetchval", new=AsyncMock(return_value=None)), \
            patch.object(W.db, "fetchrow", new=AsyncMock(side_effect=lambda sql, *a: a)):
        try:
            return await W.connect("org", "user", **{**GOOD, **changed}), None
        except W.Problem as e:
            return None, e


class Boxes(unittest.IsolatedAsyncioTestCase):
    async def blamed(self, answers=None, **changed):
        return set((await connect(answers, **changed))[1].fields)

    async def test_right_values_pass_however_they_were_pasted(self):
        for changed in ({}, {"phone_number_id": " 106540352242922\n"}, {"waba_id": "\u200e102290129340398"}, {"waba_id": "١٠٢٢٩٠١٢٩٣٤٠٣٩٨"},
                        {"app_secret": " " + GOOD["app_secret"]}):
            row, problem = await connect(**changed)
            self.assertIsNone(problem, changed)
            self.assertEqual(row[1:3], (GOOD["phone_number_id"], GOOD["waba_id"]))

    async def test_only_the_wrong_box_is_blamed(self):
        for field, value in (("phone_number_id", "0790000000"), ("phone_number_id", "+962790000000"), ("phone_number_id", "my shop"),
                             ("waba_id", GOOD["app_secret"]), ("waba_id", GOOD["phone_number_id"]), ("token", "short"), ("app_secret", "1234")):
            self.assertEqual(await self.blamed(**{field: value}), {field}, value)

    async def test_the_reason_names_what_was_pasted(self):
        said = lambda p, f: p.fields[f]["en"]
        self.assertIn("phone number itself", said((await connect(phone_number_id="0790000000"))[1], "phone_number_id"))
        self.assertIn("app secret", said((await connect(waba_id=GOOD["app_secret"]))[1], "waba_id"))
        self.assertIn("4 are here", said((await connect(app_secret="1234"))[1], "app_secret"))

    async def test_every_wrong_box_is_told_at_once(self):
        self.assertEqual(await self.blamed(phone_number_id="0790000000", waba_id=GOOD["app_secret"], token="short", app_secret="1234"), set(GOOD))

    async def test_metas_refusal_lands_on_the_box_it_is_about(self):
        no = W._refusal(400, {"code": 100, "message": "Unsupported get request."})
        self.assertEqual(await self.blamed({GOOD["phone_number_id"]: no}), {"phone_number_id"})
        self.assertEqual(await self.blamed({GOOD["waba_id"]: no}), {"waba_id"})
        for error, field in (({"code": 190}, "token"), ({"code": 200, "message": "Permissions error"}, "token"),
                             ({"code": 100, "message": "Invalid appsecret_proof provided in the API argument"}, "app_secret")):
            self.assertEqual(await self.blamed({GOOD["phone_number_id"]: W._refusal(400, error)}), {field})

    async def test_meta_being_down_blames_no_box(self):
        self.assertEqual(await self.blamed({GOOD["phone_number_id"]: W.Problem("WhatsApp didn't answer.", "واتساب ما رد.")}), set())


class Check(unittest.IsolatedAsyncioTestCase):
    async def checked(self, health):
        async def call(method, path, creds, params=None, **kw):
            if (params or {}).get("fields") == "health_status":
                if isinstance(health, Exception):
                    raise health
                return {"health_status": health}
            return {"display_phone_number": "+1 555", "verified_name": "Shop"}
        conn = {"id": "c", "phone_number_id": "1", "waba_id": "2"}
        with patch.object(W, "call", new=call), patch.object(W, "unseal", return_value={}), \
                patch.object(W, "notice_status", new=AsyncMock(return_value="APPROVED")), \
                patch.object(W.db, "fetchrow", new=AsyncMock(return_value={"id": "c"})):
            return await W.check(conn)

    async def test_a_number_meta_will_not_send_from_does_not_pass(self):
        def blocked(**e):
            return {"can_send_message": "BLOCKED", "entities": [{"entity_type": "PHONE_NUMBER", "can_send_message": "AVAILABLE"},
                                                                {"entity_type": "WABA", "can_send_message": "BLOCKED", "errors": [e]}]}
        with self.assertRaises(W.Problem) as p:
            await self.checked(blocked(error_code=131042, error_description="x"))
        self.assertIn("payment", p.exception.detail["en"])
        with self.assertRaises(W.Problem) as p:
            await self.checked(blocked(error_code=1, error_description="Not verified.", possible_solution="Verify it."))
        self.assertIn("Not verified. Verify it.", p.exception.detail["ar"])

    async def test_the_reason_comes_from_the_part_that_blocks_messages_not_calls(self):
        sip = {"error_code": 138000, "error_description": "WhatsApp Business calling cannot use SIP because it is not enabled", "possible_solution": "Configure SIP"}
        lock = {"error_code": 131031, "error_description": "Account locked.", "possible_solution": "Appeal."}
        part = lambda kind, state, *errors: {"entity_type": kind, "can_send_message": state, "can_receive_call_sip": "BLOCKED", "errors": list(errors)}
        for parts, there in (([part("PHONE_NUMBER", "AVAILABLE", sip), part("BUSINESS", "BLOCKED", lock)], "البزنس كله"),
                             ([part("PHONE_NUMBER", "BLOCKED", sip, lock)], "رقم واتساب")):
            with self.assertRaises(W.Problem) as p:
                await self.checked({"can_send_message": "BLOCKED", "entities": parts})
            said = p.exception.detail["ar"]
            self.assertIn(there, said)
            self.assertIn("Account locked. Appeal. (131031)", said)
            self.assertNotIn("SIP", said)
        with self.assertRaises(W.Problem) as p:
            await self.checked({"can_send_message": "BLOCKED", "entities": [part("PHONE_NUMBER", "AVAILABLE", sip)]})
        self.assertIn("ما حكت السبب", p.exception.detail["ar"])

    async def test_a_number_that_can_send_passes_and_so_does_one_with_no_report(self):
        for health in ({"can_send_message": "AVAILABLE"}, {"can_send_message": "LIMITED"}, {}, None, W.Problem("down", "x")):
            self.assertEqual(await self.checked(health), {"id": "c"}, health)


if __name__ == "__main__":
    unittest.main()
