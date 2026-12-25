import asyncio
import html
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import db
from ..cleaning.arabic import match_key, place_key
from ..services.branches import is_real, linked_stores, move_links, move_stock
from ..auth import Ctx, User, current_user, org_ctx, require
from ..config import settings
from ..services import cashier, email

router = APIRouter(tags=["account"])


@router.get("/me")
async def me(user: User = Depends(current_user)):
    orgs, prof = await asyncio.gather(db.fetch("""select o.id, o.name, o.name_ar, o.industry, o.city, o.plan, o.onboarding_completed, o.is_demo, m.role,
                                    (select count(*) from branches b where b.org_id=o.id) branches
                             from memberships m join organizations o on o.id=m.org_id where m.user_id=$1 order by o.created_at""", user.id),
        db.fetchrow("select full_name, locale, is_super_admin from profiles where id=$1", user.id))
    return {"id": user.id, "email": user.email, "full_name": prof["full_name"], "locale": prof["locale"], "is_super_admin": prof["is_super_admin"], "orgs": orgs}


class ProfilePatch(BaseModel):
    full_name: str | None = None
    locale: str | None = None


@router.patch("/me")
async def patch_me(p: ProfilePatch, user: User = Depends(current_user)):
    await db.execute("update profiles set full_name=coalesce($2, full_name), locale=coalesce($3, locale) where id=$1", user.id, p.full_name, p.locale)
    return {"ok": True}


class BranchIn(BaseModel):
    name: str
    name_ar: str | None = None
    city: str | None = None
    area: str | None = None


class OrgIn(BaseModel):
    name: str
    name_ar: str | None = None
    industry: str = "minimarket"
    city: str | None = "Amman"
    locale: str = "ar"
    tax_number: str | None = None
    branches: list[BranchIn] = []


@router.post("/orgs")
async def create_org(o: OrgIn, user: User = Depends(current_user)):
    slug = re.sub(r"[^a-z0-9]+", "-", o.name.lower()).strip("-")[:40] + "-" + secrets.token_hex(2)
    async with db.transaction() as c:
        org_id = await c.fetchval("""insert into organizations(name,name_ar,slug,industry,city,locale,tax_number,onboarding_completed,plan)
                                     values($1,$2,$3,$4,$5,$6,$7,true,'growth') returning id""", o.name, o.name_ar, slug, o.industry, o.city, o.locale, o.tax_number)
        await c.execute("insert into memberships(org_id,user_id,role) values($1,$2,'owner')", org_id, user.id)
        for b in o.branches or [BranchIn(name="Main branch", name_ar="الفرع الرئيسي", city=o.city)]:
            await c.execute("insert into branches(org_id,name,name_ar,city,area) values($1,$2,$3,$4,$5)", org_id, b.name, b.name_ar, b.city or o.city, b.area)
    await db.audit(str(org_id), user.id, "org.created", "organization", str(org_id), {"name": o.name})
    ar = o.locale == "ar"
    body = ("<p>" + ("أهلاً فيك بإدراك! حسابك جاهز. أول خطوة: ارفع ملف مبيعات أو مخزون وخلّي إدراك ينظّفه ويطلعلك وين عم تخسر." if ar else
                     "Welcome to Idrak! Your workspace is ready. First step: upload a sales or stock file and let Idrak clean it and show you where you're losing money.") + "</p>")
    await email.send(user.email, "أهلاً بك في إدراك" if ar else "Welcome to Idrak",
                     email.layout(f"{'أهلاً' if ar else 'Welcome'} {html.escape(user.full_name or '')}", body, o.locale, ("افتح إدراك" if ar else "Open Idrak", f"{settings.web_url}/{o.locale}/app")))
    return {"id": str(org_id)}


@router.post("/me/join-demo")
async def join_demo(user: User = Depends(current_user)):
    # شرطان: المتجر مُعلَّم is_demo (عمود موجود في organizations)،
    # والرتبة الممنوحة cashier لا manager. manager يحمل clean_data الذي
    # يمكّن POST /data/runs/{id}/undo من حذف sales/customers/products.
    # cashier يسمح بالاستعراض فقط، وهذا كافٍ لهدف العرض التجريبي.
    org = await db.fetchval("select id from organizations where slug='al-nashama' and is_demo")
    if not org:
        raise HTTPException(404, "Demo data not seeded")
    await db.execute("insert into memberships(org_id,user_id,role) values($1,$2,'cashier') on conflict do nothing", org, user.id)
    return {"id": org}


@router.get("/org")
async def get_org(ctx: Ctx = Depends(org_ctx)):
    o = await db.fetchrow("select * from organizations where id=$1", ctx.org_id)
    o["branches"] = await db.fetch("select id,name,name_ar,city,area,lat,lng,opened_at from branches where org_id=$1 order by name", ctx.org_id)
    # نطاق البيانات الفعلي. الفلاتر والتقارير لازم تحدّد الخيارات به، وإلا
    # تعرض تواريخ ما فيها ولا فاتورة (أو تمنع تواريخ موجودة).
    o["data_range"] = await db.fetchrow(
        "select min(amman_date(sold_at)) as first_day, max(amman_date(sold_at)) as last_day"
        " from sales where org_id=$1 and status='completed'", ctx.org_id)
    o["role"] = ctx.role
    o["usage"] = await db.fetchrow("""select (select count(*) from uploads where org_id=$1 and created_at > now() - interval '30 days') uploads_30d,
        (select coalesce(sum(row_count),0) from uploads where org_id=$1 and created_at > now() - interval '30 days') rows_30d,
        (select count(*) from ai_usage where org_id=$1 and created_at > now() - interval '30 days') ai_calls_30d,
        (select count(*) from memberships where org_id=$1) members""", ctx.org_id)
    return o if ctx.can("view_finance") else cashier.org(o)


class OrgPatch(BaseModel):
    name: str | None = None
    name_ar: str | None = None
    industry: str | None = None
    city: str | None = None
    tax_number: str | None = None
    locale: str | None = None
    plan: str | None = None


@router.patch("/org")
async def patch_org(p: OrgPatch, ctx: Ctx = Depends(require("manage_org"))):
    data = {k: v for k, v in p.model_dump().items() if v is not None}
    if not data:
        return {"ok": True}
    sets = ", ".join(f"{k}=${i + 2}" for i, k in enumerate(data))
    await db.execute(f"update organizations set {sets} where id=$1", ctx.org_id, *data.values())
    await db.audit(ctx.org_id, ctx.user.id, "settings.updated", "organization", ctx.org_id, data)
    return {"ok": True}


@router.post("/org/branches")
async def add_branch(b: BranchIn, ctx: Ctx = Depends(require("manage_org"))):
    bid = await db.fetchval("insert into branches(org_id,name,name_ar,city,area) values($1,$2,$3,$4,$5) returning id", ctx.org_id, b.name, b.name_ar, b.city, b.area)
    await db.audit(ctx.org_id, ctx.user.id, "branch.created", "branch", str(bid), {"name": b.name})
    return {"id": str(bid)}


@router.patch("/org/branches/{branch_id}")
async def rename_branch(branch_id: str, b: BranchIn, ctx: Ctx = Depends(require("manage_org"))):
    """Correct a branch's names or place. Its sales, stock and store links hang on its id."""
    name, name_ar = b.name.strip(), (b.name_ar or "").strip() or None
    if not name:
        raise HTTPException(422, {"en": "A branch needs a name.", "ar": "الفرع لازمه اسم."})
    async with db.transaction() as c:
        rows = await c.fetch("select id, name, name_ar from branches where org_id=$1", ctx.org_id)
        was = next((r for r in rows if str(r["id"]) == branch_id), None)
        if not was:
            raise HTTPException(404, "Branch not found")
        old, new = [{n for n in pair if n} for pair in ((was["name"], was["name_ar"]), (name, name_ar))]
        taken = {place_key(n) for r in rows if r is not was for n in (r["name"], r["name_ar"]) if n}
        # A clash that was there before is not this edit's doing, and renaming is the way out of it.
        if any(place_key(n) in taken for n in new - old):
            raise HTTPException(409, {"en": "Another branch already has this name. If they are the same place, merge them instead.",
                                      "ar": "في فرع ثاني بنفس الاسم. إذا هم نفس المكان، ادمجهم بدل هيك."})
        await c.execute("update branches set name=$3, name_ar=$4, city=$5, area=$6 where id=$1 and org_id=$2",
                        was["id"], ctx.org_id, name, name_ar, b.city, b.area)
        keys = {match_key(n) for n in new}
        # Files keep the old name: without this the next one would create the branch again.
        await _follow_name(c, ctx, [n for n in old if match_key(n) not in keys and place_key(n) not in taken], name)
        await c.execute("delete from cleaning_rules where org_id=$1 and column_kind='branch' and match_value=any($2::text[])", ctx.org_id, list(new))
    db.cache_clear()
    await db.audit(ctx.org_id, ctx.user.id, "branch.renamed", "branch", branch_id, {"from": was["name"], "to": name})
    return {"ok": True}


async def _follow_name(c, ctx: Ctx, names: list[str], to: str) -> None:
    """From now on a file that says one of these names means the branch called `to`."""
    await c.execute("update cleaning_rules set replace_value=$3 where org_id=$1 and column_kind='branch' and replace_value=any($2::text[])",
                    ctx.org_id, names, to)
    for alias in names:
        await c.execute("""insert into cleaning_rules(org_id,column_kind,match_value,replace_value,created_by)
                           values($1,'branch',$2,$3,$4)
                           on conflict (org_id,column_kind,match_value) do update set replace_value=excluded.replace_value""",
                        ctx.org_id, alias, to, ctx.user.id)


class MergeBranchIn(BaseModel):
    into: str

@router.post("/org/branches/{branch_id}/merge")
async def merge_branch(branch_id: str, body: MergeBranchIn, ctx: Ctx = Depends(require("manage_org"))):
    """يدمج فرعاً في فرع آخر ويحذف الأصل.

    ينشأ الفرع المكرّر لما يجي الملف باسم مختلف لنفس المكان
    ("Sweifieh" و"الصويفية")، فتظهر مبيعاته منقسمة على صفّين بالتقارير.
    بعد الدمج تنتقل كل المبيعات والموظفين والأهداف للفرع الهدف، ويُسجَّل
    الاسم القديم كقاعدة تنظيف حتى ما يتكرّر الإنشاء بالملفات الجاية.
    """
    if branch_id == body.into:
        raise HTTPException(422, "Cannot merge a branch into itself")
    src = await db.fetchrow("select id, name, name_ar from branches where id=$1 and org_id=$2", branch_id, ctx.org_id)
    dst = await db.fetchrow("select id, name, name_ar from branches where id=$1 and org_id=$2", body.into, ctx.org_id)
    if not src or not dst:
        raise HTTPException(404, "Branch not found")
    async with db.transaction() as c:
        if await linked_stores(c, ctx.org_id, branch_id) and await linked_stores(c, ctx.org_id, body.into):
            raise HTTPException(409, {
                "en": "Both branches are linked to a store in a connected system, so their stock would overwrite each other. "
                      "Merge only a branch that isn't linked to a store.",
                "ar": "الفرعين مربوطين بمتاجر من نظام متصل، ومخزون كل واحد رح يكتب فوق الثاني. ادمج بس فرع مش مربوط بمتجر."})
        await move_links(c, ctx.org_id, branch_id, body.into)
        moved_sales = await c.execute("update sales set branch_id=$2 where branch_id=$1 and org_id=$3", branch_id, body.into, ctx.org_id)
        moved_emps = await c.execute("update employees set branch_id=$2 where branch_id=$1 and org_id=$3", branch_id, body.into, ctx.org_id)
        # الأهداف: لا يمكن أن يوجد هدفان لنفس الفرع ونفس الشهر، فنحذف
        # هدف الفرع المصدر إذا الهدف موجود أصلاً بالفرع الهدف.
        await c.execute("""delete from goals g where g.org_id=$3 and g.branch_id=$1
                             and exists (select 1 from goals t where t.org_id=$3 and t.branch_id=$2
                                           and t.metric=g.metric and t.period_month=g.period_month)""",
                        branch_id, body.into, ctx.org_id)
        moved_goals = await c.execute("update goals set branch_id=$2 where branch_id=$1 and org_id=$3", branch_id, body.into, ctx.org_id)
        await c.execute("update purchases set branch_id=$2 where branch_id=$1 and org_id=$3", branch_id, body.into, ctx.org_id)
        await move_stock(c, ctx.org_id, branch_id, body.into)
        await c.execute("delete from branches where id=$1 and org_id=$2", branch_id, ctx.org_id)
        # قواعد التنظيف: كل شكل استُخدم للمصدر يتحوّل لاسم الهدف.
        # A made-up branch is not a spelling of anything, so it teaches no rule.
        aliases = {src["name"], src["name_ar"] or ""} - {""} if is_real(src) else set()
        await _follow_name(c, ctx, list(aliases), dst["name"])
    db.cache_clear()
    await db.audit(ctx.org_id, ctx.user.id, "branch.merged", "branch", branch_id,
                   {"from": src["name"], "to": dst["name"], "sales": _n(moved_sales), "employees": _n(moved_emps), "goals": _n(moved_goals)})
    return {"ok": True, "moved": {"sales": _n(moved_sales), "employees": _n(moved_emps), "goals": _n(moved_goals)}}


def _n(res) -> int:
    try:
        return int(str(res).split()[-1])
    except (ValueError, IndexError):
        return 0


@router.delete("/org/branches/{branch_id}")
async def delete_branch(branch_id: str, ctx: Ctx = Depends(require("manage_org"))):
    """يحذف فرعاً بشرط ألا يكون مرتبطاً بأي بيانات.

    الفرع اللي عليه مبيعات أو موظفين أو أهداف لا يُحذف — حذفه يضيّع
    أرقاماً أو يترك صفوفاً معلّقة. في هذه الحالة يُوجَّه المستخدم للدمج.
    """
    br = await db.fetchrow("select id, name from branches where id=$1 and org_id=$2", branch_id, ctx.org_id)
    if not br:
        raise HTTPException(404, "Branch not found")
    used = await db.fetchrow("""select (select count(*) from sales where branch_id=$1) sales,
                                       (select count(*) from employees where branch_id=$1) employees,
                                       (select count(*) from goals where branch_id=$1) goals,
                                       (select count(*) from purchases where branch_id=$1) purchases,
                                       (select count(distinct product_id) from (
                                            select product_id from inventory_levels where branch_id=$1 and quantity<>0
                                            union all select product_id from inventory_batches where branch_id=$1 and quantity<>0) x) stock""", branch_id)
    async with db.pool().acquire() as c:
        links = await linked_stores(c, ctx.org_id, branch_id)
    if links:
        # Its next receipt would have nowhere to go.
        raise HTTPException(409, {"en": "A store in a connected system is linked to this branch. Merge it into another branch instead, and the link moves with it.",
                                  "ar": "في محل من نظام مربوط مرتبط بهالفرع. ادمجه مع فرع ثاني، والربط بينتقل معه."})
    if used["stock"]:
        raise HTTPException(409, {"en": f"This branch still holds stock for {used['stock']} items. Merge it into another branch instead.",
                                  "ar": f"هالفرع لسا فيه مخزون لـ {used['stock']} صنف. ادمجه مع فرع ثاني."})
    if used["sales"] or used["employees"] or used["goals"] or used["purchases"]:
        raise HTTPException(409, {"en": f"This branch still has {used['sales']} sales, {used['purchases']} purchases, {used['employees']} employees "
                                        f"and {used['goals']} goals. Merge it into another branch instead.",
                                  "ar": f"هالفرع لسا عليه {used['sales']} عملية بيع و{used['purchases']} فاتورة شراء و{used['employees']} موظف "
                                        f"و{used['goals']} هدف. ادمجه مع فرع ثاني."})
    total = await db.fetchval("select count(*) from branches where org_id=$1", ctx.org_id)
    if total <= 1:
        raise HTTPException(409, {"en": "This is your only branch, so it stays.", "ar": "هذا فرعك الوحيد، فبضل."})
    await db.execute("delete from branches where id=$1 and org_id=$2", branch_id, ctx.org_id)
    db.cache_clear()
    await db.audit(ctx.org_id, ctx.user.id, "branch.deleted", "branch", branch_id, {"name": br["name"]})
    return {"ok": True}


@router.get("/team")
async def team(ctx: Ctx = Depends(require("view_finance"))):
    members = await db.fetch("""select m.id, m.role, m.created_at, u.email, p.full_name from memberships m join auth.users u on u.id=m.user_id
                                left join profiles p on p.id=m.user_id where m.org_id=$1 order by m.created_at""", ctx.org_id)
    invites = await db.fetch("select id,email,role,status,created_at,expires_at from invitations where org_id=$1 and status='pending' order by created_at desc", ctx.org_id)
    return {"members": members, "invites": invites, "my_role": ctx.role}


class InviteIn(BaseModel):
    email: str
    role: str = "manager"


@router.post("/team/invite")
async def invite(i: InviteIn, ctx: Ctx = Depends(require("manage_team"))):
    if i.role not in ("owner", "manager", "accountant", "cashier"):
        raise HTTPException(422, "Bad role")
    token = secrets.token_urlsafe(24)
    await db.execute("insert into invitations(org_id,email,role,token,invited_by) values($1,$2,$3,$4,$5)", ctx.org_id, i.email.lower().strip(), i.role, token, ctx.user.id)
    org = await db.fetchrow("select name, name_ar, locale from organizations where id=$1", ctx.org_id)
    loc = org["locale"] or "ar"
    ar = loc == "ar"
    link = f"{settings.web_url}/{loc}/invite/{token}"
    roles_ar = {"owner": "مالك", "manager": "مدير", "accountant": "محاسب", "cashier": "كاشير"}
    body = (f"<p>{html.escape(ctx.user.full_name or ctx.user.email)} " + (f"دعاك تنضم لـ <b>{html.escape(org['name_ar'] or org['name'])}</b> على إدراك كـ {roles_ar[i.role]}." if ar else
            f"invited you to join <b>{html.escape(org['name'])}</b> on Idrak as {i.role}.") + "</p>")
    res = await email.send(i.email, "دعوة للانضمام إلى إدراك" if ar else "You're invited to Idrak", email.layout("دعوة فريق" if ar else "Team invitation", body, loc, ("قبول الدعوة" if ar else "Accept invitation", link)))
    await db.audit(ctx.org_id, ctx.user.id, "team.invited", "invitation", i.email, {"role": i.role, "email_ok": res.get("ok")})
    return {"ok": True, "link": link, "email": res}


@router.get("/invitations/{token}")
async def get_invite(token: str):
    inv = await db.fetchrow("""select i.email, i.role, i.status, i.expires_at, o.name, o.name_ar from invitations i join organizations o on o.id=i.org_id where token=$1""", token)
    if not inv:
        raise HTTPException(404, "Invitation not found")
    return inv


@router.post("/invitations/{token}/accept")
async def accept_invite(token: str, user: User = Depends(current_user)):
    async with db.transaction() as c:
        inv = await c.fetchrow("select * from invitations where token=$1 and status='pending' and expires_at > now() for update", token)
        if not inv:
            raise HTTPException(404, {"en": "Invitation expired or already used", "ar": "الدعوة انتهت أو انستعملت من قبل."})
        if inv["email"].strip().casefold() != user.email.strip().casefold():
            raise HTTPException(403, {"en": "This invitation was sent to a different email address", "ar": "هالدعوة انبعتت لإيميل ثاني."})
        # The rule change_role keeps, kept here too: a link must not leave a business without an owner.
        team = await c.fetch("select user_id, role from memberships where org_id=$1 for update", inv["org_id"])
        owners = [str(m["user_id"]) for m in team if m["role"] == "owner"]
        if inv["role"] != "owner" and owners == [str(user.id)]:
            raise HTTPException(400, {"en": "Can't demote the last owner", "ar": "ما بصير تغيّر دور آخر مالك."})
        await c.execute("insert into memberships(org_id,user_id,role) values($1,$2,$3) on conflict (org_id,user_id) do update set role=excluded.role", inv["org_id"], user.id, inv["role"])
        await c.execute("update invitations set status='accepted' where id=$1", inv["id"])
        # One person, one way in: another invitation left open would let somebody back in after
        # they were removed, or give back a role that was taken from them.
        await c.execute("""update invitations set status='revoked'
                           where org_id=$1 and status='pending' and lower(trim(email))=lower(trim($2))""", inv["org_id"], inv["email"])
    db.cache_evict(("member", str(user.id), str(inv["org_id"])))
    await db.audit(inv["org_id"], user.id, "team.joined", "membership", user.id, {"role": inv["role"]})
    return {"org_id": inv["org_id"]}


async def _email_of(user_id) -> str | None:
    """Who a line of the audit log is about, kept as text: the membership may be gone when it is read."""
    return await db.fetchval("select email from auth.users where id=$1", user_id)


class RolePatch(BaseModel):
    role: str


@router.patch("/team/{membership_id}")
async def change_role(membership_id: str, p: RolePatch, ctx: Ctx = Depends(require("manage_team"))):
    if p.role not in ("owner", "manager", "accountant", "cashier"):
        raise HTTPException(422, "Bad role")
    async with db.transaction() as c:
        await c.fetch("select id from memberships where org_id=$1 for update", ctx.org_id)
        target = await c.fetchrow("select role, user_id from memberships where id=$1 and org_id=$2", membership_id, ctx.org_id)
        if not target:
            raise HTTPException(404, "Member not found")
        if target["role"] == "owner" and p.role != "owner":
            owners = await c.fetchval("select count(*) from memberships where org_id=$1 and role='owner'", ctx.org_id)
            if owners <= 1:
                raise HTTPException(400, {"en": "Can't demote the last owner", "ar": "ما بصير تغيّر دور آخر مالك."})
        await c.execute("update memberships set role=$3 where id=$1 and org_id=$2", membership_id, ctx.org_id, p.role)
    # إبطال ذاكرة الصلاحيات للمستخدم بعد تغيير الدور. بدونه يظلّ عاملاً
    # برتبته السابقة حتى 30 ثانية.
    db.cache_evict(("member", str(target["user_id"]), ctx.org_id))
    await db.audit(ctx.org_id, ctx.user.id, "team.role_changed", "membership", membership_id,
                   {"member": await _email_of(target["user_id"]), "from": target["role"], "to": p.role})
    return {"ok": True}


@router.delete("/team/{membership_id}")
async def remove_member(membership_id: str, ctx: Ctx = Depends(require("manage_team"))):
    # نفس نمط change_role أعلاه: نقفل كل عضويات المؤسسة ضمن معاملة واحدة
    # قبل القراءة والفحص والحذف. بدون القفل كان طلبان متزامنان لحذف آخر
    # مالكَين يمرّان كلاهما ويتركان المؤسسة بلا مالك.
    async with db.transaction() as c:
        await c.fetch("select id from memberships where org_id=$1 for update", ctx.org_id)
        target = await c.fetchrow(
            "select role, user_id from memberships where id=$1 and org_id=$2",
            membership_id, ctx.org_id)
        if not target:
            raise HTTPException(404, "Member not found")
        if target["role"] == "owner":
            owners = await c.fetchval(
                "select count(*) from memberships where org_id=$1 and role='owner'",
                ctx.org_id)
            if owners <= 1:
                raise HTTPException(400, {"en": "Can't remove the last owner", "ar": "ما بصير تشيل آخر مالك."})
        await c.execute(
            "delete from memberships where id=$1 and org_id=$2",
            membership_id, ctx.org_id)
    # إبطال ذاكرة الصلاحيات للمستخدم المحذوف. بدونه يظلّ قادراً على
    # استخدام رتبته السابقة حتى 30 ثانية (TTL في auth.py:89).
    db.cache_evict(("member", str(target["user_id"]), ctx.org_id))
    await db.audit(ctx.org_id, ctx.user.id, "team.removed", "membership", membership_id,
                   {"member": await _email_of(target["user_id"]), "role": target["role"]})
    return {"ok": True}


@router.delete("/team/invites/{invite_id}")
async def revoke_invite(invite_id: str, ctx: Ctx = Depends(require("manage_team"))):
    inv = await db.fetchrow("""update invitations set status='revoked' where id=$1 and org_id=$2 and status='pending'
                               returning email, role""", invite_id, ctx.org_id)
    if inv:
        await db.audit(ctx.org_id, ctx.user.id, "team.invite_revoked", "invitation", inv["email"], {"member": inv["email"], "role": inv["role"]})
    return {"ok": True}


@router.get("/notifications")
async def notifications(ctx: Ctx = Depends(org_ctx)):
    # What is told to the whole business comes from alerts and file cleaning, two
    # areas a cashier has no part in: they get what is addressed to them.
    rows = await db.fetch("select * from notifications where org_id=$1 and (user_id=$2 or (user_id is null and $3)) order by created_at desc limit 30",
                          ctx.org_id, ctx.user.id, ctx.can("view_finance"))
    return {"items": rows, "unread": sum(1 for r in rows if not r["read_at"])}


@router.post("/notifications/read")
async def read_all(ctx: Ctx = Depends(org_ctx)):
    await db.execute("update notifications set read_at=now() where org_id=$1 and (user_id=$2 or (user_id is null and $3)) and read_at is null",
                     ctx.org_id, ctx.user.id, ctx.can("view_finance"))
    return {"ok": True}


@router.get("/audit")
async def audit_log(ctx: Ctx = Depends(require("view_audit"))):
    # A connected till is checked every few minutes. Each check stays on record, but one that
    # changed nothing and failed nothing is not listed: within a day they filled all 200 rows
    # and no action by a person was left to see.
    return await db.fetch("""select a.*, p.full_name from audit_log a left join profiles p on p.id=a.user_id
                             where a.org_id=$1 and not (
                                 a.user_id is null and a.action='pos.sync' and a.details->>'trigger'='scheduled'
                                 and not exists (select 1 from jsonb_each_text(a.details) d where d.key<>'skipped' and d.value ~ '^([1-9][0-9]*|true)$'))
                             order by a.created_at desc limit 200""", ctx.org_id)
