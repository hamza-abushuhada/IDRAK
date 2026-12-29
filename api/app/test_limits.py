"""What anybody can send without signing in: how often, and how much."""
import asyncio
import json
import unittest
from unittest import mock

from asyncpg import UndefinedTableError
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app import limits
from app.body import read_body


def asked(headers=(), peer="10.0.0.1", path="/public/contact"):
    return Request({"type": "http", "method": "POST", "path": path, "query_string": b"", "client": (peer, 1),
                    "headers": [(k.encode(), v.encode()) for k, v in headers]})


class Visitor(unittest.TestCase):
    def test_on_vercel_the_address_is_the_one_vercel_writes(self):
        with mock.patch.object(limits.db, "SERVERLESS", True):
            self.assertEqual(limits.visitor(asked([("x-real-ip", "1.2.3.4")])), "1.2.3.4")
            self.assertEqual(limits.visitor(asked([("x-forwarded-for", "1.2.3.4")])), "1.2.3.4")
            self.assertEqual(limits.visitor(asked()), "10.0.0.1")

    def test_elsewhere_a_header_is_believed_only_from_a_known_proxy(self):
        sent = asked([("x-forwarded-for", "9.9.9.9, 1.2.3.4"), ("x-real-ip", "9.9.9.9")])
        with mock.patch.object(limits.db, "SERVERLESS", False):
            self.assertEqual(limits.visitor(sent), "10.0.0.1")
            with mock.patch.object(limits, "_TRUSTED_PROXIES", {"10.0.0.1"}):
                self.assertEqual(limits.visitor(sent), "1.2.3.4")

    def test_changing_the_end_of_an_ipv6_address_is_the_same_visitor(self):
        a, b, c = (limits.visitor(asked(peer=p)) for p in ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9", "2001:db8:1:3::1"))
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)


class Limit(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.middleware("http")(limits.limit_public_forms)

        @app.post("/public/waitlist")
        async def form():
            return {"ok": True}
        self.web = TestClient(app)
        self.row = mock.AsyncMock(return_value={"hits": 2, "left_s": 40})
        for p in (mock.patch.object(limits.db, "fetchrow", self.row), mock.patch.object(limits.db, "execute", mock.AsyncMock()),
                  mock.patch.object(limits, "_no_table_since", None), mock.patch.dict(limits._seen, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def codes(self, n, **kw):
        return [self.web.post("/public/waitlist", **kw).status_code for _ in range(n)]

    def test_the_sixth_in_five_minutes_waits(self):
        self.assertEqual(self.codes(6), [200] * 5 + [429])

    def test_another_host_name_does_not_get_around_it(self):
        self.assertEqual(self.codes(6, headers={"host": "x/public/other?"}), [200] * 5 + [429])

    def test_what_the_other_servers_counted_is_enough_to_refuse(self):
        self.row.return_value = {"hits": 6, "left_s": 40}
        r = self.web.post("/public/waitlist")
        self.assertEqual((r.status_code, r.headers["retry-after"]), (429, "40"))

    def test_before_the_table_exists_and_when_the_database_fails_forms_still_work(self):
        self.row.side_effect = UndefinedTableError("no table")
        self.assertEqual(self.codes(2), [200, 200])
        self.assertEqual(self.row.await_count, 1)
        with mock.patch.object(limits, "_no_table_since", None):
            self.row.side_effect = OSError("down")
            with self.assertLogs(limits.log, "ERROR"):
                self.assertEqual(self.codes(1), [200])


class Body(unittest.TestCase):
    def read(self, chunks, most, headers=()):
        left = list(chunks)
        self.taken = 0

        async def receive():
            self.taken += 1
            return {"type": "http.request", "body": left.pop(0), "more_body": bool(left)}
        scope = asked(headers).scope
        return asyncio.run(read_body(Request(scope, receive), most))

    def test_it_stops_at_the_limit_without_waiting_for_the_rest(self):
        self.assertEqual(self.read([b"ab", b"cd"], 4), b"abcd")
        with self.assertRaises(HTTPException) as e:
            self.read([b"abc"] * 100, 4)
        self.assertEqual((e.exception.status_code, self.taken), (413, 2))
        with self.assertRaises(HTTPException):
            self.read([b"a"], 4, [("content-length", "5")])
        self.assertEqual(self.taken, 0)

    def test_a_shop_notification_that_is_too_big_is_refused(self):
        from app.routers import integrations as R
        app = FastAPI()
        app.include_router(R.router)
        conn = {"id": "c", "org_id": "o", "provider_code": "x", "account_ref": None, "config": {}, "status": "connected"}
        read = mock.AsyncMock(side_effect=ValueError("inside detail"))
        with mock.patch.object(R.db, "fetchrow", mock.AsyncMock(return_value=conn)), \
                mock.patch.object(R.pipeline, "run_webhook", read), mock.patch.object(R, "WEBHOOK_BYTES", 10):
            web = TestClient(app)
            self.assertEqual(web.post("/integrations/webhooks/x/c", content=b"x" * 11).status_code, 413)
            read.assert_not_awaited()
            with self.assertLogs(R.log, "WARNING"):
                r = web.post("/integrations/webhooks/x/c", content=b"x")
            self.assertEqual(r.status_code, 400)
            self.assertNotIn("inside detail", r.text)


class WhatErrorsSay(unittest.TestCase):
    def test_the_assistant_never_repeats_an_internal_error(self):
        from app.auth import Ctx, User, org_ctx
        from app.routers import assistant as R
        app = FastAPI()
        app.include_router(R.router)
        app.dependency_overrides[org_ctx] = lambda: Ctx(User("u", "a@example.org", None, False), "o", "owner")
        with mock.patch.object(R._ai, "budget_reserve", mock.AsyncMock(return_value=True)), \
                mock.patch.object(R._ai, "budget_release", mock.AsyncMock()), \
                mock.patch.object(R.A, "chat", mock.AsyncMock(side_effect=RuntimeError("secret table"))), \
                self.assertLogs(R.log, "ERROR"):
            text = TestClient(app).post("/assistant/chat", json={"message": "hi", "locale": "en"}).text
        self.assertNotIn("secret table", text)
        self.assertIn("Something went wrong", text)
        self.assertEqual(json.loads(text.strip().split("\n\n")[-1].removeprefix("data: "))["type"], "done")

    def test_the_list_of_addresses_is_closed_on_the_real_server(self):
        from app.main import docs_pages
        self.assertEqual(TestClient(FastAPI(**docs_pages(False))).get("/openapi.json").status_code, 200)
        for page in ("/openapi.json", "/docs", "/redoc"):
            self.assertEqual(TestClient(FastAPI(**docs_pages(True))).get(page).status_code, 404, page)


if __name__ == "__main__":
    unittest.main()
