import asyncio
import re
from dataclasses import replace
import uuid
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.routing import iter_route_contexts

from app import db, limits
from app.auth import PERMISSIONS, ROLE_RANK, User, current_user
from app.main import app
from app.routers import me, reports
from app.services.test_money_truth_pg import MoneyCase


class Members(MoneyCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.shop = str(self.org)
        self.other = str(await self.pool.fetchval(
            "insert into organizations(name,slug) values('Other shop',$1) returning id", f"other-{uuid.uuid4().hex[:8]}"))
        self.owner = await self.person("owner@example.org", self.shop, "owner")
        await self.person("stranger@example.org", self.other, "owner")
        self.mail = AsyncMock(return_value={"ok": True})
        for p in (patch.object(me.email, "send", self.mail),
                  patch.dict(app.dependency_overrides, {current_user: lambda: self.who})):
            p.start()
            self.addCleanup(p.stop)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.http.aclose)
        self.who = self.owner

    async def person(self, email, org=None, role=None):
        uid = await self.pool.fetchval("insert into auth.users(id,email) values(gen_random_uuid(),$1) returning id", email)
        await self.pool.execute("insert into profiles(id,full_name) values($1,$2) on conflict (id) do nothing", uid, email.split("@")[0])
        if org:
            await self.pool.execute("insert into memberships(org_id,user_id,role) values($1,$2,$3)", org, uid, role)
        return User(str(uid), email, None, False, True)

    async def ask(self, method, path, who=None, org=None, **kw):
        self.who = who or self.owner
        return await self.http.request(method, path, headers={"X-Org-Id": org or self.shop}, **kw)

    async def invite(self, email, role):
        r = await self.ask("POST", "/team/invite", json={"email": email, "role": role})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["link"].rsplit("/", 1)[1]

    async def role_of(self, user):
        return await self.pool.fetchval("select role from memberships where org_id=$1 and user_id=$2", self.org, uuid.UUID(user.id))

    async def member(self, role):
        return await self.person(f"{role}-{uuid.uuid4().hex[:6]}@example.org", self.shop, role)


class Team(Members):
    async def test_an_invited_person_joins_with_the_role_they_were_given(self):
        sara = await self.person("sara@example.org")
        token = await self.invite(" Sara@Example.org ", "accountant")
        self.assertEqual(self.mail.await_args.args[0].strip().lower(), "sara@example.org")
        self.assertEqual((await self.ask("GET", "/team", sara)).status_code, 403)
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", sara)).status_code, 200)
        self.assertEqual(await self.role_of(sara), "accountant")
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", sara)).status_code, 404)

    async def test_joining_closes_the_other_invitations_of_that_person_and_nobody_elses(self):
        sara = await self.person("sara@example.org")
        first, second = await self.invite("sara@example.org", "manager"), await self.invite("Sara@example.org", "cashier")
        await self.pool.execute("update invitations set status='pending' where token=$1", first)
        omars = await self.invite("omar@example.org", "cashier")
        elsewhere = uuid.uuid4().hex
        await self.pool.execute("insert into invitations(org_id,email,role,token) values($1,'sara@example.org','cashier',$2)", uuid.UUID(self.other), elsewhere)
        self.assertEqual((await self.ask("POST", f"/invitations/{second}/accept", sara)).status_code, 200)
        self.assertEqual((await self.ask("POST", f"/invitations/{first}/accept", sara)).status_code, 404)
        self.assertEqual(await self.role_of(sara), "cashier")
        self.assertEqual(await self.pool.fetchval("select count(*) from memberships where org_id=$1 and user_id=$2", self.org, uuid.UUID(sara.id)), 1)
        state = {t: await self.pool.fetchval("select status from invitations where token=$1", t) for t in (first, second, omars, elsewhere)}
        self.assertEqual(list(state.values()), ["revoked", "accepted", "pending", "pending"])
        seat = await self.pool.fetchval("select id from memberships where org_id=$1 and user_id=$2", self.org, uuid.UUID(sara.id))
        self.assertEqual((await self.ask("DELETE", f"/team/{seat}")).status_code, 200)
        self.assertEqual((await self.ask("POST", f"/invitations/{first}/accept", sara)).status_code, 404)
        self.assertIsNone(await self.role_of(sara))

    async def test_a_refused_invitation_stays_open_for_the_person_it_was_sent_to(self):
        token = await self.invite("new@example.org", "cashier")
        somebody = await self.person("somebody@example.org")
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", somebody)).status_code, 403)
        self.assertEqual((await self.ask("GET", f"/invitations/{token}")).json()["status"], "pending")
        new = await self.person("new@example.org")
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", new)).status_code, 200)
        self.assertEqual(await self.role_of(new), "cashier")
        self.assertEqual(await self.pool.fetchval("select count(*) from memberships where user_id=$1", uuid.UUID(new.id)), 1)

    async def test_a_link_is_no_use_to_anybody_else_or_after_it_is_withdrawn(self):
        sara, omar = await self.person("sara@example.org"), await self.person("omar@example.org")
        token = await self.invite("sara@example.org", "manager")
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", omar)).status_code, 403)
        waiting = await self.pool.fetchval("select id from invitations where token=$1", token)
        self.assertEqual((await self.ask("DELETE", f"/team/invites/{waiting}")).status_code, 200)
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", sara)).status_code, 404)
        late = await self.invite("sara@example.org", "manager")
        await self.pool.execute("update invitations set expires_at=now()-interval '1 minute' where token=$1", late)
        self.assertEqual((await self.ask("POST", f"/invitations/{late}/accept", sara)).status_code, 404)
        self.assertEqual((await self.role_of(sara), await self.role_of(omar)), (None, None))

    async def test_a_person_is_shown_the_open_invitations_sent_to_them_and_nobody_elses(self):
        sara, omar = await self.person("Waiting.Sara@Example.org"), await self.person("waiting.omar@example.org")

        async def waiting(who):
            return [(i["token"], i["role"], i["name"]) for i in (await self.ask("GET", "/me/invitations", who)).json()]
        self.assertEqual(await waiting(sara), [])
        shop = await self.pool.fetchval("select name from organizations where id=$1", self.org)
        old = await self.invite("waiting.sara@example.org", "manager")
        await self.pool.execute("update invitations set created_at=now()-interval '1 hour' where token=$1", old)
        new = await self.invite("waiting.sara@example.org", "cashier")
        self.assertEqual(await waiting(sara), [(new, "cashier", shop)])
        self.assertEqual(await waiting(omar), [])
        self.assertEqual(await waiting(User(omar.id, "", None, False)), [])
        await self.pool.execute("update invitations set status='revoked' where token=$1", new)
        self.assertEqual(await waiting(sara), [])
        late = await self.invite("waiting.sara@example.org", "manager")
        self.assertEqual(await waiting(sara), [(late, "manager", shop)])
        await self.pool.execute("update invitations set expires_at=now()-interval '1 minute' where token=$1", late)
        self.assertEqual(await waiting(sara), [])

    async def test_knowing_the_password_is_not_enough_to_get_the_link(self):
        sara = await self.person("first.sara@example.org")
        token = await self.invite("first.sara@example.org", "manager")
        (seen,) = (await self.ask("GET", "/me/invitations", replace(sara, proved_address=False))).json()
        self.assertEqual((seen["token"], seen["role"]), (None, "manager"))
        (seen,) = (await self.ask("GET", "/me/invitations", sara)).json()
        self.assertEqual(seen["token"], token)

    async def test_somebody_already_in_the_business_is_not_asked_to_join_it_again(self):
        token = await self.invite("joined.sara@example.org", "cashier")
        sara = await self.person("joined.sara@example.org")
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", sara)).status_code, 200)
        again = await self.ask("POST", "/team/invite", json={"email": "Joined.Sara@example.org", "role": "accountant"})
        self.assertEqual(again.status_code, 409, again.text)
        left = await self.leftover("joined.sara@example.org", "manager")
        self.assertEqual((await self.ask("GET", "/me/invitations", sara)).json(), [])
        self.assertEqual((await self.ask("POST", f"/invitations/{left}/accept", sara)).status_code, 200)
        self.assertEqual(await self.role_of(sara), "cashier")

    async def leftover(self, email, role, by=None):
        """An open invitation from before invitations were withdrawn on every change to the team."""
        token = uuid.uuid4().hex
        await self.pool.execute("insert into invitations(org_id,email,role,token,invited_by) values($1,$2,$3,$4,$5)",
                                self.org, email, role, token, uuid.UUID((by or self.owner).id))
        return token

    async def seat(self, user):
        return await self.pool.fetchval("select id from memberships where org_id=$1 and user_id=$2", self.org, uuid.UUID(user.id))

    async def refused(self, token, who):
        self.assertEqual((await self.ask("GET", f"/invitations/{token}")).json()["status"], "revoked")
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", who)).status_code, 404)

    async def test_a_newer_invitation_replaces_the_one_before_it(self):
        sara = await self.person("newer.sara@example.org")
        old, new = await self.invite("newer.sara@example.org", "owner"), await self.invite("newer.sara@example.org", "cashier")
        await self.refused(old, sara)
        self.assertEqual((await self.ask("POST", f"/invitations/{new}/accept", sara)).status_code, 200)
        self.assertEqual(await self.role_of(sara), "cashier")

    async def test_somebody_removed_cannot_come_back_with_an_old_invitation(self):
        sara = await self.person("Back.Sara@example.org", self.shop, "manager")
        old = await self.leftover("back.sara@example.org", "manager")
        omars = await self.invite("back.omar@example.org", "cashier")
        self.assertEqual((await self.ask("DELETE", f"/team/{await self.seat(sara)}")).status_code, 200)
        await self.refused(old, sara)
        self.assertIsNone(await self.role_of(sara))
        self.assertEqual((await self.ask("GET", f"/invitations/{omars}")).json()["status"], "pending")

    async def test_a_changed_role_cannot_be_undone_with_an_old_invitation(self):
        sara = await self.person("lower.sara@example.org", self.shop, "manager")
        old = await self.leftover("lower.sara@example.org", "manager")
        self.assertEqual((await self.ask("PATCH", f"/team/{await self.seat(sara)}", json={"role": "cashier"})).status_code, 200)
        await self.refused(old, sara)
        self.assertEqual(await self.role_of(sara), "cashier")

    async def test_what_an_owner_sent_stops_with_them(self):
        for change in ("DELETE", "PATCH"):
            partner = await self.person(f"partner.{change.lower()}@example.org", self.shop, "owner")
            second = await self.person(f"second.{change.lower()}@example.org")
            sent = await self.leftover(second.email, "owner", by=partner)
            body = {"json": {"role": "manager"}} if change == "PATCH" else {}
            self.assertEqual((await self.ask(change, f"/team/{await self.seat(partner)}", **body)).status_code, 200)
            self.assertEqual(await self.pool.fetchval("select status from invitations where token=$1", sent), "revoked")
            await self.refused(sent, second)
            self.assertIsNone(await self.role_of(second))

    async def test_an_invitation_from_somebody_no_longer_an_owner_does_not_work(self):
        gone, second = await self.person("gone.partner@example.org"), await self.person("gone.second@example.org")
        sent = await self.leftover("gone.second@example.org", "owner", by=gone)
        self.assertEqual((await self.ask("GET", "/me/invitations", second)).json(), [])
        await self.refused(sent, second)
        self.assertIsNone(await self.role_of(second))

    async def test_each_role_reaches_what_it_may_and_no_more(self):
        doors = {"/insights/dashboard": "cashier", "/audit": "manager"}
        for role, rank in {"cashier": 1, "accountant": 2, "manager": 3}.items():
            who = await self.person(f"{role}@example.org", self.shop, role)
            for path, needs in doors.items():
                allowed = rank >= {"cashier": 1, "accountant": 2, "manager": 3}[needs]
                self.assertEqual((await self.ask("GET", path, who)).status_code, 200 if allowed else 403, (role, path))
            for method, path, body in (("POST", "/team/invite", {"email": "x@example.org", "role": "owner"}),
                                       ("PATCH", "/org", {"name": "Mine now"}), ("POST", "/org/branches", {"name": "B"})):
                self.assertEqual((await self.ask(method, path, who, json=body)).status_code, 403, (role, path))
            self.assertEqual((await self.ask("POST", "/data/clear-all", who, json={"shop_name": "Shop"})).status_code, 403, role)

    async def test_an_owner_clears_the_shop_only_by_typing_its_name(self):
        await self.pool.execute("update organizations set name='Lyan  Shop', name_ar='محل ليان' where id=$1", self.org)
        await self.pool.execute("insert into customers(org_id,full_name) values($1,'Kept')", self.org)
        await self.pool.execute("""with s as (insert into suppliers(org_id,name) values($1,'Mill') returning id),
                                        p as (insert into purchases(org_id,supplier_id,po_number) select $1,id,'PO-1' from s returning id)
                                   insert into purchase_items(org_id,purchase_id,quantity,unit_cost,line_total) select $1,id,1,2,2 from p""", self.org)
        left = lambda: self.pool.fetchval("""select (select count(*) from customers where org_id=$1) + (select count(*) from suppliers where org_id=$1)
            + (select count(*) from purchases where org_id=$1) + (select count(*) from purchase_items where org_id=$1)""", self.org)
        before = await left()
        for kw in ({}, {"json": {}}, {"json": {"shop_name": " "}}, {"json": {"shop_name": "Other shop"}}):
            r = await self.ask("POST", "/data/clear-all", **kw)
            self.assertEqual(r.status_code, 422, kw)
            self.assertEqual("Refresh" in r.json()["detail"]["en"], "Other" not in str(kw), kw)
        self.assertEqual(await left(), before)
        self.assertEqual((await self.ask("POST", "/data/clear-all", json={"shop_name": " lyan shop "})).status_code, 200)
        self.assertEqual(await left(), 0)
        self.assertEqual((await self.ask("POST", "/data/clear-all", json={"shop_name": "محل ليان"})).status_code, 200)

    async def test_an_owner_cannot_move_the_shop_to_another_plan_and_support_can(self):
        plan = lambda: self.pool.fetchval("select plan from organizations where id=$1", self.org)
        before = await plan()
        for body in ({"plan": "business"}, {"plan": "business", "city": "Irbid"}):
            self.assertEqual((await self.ask("PATCH", "/org", json=body)).status_code, 403)
        self.assertEqual(await plan(), before)
        self.assertEqual((await self.ask("PATCH", "/org", json={"city": "Irbid"})).status_code, 200)
        self.assertEqual((await self.ask("PATCH", "/org", replace(self.owner, is_super_admin=True), json={"plan": "business"})).status_code, 200)
        self.assertEqual(await plan(), "business")

    async def test_every_server_counts_the_same_visitor(self):
        with patch.object(limits, "_no_table_since", None):
            waits = [await limits._wait_everywhere("/public/waitlist", "1.2.3.4", 5, 300) for _ in range(6)]
            other = await limits._wait_everywhere("/public/waitlist", "1.2.3.5", 5, 300)
        if any(waits[:5]):
            self.skipTest("a five-minute window ended during the test")
        self.assertTrue(0 < waits[5] <= 300, waits)
        self.assertEqual(other, 0)
        self.assertEqual(await self.pool.fetchval("select count(*) from public_hits where bucket like '%1.2.3%'"), 0)

    async def test_a_shared_report_is_drawn_once_until_the_shop_changes(self):
        token = (await self.ask("POST", "/reports/share/sales_performance", json={"channel": "whatsapp", "locale": "en"})).json()["text"].rsplit("/", 1)[1]
        drawn = AsyncMock(return_value=(b"%PDF-1", "application/pdf", "r.pdf", None, None))
        with patch.object(reports, "_file", drawn), patch.object(db, "_VERSION_FOR", 0):
            for _ in range(3):
                r = await self.ask("GET", f"/public/report/{token}")
                self.assertEqual((r.status_code, r.content), (200, b"%PDF-1"))
            self.assertEqual(drawn.await_count, 1)
            await self.pool.execute("insert into audit_log(org_id,action) values($1,'data.changed')", self.org)
            await self.ask("GET", f"/public/report/{token}")
            self.assertEqual(drawn.await_count, 2)
            await self.pool.execute("delete from memberships where org_id=$1 and user_id=$2", self.org, uuid.UUID(self.owner.id))
            self.assertEqual((await self.ask("GET", f"/public/report/{token}")).status_code, 404)

    async def test_the_weekly_email_shows_the_shops_name_as_text(self):
        await self.pool.execute("update organizations set name='<a href=x>Shop</a>', name_ar=null where id=$1", self.org)
        with patch.object(reports.email, "send", self.mail):
            self.assertEqual((await self.ask("POST", "/reports/digest?locale=en")).status_code, 200)
        self.assertIn("&lt;a href=x&gt;Shop", self.mail.await_args.args[2])
        self.assertNotIn("<a href=x>", self.mail.await_args.args[2])

    async def test_a_member_of_one_business_cannot_see_another(self):
        cashier = await self.person("cashier@example.org", self.shop, "cashier")
        for path in ("/insights/dashboard", "/ws/products", "/ws/sales", "/team", "/org"):
            self.assertEqual((await self.ask("GET", path, cashier, org=self.other)).status_code, 403, path)
        self.assertEqual({o["id"] for o in (await self.ask("GET", "/me", cashier)).json()["orgs"]}, {self.shop})

    async def test_somebody_removed_is_out_at_once(self):
        sara = await self.person("sara@example.org", self.shop, "manager")
        self.assertEqual((await self.ask("GET", "/org", sara)).status_code, 200)
        mid = await self.pool.fetchval("select id from memberships where org_id=$1 and user_id=$2", self.org, uuid.UUID(sara.id))
        self.assertEqual((await self.ask("DELETE", f"/team/{mid}")).status_code, 200)
        self.assertEqual((await self.ask("GET", "/org", sara)).status_code, 403)

    async def test_an_invitation_cannot_take_a_business_from_its_only_owner(self):
        r = await self.ask("POST", "/team/invite", json={"email": "owner@example.org", "role": "cashier"})
        if r.status_code == 200:
            await self.ask("POST", f"/invitations/{r.json()['link'].rsplit('/', 1)[1]}/accept")
        self.assertEqual(await self.role_of(self.owner), "owner")

    async def test_a_cashier_can_change_nothing_that_belongs_to_the_business(self):
        own = {"/me", "/me/avatar", "/me/join-demo", "/orgs", "/invitations/{token}/accept", "/notifications/read",
               "/assistant/chat", "/assistant/sessions/{sid}", "/integrations/catch-up",
               "/integrations/folder/{connection_id}/check", "/integrations/folder/{connection_id}/files", "/integrations/folder/{connection_id}/retry"}
        outside = ("/public/", "/integrations/webhooks/", "/integrations/store/notify", "/integrations/loyverse/webhook",
                   "/integrations/woocommerce/", "/integrations/lab/", "/whatsapp/webhook/", "/v1/")
        cashier, tried = await self.member("cashier"), 0
        for route in iter_route_contexts(app.routes):
            for method in sorted(getattr(route, "methods", None) or ()):
                path = route.path
                if method not in ("POST", "PUT", "PATCH", "DELETE") or path in own or path.startswith(outside):
                    continue
                r = await self.ask(method, re.sub(r"{[^}]+}", str(uuid.uuid4()), path), cashier, json={})
                self.assertEqual(r.status_code, 403, (method, path, r.text[:200]))
                tried += 1
        self.assertGreater(tried, 35)

    async def test_linking_a_shop_is_refused_to_a_cashier(self):
        cashier = await self.member("cashier")
        for path in ("/integrations/loyverse/authorize", "/integrations/loyverse/connect",
                     "/integrations/woocommerce/begin", "/integrations/woocommerce/connect"):
            self.assertEqual((await self.ask("POST", path, cashier, json={})).status_code, 403, path)

    async def test_salaries_are_told_only_to_those_who_may_see_finance(self):
        await self.pool.execute("insert into employees(org_id,full_name,monthly_salary) values($1,'Lina',450)", self.org)
        for role, rank in ROLE_RANK.items():
            r = await self.ask("GET", "/ws/employees", await self.member(role))
            if rank >= ROLE_RANK[PERMISSIONS["view_finance"]]:
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(float(r.json()[0]["monthly_salary"]), 450, role)
            else:
                self.assertEqual(r.status_code, 403, role)

    async def test_invoice_readiness_does_not_come_in_through_the_summary(self):
        for role, may in {"cashier": False, "accountant": True}.items():
            who = await self.member(role)
            self.assertEqual((await self.ask("GET", "/compliance", who)).status_code, 200 if may else 403, role)

    async def test_an_uploaded_file_is_not_a_way_around_the_salary_rule(self):
        some = str(uuid.uuid4())
        doors = ("/data/uploads", f"/data/uploads/{some}", f"/data/batches/{some}", f"/data/runs/{some}",
                 f"/data/runs/{some}/grid", f"/data/runs/{some}/skipped.csv", "/data/rules")
        for role, may in (("cashier", False), ("accountant", True), ("manager", True)):
            who = await self.member(role)
            for path in doors:
                code = (await self.ask("GET", path, who)).status_code
                self.assertEqual(code != 403, may, (role, path, code))
                self.assertLess(code, 500, (role, path))

    async def test_reading_your_notifications_leaves_other_peoples_alone(self):
        cashier = await self.member("cashier")
        await self.pool.execute("insert into notifications(org_id,user_id,kind,title) values($1,$2,'alert','For the owner')",
                                self.org, uuid.UUID(self.owner.id))
        self.assertEqual((await self.ask("POST", "/notifications/read", cashier)).status_code, 200)
        self.assertEqual((await self.ask("GET", "/notifications")).json()["unread"], 1)

    async def test_a_new_role_counts_at_once_and_the_only_owner_stays(self):
        sara = await self.person("sara@example.org", self.shop, "cashier")
        ids = {str(r["user_id"]): str(r["id"]) for r in await self.pool.fetch("select id,user_id from memberships where org_id=$1", self.org)}
        self.assertEqual((await self.ask("GET", "/audit", sara)).status_code, 403)
        self.assertEqual((await self.ask("PATCH", f"/team/{ids[sara.id]}", json={"role": "manager"})).status_code, 200)
        self.assertEqual((await self.ask("GET", "/audit", sara)).status_code, 200)
        self.assertEqual((await self.ask("PATCH", f"/team/{ids[self.owner.id]}", json={"role": "cashier"})).status_code, 400)
        self.assertEqual((await self.ask("DELETE", f"/team/{ids[self.owner.id]}")).status_code, 400)
        self.assertEqual(await self.role_of(self.owner), "owner")

    async def test_the_audit_log_says_who_it_happened_to(self):
        sara = await self.person("sara@example.org", self.shop, "cashier")
        mid = await self.pool.fetchval("select id from memberships where org_id=$1 and user_id=$2", self.org, uuid.UUID(sara.id))
        await self.ask("PATCH", f"/team/{mid}", json={"role": "manager"})
        await self.ask("DELETE", f"/team/{mid}")
        self.assertEqual((await self.ask("GET", "/ws/products", sara)).status_code, 403)
        await self.pool.execute("insert into invitations(org_id,email,role,token) values($1,'omar@example.org','cashier','t-omar')", self.org)
        inv = await self.pool.fetchval("select id from invitations where token='t-omar' and org_id=$1", self.org)
        for _ in range(2):
            self.assertEqual((await self.ask("DELETE", f"/team/invites/{inv}")).status_code, 200)
        log = [(r["action"], r["details"]) for r in (await self.ask("GET", "/audit")).json()["items"] if r["action"].startswith("team.")]
        self.assertCountEqual(log, [
            ("team.role_changed", {"member": "sara@example.org", "from": "cashier", "to": "manager"}),
            ("team.removed", {"member": "sara@example.org", "role": "manager"}),
            ("team.invite_revoked", {"member": "omar@example.org", "role": "cashier"})])

    async def test_a_change_made_on_another_server_counts_on_the_next_request(self):
        sara = await self.person("sara@example.org", self.shop, "manager")
        for org in (self.shop, self.shop.upper()):
            self.assertEqual((await self.ask("GET", "/audit", sara, org=org)).status_code, 200)
        await self.pool.execute("update memberships set role='cashier' where user_id=$1", uuid.UUID(sara.id))
        for org in (self.shop, self.shop.upper()):
            self.assertEqual((await self.ask("GET", "/audit", sara, org=org)).status_code, 403)
        await self.pool.execute("delete from memberships where user_id=$1", uuid.UUID(sara.id))
        for org in (self.shop, self.shop.upper()):
            self.assertEqual((await self.ask("GET", "/notifications", sara, org=org)).status_code, 403)
        self.assertEqual((await self.ask("GET", "/notifications", sara, org="-" * 36)).status_code, 400)


class InvitationEmails(Members):
    async def try_invite(self, email, who=None, org=None):
        return (await self.ask("POST", "/team/invite", who, org, json={"email": email, "role": "cashier"})).status_code

    async def already_sent(self, n, org=None, by=None, ago="1 hour"):
        await self.pool.execute("""insert into invitations(org_id,email,role,token,invited_by,created_at,status)
                                   select $1,'x@example.org','cashier',gen_random_uuid()::text,$2,now()-$4::text::interval,'revoked' from generate_series(1,$3)""",
                                uuid.UUID(org or self.shop), by and uuid.UUID(by.id), n, ago)

    async def test_only_one_real_address_is_accepted(self):
        for bad in ("", "  ", "not-an-email", "a@b", "a@example.org,b@example.org", "a@example.org b@example.org", "x" * 200 + "@example.org"):
            self.assertEqual(await self.try_invite(bad), 422, bad)
        self.mail.assert_not_awaited()
        self.assertEqual(await self.pool.fetchval("select count(*) from invitations where org_id=$1", self.org), 0)

    async def test_a_business_has_a_daily_limit_whoever_sends(self):
        await self.already_sent(me.INVITES_A_DAY - 1)
        self.assertEqual(await self.try_invite("last@example.org"), 200)
        partner = await self.person("partner@example.org", self.shop, "owner")
        self.assertEqual(await self.try_invite("over@example.org"), 429)
        self.assertEqual(await self.try_invite("over@example.org", partner), 429)
        self.assertEqual(self.mail.await_count, 1)

    async def test_opening_more_businesses_does_not_raise_the_limit(self):
        await self.already_sent(me.INVITES_A_DAY, org=self.other, by=self.owner)
        self.assertEqual(await self.try_invite("over@example.org"), 429)
        self.mail.assert_not_awaited()

    async def test_yesterdays_invitations_do_not_count(self):
        await self.already_sent(me.INVITES_A_DAY, by=self.owner, ago="25 hours")
        self.assertEqual(await self.try_invite("new@example.org"), 200)

    async def test_sending_many_at_once_does_not_slip_past_the_limit(self):
        await self.already_sent(me.INVITES_A_DAY - 2)
        codes = await asyncio.gather(*(self.try_invite(f"p{n}@example.org") for n in range(6)))
        self.assertEqual(sorted(codes), [200, 200, 429, 429, 429, 429])

    async def test_a_long_name_cannot_carry_a_message(self):
        await self.pool.execute("update organizations set name=$2, name_ar=$2 where id=$1", self.org, "Shop " + "word " * 100 + "THE END")
        self.owner.full_name = "Owner " + "word " * 100 + "THE END"
        self.assertEqual(await self.try_invite("new@example.org"), 200)
        body = self.mail.await_args.args[2]
        self.assertIn("Owner word", body)
        self.assertIn("Shop word", body)
        self.assertNotIn("THE END", body)


class DemoBusiness(Members):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.pool.execute("update organizations set is_demo=true, name='Demo shop' where id=$1", self.org)
        self.owner = await self.person("owner@shop.example.com", self.shop, "owner")
        self.visitor = await self.person("visitor@gmail.test", self.shop, "cashier")

    async def test_no_real_person_is_shown(self):
        for email in ("friend@gmail.test", "clerk@shop.example.com"):
            await self.pool.execute("insert into invitations(org_id,email,role,token) values($1,$2,'cashier',$2)", self.org, email)
        for who, action, about in ((self.owner, "seen.demo", "clerk@shop.example.com"), (self.owner, "hidden.sent", "friend@gmail.test"),
                                   (self.owner, "hidden.mixed", "clerk@shop.example.com friend@gmail.test"), (self.visitor, "hidden.done", None),
                                   (self.owner, "seen.plain", None)):
            await self.pool.execute("insert into audit_log(org_id,user_id,action,details) values($1,$2,$3,$4)",
                                    self.org, uuid.UUID(who.id), action, {"to": [about]} if about else {})
        team, log = await self.ask("GET", "/team"), await self.ask("GET", "/audit")
        self.assertEqual([m["email"] for m in team.json()["members"]], ["owner@shop.example.com"])
        self.assertEqual([i["email"] for i in team.json()["invites"]], ["clerk@shop.example.com"])
        self.assertEqual({i["action"] for i in log.json()["items"]}, {"seen.demo", "seen.plain"})
        self.assertNotIn("gmail.test", team.text + log.text)

    async def test_the_team_and_settings_cannot_be_changed(self):
        seat = await self.pool.fetchval("select id from memberships where user_id=$1", uuid.UUID(self.visitor.id))
        for method, path, body in (("POST", "/team/invite", {"email": "a@example.org", "role": "owner"}), ("PATCH", f"/team/{seat}", {"role": "owner"}),
                                   ("DELETE", f"/team/{seat}", None), ("DELETE", f"/team/invites/{seat}", None), ("PATCH", "/org", {"name": "Mine now"}),
                                   ("POST", "/org/branches", {"name": "B"}), ("DELETE", f"/org/branches/{self.branch}", None)):
            r = await self.ask(method, path, json=body)
            self.assertEqual(r.status_code, 403, (method, path))
            self.assertIn("demo business", r.json()["detail"]["en"])
        self.mail.assert_not_awaited()
        self.assertEqual(await self.role_of(self.visitor), "cashier")
        self.assertEqual(await self.pool.fetchval("select name from organizations where id=$1", self.org), "Demo shop")

    async def test_a_real_business_still_sees_everybody(self):
        await self.pool.execute("update organizations set is_demo=false where id=$1", self.org)
        self.assertIn("visitor@gmail.test", (await self.ask("GET", "/team")).text)
