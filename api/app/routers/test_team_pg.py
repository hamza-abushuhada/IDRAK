"""Who may join a business, and what they may do there, against a real PostgreSQL.

Every request goes through the real routes and the real membership check. Only
the sign-in is replaced: `self.who` is whoever the token would have named.
"""

import re
import uuid
from unittest.mock import AsyncMock, patch

import httpx

from app import db
from app.auth import PERMISSIONS, ROLE_RANK, User, current_user
from app.main import app
from app.routers import me
from app.services.test_money_truth_pg import MoneyCase


class Members(MoneyCase):
    """A shop with an owner, another shop beside it, and requests made as anybody."""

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
        return User(str(uid), email, None, False)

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
        self.assertEqual((await self.ask("GET", "/team", sara)).status_code, 403)   # not before accepting
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", sara)).status_code, 200)
        self.assertEqual(await self.role_of(sara), "accountant")
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", sara)).status_code, 404)  # once only

    async def test_joining_closes_the_other_invitations_of_that_person_and_nobody_elses(self):
        sara = await self.person("sara@example.org")
        first, second = await self.invite("sara@example.org", "manager"), await self.invite("Sara@example.org", "cashier")
        omars = await self.invite("omar@example.org", "cashier")
        elsewhere = uuid.uuid4().hex
        await self.pool.execute("insert into invitations(org_id,email,role,token) values($1,'sara@example.org','cashier',$2)", uuid.UUID(self.other), elsewhere)
        self.assertEqual((await self.ask("POST", f"/invitations/{second}/accept", sara)).status_code, 200)
        self.assertEqual((await self.ask("POST", f"/invitations/{first}/accept", sara)).status_code, 404)   # no way up to manager
        self.assertEqual(await self.role_of(sara), "cashier")
        self.assertEqual(await self.pool.fetchval("select count(*) from memberships where org_id=$1 and user_id=$2", self.org, uuid.UUID(sara.id)), 1)
        state = {t: await self.pool.fetchval("select status from invitations where token=$1", t) for t in (first, second, omars, elsewhere)}
        self.assertEqual(list(state.values()), ["revoked", "accepted", "pending", "pending"])
        seat = await self.pool.fetchval("select id from memberships where org_id=$1 and user_id=$2", self.org, uuid.UUID(sara.id))
        self.assertEqual((await self.ask("DELETE", f"/team/{seat}")).status_code, 200)
        self.assertEqual((await self.ask("POST", f"/invitations/{first}/accept", sara)).status_code, 404)   # removed is removed
        self.assertIsNone(await self.role_of(sara))

    async def test_a_refused_invitation_stays_open_for_the_person_it_was_sent_to(self):
        token = await self.invite("new@example.org", "cashier")
        somebody = await self.person("somebody@example.org")
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", somebody)).status_code, 403)
        self.assertEqual((await self.ask("GET", f"/invitations/{token}")).json()["status"], "pending")
        new = await self.person("new@example.org")                       # registers only afterwards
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

    async def test_each_role_reaches_what_it_may_and_no_more(self):
        # The settings screen promises these; the server is what keeps the promise.
        doors = {"/insights/dashboard": "cashier", "/audit": "manager"}
        for role, rank in {"cashier": 1, "accountant": 2, "manager": 3}.items():
            who = await self.person(f"{role}@example.org", self.shop, role)
            for path, needs in doors.items():
                allowed = rank >= {"cashier": 1, "accountant": 2, "manager": 3}[needs]
                self.assertEqual((await self.ask("GET", path, who)).status_code, 200 if allowed else 403, (role, path))
            for method, path, body in (("POST", "/team/invite", {"email": "x@example.org", "role": "owner"}),
                                       ("PATCH", "/org", {"name": "Mine now"}), ("POST", "/org/branches", {"name": "B"})):
                self.assertEqual((await self.ask(method, path, who, json=body)).status_code, 403, (role, path))
            self.assertEqual((await self.ask("POST", "/data/clear-all", who)).status_code, 403 if role != "manager" else 200, role)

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
        """The Team screen refuses to demote the last owner; a link must not do it instead."""
        r = await self.ask("POST", "/team/invite", json={"email": "owner@example.org", "role": "cashier"})
        if r.status_code == 200:
            await self.ask("POST", f"/invitations/{r.json()['link'].rsplit('/', 1)[1]}/accept")
        self.assertEqual(await self.role_of(self.owner), "owner")

    async def test_a_cashier_can_change_nothing_that_belongs_to_the_business(self):
        """Every route that writes, asked directly: hiding a button is not a permission."""
        # A person's own things, and work that runs by itself while an app is open.
        own = {"/me", "/me/join-demo", "/orgs", "/invitations/{token}/accept", "/notifications/read",
               "/assistant/chat", "/assistant/sessions/{sid}", "/integrations/catch-up"}
        outside = ("/public/", "/integrations/webhooks/", "/integrations/store/notify", "/integrations/loyverse/webhook",
                   "/integrations/woocommerce/", "/integrations/lab/")
        cashier, tried = await self.member("cashier"), 0
        for route in app.routes:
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
            r = await self.ask("GET", "/reports/summary", who)
            self.assertEqual(r.status_code, 200 if may else 403, role)
            self.assertEqual("compliance" in r.json(), may, role)

    async def test_an_uploaded_file_is_not_a_way_around_the_salary_rule(self):
        """A file keeps every column it came with, a salary list included."""
        some = str(uuid.uuid4())
        doors = ("/data/uploads", f"/data/uploads/{some}", f"/data/batches/{some}", f"/data/runs/{some}",
                 f"/data/runs/{some}/changes", f"/data/runs/{some}/grid", f"/data/runs/{some}/skipped.csv", "/data/rules")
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
        """A removed member has no membership left to look up, so the line itself must name them."""
        sara = await self.person("sara@example.org", self.shop, "cashier")
        mid = await self.pool.fetchval("select id from memberships where org_id=$1 and user_id=$2", self.org, uuid.UUID(sara.id))
        await self.ask("PATCH", f"/team/{mid}", json={"role": "manager"})
        await self.ask("DELETE", f"/team/{mid}")
        self.assertEqual((await self.ask("GET", "/ws/products", sara)).status_code, 403)
        await self.pool.execute("insert into invitations(org_id,email,role,token) values($1,'omar@example.org','cashier','t-omar')", self.org)
        inv = await self.pool.fetchval("select id from invitations where token='t-omar' and org_id=$1", self.org)
        for _ in range(2):   # a second click revokes nothing and is not written down again
            self.assertEqual((await self.ask("DELETE", f"/team/invites/{inv}")).status_code, 200)
        log = [(r["action"], r["details"]) for r in (await self.ask("GET", "/audit")).json() if r["action"].startswith("team.")]
        self.assertCountEqual(log, [
            ("team.role_changed", {"member": "sara@example.org", "from": "cashier", "to": "manager"}),
            ("team.removed", {"member": "sara@example.org", "role": "manager"}),
            ("team.invite_revoked", {"member": "omar@example.org", "role": "cashier"})])
