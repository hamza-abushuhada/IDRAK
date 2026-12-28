import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from decimal import Decimal as D
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet

from app.routers.test_team_pg import Members
from app.services import alerts as A
from app.services import orders as O
from app.services import whatsapp as W

SECRET = "a" * 32


class Orders(Members):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        p = patch.dict(os.environ, {"IDRAK_CONNECT_ENCRYPTION_KEY": Fernet.generate_key().decode()})
        p.start()
        self.addCleanup(p.stop)
        self.tomato = await self.pool.fetchval("insert into products(org_id,name,name_ar,cost,price,tax_rate) values($1,'Tomatoes','بندورة',0.4,0.65,0) returning id", self.shop)
        self.soap = await self.pool.fetchval("insert into products(org_id,name,name_ar,cost,price,tax_rate) values($1,'Soap','صابون',0,1.16,16) returning id", self.shop)
        self.line = await self.pool.fetchval("""insert into whatsapp_connections(org_id,phone_number_id,display_phone,credentials_encrypted,verify_token)
                                                values($1,'11111','+962 6 000 0000',$2,'the-token') returning id""", self.shop, W.seal("t" * 50, SECRET))
        for p in (patch.object(O, "WAIT_FOR_MORE_S", 0), patch.object(O.ai, "available", lambda: True),
                  patch.object(O.ai, "budget_reserve", AsyncMock(return_value=True)), patch.object(O.ai, "budget_release", AsyncMock())):
            p.start()
            self.addCleanup(p.stop)

    def reads(self, *items, is_order=True, **more):
        listed = {str(self.tomato): "Tomatoes", str(self.soap): "Soap"}

        async def answer(prompt, *_a, **_k):
            rows = {line.split(" | ")[2]: int(line.split(" | ")[0]) for line in prompt.splitlines() if line.count(" | ") == 4 and line[0].isdigit()}
            return {"is_order": is_order, "items": [{"said": s, "product": rows.get(listed.get(str(p))) if p else None, "quantity": q, "sure": sure}
                                                    for s, p, q, sure in items], **more}
        return patch.object(O.ai, "generate_json", answer)

    async def meta(self, text, wamid=None, phone="962791234567", secret=SECRET, conn=None):
        raw = json.dumps({"entry": [{"changes": [{"field": "messages", "value": {
            "metadata": {"phone_number_id": "11111"}, "contacts": [{"wa_id": phone, "profile": {"name": "Sara"}}],
            "messages": [{"from": phone, "id": wamid or uuid.uuid4().hex, "timestamp": str(int(time.time())), "type": "text", "text": {"body": text}}]}}]}]}).encode()
        return await self.http.post(f"/whatsapp/webhook/{conn or self.line}", content=raw,
                                    headers={"x-hub-signature-256": "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()})

    async def news(self, wamid, status, *errors):
        raw = json.dumps({"entry": [{"changes": [{"field": "messages", "value": {"metadata": {"phone_number_id": "11111"}, "statuses": [
            {"id": wamid, "status": status, "recipient_id": "962791234567", **({"errors": list(errors)} if errors else {})}]}}]}]}).encode()
        r = await self.http.post(f"/whatsapp/webhook/{self.line}", content=raw,
                                 headers={"x-hub-signature-256": "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()})
        self.assertEqual(r.status_code, 200, r.text)

    async def call(self, method, path, **kw):
        return await self.http.request(method, path, headers={"X-Org-Id": self.shop}, **kw)

    async def only(self):
        r = await self.call("GET", "/whatsapp/orders")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["total"], 1)
        return (await self.call("GET", f"/whatsapp/orders/{r.json()['items'][0]['id']}")).json()


class FromMessageToInvoice(Orders):
    async def test_a_message_becomes_an_order_an_invoice_and_a_customer(self):
        await self.pool.execute("insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,10)", self.shop, self.branch, self.tomato)
        with self.reads(("كيلوين بندورة", self.tomato, 2, True), ("صابونة", self.soap, 1, False), address="خلدا"):
            self.assertEqual((await self.meta("بدي كيلوين بندورة وصابونة على خلدا")).status_code, 200)
        o = await self.only()
        self.assertEqual((o["status"], o["read_state"], o["sender_name"], o["address"], o["unsure"]), ("new", "done", "Sara", "خلدا", 1))
        self.assertEqual([(x["name"], x["quantity"], x["unit_price"]) for x in o["lines"]], [("Tomatoes", 2, 0.65), ("Soap", 1, 1.16)])
        self.assertTrue(o["can_answer"])
        self.assertEqual(await self.pool.fetchval("select link from notifications where org_id=$1 and kind='order'", self.shop), f"/app/sales?tab=whatsapp&order={o['id']}")

        sale = {"branch_id": str(self.branch), "payment_method": "cash"}
        self.assertEqual((await self.call("POST", f"/whatsapp/orders/{o['id']}/sale", json=sale)).status_code, 422)
        r = await self.call("POST", f"/whatsapp/orders/{o['id']}/status", json={"status": "accepted"})
        self.assertEqual(r.json()["customer"], "Sara", r.text)
        first = (await self.call("POST", f"/whatsapp/orders/{o['id']}/sale", json=sale)).json()
        again = (await self.call("POST", f"/whatsapp/orders/{o['id']}/sale", json=sale)).json()
        self.assertEqual(first["sale_id"], again["sale_id"])
        s = await self.pool.fetchrow("select * from sales where id=$1", uuid.UUID(first["sale_id"]))
        self.assertEqual((s["subtotal"], s["tax"], s["total"], s["channel"], s["customer_id"]), (D("2.460"), D("0.160"), D("2.460"), "whatsapp", uuid.UUID(first["customer_id"])))
        self.assertEqual({r["cost_known"] for r in await self.pool.fetch("select cost_known from sale_items where sale_id=$1", s["id"])}, {True, False})
        self.assertEqual(await self.pool.fetchval("select quantity from inventory_levels where product_id=$1", self.tomato), 8)
        self.assertEqual((await self.call("POST", f"/whatsapp/orders/{o['id']}/status", json={"status": "cancelled"})).status_code, 422)

    async def test_several_messages_are_one_order_and_a_repeat_changes_nothing(self):
        with self.reads(("x", self.tomato, 1, True)):
            await self.meta("مرحبا", "m1")
            await self.meta("بدي بندورة", "m2")
            await self.meta("بدي بندورة", "m2")
            o = await self.only()
            self.assertEqual([m["body"] for m in o["messages"]], ["مرحبا", "بدي بندورة"])
            self.assertEqual(await self.pool.fetchval("select count(*) from notifications where org_id=$1 and kind='order'", self.shop), 1)
            await self.call("POST", f"/whatsapp/orders/{o['id']}/status", json={"status": "accepted"})
            await self.meta("وكمان خبز", "m3")
        self.assertEqual((await self.call("GET", "/whatsapp/orders")).json()["counts"], {"new": 1, "accepted": 1})

    async def test_a_greeting_shows_for_a_day_marked_not_an_order_and_can_be_brought_back(self):
        with self.reads(is_order=False):
            await self.meta("شكرا")
        r = (await self.call("GET", "/whatsapp/orders")).json()
        self.assertEqual((r["total"], r["all"], [o["status"] for o in r["items"]]), (1, 1, ["ignored"]))
        await self.pool.execute("update whatsapp_orders set last_message_at=now()-interval '25 hours' where org_id=$1", self.shop)
        r = (await self.call("GET", "/whatsapp/orders")).json()
        self.assertEqual((r["total"], r["all"], r["counts"]), (0, 0, {"ignored": 1}))
        aside = (await self.call("GET", "/whatsapp/orders?status=ignored")).json()["items"]
        self.assertEqual(len(aside), 1)
        self.assertEqual((await self.call("POST", f"/whatsapp/orders/{aside[0]['id']}/status", json={"status": "new"})).json()["status"], "new")

    async def test_a_persons_changes_are_never_read_over(self):
        with self.reads(("x", self.tomato, 1, False), ("y", self.soap, 1, False)):
            await self.meta("بندورة")
            o = await self.only()
            r = await self.call("PATCH", f"/whatsapp/orders/{o['id']}", json={"sender_name": "Rana", "phone": "0791234567", "lines": [
                {"said": "x", "product_id": str(self.tomato), "quantity": 5, "unit_price": 0.5, "sure": True},
                {"said": "y", "product_id": str(self.soap), "quantity": 1, "unit_price": 1, "sure": False}]})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((r.json()["total"], r.json()["unsure"]), (3.5, 1))
            await self.pool.execute("update whatsapp_orders set updated_at=now()-interval '1 hour'")
            await O.read_waiting()
        self.assertEqual((await self.only())["lines"][0]["quantity"], 5)

    async def test_a_message_the_ai_cannot_read_is_kept_for_a_person(self):
        with patch.object(O.ai, "generate_json", AsyncMock(side_effect=RuntimeError("down"))):
            r = await self.call("POST", "/whatsapp/orders/paste", json={"text": "بدي بندورة", "phone": "0791234567"})
            self.assertEqual((r.status_code, r.json()["read_state"], r.json()["phone"]), (200, "failed", "+962791234567"), r.text)
            self.assertEqual((await self.call("POST", f"/whatsapp/orders/{r.json()['id']}/read")).status_code, 503)
        with self.reads(("بندورة", self.tomato, 1, True)):
            again = await self.call("POST", f"/whatsapp/orders/{r.json()['id']}/read")
        self.assertEqual((again.json()["read_state"], again.json()["items"]), ("done", 1), again.text)

    async def test_a_known_customer_is_recognised_however_the_number_was_written(self):
        known = await self.pool.fetchval("insert into customers(org_id,full_name,phone) values($1,'Sara K','079 123 4567') returning id", self.shop)
        await self.pool.execute("insert into customers(org_id,full_name,phone) values($1,'Elsewhere','0791234567')", self.other)
        with self.reads(("x", self.tomato, 1, True)):
            await self.meta("بندورة")
        self.assertEqual((await self.only())["customer_id"], str(known))


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


class WithFiles(Orders):
    async def paste(self, **body):
        with self.reads(("x", self.tomato, 1, True)):
            return await self.call("POST", "/whatsapp/orders/paste", json=body)

    def photo(self, name="list.png"):
        return {"name": name, "data": base64.b64encode(PNG).decode()}

    async def test_a_photo_is_an_order_and_can_be_opened_again(self):
        r = await self.paste(files=[self.photo()])
        self.assertEqual((r.status_code, r.json()["items"]), (200, 1), r.text)
        o = await self.only()
        m = next(m for m in o["messages"] if m["has_file"])
        self.assertEqual((m["file_name"], m["file_kind"]), ("list.png", "image"))
        path = f"/whatsapp/orders/{o['id']}/files/{m['id']}"
        f = await self.call("GET", path)
        self.assertEqual((f.content, f.headers["content-type"], f.headers["x-content-type-options"]), (PNG, "image/png", "nosniff"))
        await self.pool.execute("update whatsapp_files set created_at=now()-interval '31 days'")
        await O.read_waiting()
        self.assertEqual((await self.call("GET", path)).status_code, 404)
        self.who = await self.person("boss@example.org", self.other, "owner")
        self.assertEqual((await self.http.get(path, headers={"X-Org-Id": self.other})).status_code, 404)

    async def test_nothing_at_all_and_what_is_not_a_file_are_refused(self):
        self.assertEqual((await self.paste()).status_code, 422)
        bad = {"name": "run.exe", "data": base64.b64encode(b"MZ\x90\x00\x03" + b"\x00\xff" * 64).decode()}
        self.assertEqual((await self.paste(files=[bad])).status_code, 422)
        self.assertEqual(await self.pool.fetchval("select count(*) from whatsapp_orders"), 0)

    async def test_the_chosen_customer_is_kept_and_nobody_elses_can_be_chosen(self):
        sara = await self.pool.fetchval("insert into customers(org_id,full_name,phone) values($1,'Sara K','+962791112222') returning id", self.shop)
        rana = await self.pool.fetchval("insert into customers(org_id,full_name) values($1,'Rana') returning id", self.shop)
        away = await self.pool.fetchval("insert into customers(org_id,full_name) values($1,'Elsewhere') returning id", self.other)
        self.assertEqual((await self.paste(text="بندورة", customer_id=str(away))).status_code, 422)
        r = await self.paste(text="بندورة", customer_id=str(sara))
        o = await self.only()
        self.assertEqual((o["customer_id"], o["sender_name"], o["phone"]), (str(sara), "Sara K", "+962791112222"), r.text)
        lines = [{"said": "x", "product_id": str(self.tomato), "quantity": 1, "unit_price": 1, "sure": True}]
        self.assertEqual((await self.call("PATCH", f"/whatsapp/orders/{o['id']}", json={"customer_id": str(away), "lines": lines})).status_code, 422)
        changed = await self.call("PATCH", f"/whatsapp/orders/{o['id']}", json={"customer_id": str(rana), "sender_name": "Rana", "lines": lines})
        self.assertEqual(changed.json()["customer_id"], str(rana), changed.text)


class Answers(Orders):
    async def answer(self, order, wamid, before=None):
        async def send(*_a):
            if before:
                await self.news(wamid, *before)
            return wamid
        with patch.object(W, "send_text", send):
            r = await self.call("POST", f"/whatsapp/orders/{order}/reply", json={"text": f"answer {wamid}"})
        self.assertEqual((r.status_code, r.json()), (200, {"sent": True}), r.text)

    async def shown(self, order):
        messages = (await self.call("GET", f"/whatsapp/orders/{order}")).json()["messages"]
        return {m["body"].split()[-1]: (m["delivery"], (m["problem"] or {}).get("en")) for m in messages if m["direction"] == "out"}

    async def test_an_answer_says_what_became_of_it(self):
        with self.reads(("x", self.tomato, 1, True)):
            await self.meta("بندورة", "in1")
        o = (await self.only())["id"]
        await self.answer(o, "a")
        self.assertEqual(await self.shown(o), {"a": ("accepted", None)})
        for told, shown in (("sent", "sent"), ("read", "read"), ("delivered", "read"), ("failed", "read")):
            await self.news("a", told)
            self.assertEqual((await self.shown(o))["a"], (shown, None), told)
        await self.answer(o, "b")
        await self.news("b", "failed", {"code": 131030, "title": "x", "error_data": {"details": "Not in allowed list"}})
        await self.news("b", "sent")
        state, why = (await self.shown(o))["b"]
        self.assertEqual(state, "failed")
        self.assertIn("test number", why)

    async def test_news_that_comes_before_the_answer_is_saved_is_not_lost(self):
        with self.reads(("x", self.tomato, 1, True)):
            await self.meta("بندورة", "in1")
        o = (await self.only())["id"]
        await self.answer(o, "c", before=("failed", {"code": 131026}))
        self.assertEqual((await self.shown(o))["c"][0], "failed")
        self.assertEqual(await self.pool.fetchval("select count(*) from whatsapp_messages where wa_id='c'"), 1)

    async def test_news_never_touches_what_a_customer_wrote(self):
        with self.reads(("x", self.tomato, 1, True)):
            await self.meta("بندورة", "in1")
        await self.news("in1", "failed", {"code": 1})
        [m] = (await self.only())["messages"]
        self.assertEqual((m["direction"], m["body"], m["delivery"]), ("in", "بندورة", None))


class WritingFirst(Orders):
    async def pasted(self, phone="0791234567"):
        with self.reads(("x", self.tomato, 1, True)):
            r = await self.call("POST", "/whatsapp/orders/paste", json={"text": "بندورة", "phone": phone})
        self.assertEqual(r.status_code, 200, r.text)
        return (await self.only())

    async def first(self, order, **more):
        async def send(conn, phone, shop, text):
            return "first1", f"[{text}]"
        with patch.object(W, "send_first", send):
            return await self.call("POST", f"/whatsapp/orders/{order}/reply", json={"text": "جاهز", **more})

    async def test_a_customer_who_never_wrote_gets_the_approved_wording_only_when_asked(self):
        o = await self.pasted()
        self.assertFalse(o["can_answer"])
        self.assertIn("{{2}}", o["first"]["ar"])
        self.assertFalse((await self.first(o["id"])).json()["sent"])
        r = await self.first(o["id"], first=True)
        self.assertEqual(r.json(), {"sent": True}, r.text)
        out = [m for m in (await self.only())["messages"] if m["direction"] == "out"]
        self.assertEqual([(m["body"], m["delivery"]) for m in out], [("[جاهز]", "accepted")])

    async def test_their_reply_joins_that_order_and_opens_free_writing(self):
        o = await self.pasted()
        await self.first(o["id"], first=True)
        # Meta gives times in whole seconds, so a reply in the same second would look older than what it answers.
        await self.pool.execute("update whatsapp_messages set sent_at=sent_at - interval '1 minute'")
        with self.reads(is_order=False):
            await self.meta("تمام")
        after = await self.only()
        self.assertEqual((after["id"], after["messages"][-1]["body"], len(after["lines"])), (o["id"], "تمام", 1))
        self.assertTrue(after["can_answer"])
        self.assertIsNone(after["first"])
        self.assertEqual(await self.pool.fetchval("select count(*) from notifications where link like $1", f"%{o['id']}"), 1)

    async def test_an_order_added_by_hand_for_someone_who_wrote_today_is_answered_freely(self):
        with self.reads(is_order=False):
            await self.meta("مرحبا")
        with self.reads(("x", self.tomato, 1, True)):
            r = await self.call("POST", "/whatsapp/orders/paste", json={"text": "بندورة", "phone": "0791234567"})
        self.assertTrue(r.json()["can_answer"], r.text)
        with self.reads(("x", self.tomato, 1, True)):
            r = await self.call("POST", "/whatsapp/orders/paste", json={"text": "بندورة", "phone": "0791234568"})
        self.assertFalse(r.json()["can_answer"], r.text)


class Waiting(Orders):
    async def wrote(self, text, hours, phone="962791234567", order=True):
        """The customer writes, `hours` ago. Returns nothing: orders are looked up by what they say."""
        wamid = uuid.uuid4().hex
        with self.reads(*([("x", self.tomato, 1, True)] if order else []), is_order=order):
            await self.meta(text, wamid, phone)
        await self.pool.execute("""update whatsapp_orders set last_message_at=now()-$2*interval '1 hour', created_at=now()-$2*interval '1 hour'
                                   where id=(select order_id from whatsapp_messages where wa_id=$1)""", wamid, hours)
        await self.pool.execute("update whatsapp_messages set sent_at=now()-$2*interval '1 hour' where wa_id=$1", wamid, hours)

    async def listed(self, status=""):
        r = await self.call("GET", f"/whatsapp/orders?status={status}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    async def answer(self, order, wamid):
        with patch.object(W, "send_text", AsyncMock(return_value=wamid)):
            r = await self.call("POST", f"/whatsapp/orders/{order}/reply", json={"text": "تمام"})
        self.assertEqual(r.json(), {"sent": True}, r.text)

    async def test_who_waits_is_first_and_the_nearest_to_closing_before_the_rest(self):
        await self.wrote("late", 25, "962790000001")
        await self.wrote("early", 2, "962790000002")
        await self.wrote("soon", 23, "962790000003")
        r = await self.listed()
        self.assertEqual([(o["last_text"], o["waiting"], bool(o["answer_until"])) for o in r["items"]],
                         [("soon", True, True), ("early", True, True), ("late", False, False)])
        self.assertEqual((r["waiting"], [o["last_text"] for o in (await self.listed("waiting"))["items"]]), (2, ["soon", "early"]))

    async def test_an_answer_ends_the_wait_and_a_failed_one_does_not(self):
        await self.wrote("بندورة", 3)
        [o] = (await self.listed())["items"]
        await self.answer(o["id"], "a1")
        [o] = (await self.listed())["items"]
        self.assertEqual((o["waiting"], bool(o["answer_until"])), (False, True))
        await self.news("a1", "failed", {"code": 131026})
        self.assertTrue((await self.listed())["items"][0]["waiting"])

    async def test_a_question_after_the_order_is_waiting_on_the_order(self):
        await self.wrote("بندورة", 30)
        [o] = (await self.listed())["items"]
        self.assertFalse(o["waiting"])
        await self.wrote("وين طلبي؟", 1, order=False)
        [o] = (await self.listed())["items"]
        self.assertTrue(o["waiting"])
        full = (await self.call("GET", f"/whatsapp/orders/{o['id']}")).json()
        self.assertTrue(full["can_answer"])
        self.assertEqual((await self.call("GET", f"/whatsapp/orders/{full['wrote_in']}")).json()["last_text"], "وين طلبي؟")

    async def test_a_question_with_no_order_stays_listed_until_a_person_puts_it_aside(self):
        await self.wrote("بكم البندورة؟", 1, order=False)
        for status in ("", "waiting"):
            [o] = (await self.listed(status))["items"]
            self.assertEqual((o["last_text"], o["waiting"]), ("بكم البندورة؟", True))
        await self.answer(o["id"], "a1")
        self.assertEqual([o["waiting"] for o in (await self.listed())["items"]], [False])
        for status in ("new", "ignored"):
            await self.call("POST", f"/whatsapp/orders/{o['id']}/status", json={"status": status})
        r = await self.listed()
        self.assertEqual((r["items"], r["all"]), ([], 0))

    async def test_the_reminder_comes_once_near_the_end_and_only_for_who_waits(self):
        async def told():
            return [n["title"] for n in await self.pool.fetch("select title from notifications where title like 'Answer %' order by title")]
        await self.wrote("early", 5, "962790000001")
        await self.wrote("over", 25, "962790000002")
        await self.wrote("question", 23, "962790000003", order=False)
        await self.wrote("answered", 23, "962790000004")
        await self.answer(next(o["id"] for o in (await self.listed())["items"] if o["last_text"] == "answered"), "a1")
        self.assertEqual((await O.remind(), await told()), (0, []))
        await self.wrote("soon", 23, "962790000005")
        self.assertEqual((await O.remind(), await O.remind()), (1, 0))
        self.assertEqual(await told(), ["Answer Sara on WhatsApp before the 24 hours end"])


class Deleting(Orders):
    async def count(self, table, where="true"):
        return await self.pool.fetchval(f"select count(*) from {table} where {where}")

    async def test_everything_in_it_goes_and_nothing_else_does(self):
        with self.reads(("x", self.tomato, 1, True)):
            await self.meta("بندورة", phone="962790000001")
            await self.meta("بندورة كمان", phone="962790000002")
        gone, kept = [o["id"] for o in (await self.call("GET", "/whatsapp/orders")).json()["items"]]
        message = await self.pool.fetchval("select id from whatsapp_messages where order_id=$1", uuid.UUID(gone))
        await self.pool.execute("insert into whatsapp_files(org_id,order_id,message_id,name,kind,mime,data) values($1,$2,$3,'a.png','image','image/png','x')",
                                uuid.UUID(str(self.shop)), uuid.UUID(gone), message)
        r = await self.call("DELETE", f"/whatsapp/orders/{gone}")
        self.assertEqual(r.json(), {"ok": True}, r.text)
        for table in ("whatsapp_orders", "whatsapp_messages", "whatsapp_order_items", "notifications"):
            self.assertEqual(await self.count(table), 1, table)
        self.assertEqual(await self.count("whatsapp_files"), 0)
        self.assertEqual((await self.only())["id"], kept)
        for method in ("GET", "DELETE"):
            self.assertEqual((await self.call(method, f"/whatsapp/orders/{gone}")).status_code, 404)
        self.assertEqual(await self.count("audit_log", "action='order.deleted'"), 1)

    async def test_the_sale_and_the_customer_stay(self):
        with self.reads(("x", self.tomato, 1, True)):
            await self.meta("بندورة")
        o = await self.only()
        await self.call("POST", f"/whatsapp/orders/{o['id']}/status", json={"status": "accepted"})
        r = await self.call("POST", f"/whatsapp/orders/{o['id']}/sale", json={"branch_id": str(self.branch)})
        self.assertEqual(r.status_code, 200, r.text)
        before = [await self.count(t) for t in ("sales", "sale_items", "customers")]
        self.assertEqual((await self.call("DELETE", f"/whatsapp/orders/{o['id']}")).status_code, 200)
        self.assertEqual([await self.count(t) for t in ("sales", "sale_items", "customers")], before)
        self.assertEqual(before[0], 1)

    async def test_the_customer_can_write_again_after_it(self):
        with self.reads(("x", self.tomato, 1, True)):
            await self.meta("بندورة")
            await self.call("DELETE", f"/whatsapp/orders/{(await self.only())['id']}")
            await self.meta("بندورة كمان مرة")
        self.assertEqual([m["body"] for m in (await self.only())["messages"]], ["بندورة كمان مرة"])

    async def test_only_a_manager_of_this_business_deletes(self):
        with self.reads(("x", self.tomato, 1, True)):
            await self.meta("بندورة")
        path = f"/whatsapp/orders/{(await self.only())['id']}"
        for role in ("cashier", "accountant"):
            self.who = await self.person(f"{role}@example.org", self.shop, role)
            self.assertEqual((await self.call("DELETE", path)).status_code, 403, role)
        self.who = await self.person("boss@example.org", self.other, "owner")
        self.assertEqual((await self.http.delete(path, headers={"X-Org-Id": str(self.other)})).status_code, 404)
        self.assertEqual(await self.count("whatsapp_orders"), 1)


class WhoMay(Orders):
    async def test_only_meta_can_write_here(self):
        with self.reads(("x", self.tomato, 1, True)):
            self.assertEqual((await self.meta("x", secret="b" * 32)).status_code, 401)
            self.assertEqual((await self.meta("x", conn=uuid.uuid4())).status_code, 401)
        self.assertEqual(await self.pool.fetchval("select count(*) from whatsapp_messages"), 0)
        ask = "/whatsapp/webhook/%s?hub.mode=subscribe&hub.challenge=42&hub.verify_token=%s"
        self.assertEqual((await self.http.get(ask % (self.line, "wrong"))).status_code, 403)
        ok = await self.http.get(ask % (self.line, "the-token"))
        self.assertEqual((ok.status_code, ok.text), (200, "42"))

    async def test_another_business_and_a_cashier_see_no_order(self):
        with self.reads(("x", self.tomato, 1, True)):
            await self.meta("بندورة")
        o = await self.only()
        self.who = await self.person("cashier@example.org", self.shop, "cashier")
        self.assertEqual((await self.call("GET", "/whatsapp/orders")).status_code, 403)
        self.who = await self.person("boss@example.org", self.other, "owner")
        for method, path, body in (("GET", "", None), ("PATCH", "", {"lines": []}), ("POST", "/status", {"status": "accepted"}), ("POST", "/read", None),
                                   ("POST", "/reply", {"text": "x"}), ("POST", "/sale", {"branch_id": str(self.branch)})):
            r = await self.http.request(method, f"/whatsapp/orders/{o['id']}{path}", json=body, headers={"X-Org-Id": self.other})
            self.assertEqual(r.status_code, 404, (method, path, r.text))

    async def test_the_keys_are_never_shown_and_an_accountant_sees_no_token(self):
        r = await self.call("GET", "/whatsapp/connection")
        self.assertEqual(r.json()["connection"]["verify_token"], "the-token")
        self.assertNotIn("credentials", r.text)
        self.who = await self.person("books@example.org", self.shop, "accountant")
        r = await self.call("GET", "/whatsapp/connection")
        self.assertNotIn("the-token", r.text)
        self.assertEqual((await self.call("DELETE", "/whatsapp/connection")).status_code, 403)
        self.assertEqual((await self.call("GET", "/whatsapp/connection/name")).status_code, 403)
        self.assertEqual((await self.call("POST", "/whatsapp/connection/name", json={"pin": "123456"})).status_code, 403)


class SentOutside(Orders):
    async def test_an_alert_speaks_once_until_it_settles(self):
        rule = await self.pool.fetchval("""insert into alert_rules(org_id,name,metric,operator,threshold,channel,phone,created_by)
            values($1,'Slow day','revenue_below','<',100,'email,whatsapp','+962791234567',$2) returning id""", self.shop, uuid.UUID(self.owner.id))
        due = "update alert_rules set checked_at=now()-interval '2 hours' where id=$1"
        with patch.object(A.email, "send", AsyncMock(return_value={"ok": True})) as mail, patch.object(A.whatsapp, "send_notice", AsyncMock()) as chat:
            self.assertEqual(await A.run_due(), 1)
            self.assertEqual(mail.await_args.args[0], "owner@example.org")
            await self.pool.execute(due, rule)
            self.assertEqual(await A.run_due(), 0)
            await self.pool.execute("update alert_rules set threshold=-1, checked_at=null where id=$1", rule)
            await A.run_due()
            await self.pool.execute("update alert_rules set threshold=100, checked_at=null where id=$1", rule)
            self.assertEqual(await A.run_due(), 1)
        self.assertEqual((mail.await_count, chat.await_count), (2, 2))

    async def test_an_alert_never_emails_a_made_up_demo_address(self):
        await self.pool.execute("update auth.users set email='owner@shop.example.com' where id=$1", uuid.UUID(self.owner.id))
        await self.pool.execute("""insert into alert_rules(org_id,name,metric,operator,threshold,channel,created_by)
            values($1,'Slow day','revenue_below','<',100,'email',$2)""", self.shop, uuid.UUID(self.owner.id))
        with patch.object(A.email, "send", AsyncMock(return_value={"ok": True})) as mail:
            self.assertEqual(await A.run_due(), 1)
        mail.assert_not_awaited()
        self.assertEqual(await self.pool.fetchval("select count(*) from notifications where org_id=$1 and kind='alert'", self.shop), 1)

    async def test_a_report_link_opens_that_report_and_nothing_else(self):
        r = await self.call("POST", "/reports/share/sales_performance", json={"channel": "whatsapp", "locale": "en"})
        self.assertEqual(r.status_code, 200, r.text)
        link = next(w for w in r.json()["text"].split() if w.startswith("http"))
        path = link[link.index("/public/report/"):]
        opened = await self.http.get(path)
        self.assertEqual((opened.status_code, opened.headers["content-type"]), (200, "application/pdf"), opened.text[:300])
        self.assertEqual((await self.http.get(path[:-3] + "xyz")).status_code, 404)
        await self.pool.execute("update report_shares set expires_at=now()-interval '1 minute'")
        self.assertEqual((await self.http.get(path)).status_code, 404)
