import datetime as dt
import re
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
import html

from .. import db
from ..auth import Ctx, require
from ..config import settings
from ..services import email
from ..services import insights as I
from ..services import reports as R
from ..services.reports import render_pdf, render_sheets

router = APIRouter(prefix="/reports", tags=["reports"])


async def build_summary(org_id: str, days: int, start: dt.date | None = None, end: dt.date | None = None) -> dict:
    dash = await I.dashboard(org_id, days, start=start, end=end)
    leaks = await I.leaks(org_id)
    reo = await I.reorder(org_id)
    org = await db.fetchrow("select name, name_ar, city, tax_number from organizations where id=$1", org_id)
    comp = await I.compliance(org_id, 90)
    return {"org": org, "period_days": dash["range"]["days"], "dashboard": dash, "leaks": leaks[:6], "reorder": {"total": reo["total"], "lines": reo["lines"], "critical": reo["critical"],
            "suppliers": [{"supplier": g["supplier"], "supplier_ar": g["supplier_ar"], "total": g["total"], "lines": len(g["lines"])} for g in reo["groups"][:6]]},
            "compliance": {"score": comp["score"], "issues": [{"en": i["en"], "ar": i["ar"], "count": i["count"]} for i in comp["issues"]]}}


@router.get("/summary")
async def summary(days: int = 7, start: dt.date | None = None, end: dt.date | None = None,
                  ctx: Ctx = Depends(require("view_dashboard"))):
    # نطاق صريح (start/end) يغلب days — نفس منطق لوحة التحكم: صاحب العمل
    # بيسأل "شو صار بين ١ و١٥ أيلول؟" ومو لازم نجيبره على 7/30 يوم بس.
    await db.audit(ctx.org_id, ctx.user.id, "report.viewed", "report",
                   f"{start}..{end}" if start and end else f"{days}d")
    return await build_summary(ctx.org_id, max(7, min(days, 90)), start, end)


@router.post("/digest")
async def send_digest(locale: str = "ar", ctx: Ctx = Depends(require("view_dashboard"))):
    s = await build_summary(ctx.org_id, 7)
    k, dlt = s["dashboard"]["kpis"], s["dashboard"]["deltas"]
    ar = locale == "ar"
    org_name = s["org"]["name_ar"] if ar and s["org"]["name_ar"] else s["org"]["name"]

    def arrow(v):
        return "" if v is None else (f"▲ {v:.1f}%" if v >= 0 else f"▼ {abs(v):.1f}%")
    kpi = lambda label, val, d: (f"<td style='padding:12px;border:1px solid #E2D6C3;border-radius:10px;width:33%'><div style='font-size:12px;color:#8A786A'>{label}</div>"
                                f"<div style='font-size:20px;font-weight:700;font-family:IBM Plex Mono,monospace'>{val}</div><div style='font-size:12px;color:{'#6B7A3A' if (d or 0) >= 0 else '#B3412E'}'>{arrow(d)}</div></td>")
    # نهرّب أسماء التسريبات والمنتجات لأنها تأتي من جداول مرفوعة بواسطة
    # المستخدم (أسماء منتجات، عناوين تسريبات). كل مواقع الاستدعاء الأخرى
    # في هذا المسار تهرّب أصلاً — هذان الموقعان كانا الاستثناء الوحيد.
    leaks_html = "".join(f"<li style='margin-bottom:8px'><b>{html.escape(l['title_ar'] if ar else l['title'])}</b></li>" for l in s["leaks"][:3])
    top = "".join(f"<li>{html.escape(p['name_ar'] if ar and p['name_ar'] else p['name'])} — {p['revenue']:,.0f} {'د.أ' if ar else 'JD'}</li>" for p in s["dashboard"]["top_products"][:5])
    body = (f"<p>{'هاد ملخص أسبوعك في' if ar else 'Here is your week at'} <b>{org_name}</b>.</p>"
            f"<table width='100%' cellspacing='6'><tr>{kpi('المبيعات' if ar else 'Revenue', f'{k['revenue']:,.0f}', dlt['revenue'])}"
            f"{kpi('الربح الإجمالي' if ar else 'Gross profit', f'{k['profit']:,.0f}', dlt['profit'])}{kpi('متوسط السلة' if ar else 'Avg basket', f'{k['basket']:.3f}', dlt['basket'])}</tr></table>"
            f"<h3 style='margin:22px 0 8px'>{'وين عم تخسر' if ar else 'Where you are losing money'}</h3><ul style='padding-inline-start:18px'>{leaks_html}</ul>"
            f"<h3 style='margin:22px 0 8px'>{'الأكثر مبيعاً' if ar else 'Best sellers'}</h3><ul style='padding-inline-start:18px'>{top}</ul>"
            f"<p>{'طلبيات مقترحة' if ar else 'Suggested reorders'}: <b>{s['reorder']['lines']}</b> ({s['reorder']['critical']} {'عاجلة' if ar else 'critical'})</p>")
    res = await email.send(ctx.user.email, ("ملخص إدراك الأسبوعي — " if ar else "Your Idrak weekly digest — ") + org_name,
                           email.layout("ملخصك الأسبوعي" if ar else "Your weekly digest", body, locale, ("افتح لوحة التحكم" if ar else "Open dashboard", f"{settings.web_url}/{locale}/app")))
    await db.audit(ctx.org_id, ctx.user.id, "digest.sent", "report", "weekly", {"ok": res.get("ok"), "error": res.get("error")})
    return {"ok": res.get("ok"), "email": res}


# ── Reports Centre ───────────────────────────────────────────────────────────
#
# Three endpoints serve all ten reports: the catalogue of cards, one report's
# document, and that same document as a file. The catalogue carries no figures
# at all — opening the centre must not run ten reports' worth of SQL.
#
# Every one of them is behind `require(...)`, in the API and not in the UI, and
# the export endpoint repeats the check: a role that cannot read a report must
# not be able to download it by asking for the file directly. The organisation
# comes from the signed session's X-Org-Id and the branch is read back from
# that organisation's own branches, so editing the URL reaches nobody else's
# business.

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
async def catalog(ctx: Ctx = Depends(require("view_dashboard"))):
    """The cards shown on the centre's front page. No report is run here."""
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
               full: bool = False,
               ctx: Ctx = Depends(require("view_dashboard"))):
    """`full` is for printing: the paged table comes with every row, as in an export."""
    _, f, doc = await _build(report_id, ctx, period=period, start=start, end=end, compare=compare,
                             branch_id=branch_id, page=page, granularity=granularity,
                             stock_view=stock_view)
    if full:
        await _widen_for_export(report_id, ctx.org_id, f, doc, granularity=granularity, stock_view=stock_view)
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
                 ctx: Ctx = Depends(require("view_dashboard"))):
    """The report as a file. Same document, same figures, three containers.

    An export is NOT paged: a spreadsheet of the first fifty rows would be a
    trap. The row cap below is what keeps one download from reading a whole
    sales history into memory, and the document says when it bit.
    """
    if fmt not in ("pdf", "xlsx", "csv"):
        raise HTTPException(404, "Unknown format")
    if locale not in ("ar", "en"):
        locale = "ar"
    spec, f, doc = await _build(report_id, ctx, period=period, start=start, end=end, compare=compare,
                                branch_id=branch_id, page=1, granularity=granularity,
                                stock_view=stock_view)
    await _widen_for_export(report_id, ctx.org_id, f, doc, granularity=granularity, stock_view=stock_view)

    if fmt == "pdf":
        body, media = render_pdf.to_pdf(doc, locale), "application/pdf"
    elif fmt == "xlsx":
        body = render_sheets.to_xlsx(doc, locale)
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        body, media = render_sheets.to_csv(doc, locale), "text/csv; charset=utf-8"

    await db.audit(ctx.org_id, ctx.user.id, "report.exported", "report", report_id,
                   {"format": fmt, "period": f.period.preset,
                    "start": f.period.start.isoformat(), "end": f.period.end.isoformat(),
                    "branch_id": f.branch_id, "locale": locale})

    stem = f"idrak-{_SAFE_NAME.sub('-', report_id)}-{f.period.start}_{f.period.end}"
    pretty = f"{stem}.{fmt}"
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f"attachment; filename=\"{pretty}\"; filename*=UTF-8''{quote(pretty)}",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


# How many detail rows one exported table may carry. Well past what a merchant
# reads, well short of what would make a download hold a whole history.
EXPORT_ROW_CAP = 5000


async def _widen_for_export(report_id: str, org_id: str, f, doc, *, granularity: str, stock_view: str) -> None:
    """Refill the paged table with every row the cap allows.

    Only the one table a report pages is refetched; everything else in the
    document is already complete and is left exactly as the screen has it, so
    the file and the screen still agree figure for figure.
    """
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
