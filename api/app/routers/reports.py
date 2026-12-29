import asyncio
import datetime as dt
import hashlib
import json
import re
import secrets
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
import html

from .. import db
from ..auth import Ctx, User, many_reads, require
from ..config import settings
from ..services import email
from ..services import insights as I
from ..services import reports as R
from ..services.reports.document import fmt_value, pick
from .whatsapp import public_base

router = APIRouter(prefix="/reports", tags=["reports"], dependencies=[Depends(many_reads)])
public_router = APIRouter(prefix="/public", tags=["public"])


async def build_summary(org_id: str, days: int, start: dt.date | None = None, end: dt.date | None = None) -> dict:
    dash = await I.dashboard(org_id, days, start=start, end=end)
    leaks = await I.leaks(org_id)
    reo = await I.reorder(org_id)
    org = await db.fetchrow("select name, name_ar, city from organizations where id=$1", org_id)
    comp = await I.compliance(org_id, 90)
    return {"org": org, "period_days": dash["range"]["days"], "dashboard": dash, "leaks": [{**x, "items": (x.get("items") or [])[:20]} for x in leaks[:6]], "reorder": {"total": reo["total"], "lines": reo["lines"], "critical": reo["critical"],
            "suppliers": [{"supplier": g["supplier"], "supplier_ar": g["supplier_ar"], "total": g["total"], "lines": len(g["lines"])} for g in reo["groups"][:6]]},
            "compliance": {"score": comp["score"], "issues": [{"en": i["en"], "ar": i["ar"], "count": i["count"]} for i in comp["issues"]]}}


@router.post("/digest")
async def send_digest(locale: str = "ar", ctx: Ctx = Depends(require("view_finance"))):
    s = await build_summary(ctx.org_id, 7)
    k, dlt = s["dashboard"]["kpis"], s["dashboard"]["deltas"]
    ar = locale == "ar"
    org_name = s["org"]["name_ar"] if ar and s["org"]["name_ar"] else s["org"]["name"]

    def arrow(v):
        return "" if v is None else (f"▲ {v:.1f}%" if v >= 0 else f"▼ {abs(v):.1f}%")
    kpi = lambda label, val, d: (f"<td style='padding:12px;border:1px solid #E2D6C3;border-radius:10px;width:33%'><div style='font-size:12px;color:#8A786A'>{label}</div>"
                                f"<div style='font-size:20px;font-weight:700;font-family:IBM Plex Mono,monospace'>{val}</div><div style='font-size:12px;color:{'#6B7A3A' if (d or 0) >= 0 else '#B3412E'}'>{arrow(d)}</div></td>")
    leaks_html = "".join(f"<li style='margin-bottom:8px'><b>{html.escape(l['title_ar'] if ar else l['title'])}</b></li>" for l in s["leaks"][:3])
    top = "".join(f"<li>{html.escape(p['name_ar'] if ar and p['name_ar'] else p['name'])} — {p['revenue']:,.0f} {'د.أ' if ar else 'JD'}</li>" for p in s["dashboard"]["top_products"][:5])
    body = (f"<p>{'هاد ملخص أسبوعك في' if ar else 'Here is your week at'} <b>{html.escape(org_name)}</b>.</p>"
            f"<table width='100%' cellspacing='6'><tr>{kpi('المبيعات' if ar else 'Revenue', f'{k['revenue']:,.0f}', dlt['revenue'])}"
            f"{kpi('الربح الإجمالي' if ar else 'Gross profit', f'{k['profit']:,.0f}', dlt['profit'])}{kpi('متوسط السلة' if ar else 'Avg basket', f'{k['basket']:.3f}', dlt['basket'])}</tr></table>"
            f"<h3 style='margin:22px 0 8px'>{'وين عم تخسر' if ar else 'Where you are losing money'}</h3><ul style='padding-inline-start:18px'>{leaks_html}</ul>"
            f"<h3 style='margin:22px 0 8px'>{'الأكثر مبيعاً' if ar else 'Best sellers'}</h3><ul style='padding-inline-start:18px'>{top}</ul>"
            f"<p>{'طلبيات مقترحة' if ar else 'Suggested reorders'}: <b>{s['reorder']['lines']}</b> ({s['reorder']['critical']} {'عاجلة' if ar else 'critical'})</p>")
    res = await email.send(ctx.user.email, ("ملخص إدراك الأسبوعي — " if ar else "Your Idrak weekly digest — ") + org_name,
                           email.layout("ملخصك الأسبوعي" if ar else "Your weekly digest", body, locale, ("افتح لوحة التحكم" if ar else "Open dashboard", f"{settings.web_url}/{locale}/app")))
    await db.audit(ctx.org_id, ctx.user.id, "digest.sent", "report", "weekly", {"ok": res.get("ok"), "error": res.get("error")})
    return {"ok": res.get("ok"), "email": res}


_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]+")


def _spec_or_404(report_id: str):
    spec = R.BY_ID.get(report_id)
    if spec is None:
        raise HTTPException(404, "No such report")
    return spec


async def _build(report_id: str, ctx: Ctx, *, period: str, start: dt.date | None, end: dt.date | None,
                 compare: str, branch_id: str | None, page: int, granularity: str, stock_view: str):
    spec = _spec_or_404(report_id)
    if not ctx.can(spec.permission):
        raise HTTPException(403, f"Your role ({ctx.role}) cannot open this report")
    if not spec.supports_branch:
        branch_id = None
    if not spec.supports_compare:
        compare = "none"
    f = await R.resolve(ctx.org_id, preset=period, start=start, end=end,
                        compare=compare, branch_id=branch_id)
    doc = await R.BUILDERS[report_id](ctx.org_id, f, page=page,
                                      granularity=granularity, stock_view=stock_view)
    return spec, f, doc


@router.get("/catalog")
async def catalog(ctx: Ctx = Depends(require("view_finance"))):
    org = await db.fetchrow("select name, name_ar, city, currency from organizations where id=$1", ctx.org_id)
    branches = await db.fetch("select id, name, name_ar from branches where org_id=$1 order by name", ctx.org_id)
    data_range = await db.fetchrow(
        "select min(amman_date(sold_at)) first_day, max(amman_date(sold_at)) last_day"
        " from sales where org_id=$1 and status='completed'", ctx.org_id)
    return {
        "org": org, "branches": branches, "data_range": data_range,
        "reports": [s.card() for s in R.SPECS if ctx.can(s.permission)],
    }


@router.get("/view/{report_id}")
async def view(report_id: str,
               period: str = "last_30",
               start: dt.date | None = None,
               end: dt.date | None = None,
               compare: str = "previous",
               branch_id: str | None = None,
               page: Annotated[int, Query(ge=1, le=500)] = 1,
               granularity: str = "day",
               stock_view: str = "all",
               ctx: Ctx = Depends(require("view_finance"))):
    _, _, doc = await _build(report_id, ctx, period=period, start=start, end=end, compare=compare,
                             branch_id=branch_id, page=page, granularity=granularity,
                             stock_view=stock_view)
    return doc.as_json()


@router.get("/export/{report_id}.{fmt}")
async def export(report_id: str, fmt: str,
                 period: str = "last_30",
                 start: dt.date | None = None,
                 end: dt.date | None = None,
                 compare: str = "previous",
                 branch_id: str | None = None,
                 granularity: str = "day",
                 stock_view: str = "all",
                 locale: str = "ar",
                 ctx: Ctx = Depends(require("view_finance"))):
    if fmt not in ("pdf", "xlsx", "csv"):
        raise HTTPException(404, "Unknown format")
    if locale not in ("ar", "en"):
        locale = "ar"
    body, media, pretty, f, _ = await _file(report_id, fmt, ctx, locale, period=period, start=start, end=end, compare=compare,
                                            branch_id=branch_id, granularity=granularity, stock_view=stock_view)
    await db.audit(ctx.org_id, ctx.user.id, "report.exported", "report", report_id,
                   {"format": fmt, "period": f.period.preset,
                    "start": f.period.start.isoformat(), "end": f.period.end.isoformat(),
                    "branch_id": f.branch_id, "locale": locale})
    return _download(body, media, pretty, "attachment")


def _download(body, media: str, pretty: str, how: str) -> Response:
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f"{how}; filename=\"{pretty}\"; filename*=UTF-8''{quote(pretty)}",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Robots-Tag": "noindex, nofollow",
    })


def _drawn(doc, fmt: str, locale: str) -> bytes:
    # The PDF and Excel libraries are slow to load: only the first file on a server waits for its own.
    if fmt == "pdf":
        from ..services.reports import render_pdf
        return render_pdf.to_pdf(doc, locale)
    from ..services.reports import render_sheets
    return (render_sheets.to_xlsx if fmt == "xlsx" else render_sheets.to_csv)(doc, locale)


_MEDIA = {"pdf": "application/pdf", "csv": "text/csv; charset=utf-8",
          "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


async def _file(report_id: str, fmt: str, ctx: Ctx, locale: str, *, granularity: str, stock_view: str, **asked):
    _, f, doc = await _build(report_id, ctx, page=1, granularity=granularity, stock_view=stock_view, **asked)
    await _widen_for_export(report_id, ctx.org_id, f, doc, granularity=granularity, stock_view=stock_view)

    body = await asyncio.to_thread(_drawn, doc, fmt, locale)

    stem = f"idrak-{_SAFE_NAME.sub('-', report_id)}-{f.period.start}_{f.period.end}"
    return body, _MEDIA[fmt], f"{stem}.{fmt}", f, doc


SENDS_A_DAY = 50
LINK_DAYS = 7
_EMAIL = re.compile(r"[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]{2,}")


class ShareIn(BaseModel):
    channel: Literal["email", "whatsapp"]
    to: list[str] = Field(default=[], max_length=5)
    note: str | None = Field(default=None, max_length=600)
    locale: Literal["ar", "en"] = "ar"
    period: str = "last_30"
    start: dt.date | None = None
    end: dt.date | None = None
    compare: str = "previous"
    branch_id: str | None = None
    granularity: str = "day"
    stock_view: str = "all"


def recipients(raw: list[str]) -> list[str]:
    to = list(dict.fromkeys(a.strip().lower() for a in raw if a.strip()))
    if not to or any(len(a) > 200 or not _EMAIL.fullmatch(a) for a in to):
        raise HTTPException(422, {"en": "Check the email address.", "ar": "تأكد من الإيميل."})
    return to


async def allow_sending(ctx: Ctx) -> None:
    n = await db.fetchval("""select count(*) from audit_log where org_id=$1 and action in ('report.sent','notification.sent')
                             and created_at > now() - interval '1 day'""", ctx.org_id)
    if n >= SENDS_A_DAY:
        raise HTTPException(429, {"en": "You reached today's sending limit. Try again tomorrow.", "ar": "وصلت حد الإرسال لليوم. جرّب بكرا."})


def _figures(doc, locale: str) -> list[tuple[str, str]]:
    return [(pick(k.label, locale), fmt_value(k.value, k.fmt, locale)) for k in doc.kpis if k.unavailable is None and k.value is not None][:6]


@router.post("/share/{report_id}")
async def share(report_id: str, body: ShareIn, request: Request, ctx: Ctx = Depends(require("view_finance"))):
    ar = body.locale == "ar"
    to = recipients(body.to) if body.channel == "email" else []
    await allow_sending(ctx)
    asked = {"period": body.period, "start": body.start, "end": body.end, "compare": body.compare, "branch_id": body.branch_id,
             "granularity": body.granularity, "stock_view": body.stock_view}
    note = (body.note or "").strip()
    org = await db.fetchrow("select name, name_ar from organizations where id=$1", ctx.org_id)
    shop = (org["name_ar"] if ar else None) or org["name"]
    if body.channel == "email":
        pdf, _, name, f, doc = await _file(report_id, "pdf", ctx, body.locale, **asked)
    else:
        _, f, doc = await _build(report_id, ctx, page=1, **asked)
    title, days = pick(doc.title, body.locale), f"{f.period.start:%d/%m/%Y} - {f.period.end:%d/%m/%Y}"
    figures = _figures(doc, body.locale)
    if body.channel == "email":
        table = "".join(f"<tr><td style='padding:8px 4px;border-bottom:1px solid #E2D6C3;color:#6B5A4C'>{html.escape(k)}</td>"
                        f"<td style='padding:8px 4px;border-bottom:1px solid #E2D6C3;font-weight:700;text-align:end'>{html.escape(v)}</td></tr>" for k, v in figures)
        res = await email.send(to, f"{title} - {shop}", email.layout(title, (
            f"<p><b>{html.escape(shop)}</b><br><span dir='ltr'>{days}</span></p>" + (f"<p>{html.escape(note)}</p>" if note else "")
            + f"<table style='width:100%;border-collapse:collapse;font-size:14px'>{table}</table>"
            + f"<p>{'التقرير كامل بالملف المرفق.' if ar else 'The full report is attached.'}</p>"), body.locale),
            reply_to=ctx.user.email, files=[(name, bytes(pdf))])
        await db.audit(ctx.org_id, ctx.user.id, "report.sent", "report", report_id, {"channel": "email", "to": to, "ok": res.get("ok"), "error": res.get("error")})
        if not res.get("ok"):
            raise HTTPException(502, {"en": "The email didn't go out. Try again in a minute.", "ar": "الإيميل ما انبعت. جرّب بعد دقيقة."})
        return {"ok": True, "to": res.get("delivered_to") or to}
    token = secrets.token_urlsafe(32)
    kept = {**{k: v for k, v in asked.items() if k not in ("period", "start", "end")}, "period": "custom",
            "start": f.period.start.isoformat(), "end": f.period.end.isoformat(), "locale": body.locale}
    await db.execute("delete from report_shares where expires_at < now()")
    await db.execute(f"""insert into report_shares(token_hash,org_id,user_id,report_id,params,expires_at)
                         values($1,$2,$3,$4,$5,now() + interval '{LINK_DAYS} days')""", _hash(token), ctx.org_id, ctx.user.id, report_id, kept)
    url = f"{public_base(request)}/public/report/{token}"
    text = "\n".join([f"*{title}*", shop, days, "", *(f"• {k}: {v}" for k, v in figures), *(["", note] if note else []), "",
                      f"{'التقرير كامل (الرابط شغّال 7 أيام):' if ar else 'Full report (the link works for 7 days):'}", url])
    await db.audit(ctx.org_id, ctx.user.id, "report.sent", "report", report_id, {"channel": "whatsapp"})
    return {"ok": True, "text": text}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@db.cached(600, most=20)
async def _shared_pdf(org_id: str, user_id: str, email_address: str, role: str, report_id: str, locale: str, asked: str):
    """Anyone with the link can open it again and again: drawn once, then once more only if the shop's data changed."""
    p = json.loads(asked)
    p["start"], p["end"] = dt.date.fromisoformat(p["start"]), dt.date.fromisoformat(p["end"])
    body, media, name, _, _ = await _file(report_id, "pdf", Ctx(User(user_id, email_address, None, False), org_id, role), locale, **p)
    return bytes(body), media, name


@public_router.get("/report/{token}")
async def shared(token: str):
    row = await db.fetchrow("""select s.*, m.role, u.email from report_shares s join memberships m on m.org_id=s.org_id and m.user_id=s.user_id
                               join auth.users u on u.id=s.user_id where s.token_hash=$1 and s.expires_at > now()""", _hash(token))
    ctx = row and Ctx(User(str(row["user_id"]), row["email"] or "", None, False), str(row["org_id"]), row["role"])
    if not ctx or not ctx.can("view_finance"):
        return HTMLResponse("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Idrak</title>"
                            "<body style='font-family:sans-serif;background:#F6F0E6;color:#2B211A;display:grid;place-content:center;min-height:90vh;text-align:center'>"
                            "<h1 style='font-size:22px'>الرابط انتهى أو ما عاد شغّال</h1><p>This link has expired. Ask for a new one.</p>", status_code=404)
    p = dict(row["params"])
    locale = p.pop("locale", "ar")
    body, media, name = await _shared_pdf(ctx.org_id, ctx.user.id, ctx.user.email, ctx.role, row["report_id"], locale, json.dumps(p, sort_keys=True))
    return _download(body, media, name, "inline")


EXPORT_ROW_CAP = 5000


async def _widen_for_export(report_id: str, org_id: str, f, doc, *, granularity: str, stock_view: str) -> None:
    from ..services.reports import queries as Q
    from ..services.reports.builders import _bilingual_rows, _name

    if report_id in ("sales_performance", "profitability"):
        order = "profit" if report_id == "profitability" else "revenue"
        total = await Q.products_count(org_id, f.period.start, f.period.end, f.branch_id)
        rows = await Q.products(org_id, f.period.start, f.period.end, f.branch_id,
                                limit=EXPORT_ROW_CAP, offset=0, order=order)
        section = next((s for s in doc.sections if s.key in ("products", "by_product")), None)
        if section and section.table:
            section.table.rows = [{**r, "category_label": _name(r, "category", "category_ar")}
                                  for r in _bilingual_rows(rows)]
            section.table.total = total
            section.table.page = 1
            section.table.page_size = None
            if total > len(rows):
                doc.notes.append({
                    "en": f"This export holds the first {len(rows):,} of {total:,} products, "
                          f"ordered by {'gross profit' if order == 'profit' else 'net sales'}.",
                    "ar": f"هذا الملف يحتوي أول {len(rows):,} صنف من {total:,}، مرتبة حسب "
                          f"{'إجمالي الربح' if order == 'profit' else 'صافي المبيعات'}.",
                })
    elif report_id == "inventory":
        view = stock_view if stock_view in ("all", "low", "out", "value") else "all"
        total = await Q.inventory_count(org_id, f.branch_id, view)
        rows = await Q.inventory_lines(org_id, f.branch_id, view, EXPORT_ROW_CAP, 0)
        section = next((s for s in doc.sections if s.key == "stock"), None)
        if section and section.table:
            section.table.rows = [{**r, "branch_label": _name(r, "branch", "branch_ar")}
                                  for r in _bilingual_rows(rows)]
            section.table.total = total
            section.table.page = 1
            section.table.page_size = None
            if total > len(rows):
                doc.notes.append({
                    "en": f"This export holds the first {len(rows):,} of {total:,} stock lines, "
                          f"highest value first.",
                    "ar": f"هذا الملف يحتوي أول {len(rows):,} سطر مخزون من {total:,}، الأعلى قيمة أولاً.",
                })
