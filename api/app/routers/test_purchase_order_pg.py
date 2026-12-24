"""Sending an order to a supplier, against a real PostgreSQL.

The product's cost comes back from the database as a Decimal and the quantity
arrives as a float. Multiplying the two raised, so no order could be sent by
any shop: the reorder planner answered every one with an error.
"""

from decimal import Decimal as D
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app.auth import Ctx, User
from app.routers import insights as R
from app.services.test_money_truth_pg import MoneyCase


class SendingAnOrder(MoneyCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.supplier = await self.pool.fetchval(
            "insert into suppliers(org_id,name,email) values($1,'Mills','orders@example.org') returning id", self.org)
        self.user = await self.pool.fetchval("select user_id from memberships where org_id=$1 limit 1", self.org)
        self.ctx = Ctx(User(str(self.user) if self.user else None, "owner@example.org", None, False), str(self.org), "owner")

    async def send(self, lines, **kw):
        body = R.POIn(supplier_id=str(self.supplier), locale="en",
                      lines=[R.POLine(product_id=str(p), branch_id=str(self.branch), quantity=q) for p, q in lines], **kw)
        with patch.object(R.email, "send", AsyncMock(return_value={"ok": True})) as out:
            return await R.send_po(body, self.ctx), out

    async def test_the_order_is_saved_with_its_costs_and_total(self):
        flour = await self.product("Flour", cost="1.255")
        dates = await self.product("Dates per kg", cost="3.100")
        res, out = await self.send([(flour, 12), (dates, 2.5)])
        po = res["purchase_orders"][0]
        self.money(po["total"], "22.810")                      # 15.060 + 7.750
        self.money(await self.pool.fetchval("select total from purchases where id=$1::uuid", po["id"]), "22.810")
        rows = await self.pool.fetch(
            "select unit_cost, line_total from purchase_items where purchase_id=$1::uuid order by line_total desc", po["id"])
        self.assertEqual([(r["unit_cost"], r["line_total"]) for r in rows],
                         [(D("1.255"), D("15.060")), (D("3.100"), D("7.750"))])
        out.assert_awaited_once()

    async def test_a_product_with_no_cost_can_still_be_ordered(self):
        p = await self.product("New item", cost="0")
        res, _ = await self.send([(p, 4)])
        self.money(res["purchase_orders"][0]["total"], "0.000")

    async def test_nothing_is_emailed_when_the_shop_asks_not_to(self):
        p = await self.product("Rice", cost="2.000")
        res, out = await self.send([(p, 3)], send_email=False)
        self.money(res["purchase_orders"][0]["total"], "6.000")
        out.assert_not_awaited()

    async def test_an_unknown_product_leaves_no_half_written_order(self):
        p = await self.product("Rice", cost="2.000")
        with self.assertRaises(HTTPException) as e:
            await self.send([(p, 3), ("00000000-0000-0000-0000-000000000000", 1)])
        self.assertEqual(e.exception.status_code, 404)
        self.assertEqual(await self.pool.fetchval("select count(*) from purchases where org_id=$1", self.org), 0)
