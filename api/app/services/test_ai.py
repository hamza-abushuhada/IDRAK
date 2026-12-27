import asyncio
import json
import unittest
from unittest import mock

import httpx

from app.services import ai

FLASH, LITE, BACKUP = "flash", "lite", "backup"


def sse(*chunks) -> str:
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks)


def said(*parts, finish="STOP") -> str:
    return sse(
        *({"candidates": [{"content": {"parts": [p]}}]} for p in parts), {"candidates": [{"finishReason": finish}], "usageMetadata": {"promptTokenCount": 10}})


def limited(daily: bool) -> httpx.Response:
    return httpx.Response(429, json={"error": {"message": "quota", "details": [{"quotaId": f"Requests{'PerDay' if daily else 'PerMinute'}PerProject"}]}})


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.asked, self.heard, self.replies = [], [], {}

        async def handle(request: httpx.Request) -> httpx.Response:
            model = request.url.path.split("/")[-1].split(":")[0]
            self.asked.append((model, json.loads(request.content)))
            self.assertNotIn("key", request.url.params)
            answer = self.replies[model].pop(0)
            if callable(answer):
                answer = await answer()
            return answer if isinstance(answer, httpx.Response) else httpx.Response(200, text=answer)
        real = asyncio.sleep
        for p in (mock.patch.object(ai, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handle))),
                  mock.patch.object(ai, "FIRST_WORD_S", {FLASH: 0.2}), mock.patch.object(ai.asyncio, "sleep", lambda s: real(0)),
                  mock.patch.multiple(ai.settings, gemini_api_key="k", gemini_flash_model=FLASH, gemini_lite_model=LITE, gemini_backup_model=BACKUP)):
            p.start()
            self.addCleanup(p.stop)
        self.real_sleep = real

    async def ask(self, contents=None, models=(FLASH, LITE, BACKUP), tools=()):
        async def on_text(t):
            self.heard.append(t)
        return await ai.ask(list(models), "sys", contents or [{"role": "user", "parts": [{"text": "hi"}]}], list(tools), on_text)

    def models(self):
        return [m for m, _ in self.asked]


class Which(Base):
    async def test_a_question_that_gets_a_place_goes_to_flash_and_the_rest_to_flash_lite(self):
        for place, models in ((True, [FLASH, LITE, BACKUP]), (None, [LITE, BACKUP])):
            with mock.patch.object(ai.db, "fetchval", mock.AsyncMock(return_value=place)) as asked:
                self.assertEqual(await ai.chat_models(), models)
            self.assertEqual(asked.await_args.args[-2:], (FLASH, 5))

    async def test_a_count_that_cannot_be_read_uses_flash_lite(self):
        with mock.patch.object(ai.db, "fetchval", mock.AsyncMock(side_effect=RuntimeError)):
            self.assertEqual(await ai.chat_models(), [LITE, BACKUP])


class Ask(Base):
    async def test_words_arrive_as_they_come_and_tools_are_offered(self):
        self.replies = {FLASH: [said({"text": "Hel"}, {"text": "lo"})]}
        r = await self.ask(tools=[{"name": "t"}])
        self.assertEqual((r.model, r.text, self.heard, r.usage), (FLASH, "Hello", ["Hel", "lo"], {"promptTokenCount": 10}))
        self.assertEqual(self.asked[0][1]["tools"], [{"functionDeclarations": [{"name": "t"}]}])

    async def test_a_used_up_or_broken_flash_hands_over(self):
        for bad in (limited(True), httpx.Response(503, text="busy"), said(finish="MALFORMED_FUNCTION_CALL")):
            self.asked, self.replies = [], {FLASH: [bad], LITE: [said({"text": "ok"})]}
            self.assertEqual((await self.ask()).model, LITE)
            self.assertEqual(self.models(), [FLASH, LITE])

    async def test_a_slow_flash_is_not_waited_for(self):
        async def slow():
            await self.real_sleep(5)
        self.replies = {FLASH: [slow], LITE: [said({"text": "ok"})]}
        self.assertEqual((await asyncio.wait_for(self.ask(), 2)).model, LITE)

    async def test_a_minute_limit_is_tried_once_more_and_a_day_limit_is_not(self):
        self.replies = {LITE: [limited(False), said({"text": "ok"})], BACKUP: [limited(True)]}
        self.assertEqual((await self.ask(models=(LITE, BACKUP))).text, "ok")
        self.assertEqual(self.models(), [LITE, BACKUP, LITE])
        self.asked, self.replies = [], {LITE: [limited(True)], BACKUP: [limited(True)]}
        with self.assertRaises(ai.AiError) as e:
            await self.ask(models=(LITE, BACKUP))
        self.assertEqual((e.exception.code, self.models()), (429, [LITE, BACKUP]))

    async def test_an_answer_cut_in_the_middle_is_not_started_over(self):
        self.replies = {FLASH: [sse({"candidates": [{"content": {"parts": [{"text": "half"}]}}]})]}
        with self.assertRaises(ai.AiError):
            await self.ask()
        self.assertEqual((self.models(), self.heard), ([FLASH], ["half"]))

    async def test_a_refused_question_is_an_answer(self):
        self.replies = {FLASH: [sse({"promptFeedback": {"blockReason": "SAFETY"}})]}
        self.assertIn((await self.ask()).finish, ai.BLOCKED)

    async def test_a_signature_goes_back_only_to_the_model_that_wrote_it(self):
        call = {"functionCall": {"name": "t", "args": {}}, "thoughtSignature": "abc"}
        contents = [{"role": "user", "parts": [{"text": "hi"}]}, {"role": "model", "parts": [call], "model": FLASH}]
        self.replies = {FLASH: [limited(True)], LITE: [said({"text": "ok"})]}
        await self.ask(contents)
        self.assertEqual([b["contents"][1] for _, b in self.asked],
                         [{"role": "model", "parts": [call]}, {"role": "model", "parts": [{**call, "thoughtSignature": ai.UNSIGNED}]}])


class Json(Base):
    async def test_structured_answers_use_flash_lite_then_its_backup(self):
        ok = httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"a": 1}'}]}}]})
        self.replies = {LITE: [limited(True)], BACKUP: [ok]}
        with mock.patch.object(ai, "track", mock.AsyncMock()):
            self.assertEqual(await ai.generate_json("p", "s", {"type": "object"}), {"a": 1})
        self.assertEqual(self.models(), [LITE, BACKUP])


class AmountsTheModelReads(unittest.TestCase):
    def test_thousands_cannot_be_read_as_fils(self):
        from app.services.assistant import for_model
        given = {"rows": [{"revenue": 25568.0, "profit": -22596.75, "price": 743.5, "units": 22.0, "receipts": 7924, "product": "Dates"}]}
        self.assertEqual(json.dumps(for_model(given)), json.dumps({"rows": [{"revenue": 25568, "profit": -22597, "price": 743.5, "units": 22, "receipts": 7924, "product": "Dates"}]}))


if __name__ == "__main__":
    unittest.main()
