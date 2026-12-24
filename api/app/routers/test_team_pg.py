"""Who may join a business, and what they may do there, against a real PostgreSQL.

Every request goes through the real routes and the real membership check. Only
the sign-in is replaced: `self.who` is whoever the token would have named.
"""

import uuid
from unittest.mock import AsyncMock, patch

import httpx

from app import db
from app.auth import User, current_user
from app.main import app
from app.routers import me
from app.services.test_money_truth_pg import MoneyCase


class Team(MoneyCase):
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
        uid = await self.pool.fetchval("insert into auth.users(id) values(gen_random_uuid()) returning id")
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

    async def test_an_invited_person_joins_with_the_role_they_were_given(self):
        sara = await self.person("sara@example.org")
        token = await self.invite(" Sara@Example.org ", "accountant")
        self.assertEqual(self.mail.await_args.args[0].strip().lower(), "sara@example.org")
        self.assertEqual((await self.ask("GET", "/team", sara)).status_code, 403)   # not before accepting
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", sara)).status_code, 200)
        self.assertEqual(await self.role_of(sara), "accountant")
        self.assertEqual((await self.ask("POST", f"/invitations/{token}/accept", sara)).status_code, 404)  # once only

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
