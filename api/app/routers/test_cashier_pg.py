"""What a cashier can read, asked of the real routes against a real PostgreSQL.

The owner approved this on 25 December 2026: the dashboard, sales, products and
stock, and customers, read only, with no cost, profit, margin, stock value or
money leak in any of them. Everything else is refused, and the other three roles
get exactly what they got before.
"""

import json
import re
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from app import db
from app.auth import ROLE_RANK
from app.main import app
from app.routers.test_team_pg import Members
from app.services import ai, cashier
from app.services import assistant as A

ANY_ID = "00000000-0000-4000-8000-000000000000"
# No name a cashier's answer may use, at any depth. "discounts" and "tax" are sales figures.
FORBIDDEN = re.compile(r"cost|profit|margin|leak|salary|supplier|stock_value|forecast|spend|rent$|opening_cash|"
                       r"tax_rate_default|tax_number$|plan|usage|alias|next30|\bgp\b", re.I)
ALLOWED_NAMES = {"buyer_tax_number"}
FINANCE = [r for r, n in ROLE_RANK.items() if n >= 2]


def names(value, at=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield f"{at}.{k}", k
            yield from names(v, f"{at}.{k}")
    elif isinstance(value, list):
        for v in value:
            yield from names(v, at + "[]")


def numbers(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for v in value:
            yield from numbers(v)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield round(float(value), 3)
    elif isinstance(value, str) and re.fullmatch(r"-?\d+\.\d+", value):
        yield round(float(value), 3)


class CashierCase(Members):
    # Numbers that turn up nowhere by accident, so finding one is finding a leak.
    COST, PRICE = "3.417", "11"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.supplier = await self.pool.fetchval("insert into suppliers(org_id,name,contact_name) values($1,'Hidden Trading','Rami') returning id", self.org)
        self.tea = await self.product("Tea", cost=self.COST, price=self.PRICE)
        self.loss = await self.product("Loss leader", cost="23.719", price="13")
        await self.pool.execute("update products set supplier_id=$2, sku='T-'||left(id::text,8), reorder_level=2 where org_id=$1", self.org, self.supplier)
        await self.pool.execute("insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,7),($1,$2,$4,9)",
                                self.org, self.branch, self.tea, self.loss)
        self.buyer = await self.pool.fetchval("insert into customers(org_id,full_name,phone) values($1,'Huda','0790000001') returning id", self.org)
        self.receipt = await self.sale("R-1", [(self.tea, "2", self.PRICE, self.COST)], tax="1.6")
        await self.sale("R-2", [(self.loss, "1", "13", "23.719")], days_ago=8)
        await self.sale("R-3", [(self.tea, "1", self.PRICE, self.COST)], days_ago=8, status="returned")
        await self.pool.execute("update sales set customer_id=$2 where org_id=$1", self.org, self.buyer)
        await self.pool.execute("update organizations set tax_number='998877', monthly_rent=777.123, opening_cash=888.321 where id=$1", self.org)
        await self.pool.execute("insert into product_aliases(org_id,product_id,alias,source) values($1,$2,'Shai','ai')", self.org, self.tea)
        await self.pool.execute("insert into goals(org_id,branch_id,metric,period_month,target) values($1,$2,'revenue',date_trunc('month',$3::date),500)",
                                self.org, self.branch, self.today)
        await self.pool.execute("insert into employees(org_id,full_name,monthly_salary) values($1,'Lina',451.7)", self.org)
        db.cache_clear()
        self.till = await self.member("cashier")
        # Every way the cost could be told: per unit, per line, as profit, as a margin, as stock.
        self.secret = {3.417, 6.834, 15.166, 7.583, -10.719, 10.719, 23.719, 213.471, 23.919, 237.39, 68.9, 68.936, -82.5, 82.5,
                       777.123, 888.321, 451.7}
        self.open = {
            "/insights/dashboard?days=30": None, "/insights/customers": None,
            "/ws/sales": None, f"/ws/sales/{self.receipt}": None, "/ws/products": None,
            "/ws/products?filter=low_stock": None, "/ws/products?filter=dead": None, "/ws/products?filter=expiring": None,
            f"/ws/products/{self.tea}": None, f"/ws/products/{self.loss}": None,
            "/ws/customers": None, f"/ws/customers/{self.buyer}": None, "/org": None,
        }

    async def read(self, path, who):
        r = await self.ask("GET", path, who)
        self.assertEqual(r.status_code, 200, (path, r.text[:300]))
        return r.json()

    def holds_nothing_secret(self, answer, where):
        for at, name in names(answer):
            self.assertFalse(FORBIDDEN.search(name) and name not in ALLOWED_NAMES, (where, at))
        self.assertFalse(self.secret & set(numbers(answer)), where)
        self.assertNotIn("Hidden Trading", json.dumps(answer, ensure_ascii=False), where)

    def part_of(self, less, more, at):
        """Whatever a cashier is told is what the owner is told, with fields missing and none changed."""
        if isinstance(less, dict):
            for k, v in less.items():
                self.assertIn(k, more, at)
                self.part_of(v, more[k], f"{at}.{k}")
        elif isinstance(less, list):
            self.assertEqual(len(less), len(more), at)
            for i, (a, b) in enumerate(zip(less, more)):
                self.part_of(a, b, f"{at}[{i}]")
        else:
            self.assertEqual(less, more, at)


class WhatACashierReads(CashierCase):
    async def test_the_fixture_does_hold_the_figures_being_hidden(self):
        """Without this, a test that finds no cost could be looking at a shop that has none."""
        seen = set()
        for path in self.open:
            seen |= self.secret & set(numbers(await self.read(path, self.owner)))
        self.assertGreaterEqual(len(seen), 6, seen)

    async def test_no_answer_holds_a_cost_a_profit_or_a_margin(self):
        for path in self.open:
            self.holds_nothing_secret(await self.read(path, self.till), path)

    async def test_whoever_asked_first_nobody_gets_the_other_ones_answer(self):
        for path in self.open:
            db.cache_clear()
            owner_first = await self.read(path, self.owner)
            after_owner = await self.read(path, self.till)
            db.cache_clear()
            cashier_first = await self.read(path, self.till)
            after_cashier = await self.read(path, self.owner)
            self.assertEqual(owner_first["role"] if path == "/org" else "", "owner" if path == "/org" else "")
            self.assertEqual(owner_first, after_cashier, path)
            self.assertEqual(after_owner, cashier_first, path)
            self.holds_nothing_secret(after_owner, path)
            if path != "/org":
                self.part_of(after_owner, owner_first, path)

    async def test_the_figures_a_cashier_needs_are_there(self):
        d = await self.read("/insights/dashboard?days=30", self.till)
        for k in ("revenue", "tx", "basket", "discounts", "returns_value"):
            self.assertIn(k, d["kpis"])
        self.assertTrue(d["series"] and d["top_products"] and d["branches"] and d["goals"])
        row = next(p for p in (await self.read("/ws/products", self.till))["items"] if p["name"] == "Tea")
        self.assertEqual((float(row["price"]), float(row["stock"])), (11, 7))
        line = (await self.read(f"/ws/sales/{self.receipt}", self.till))["lines"][0]
        self.assertEqual((float(line["quantity"]), float(line["unit_price"])), (2, 11))
        self.assertEqual((await self.read(f"/ws/customers/{self.buyer}", self.till))["phone"], "0790000001")

    async def test_the_products_that_sell_at_a_loss_are_not_listed_for_a_cashier(self):
        """No figure in it, and still it says which products cost more than their price."""
        self.assertEqual((await self.ask("GET", "/ws/products?filter=below_cost", self.till)).status_code, 403)
        for role in FINANCE:
            got = await self.read("/ws/products?filter=below_cost", await self.member(role))
            self.assertEqual([p["name"] for p in got["items"]], ["Loss leader"], role)

    async def test_a_field_added_later_stays_hidden_until_somebody_lists_it(self):
        real = A.I.dashboard

        async def grown(*a, **k):
            d = dict(await real(*a, **k))
            return {**d, "new_panel": [1], "kpis": {**d["kpis"], "landed": 3.417}}
        with patch.object(A.I, "dashboard", grown):
            d = await self.read("/insights/dashboard?days=30", self.till)
        self.assertNotIn("new_panel", d)
        self.assertNotIn("landed", d["kpis"])

    async def test_what_the_whole_business_is_told_is_not_told_to_a_cashier(self):
        await self.pool.execute("insert into notifications(org_id,kind,title) values($1,'alert','Low margin: 3')", self.org)
        await self.pool.execute("insert into notifications(org_id,user_id,kind,title) values($1,$2,'info','For you')", self.org, uuid.UUID(self.till.id))
        self.assertEqual([n["title"] for n in (await self.read("/notifications", self.till))["items"]], ["For you"])
        self.assertEqual((await self.ask("POST", "/notifications/read", self.till)).status_code, 200)
        owner = await self.read("/notifications", self.owner)
        self.assertEqual(([n["title"] for n in owner["items"]], owner["unread"]), (["Low margin: 3"], 1))


class WhatACashierIsRefused(CashierCase):
    async def test_every_other_page_of_the_api_is_closed(self):
        """Every route that reads, so one added later is closed until it is listed here."""
        open_to_all = {
            "/insights/dashboard", "/insights/customers", "/ws/sales", "/ws/sales/{sale_id}", "/ws/products", "/ws/products/{pid}",
            "/ws/customers", "/ws/customers/{cid}", "/org", "/me", "/notifications", "/assistant/sessions", "/assistant/sessions/{sid}",
            # The same for everybody, and about no business at all.
            "/assistant/screens", "/data/fields", "/invitations/{token}", "/health", "/", "/openapi.json", "/docs", "/redoc",
            "/docs/oauth2-redirect"}
        tried = set()
        for route in app.routes:
            path = getattr(route, "path", "")
            if "GET" not in (getattr(route, "methods", None) or ()) or path in open_to_all or path.startswith(("/public/", "/integrations/", "/internal/", "/cron/")):
                continue   # connection state stays readable to every role, on purpose
            r = await self.ask("GET", re.sub(r"{[^}]+}", ANY_ID, path), self.till)
            self.assertEqual(r.status_code, 403, (path, r.text[:200]))
            tried.add(path)
        for must in ("/insights/leaks", "/insights/forecast", "/insights/reorder", "/insights/basket", "/insights/attributes", "/compliance",
                     "/goals", "/alerts", "/ws/suppliers", "/ws/suppliers/{sid}", "/ws/employees", "/ws/branches", "/ws/purchases",
                     "/reports/summary", "/reports/catalog", "/reports/view/{report_id}", "/reports/export/{report_id}.{fmt}", "/team", "/audit"):
            self.assertIn(must, tried)

    async def test_no_report_can_be_opened_or_taken_away(self):
        from app.services.reports import registry
        self.assertEqual({s.permission for s in registry.SPECS}, {"view_finance"})
        for s in registry.SPECS:
            self.assertEqual((await self.ask("GET", f"/reports/view/{s.id}", self.till)).status_code, 403, s.id)
            for fmt in ("pdf", "xlsx", "csv"):
                self.assertEqual((await self.ask("GET", f"/reports/export/{s.id}.{fmt}", self.till)).status_code, 403, (s.id, fmt))

    async def test_the_weekly_digest_is_neither_built_nor_sent(self):
        self.assertEqual((await self.ask("POST", "/reports/digest?locale=en", self.till)).status_code, 403)
        self.mail.assert_not_awaited()
        for role in FINANCE:
            self.mail.reset_mock()
            self.assertEqual((await self.ask("POST", "/reports/digest?locale=en", await self.member(role))).status_code, 200, role)
            self.assertIn("Gross profit", self.mail.await_args.args[2], role)

    async def test_the_simulator_says_nothing_about_cost(self):
        self.assertEqual((await self.ask("POST", "/insights/simulate", self.till, json={"product_ids": [str(self.tea)], "price_pct": 5})).status_code, 403)

    async def test_the_other_three_roles_still_read_all_of_it(self):
        paths = [*self.open, "/insights/leaks", "/insights/forecast", "/insights/reorder", "/insights/basket", "/goals", "/alerts", "/compliance",
                 "/ws/suppliers", f"/ws/suppliers/{self.supplier}", "/ws/employees", "/ws/branches", "/ws/purchases", "/team",
                 "/reports/summary", "/reports/catalog", "/reports/view/profitability?period=last_30"]
        people = {role: await self.member(role) for role in FINANCE}
        for path in paths:
            db.cache_clear()
            await self.ask("GET", path, self.till)      # a cashier was here first
            got = {role: await self.read(path, who) for role, who in people.items()}
            own = {"/org": "role", "/team": "my_role"}.get(path)
            if own:
                for role in got:
                    self.assertEqual(got[role].pop(own), role)
            if "/reports/view" in path:
                continue                                # carries the minute it was made
            self.assertEqual(got["accountant"], got["owner"], path)
            self.assertEqual(got["manager"], got["owner"], path)
        org = await self.read("/org", people["accountant"])
        self.assertTrue({"monthly_rent", "opening_cash", "tax_number", "plan", "usage"} <= set(org))
        self.assertEqual(float((await self.read(f"/ws/products/{self.tea}", people["accountant"]))["cost"]), 3.417)


class WhatIdrakAITellsACashier(CashierCase):
    async def tool(self, name, args=None, role="cashier", locale="en"):
        self.said = []

        async def emit(e):
            self.said.append(e)
        return await A.run_tool(name, args or {}, self.shop, role, locale, emit)

    async def say(self, message, who=None, session=None, locale="en"):
        r = await self.ask("POST", "/assistant/chat", who or self.till, json={"message": message, "session_id": session, "locale": locale})
        self.assertEqual(r.status_code, 200)
        events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
        text = "".join(e["delta"] for e in events if e["type"] == "text")
        return text, events, next((e["id"] for e in events if e["type"] == "session"), None)

    async def test_the_headline_figures_come_without_profit(self):
        self.holds_nothing_secret(await self.tool("get_kpis", {"days": 30}), "get_kpis")
        self.assertIn("revenue", (await self.tool("get_kpis"))["kpis"])
        for role in FINANCE:
            self.assertIn("profit", (await self.tool("get_kpis", {"days": 30}, role))["kpis"], role)

    async def test_every_tool_that_reaches_further_is_refused(self):
        closed = {"query_business_data": {"sql": "select product, cost from v_products", "purpose": "x"}, "list_money_leaks": {},
                  "forecast_product": {"product_name": "Tea"}, "reorder_suggestions": {},
                  "draft_supplier_email": {"supplier_name": "Hidden Trading"}}
        self.assertEqual(set(closed) | cashier.AI_TOOLS, {t["name"] for t in A.TOOLS})
        for locale in ("en", "ar"):
            for name, args in closed.items():
                res = await self.tool(name, args, locale=locale)
                self.assertEqual(res, {"error": cashier.NOT_YOURS[locale]}, name)
                self.assertEqual(self.said, [], name)
        with patch.object(A, "_sql", side_effect=AssertionError("a cashier's SQL was run")):
            await self.tool("query_business_data", closed["query_business_data"])
        self.assertIn("findings", await self.tool("list_money_leaks", role="accountant"))
        self.assertIn("suppliers", await self.tool("reorder_suggestions", role="manager"))

    async def test_the_model_is_offered_only_what_will_run(self):
        self.assertEqual({t["name"] for t in A.tools_for("cashier")}, cashier.AI_TOOLS)
        for role in FINANCE:
            self.assertIs(A.tools_for(role), A.TOOLS)
        self.assertEqual({t["name"] for t in A.tools_for("something new")}, cashier.AI_TOOLS)

    async def test_suppliers_and_staff_are_not_looked_up(self):
        self.assertTrue((await self.tool("find_records", {"entity": "product", "query": "Tea"}))["matches"])
        self.assertTrue((await self.tool("find_records", {"entity": "customer", "query": "Huda"}))["matches"])
        for entity in ("supplier", "employee"):
            self.assertNotIn("matches", await self.tool("find_records", {"entity": entity, "query": "Lina"}))
            self.assertIn("matches", await self.tool("find_records", {"entity": entity, "query": "Lina"}, "accountant"))
        self.assertNotIn("matches", await self.tool("find_records", {"query": "Lina"}))

    async def test_only_the_open_screens_are_opened(self):
        for path in A.SCREENS:
            path = path.replace("{id}", str(self.tea))
            res = await self.tool("navigate_to", {"path": path})
            opened = [e["path"] for e in self.said]
            base = path.split("?")[0]
            may = base in ("/app", "/app/assistant", "/app/sales", "/app/products", "/app/customers") or base.startswith(("/app/products/", "/app/customers/"))
            may = may and path not in ("/app/products?tab=reorder", "/app/products?tab=basket")
            self.assertEqual(opened, [path] if may else [], path)
            self.assertEqual("error" in res, not may, path)
            self.assertNotIn("error", await self.tool("navigate_to", {"path": path}, "accountant"))
        for query, lands in (("filter=below_cost", "/app/products"), ("tab=reorder", "/app/products"), ("filter=dead", "/app/products?filter=dead")):
            await self.tool("navigate_to", {"path": "/app/products", "query": query})
            self.assertEqual(self.said, [{"type": "navigate", "path": lands}], query)
        await self.tool("navigate_to", {"path": "/app/products", "query": "filter=below_cost"}, "accountant")
        self.assertEqual(self.said[0]["path"], "/app/products?filter=below_cost")

    async def test_no_quick_command_reaches_the_model_or_a_closed_screen(self):
        with patch.object(ai, "client", side_effect=AssertionError("the model was asked")), \
                patch.object(ai, "generate_json", side_effect=AssertionError("the model was asked")):
            for locale in ("en", "ar"):
                for cmd in ("/report", "/leaks", "/reorder", "/forecast Tea", "/clean", "/LEAKS", "/goto reorder", "/goto leaks", "/goto suppliers",
                            "/goto reports", "/goto settings", "/open team", "/go الخسائر", "/goto basket"):
                    text, events, _ = await self.say(cmd, locale=locale)
                    self.assertEqual(text, cashier.NOT_YOURS[locale], cmd)
                    self.assertEqual({e["type"] for e in events}, {"session", "text", "done"}, cmd)
                for cmd, path in (("/goto sales", "/app/sales"), ("/goto stock", "/app/products?tab=inventory"), ("/goto الزبائن", "/app/customers?tab=customers")):
                    _, events, _ = await self.say(cmd, locale=locale)
                    self.assertEqual([e["path"] for e in events if e["type"] == "navigate"], [path], cmd)
                text, _, _ = await self.say("/help", locale=locale)
                self.assertEqual(set(re.findall(r"`/(\w+)", text)), {"goto", "help"})
            _, events, _ = await self.say("/goto leaks", self.owner)
            self.assertEqual([e["path"] for e in events if e["type"] == "navigate"], ["/app/insights?tab=leaks"])
            self.assertEqual((await self.say("/help", self.owner))[0], A.slash_help("en"))

    async def test_a_tool_the_model_names_anyway_is_answered_with_a_refusal(self):
        """The whole loop, with a model that asks for the cost whatever it was offered."""
        asked = []

        class Reply:
            def __init__(self, blocks, stop):
                self.content, self.stop_reason, self.model, self.usage = blocks, stop, "m", None

        class Stream:
            def __init__(self, **kw):
                asked.append(json.loads(json.dumps({"tools": [t["name"] for t in kw["tools"]], "messages": [m for m in kw["messages"] if isinstance(m["content"], (str, list))]},
                                                   default=lambda b: vars(b))))
                n = len(asked)
                self.reply = Reply([SimpleNamespace(type="tool_use", id="t1", name="query_business_data",
                                                    input={"sql": "select cost from products", "purpose": "cost"})], "tool_use") if n == 1 \
                    else Reply([SimpleNamespace(type="text", text="done")], "end_turn")

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            def __aiter__(self):
                async def nothing():
                    return
                    yield
                return nothing()

            async def get_final_message(self):
                return self.reply

        async def nothing(*a, **k):
            return None

        async def in_scope(*a, **k):
            return {"label": "in_scope"}
        client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: Stream(**kw))))
        with patch.object(ai, "client", lambda: client), patch.object(ai, "available", lambda: True), patch.object(ai, "track", nothing), \
                patch.object(A, "classify", in_scope), patch.object(A, "_sql", side_effect=AssertionError("a cashier's SQL was run")):
            _, events, _ = await self.say("what does the tea cost us?")
        self.assertEqual([set(a["tools"]) for a in asked], [set(cashier.AI_TOOLS)] * 2)
        result = asked[1]["messages"][-1]["content"][0]
        self.assertTrue(result["is_error"])
        self.assertEqual(json.loads(result["content"]), {"error": cashier.NOT_YOURS["en"]})
        self.assertEqual([e["ok"] for e in events if e["type"] == "tool_end"], [False])

    async def test_chats_from_a_higher_role_do_not_come_down_with_the_person(self):
        sara = await self.member("manager")
        mid = await self.pool.fetchval("select id from memberships where org_id=$1 and user_id=$2", self.org, uuid.UUID(sara.id))
        old = await self.pool.fetchval("insert into chat_sessions(org_id,user_id,title) values($1,$2,'margins') returning id", self.org, uuid.UUID(sara.id))
        await self.pool.execute("insert into chat_messages(session_id,org_id,role,content,events) values($1,$2,'assistant','Profit was 15.166',null)", old, self.org)
        self.assertEqual([s["id"] for s in await self.read("/assistant/sessions", sara)], [str(old)])
        self.assertEqual((await self.ask("PATCH", f"/team/{mid}", json={"role": "cashier"})).status_code, 200)

        self.assertEqual(await self.read("/assistant/sessions", sara), [])
        self.assertEqual(await self.read(f"/assistant/sessions/{old}", sara), [])
        _, _, mine = await self.say("/help", sara, session=str(old))
        self.assertNotEqual(mine, str(old))          # nor is it carried on, which would feed it to the model
        self.assertEqual([s["id"] for s in await self.read("/assistant/sessions", sara)], [mine])
        self.assertEqual(len(await self.read(f"/assistant/sessions/{mine}", sara)), 2)
        self.assertEqual((await self.say("/goto sales", sara, session=mine))[2], mine)
        # Somebody else's chat is no more open to a cashier than it was.
        self.assertEqual(await self.read(f"/assistant/sessions/{mine}", self.till), [])
        self.assertNotEqual((await self.say("/help", self.till, session=mine))[2], mine)

        self.assertEqual((await self.ask("PATCH", f"/team/{mid}", json={"role": "manager"})).status_code, 200)
        self.assertEqual({s["id"] for s in await self.read("/assistant/sessions", sara)}, {str(old), mine})
