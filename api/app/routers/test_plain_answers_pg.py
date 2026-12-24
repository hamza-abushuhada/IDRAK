"""Answers a shop can act on, against a real PostgreSQL.

A catalogue imported before any sale was called dead stock; supplier terms and
delivery times nobody had given were shown as facts; a cut-off link read as a
busy server; and a branch a till was selling into could be deleted.
"""

import datetime as dt
import uuid
from unittest.mock import AsyncMock, patch

from asyncpg import DataError
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db
from app.auth import Ctx, User, org_ctx
from app.config import settings
from app.main import app
from app.routers import insights as R
from app.routers import me
from app.routers import workspace as W
from app.services.reports.builders import money_leaks
from app.services.reports.filters import resolve
from app.services.test_money_truth_pg import MoneyCase


class Shop(MoneyCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ctx = Ctx(User(str(uuid.uuid4()), "owner@example.org", None, False), str(self.org), "owner")

    async def stock(self, product, quantity, branch=None):
        await self.pool.execute("insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,$4)",
                                self.org, branch or self.branch, product, quantity)

    async def listed(self, **kw):
        db.cache_clear()
        return {r["name"]: r for r in (await W.products(ctx=self.ctx, **kw))["items"]}


class DeadStockNeedsAHistory(Shop):
    async def test_a_catalogue_with_no_sales_yet_is_not_dead(self):
        await self.stock(await self.product("Rice", cost="1"), 40)
        self.assertFalse((await self.listed())["Rice"]["dead"])
        self.assertEqual(await self.listed(filter="dead"), {})

    async def test_nor_in_a_shops_first_days(self):
        rice, tea = await self.product("Rice", cost="1"), await self.product("Tea", cost="1")
        await self.stock(rice, 40)
        await self.sale("1", [(tea, 1, "2", "1")], days_ago=10)
        self.assertFalse((await self.listed())["Rice"]["dead"])

    async def test_after_a_month_of_sales_what_did_not_sell_is_dead(self):
        rice, tea = await self.product("Rice", cost="1"), await self.product("Tea", cost="1")
        await self.stock(rice, 40)
        await self.stock(tea, 40)
        await self.sale("1", [(tea, 1, "2", "1")], days_ago=29)
        await self.sale("2", [(tea, 5, "2", "1")])
        rows = await self.listed()
        self.assertTrue(rows["Rice"]["dead"])
        self.assertFalse(rows["Tea"]["dead"])
        self.assertEqual(list(await self.listed(filter="dead")), ["Rice"])


class NothingFoundIsNotNothingChecked(Shop):
    async def test_a_shop_with_no_sales_has_not_been_checked(self):
        user = Ctx(self.ctx.user, self.ctx.org_id, "owner")
        self.assertFalse((await R.leaks(ctx=user))["checked"])
        await self.sale("1", [(await self.product("Tea", cost="1"), 1, "2", "1")])
        self.assertTrue((await R.leaks(ctx=user))["checked"])

    async def test_nor_does_its_report_say_nothing_is_leaking(self):
        said = lambda: " ".join(p["en"] for p in doc.summary)
        doc = await money_leaks(str(self.org), await resolve(str(self.org)))
        self.assertIn("nothing to check for leaks yet", said())
        self.assertNotIn("JD 0", said())
        await self.sale("1", [(await self.product("Tea", cost="1"), 1, "2", "1")])
        db.cache_clear()
        doc = await money_leaks(str(self.org), await resolve(str(self.org)))
        self.assertIn("a month is leaking", said())


class ActivityLog(Shop):
    async def test_checks_that_found_nothing_do_not_hide_what_people_did(self):
        quiet = {"job": str(uuid.uuid4()), "trigger": "scheduled", "initial": False, "imported": 0, "updated": 0, "skipped": 4, "failed": 0}
        add = "insert into audit_log(org_id,action,entity,details,created_at) values($1,$2,'x',$3,now()-make_interval(mins=>$4))"
        await self.pool.execute(add, self.org, "branch.merged", {"from": "A"}, 5000)
        for i in range(205):
            await self.pool.execute(add, self.org, "pos.sync", quiet, i)
        for i, loud in enumerate(({**quiet, "imported": 3}, {**quiet, "failed": 1}, {**quiet, "initial": True}, {**quiet, "trigger": "manual"})):
            await self.pool.execute(add, self.org, "pos.sync", loud, 1000 + i)
        rows = [r for r in await me.audit_log(ctx=self.ctx) if r["entity"] == "x"]
        self.assertEqual([r["action"] for r in rows], ["pos.sync"] * 4 + ["branch.merged"])
        self.assertEqual(await self.pool.fetchval("select count(*) from audit_log where org_id=$1 and entity='x'", self.org), 210)


class SupplierTerms(Shop):
    async def test_only_terms_somebody_gave_are_shown(self):
        add = "insert into suppliers(org_id,name) values($1,$2) returning id"
        silent = await self.pool.fetchval(add, self.org, "Silent")
        for name, days in (("Cash", 0), ("Two months", 60)):
            await self.pool.execute("insert into suppliers(org_id,name,payment_terms_days) values($1,$2,$3)", self.org, name, days)
        rows = {s["name"]: s["payment_terms_days"] for s in await W.suppliers(ctx=self.ctx)}
        self.assertEqual(rows, {"Silent": None, "Cash": 0, "Two months": 60})
        self.assertIsNone((await W.supplier(str(silent), ctx=self.ctx))["payment_terms_days"])


class DeletingABranch(Shop):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.spare = await self.pool.fetchval("insert into branches(org_id,name) values($1,'Spare') returning id", self.org)

    async def refused(self, says):
        with self.assertRaises(HTTPException) as e:
            await me.delete_branch(str(self.spare), self.ctx)
        self.assertEqual(e.exception.status_code, 409)
        self.assertIn(says, e.exception.detail["en"])
        self.assertTrue(e.exception.detail["ar"])
        self.assertTrue(await self.pool.fetchval("select exists(select 1 from branches where id=$1)", self.spare))

    async def test_a_branch_a_connected_store_writes_to_is_kept(self):
        await self.pool.execute("update pos_connections set config=$2 where id=$1", self.conn, {"branch_map": {"s1": str(self.spare)}})
        await self.refused("connected system")

    async def test_a_branch_with_purchases_is_kept(self):
        await self.pool.execute("insert into purchases(org_id,branch_id) values($1,$2)", self.org, self.spare)
        await self.refused("1 purchases")

    async def test_a_branch_with_dated_stock_is_kept(self):
        p = await self.product("Milk", cost="1")
        await self.pool.execute("insert into inventory_batches(org_id,branch_id,product_id,quantity,expiry_date) values($1,$2,$3,5,$4)",
                                self.org, self.spare, p, dt.date(2027, 1, 1))
        await self.refused("stock for 1 items")

    async def test_an_empty_branch_goes(self):
        await me.delete_branch(str(self.spare), self.ctx)
        self.assertFalse(await self.pool.fetchval("select exists(select 1 from branches where id=$1)", self.spare))


class RenamingABranch(Shop):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.b = str(await self.pool.fetchval("insert into branches(org_id,name) values($1,'Wst') returning id", self.org))
        await self.pool.execute("insert into auth.users(id) values($1) on conflict do nothing", self.ctx.user.id)

    async def rules(self):
        return {r["match_value"]: r["replace_value"] for r in await self.pool.fetch(
            "select match_value, replace_value from cleaning_rules where org_id=$1 and column_kind='branch'", self.org)}

    async def test_the_old_name_still_finds_it(self):
        await self.pool.execute("insert into cleaning_rules(org_id,column_kind,match_value,replace_value) values($1,'branch','W.','Wst'),($1,'branch','West','Wst')", self.org)
        await me.rename_branch(self.b, me.BranchIn(name=" West ", name_ar="الغربي"), self.ctx)
        row = await self.pool.fetchrow("select name, name_ar from branches where id=$1", uuid.UUID(self.b))
        self.assertEqual(tuple(row), ("West", "الغربي"))
        self.assertEqual(await self.rules(), {"W.": "West", "Wst": "West"})

    async def test_two_branches_cannot_end_up_with_one_name(self):
        await self.pool.execute("insert into branches(org_id,name,name_ar) values($1,'Khalda','خلدا')", self.org)
        for name in ("Khalda", "فرع خلدا"):
            with self.assertRaises(HTTPException) as e:
                await me.rename_branch(self.b, me.BranchIn(name=name), self.ctx)
            self.assertEqual(e.exception.status_code, 409)
        for name, status, bid in (("  ", 422, self.b), ("New", 404, str(uuid.uuid4()))):
            with self.assertRaises(HTTPException) as e:
                await me.rename_branch(bid, me.BranchIn(name=name), self.ctx)
            self.assertEqual(e.exception.status_code, status)

    async def test_another_shop_cannot_rename_it(self):
        other = await self.pool.fetchval("insert into organizations(name) values('Other') returning id")
        theirs = await self.pool.fetchval("insert into branches(org_id,name) values($1,'Theirs') returning id", other)
        with self.assertRaises(HTTPException) as e:
            await me.rename_branch(str(theirs), me.BranchIn(name="Mine"), self.ctx)
        self.assertEqual(e.exception.status_code, 404)


class ACutOffLink(Shop):
    async def test_the_database_error_is_the_one_we_answer(self):
        with self.assertRaises(DataError) as e:
            await db.fetchrow("select * from cleaning_runs where id=$1", "383c47ab-b44e")
        self.assertIn("invalid UUID", str(e.exception))

    def ask(self, error):
        app.dependency_overrides[org_ctx] = lambda: self.ctx
        app.middleware_stack = None
        try:
            with patch.object(db, "init_pool", AsyncMock()), patch.object(db, "fetchrow", AsyncMock(side_effect=error)):
                return TestClient(app, raise_server_exceptions=False).get(
                    "/data/runs/383c47ab-b44e", headers={"Origin": settings.cors_origins[0]})
        finally:
            app.dependency_overrides.clear()
            app.middleware_stack = None

    async def test_it_says_not_found_in_both_languages(self):
        r = self.ask(DataError("invalid input for query argument $1: 'x' (invalid UUID 'x': length must be between 32..36 characters, got 1)"))
        self.assertEqual(r.status_code, 404)
        self.assertIn("access-control-allow-origin", r.headers)      # or the browser reads it as no answer
        self.assertIn("Not found", r.json()["detail"]["en"])
        self.assertTrue(r.json()["detail"]["ar"])

    async def test_any_other_bad_value_is_still_a_fault(self):
        self.assertEqual(self.ask(DataError("invalid input for query argument $2: 'x' (expected str, got int)")).status_code, 500)
