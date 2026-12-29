import asyncio
import datetime as dt
import html

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import db
from ..auth import Ctx, many_reads, require
from ..services import alerts as alerts_service
from ..services import cashier, email, whatsapp
from ..services import insights as I
from ..services import salesnet as N
from ..services.alerts import evaluate as _evaluate

router = APIRouter(tags=["insights"], dependencies=[Depends(many_reads)])

_TIED_UP = ("dead_stock", "expiring")
_NOT_MONTHLY = _TIED_UP + ("shrinkage",)


@router.get("/insights/dashboard")
async def dashboard(days: int = 30, branch_id: str | None = None, start: dt.date | None = None, end: dt.date | None = None,
                    ctx: Ctx = Depends(require("view_dashboard"))):
    d = await I.dashboard(ctx.org_id, max(7, min(days, 365)), branch_id, start, end)
    return d if ctx.can("view_finance") else cashier.dashboard(d)


@router.get("/insights/leaks")
async def leaks(ctx: Ctx = Depends(require("view_finance"))):
    items = await I.leaks(ctx.org_id)
    return {"items": items,
            "checked": bool(items) or await db.fetchval("select exists(select 1 from sales where org_id=$1)", ctx.org_id),
            "total_monthly": round(sum(i["amount_jod"] or 0 for i in items if i["kind"] not in _NOT_MONTHLY), 2),
            "tied_up": round(sum(i["amount_jod"] or 0 for i in items if i["kind"] in _TIED_UP), 2)}


@router.get("/insights/forecast")
async def forecast(product_id: str | None = None, category_id: str | None = None, horizon: int = 120, branch_id: str | None = None,
                   ctx: Ctx = Depends(require("view_finance"))):
    res, movers, products, categories = await asyncio.gather(
        I.forecast(ctx.org_id, product_id, category_id, max(14, min(horizon, 200)), branch_id),
        I.ramadan_movers(ctx.org_id),
        db.fetch("select id, name, name_ar from products where org_id=$1 and is_active order by name", ctx.org_id),
        db.fetch("select id, name, name_ar from categories where org_id=$1 order by name", ctx.org_id))
    return {**res, "ramadan_movers": movers, "products": products, "categories": categories}


@router.get("/insights/reorder")
async def reorder(cover_days: int = 14, branch_id: str | None = None, ctx: Ctx = Depends(require("view_finance"))):
    return await I.reorder(ctx.org_id, max(1, min(cover_days, 90)), branch_id)


class POLine(BaseModel):
    product_id: str
    branch_id: str
    quantity: float


class POIn(BaseModel):
    supplier_id: str
    lines: list[POLine]
    note: str | None = None
    send_email: bool = True
    whatsapp: bool = False
    locale: str = "ar"


@router.post("/insights/reorder/send")
async def send_po(p: POIn, ctx: Ctx = Depends(require("send_supplier_email"))):
    sup = await db.fetchrow("select * from suppliers where id=$1 and org_id=$2", p.supplier_id, ctx.org_id)
    if not sup:
        raise HTTPException(404, "Supplier not found")
    requested_bids = {l.branch_id for l in p.lines}
    if requested_bids:
        owned = {r["id"] for r in await db.fetch(
            "select id from branches where org_id=$1 and id = any($2::uuid[])",
            ctx.org_id, list(requested_bids))}
        unknown = requested_bids - {str(b) for b in owned}
        if unknown:
            raise HTTPException(404, "Branch not found")
    org = await db.fetchrow("select name, name_ar from organizations where id=$1", ctx.org_id)
    by_branch: dict[str, list[POLine]] = {}
    for l in p.lines:
        by_branch.setdefault(l.branch_id, []).append(l)
    pos = []
    for bid, lines in by_branch.items():
        n = await db.fetchval("select count(*) from purchases where org_id=$1", ctx.org_id)
        po_number = f"PO-{dt.date.today().year}-{n + 1:05d}"
        async with db.transaction() as c:
            pid = await c.fetchval("insert into purchases(org_id,branch_id,supplier_id,po_number,status,notes) values($1,$2,$3,$4,'sent',$5) returning id",
                                   ctx.org_id, bid, p.supplier_id, po_number, p.note)
            total = 0.0
            rows = []
            for l in lines:
                pr = await c.fetchrow("select name, name_ar, cost from products where id=$1 and org_id=$2", l.product_id, ctx.org_id)
                if not pr:
                    raise HTTPException(404, "Product not found")
                lt = round(l.quantity * float(pr["cost"]), 3)
                total += lt
                rows.append((pr, l.quantity, lt))
                await c.execute("insert into purchase_items(org_id,purchase_id,product_id,quantity,unit_cost,line_total) values($1,$2,$3,$4,$5,$6)",
                                ctx.org_id, pid, l.product_id, l.quantity, pr["cost"], lt)
            await c.execute("update purchases set total=$2 where id=$1", pid, round(total, 3))
        branch = await db.fetchrow("select name, name_ar from branches where id=$1 and org_id=$2", bid, ctx.org_id)
        ar = p.locale == "ar"
        table = "".join(f"<tr><td style='padding:6px 8px;border-bottom:1px solid #E2D6C3'>{html.escape(pr['name_ar'] if ar and pr['name_ar'] else pr['name'])}</td>"
                        f"<td style='padding:6px 8px;border-bottom:1px solid #E2D6C3;text-align:center'>{q:g}</td></tr>" for pr, q, lt in rows)
        body = (f"<p>{'مرحبا' if ar else 'Hello'} {html.escape(sup['contact_name'] or '')},</p><p>"
                + (f"نرجو تجهيز الطلبية التالية لفرع <b>{html.escape(branch['name_ar'] or branch['name'])}</b> — {html.escape(org['name_ar'] or org['name'])}:" if ar else
                   f"Please prepare the following order for our <b>{html.escape(branch['name'])}</b> branch — {html.escape(org['name'])}:") + "</p>"
                + f"<table style='border-collapse:collapse;width:100%;font-size:14px'><tr><th style='text-align:start;padding:6px 8px'>{'الصنف' if ar else 'Item'}</th>"
                f"<th style='padding:6px 8px'>{'الكمية' if ar else 'Qty'}</th></tr>{table}</table>"
                + (f"<p>{html.escape(p.note)}</p>" if p.note else "") + f"<p>{'رقم الطلبية' if ar else 'PO number'}: <b>{po_number}</b></p>")
        text = "\n".join([
            f"{'مرحبا' if ar else 'Hello'} {sup['contact_name'] or ''}".rstrip() + ("،" if ar else ","),
            (f"بدنا نطلب لفرع {branch['name_ar'] or branch['name']} - {org['name_ar'] or org['name']}:" if ar else
             f"We'd like to order for our {branch['name']} branch, {org['name']}:"),
            "", *(f"• {pr['name_ar'] if ar and pr['name_ar'] else pr['name']} × {q:g}" for pr, q, _ in rows),
            *(["", p.note] if p.note else []), "", f"{'رقم الطلبية' if ar else 'Order number'}: {po_number}"])
        res = {"ok": False, "error": "not sent"}
        if p.send_email and not p.whatsapp and sup["email"]:
            res = await email.send(sup["email"], f"{'طلبية' if ar else 'Purchase order'} {po_number} — {org['name_ar'] if ar else org['name']}",
                                   email.layout(f"{'طلبية' if ar else 'Purchase order'} {po_number}", body, p.locale), reply_to=ctx.user.email)
            if res.get("ok"):
                await db.execute("update purchases set emailed_at=now() where id=$1", pid)
        if p.whatsapp:
            await db.audit(ctx.org_id, ctx.user.id, "purchase.whatsapp", "purchase", str(pid), {"supplier": sup["name"]})
        else:
            await db.audit(ctx.org_id, ctx.user.id, "purchase.emailed", "purchase", str(pid), {"supplier": sup["name"], "email_ok": res.get("ok"), "error": res.get("error")})
        pos.append({"id": str(pid), "po_number": po_number, "total": round(total, 3), "email": res, "branch": branch["name"], "branch_ar": branch["name_ar"],
                    "text": text, "whatsapp_url": whatsapp.link(text, sup["phone"])})
    return {"ok": True, "purchase_orders": pos}


@router.get("/insights/customers")
async def customers(ctx: Ctx = Depends(require("view_dashboard"))):
    d = await I.rfm(ctx.org_id)
    return {k: d[k] for k in ("segments", "coverage")}


@router.get("/compliance")
async def compliance(days: int = 90, ctx: Ctx = Depends(require("view_finance"))):
    return await I.compliance(ctx.org_id, max(7, min(days, 365)))


@router.get("/goals")
async def goals(ctx: Ctx = Depends(require("view_finance"))):
    end = await I.window_end(ctx.org_id)
    rows = await db.fetch(f"""select g.id, g.branch_id, b.name branch, b.name_ar branch_ar, g.metric, g.period_month, g.target,
        (select coalesce(sum({N.NET_SALE}*{N.SIGN}),0) from sales s where s.branch_id=g.branch_id and s.org_id=g.org_id and {N.COUNTED}
           and date_trunc('month', amman_date(s.sold_at)) = g.period_month and amman_date(s.sold_at) <= $2) actual,
        (select coalesce(sum({N.NET_SALE}*{N.SIGN}),0) from sales s where s.branch_id=g.branch_id and s.org_id=g.org_id and {N.COUNTED}
           and amman_date(s.sold_at) = amman_date(now())) today_so_far
        from goals g left join branches b on b.id=g.branch_id and b.org_id=g.org_id where g.org_id=$1 order by g.period_month desc, b.name""", ctx.org_id, end)
    for g in rows:
        so_far = g.pop("today_so_far")
        this_month = str(g["period_month"])[:7] == end.isoformat()[:7]
        g["pace"] = I.month_pace(g["actual"], so_far, end) if this_month else g["actual"]
    return rows


class GoalIn(BaseModel):
    branch_id: str
    period_month: str
    target: float


@router.post("/goals")
async def add_goal(g: GoalIn, ctx: Ctx = Depends(require("manage_alerts"))):
    m = dt.date.fromisoformat(g.period_month[:7] + "-01")
    owned = await db.fetchval(
        "select 1 from branches where id=$1 and org_id=$2", g.branch_id, ctx.org_id)
    if not owned:
        raise HTTPException(404, "Branch not found")
    await db.execute("delete from goals where org_id=$1 and branch_id=$2 and period_month=$3", ctx.org_id, g.branch_id, m)
    await db.execute("insert into goals(org_id,branch_id,metric,period_month,target) values($1,$2,'revenue',$3,$4)", ctx.org_id, g.branch_id, m, g.target)
    return {"ok": True}


@router.get("/alerts")
async def alerts(ctx: Ctx = Depends(require("view_finance"))):
    rules = await db.fetch("select * from alert_rules where org_id=$1 order by created_at", ctx.org_id)
    await I.data_end(ctx.org_id)
    return list(await asyncio.gather(*(_evaluate(ctx.org_id, r) for r in rules)))


class AlertIn(BaseModel):
    name: str
    metric: str
    operator: str = ">"
    threshold: float
    channel: str = "in_app"
    phone: str | None = None


@router.post("/alerts")
async def add_alert(a: AlertIn, ctx: Ctx = Depends(require("manage_alerts"))):
    wanted = set(a.channel.split(","))
    if not wanted <= {"in_app", "email", "whatsapp"}:
        raise HTTPException(422, "Unknown channel")
    phone = whatsapp.number(a.phone) if "whatsapp" in wanted else None
    if "whatsapp" in wanted and not phone:
        raise HTTPException(422, {"en": "The phone number is not complete.", "ar": "رقم التلفون مش كامل."})
    if "whatsapp" in wanted and not await whatsapp.connection(ctx.org_id):
        raise HTTPException(409, {"en": "Connect WhatsApp first.", "ar": "اربط واتساب أولاً."})
    channel = ",".join(c for c in ("email", "whatsapp") if c in wanted) or "in_app"
    await db.execute("insert into alert_rules(org_id,name,metric,operator,threshold,channel,phone,created_by) values($1,$2,$3,$4,$5,$6,$7,$8)",
                     ctx.org_id, a.name, a.metric, a.operator, a.threshold, channel, phone and f"+{phone}", ctx.user.id)
    await db.audit(ctx.org_id, ctx.user.id, "alert.created", "alert", a.name)
    return {"ok": True}


@router.patch("/alerts/{aid}")
async def toggle_alert(aid: str, body: dict, ctx: Ctx = Depends(require("manage_alerts"))):
    await db.execute("update alert_rules set is_active=$3 where id=$1 and org_id=$2", aid, ctx.org_id, bool(body.get("is_active")))
    return {"ok": True}


@router.delete("/alerts/{aid}")
async def del_alert(aid: str, ctx: Ctx = Depends(require("manage_alerts"))):
    await db.execute("delete from alert_rules where id=$1 and org_id=$2", aid, ctx.org_id)
    return {"ok": True}


@router.post("/alerts/run")
async def run_alerts(locale: str = "ar", ctx: Ctx = Depends(require("manage_alerts"))):
    return {"fired": await alerts_service.run_now(ctx.org_id, "en" if locale == "en" else "ar")}
