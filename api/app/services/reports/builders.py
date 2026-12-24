"""The ten reports.

Each builder returns a `Document`: the same object the screen renders, the PDF
prints and the spreadsheet writes. A builder's only job is to ask the shared
queries for figures and arrange them; it never re-derives revenue, profit,
discounts or returns, and it never turns a missing figure into a zero. Where a
metric cannot be computed from what IDRAK holds, the builder records it with
`add_unavailable(...)` and the renderers print the reason in its place.
"""

from __future__ import annotations

import asyncio
import datetime as dt

from ... import db
from .. import insights as I
from .. import salesnet as N
from . import queries as Q
from .document import Chart, Col, Document, Kpi, Section, Table, t
from .filters import Filters, delta_pct
from .registry import BY_ID

PAGE_SIZE = 50

# The sentence that keeps "gross profit" from being read as "profit".
GROSS_PROFIT_NOTE = t(
    "Profit here is GROSS profit: net sales minus the cost of the goods sold. "
    "IDRAK holds no record of rent, wages, utilities or tax, so this is not an "
    "accounting net profit.",
    "الربح هنا ربح إجمالي: صافي المبيعات ناقص تكلفة البضاعة المباعة. إدراك لا "
    "يحتفظ ببيانات الإيجار والرواتب والمصاريف والضرائب، فهذا ليس صافي ربح محاسبي.")

# One definition of net sales, printed on every report that shows the figure.
NET_SALES_NOTE = t(
    "Net sales are after discounts and returns and BEFORE sales tax. Tax is collected for "
    "the state, and delivery charges are shown apart, so neither is counted as sales.",
    "صافي المبيعات بعد الخصومات والمرتجعات وقبل ضريبة المبيعات. الضريبة تُحصَّل لصالح "
    "الدولة، ورسوم التوصيل تظهر وحدها، فلا تُحسب أي منهما ضمن المبيعات.")

RETURNS_NOTE = t(
    "Net figures are after returns. A return is recorded as its own document, "
    "so it is subtracted once and never twice.",
    "الأرقام الصافية بعد المرتجعات. المرتجع مسجّل كمستند مستقل، فيُخصم مرة واحدة فقط.")

def _cost_coverage_note(cur: dict) -> dict | None:
    """Say it wherever profit is shown, not only in the profitability report.

    A link to a platform that keeps no cost of goods — WooCommerce core keeps
    none — brings sales whose profit equals their revenue because nobody
    recorded the cost, not because the sale was pure margin. Those lines are left
    out of profit and margin; this says how much of the business that is.
    """
    without = cur.get("lines_without_cost") or 0
    lines = cur.get("cost_lines") or 0
    if not without or not lines:
        return None
    pct = 100 * without / lines
    revenue = float(cur.get("revenue_without_cost") or 0)
    if without >= lines:
        return t(f"No cost is recorded for anything sold in this period, so profit and margin cannot be "
                 f"worked out and are left blank. Add product costs to see them. Net sales are exact.",
                 f"لا توجد تكلفة مسجّلة لأي صنف بيع في هذه الفترة، لذلك لا يمكن حساب الربح والهامش "
                 f"وتُركا فارغين. أضف تكلفة الأصناف لتظهر. صافي المبيعات دقيق.")
    return t(f"Profit and margin cover only the sales whose cost is recorded. {without:,} of {lines:,} sale "
             f"lines ({pct:.1f}%, JD {revenue:,.0f} of sales) carry no cost and are left out of both. "
             f"Net sales are exact.",
             f"الربح والهامش يغطيان فقط المبيعات التي لها تكلفة مسجّلة. {without:,} من {lines:,} سطر بيع "
             f"({pct:.1f}%، بقيمة {revenue:,.0f} د.أ) بلا تكلفة ولم تدخل في الحساب. صافي المبيعات دقيق.")


HISTORICAL_COST_NOTE = t(
    "Cost of goods uses the cost recorded on each sale line at the time of sale, "
    "not today's catalogue cost.",
    "تكلفة البضاعة مأخوذة من التكلفة المسجّلة على كل سطر بيع وقت البيع، لا من تكلفة الصنف الحالية.")


# The same words the Sales screen uses, so a merchant reading both sees one
# vocabulary rather than the raw column values.
PAYMENT_LABELS = {
    "cash": t("Cash", "كاش"), "card": t("Card", "بطاقة"), "cliq": t("CliQ", "كليك"),
    "wallet": t("E-wallet", "محفظة إلكترونية"), "credit": t("On account", "دين"),
    "online": t("Online", "أونلاين"), "other": t("Not recorded", "غير مسجّلة"),
    "mixed": t("Split payment", "أكثر من طريقة"), "check": t("Cheque", "شيك"), "unspecified": t("Not stated", "غير محدّدة"),
}


def _name(row: dict, en_key: str = "name", ar_key: str = "name_ar") -> dict:
    return {"en": row.get(en_key) or row.get(ar_key) or "—",
            "ar": row.get(ar_key) or row.get(en_key) or "—"}


def _bilingual_rows(rows: list[dict], label_from: tuple[str, str] = ("name", "name_ar")) -> list[dict]:
    """Rows carry both names so the PDF, the screen and the sheet agree in
    either language without a second query."""
    out = []
    for r in rows:
        d = dict(r)
        d["label"] = _name(r, *label_from)
        out.append(d)
    return out


def _doc(report: str, org: dict, f: Filters) -> Document:
    from .document import iso_now
    spec = BY_ID[report]
    return Document(
        report=report, title=spec.title,
        org={"name": org.get("name"), "name_ar": org.get("name_ar"),
             "city": org.get("city"), "tax_number": org.get("tax_number"),
             "currency": org.get("currency") or "JOD"},
        filters=f.as_json(), generated_at=iso_now(),
        currency=org.get("currency") or "JOD",
    )


async def _org_row(org_id: str) -> dict:
    return await db.fetchrow(
        "select name, name_ar, city, tax_number, currency from organizations where id=$1", org_id) or {}


async def _data_range(org_id: str) -> dict | None:
    return await db.fetchrow(
        "select min(amman_date(sold_at)) first_day, max(amman_date(sold_at)) last_day"
        " from sales where org_id=$1 and status='completed'", org_id)


def _kpi(key, label, cur, prev, fmt="money", inverse=False, note=None) -> Kpi:
    return Kpi(key=key, label=label, value=None if cur is None else round(float(cur), 3),
               fmt=fmt, delta=delta_pct(cur, prev), inverse=inverse, note=note)


def _series_chart(rows: list[dict], monthly: bool) -> Chart:
    return Chart(
        kind="line" if monthly or len(rows) > 45 else "bar",
        x=[str(r["d"]) for r in rows],
        x_format="text" if monthly else "date",
        series=[
            {"name": t("Net sales", "صافي المبيعات"), "data": [r["revenue"] for r in rows], "format": "money"},
            {"name": t("Gross profit", "الربح الإجمالي"), "data": [r["profit"] for r in rows], "format": "money"},
        ])


def _share(rows: list[dict], key: str = "revenue") -> list[dict]:
    total = sum(float(r.get(key) or 0) for r in rows)
    for r in rows:
        r["share"] = round(100.0 * float(r.get(key) or 0) / total, 1) if total else None
    return rows


# ── 1. Business Overview ─────────────────────────────────────────────────────

async def business_overview(org_id: str, f: Filters, **_) -> Document:
    org = await _org_row(org_id)
    d = _doc("business_overview", org, f)
    d.data_range = await _data_range(org_id)

    cur, prev, series, top, brs, leaks = await asyncio.gather(
        I.headline(org_id, f.period.start, f.period.end, f.branch_id),
        I.headline(org_id, f.prev.start, f.prev.end, f.branch_id) if f.prev else _none_headline(),
        Q.daily_series(org_id, f.period.start, f.period.end, f.branch_id),
        Q.products(org_id, f.period.start, f.period.end, f.branch_id, limit=10),
        Q.branches(org_id, f.period.start, f.period.end),
        I.leaks(org_id),
    )

    d.kpis = [
        _kpi("net_sales", t("Net sales", "صافي المبيعات"), cur["revenue"], prev.get("revenue")),
        _kpi("gross_profit", t("Gross profit", "الربح الإجمالي"), cur["profit"], prev.get("profit"),
             note=t("After returns", "بعد المرتجعات")),
        _kpi("margin", t("Gross margin", "هامش الربح"), cur["margin"], prev.get("margin"), fmt="pct"),
        _kpi("tx", t("Receipts", "عدد الفواتير"), cur["tx"], prev.get("tx"), fmt="int"),
        _kpi("basket", t("Average basket", "متوسط السلة"), cur["basket"], prev.get("basket"), fmt="money3"),
        _kpi("returns_value", t("Returns", "المرتجعات"), cur["returns_value"], prev.get("returns_value"),
             inverse=True, note=t("Value of return documents", "قيمة مستندات المرتجع")),
    ]

    d.sections.append(Section("trend", t("Performance over the period", "اتجاه الأداء خلال الفترة"),
                              chart=_series_chart(series, monthly=False)))

    if top:
        d.sections.append(Section(
            "top_products", t("Leading products", "أبرز المنتجات"),
            table=Table(
                columns=[Col("label", t("Product", "الصنف"), "text"),
                         Col("qty", t("Units", "الكمية"), "qty"),
                         Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                         Col("profit", t("Gross profit", "الربح الإجمالي"), "money"),
                         Col("margin", t("Margin", "الهامش"), "pct")],
                rows=_bilingual_rows(top))))

    if brs:
        _share(brs)
        d.sections.append(Section(
            "branches", t("Branches", "الفروع"),
            table=Table(
                columns=[Col("label", t("Branch", "الفرع"), "text"),
                         Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                         Col("share", t("Share", "المساهمة"), "pct"),
                         Col("profit", t("Gross profit", "الربح الإجمالي"), "money"),
                         Col("tx", t("Receipts", "الفواتير"), "int")],
                rows=_bilingual_rows(brs))))

    # Risks and opportunities, each one carrying the figure it rests on.
    tied = [l for l in leaks if l["kind"] in ("dead_stock", "expiring")]
    monthly = [l for l in leaks if l["kind"] not in ("dead_stock", "expiring", "shrinkage")]
    def _finding(leak, basis):
        return {"title_i18n": t(leak["title"], leak["title_ar"]),
                "body": t(leak["body"], leak["body_ar"]),
                "amount": leak["amount_jod"], "basis": basis, "tone": leak["severity"],
                "kind": leak["kind"], "link": leak["link"]}

    findings = ([_finding(l, t("per month, estimated", "بالشهر، تقديري")) for l in monthly[:3]]
                + [_finding(l, t("capital tied up", "رأس مال عالق")) for l in tied[:2]])
    if findings:
        d.sections.append(Section("risks", t("Risks and opportunities", "أبرز المخاطر والفرص"),
                                  note=t("Each line is measured from this business's own data; the monthly "
                                         "figures are rates, not amounts already lost this period.",
                                         "كل سطر مقاس من بيانات هذه المؤسسة؛ الأرقام الشهرية معدلات وليست "
                                         "مبالغ خُسرت فعلاً في هذه الفترة."),
                                  findings=findings))

    best = brs[0] if brs else None
    d.summary = _overview_summary(cur, prev, f, best, monthly)
    d.notes = [NET_SALES_NOTE, GROSS_PROFIT_NOTE, RETURNS_NOTE, HISTORICAL_COST_NOTE]
    nocost = _cost_coverage_note(cur)
    if nocost:
        d.notes.append(nocost)
    d.add_unavailable(t("Net accounting profit", "صافي الربح المحاسبي"),
                      t("Operating expenses are not recorded in IDRAK.",
                        "المصاريف التشغيلية غير مسجّلة في إدراك."))
    return d.prune()


async def _none_headline() -> dict:
    return {}


def _n(v) -> float:
    """A figure for a sentence. A missing aggregate reads as nothing.

    PostgreSQL returns NULL, not 0, for a sum over no rows. In a KPI that NULL
    has to stay a NULL so the renderers can print "no data" — but inside a
    sentence that is only written when there IS data, reading it as 0 is safe
    and keeps one missing column from taking the whole report down.
    """
    return float(v or 0)


def _nothing_sold(cur: dict) -> bool:
    """No counted sale in the window at all — not a quiet one, an empty one."""
    return not (cur.get("tx") or 0) and not (cur.get("revenue") or 0)


def _no_sales_line(f: Filters) -> dict:
    return t(f"No sales are recorded between {f.period.start:%d %b %Y} and {f.period.end:%d %b %Y}. "
             f"The figures below are empty because there is nothing to measure, not because they "
             f"came out at zero.",
             f"لا توجد مبيعات مسجّلة بين {f.period.start:%Y-%m-%d} و{f.period.end:%Y-%m-%d}. "
             f"الأرقام أدناه فارغة لأنه لا يوجد ما يُقاس، لا لأنها طلعت أصفاراً.")


def _overview_summary(cur, prev, f: Filters, best, monthly_leaks) -> list[dict]:
    rev = cur.get("revenue") or 0
    pf, mg = cur.get("profit"), cur.get("margin")
    dr = delta_pct(cur.get("revenue"), prev.get("revenue"))
    if pf is None or mg is None:
        out = [t(f"Net sales were JD {rev:,.0f} across {int(cur.get('tx') or 0):,} receipts.",
                 f"صافي المبيعات {rev:,.0f} د.أ على {int(cur.get('tx') or 0):,} فاتورة.")]
    else:
        out = [t(f"Net sales were JD {rev:,.0f} with a gross profit of JD {pf:,.0f} "
                 f"({mg:.1f}% margin) across {int(cur.get('tx') or 0):,} receipts.",
                 f"صافي المبيعات {rev:,.0f} د.أ بربح إجمالي {pf:,.0f} د.أ "
                 f"(هامش {mg:.1f}%) على {int(cur.get('tx') or 0):,} فاتورة.")]
    if dr is not None:
        word_en = "up" if dr >= 0 else "down"
        word_ar = "أعلى" if dr >= 0 else "أقل"
        basis_en = "the same period last year" if f.compare == "year" else "the previous period"
        basis_ar = "نفس الفترة من السنة الماضية" if f.compare == "year" else "الفترة السابقة"
        out.append(t(f"That is {word_en} {abs(dr):.1f}% against {basis_en}.",
                     f"وهذا {word_ar} بـ {abs(dr):.1f}% مقارنة بـ{basis_ar}."))
    if cur.get("returns_value"):
        out.append(t(f"Returns of JD {cur['returns_value']:,.0f} are already deducted "
                     f"(gross sales JD {cur.get('gross_sales', 0):,.0f}).",
                     f"مرتجعات بقيمة {cur['returns_value']:,.0f} د.أ مخصومة أصلاً "
                     f"(إجمالي المبيعات {cur.get('gross_sales', 0):,.0f} د.أ)."))
    if best and best.get("revenue"):
        out.append(t(f"{best['name']} was the strongest branch.",
                     f"أقوى فرع كان {best.get('name_ar') or best['name']}."))
    if monthly_leaks:
        total = sum(l["amount_jod"] or 0 for l in monthly_leaks)
        out.append(t(f"About JD {total:,.0f} a month is estimated to be leaking — see the risks below.",
                     f"يُقدَّر تسرّب حوالي {total:,.0f} د.أ شهرياً — انظر المخاطر أدناه."))
    return out


# ── 2. Sales Performance ─────────────────────────────────────────────────────

async def sales_performance(org_id: str, f: Filters, granularity: str = "day",
                            page: int = 1, **_) -> Document:
    org = await _org_row(org_id)
    d = _doc("sales_performance", org, f)
    d.data_range = await _data_range(org_id)
    monthly = granularity == "month" or f.period.days > 120
    off = max(0, (page - 1) * PAGE_SIZE)

    cur, prev, series, prods, n_prods, cats, brs, pays = await asyncio.gather(
        I.headline(org_id, f.period.start, f.period.end, f.branch_id),
        I.headline(org_id, f.prev.start, f.prev.end, f.branch_id) if f.prev else _none_headline(),
        (Q.monthly_series if monthly else Q.daily_series)(org_id, f.period.start, f.period.end, f.branch_id),
        Q.products(org_id, f.period.start, f.period.end, f.branch_id, limit=PAGE_SIZE, offset=off),
        Q.products_count(org_id, f.period.start, f.period.end, f.branch_id),
        Q.categories(org_id, f.period.start, f.period.end, f.branch_id),
        Q.branches(org_id, f.period.start, f.period.end),
        Q.payment_methods(org_id, f.period.start, f.period.end, f.branch_id),
    )
    d.filters["granularity"] = "month" if monthly else "day"

    d.kpis = [
        _kpi("gross_sales", t("Gross sales", "المبيعات الإجمالية"), cur["gross_sales"], prev.get("gross_sales")),
        _kpi("returns_value", t("Returns", "المرتجعات"), cur["returns_value"], prev.get("returns_value"), inverse=True),
        _kpi("net_sales", t("Net sales", "صافي المبيعات"), cur["revenue"], prev.get("revenue"),
             note=t("Before tax, after discounts and returns", "قبل الضريبة وبعد الخصومات والمرتجعات")),
        _kpi("tax", t("Sales tax collected", "ضريبة المبيعات المحصّلة"), cur["tax"], prev.get("tax")),
        _kpi("collected", t("Total collected", "إجمالي المقبوض"), cur["collected"], prev.get("collected"),
             note=t("Net sales plus tax, delivery and fees", "صافي المبيعات مع الضريبة والتوصيل والرسوم")),
        _kpi("discounts", t("Discounts", "الخصومات"), cur["discounts"], prev.get("discounts"), inverse=True),
        _kpi("tx", t("Receipts", "عدد الفواتير"), cur["tx"], prev.get("tx"), fmt="int"),
        _kpi("basket", t("Average basket", "متوسط السلة"), cur["basket"], prev.get("basket"), fmt="money3"),
        _kpi("units_per_tx", t("Items per receipt", "أصناف لكل فاتورة"), cur["units_per_tx"],
             prev.get("units_per_tx"), fmt="num"),
    ]

    d.sections.append(Section(
        "trend", t("Sales trend", "اتجاه المبيعات"),
        note=t("Monthly points" if monthly else "Daily points", "نقاط شهرية" if monthly else "نقاط يومية"),
        chart=_series_chart(series, monthly)))

    d.sections.append(Section(
        "products", t("Products", "الأصناف"),
        table=Table(
            columns=[Col("label", t("Product", "الصنف"), "text"),
                     Col("category_label", t("Category", "الفئة"), "text"),
                     Col("qty", t("Units", "الكمية"), "qty"),
                     Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                     Col("profit", t("Gross profit", "الربح الإجمالي"), "money"),
                     Col("margin", t("Margin", "الهامش"), "pct")],
            rows=[{**r, "category_label": _name(r, "category", "category_ar")}
                  for r in _bilingual_rows(prods)],
            total=n_prods, page=page, page_size=PAGE_SIZE)))

    if cats:
        _share(cats)
        d.sections.append(Section(
            "categories", t("Categories", "الفئات"),
            chart=Chart("hbar", x=[_name(c) for c in cats[:12]],
                        series=[{"name": t("Net sales", "صافي المبيعات"),
                                 "data": [c["revenue"] for c in cats[:12]], "format": "money"}]),
            table=Table(
                columns=[Col("label", t("Category", "الفئة"), "text"),
                         Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                         Col("share", t("Share", "المساهمة"), "pct"),
                         Col("profit", t("Gross profit", "الربح الإجمالي"), "money"),
                         Col("margin", t("Margin", "الهامش"), "pct")],
                rows=_bilingual_rows(cats))))

    if brs and not f.branch_id:
        _share(brs)
        d.sections.append(Section(
            "branches", t("Branches", "الفروع"),
            table=Table(
                columns=[Col("label", t("Branch", "الفرع"), "text"),
                         Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                         Col("share", t("Share", "المساهمة"), "pct"),
                         Col("tx", t("Receipts", "الفواتير"), "int"),
                         Col("returns_value", t("Returns", "المرتجعات"), "money")],
                rows=_bilingual_rows(brs))))

    if pays:
        d.sections.append(Section(
            "payments", t("Payment methods", "طرق الدفع"),
            table=Table(columns=[Col("label", t("Method", "الطريقة"), "text"),
                                 Col("tx", t("Receipts", "الفواتير"), "int"),
                                 Col("revenue", t("Net sales", "صافي المبيعات"), "money")],
                        rows=[{**p, "label": PAYMENT_LABELS.get(p["method"], t(p["method"], p["method"]))}
                              for p in pays])))

    if f.prev:
        d.sections.append(_comparison_section(cur, prev, f))

    d.summary = [_no_sales_line(f)] if _nothing_sold(cur) else [
        t(f"Gross sales JD {_n(cur['gross_sales']):,.0f} less returns JD {_n(cur['returns_value']):,.0f} "
          f"gives net sales of JD {_n(cur['revenue']):,.0f} over {f.period.days} {'day' if f.period.days == 1 else 'days'}.",
          f"مبيعات إجمالية {_n(cur['gross_sales']):,.0f} د.أ ناقص مرتجعات {_n(cur['returns_value']):,.0f} د.أ "
          f"= صافي مبيعات {_n(cur['revenue']):,.0f} د.أ خلال {_ar_days(f.period.days)}.")]
    d.notes = [NET_SALES_NOTE, RETURNS_NOTE, GROSS_PROFIT_NOTE]
    nocost = _cost_coverage_note(cur)
    if nocost:
        d.notes.append(nocost)
    return d.prune()


def _ar_days(n: int) -> str:
    """Arabic counts one, two, three to ten, and the rest each in its own way."""
    if n == 1:
        return "يوم واحد"
    if n == 2:
        return "يومين"
    tail = n % 100
    return f"{n} " + ("أيام" if 3 <= tail <= 10 else "يوماً" if tail > 10 else "يوم")


def _comparison_section(cur: dict, prev: dict, f: Filters) -> Section:
    keys = [("revenue", t("Net sales", "صافي المبيعات"), "money"),
            ("gross_sales", t("Gross sales", "المبيعات الإجمالية"), "money"),
            ("returns_value", t("Returns", "المرتجعات"), "money"),
            ("discounts", t("Discounts", "الخصومات"), "money"),
            ("tax", t("Sales tax collected", "ضريبة المبيعات المحصّلة"), "money"),
            ("collected", t("Total collected", "إجمالي المقبوض"), "money"),
            ("profit", t("Gross profit", "الربح الإجمالي"), "money"),
            ("tx", t("Receipts", "الفواتير"), "int"),
            ("basket", t("Average basket", "متوسط السلة"), "money3")]
    # Each row carries a different kind of figure — money, a count, a basket to
    # three decimals — and one column cannot hold one format for all of them.
    # So the two value columns are pre-formatted here, in both languages, for the
    # screen and the PDF; a spreadsheet takes the number itself and its format.
    from .document import fmt_value
    rows = []
    for k, lbl, fmt in keys:
        c, p = cur.get(k), prev.get(k)
        rows.append({
            "label": lbl,
            "current": {"en": fmt_value(c, fmt, "en"), "ar": fmt_value(c, fmt, "ar")},
            "previous": {"en": fmt_value(p, fmt, "en"), "ar": fmt_value(p, fmt, "ar")},
            "change": delta_pct(c, p),
            "current_value": c, "previous_value": p, "format": fmt,
        })
    return Section("comparison",
                   t("Period comparison", "مقارنة الفترات"),
                   note=t(f"Against {f.prev.start.isoformat()} – {f.prev.end.isoformat()}.",
                          f"مقارنة بـ {f.prev.start.isoformat()} – {f.prev.end.isoformat()}."),
                   table=Table(columns=[Col("label", t("Measure", "المؤشر"), "text"),
                                        Col("current", t("This period", "هذه الفترة"), "text", align="end"),
                                        Col("previous", t("Comparison period", "فترة المقارنة"), "text", align="end"),
                                        Col("change", t("Change", "التغير"), "pct")],
                               rows=rows))


# ── 3. Profitability ─────────────────────────────────────────────────────────

async def profitability(org_id: str, f: Filters, page: int = 1, **_) -> Document:
    org = await _org_row(org_id)
    d = _doc("profitability", org, f)
    d.data_range = await _data_range(org_id)
    off = max(0, (page - 1) * PAGE_SIZE)

    cur, prev, prods, n_prods, cats, brs, under = await asyncio.gather(
        I.headline(org_id, f.period.start, f.period.end, f.branch_id),
        I.headline(org_id, f.prev.start, f.prev.end, f.branch_id) if f.prev else _none_headline(),
        Q.products(org_id, f.period.start, f.period.end, f.branch_id, limit=PAGE_SIZE, offset=off, order="profit"),
        Q.products_count(org_id, f.period.start, f.period.end, f.branch_id),
        Q.categories(org_id, f.period.start, f.period.end, f.branch_id),
        Q.branches(org_id, f.period.start, f.period.end),
        Q.below_cost(org_id, f.period.start, f.period.end, f.branch_id),
    )
    # Cost and profit are both of the sales that carry a cost, so the two add up to
    # the revenue they came from; nothing costed means neither can be stated.
    def _cogs(h):
        return None if h.get("profit") is None else (h.get("costed_revenue") or 0) - h["profit"]
    cogs, prev_cogs = _cogs(cur), _cogs(prev)

    d.kpis = [
        _kpi("revenue", t("Net sales", "صافي المبيعات"), cur["revenue"], prev.get("revenue")),
        _kpi("cogs", t("Cost of goods sold", "تكلفة البضاعة المباعة"), cogs, prev_cogs, inverse=True),
        _kpi("gross_profit", t("Gross profit", "إجمالي الربح"), cur["profit"], prev.get("profit")),
        _kpi("margin", t("Gross margin", "هامش الربح"), cur["margin"], prev.get("margin"), fmt="pct"),
        _kpi("returns_profit", t("Profit given back in returns", "الربح المفقود بالمرتجعات"),
             cur["returns_profit"], prev.get("returns_profit"), inverse=True),
        _kpi("discounts", t("Discounts given", "الخصومات الممنوحة"), cur["discounts"],
             prev.get("discounts"), inverse=True),
    ]

    d.sections.append(Section(
        "by_product", t("Profit by product", "ربحية الأصناف"),
        table=Table(
            columns=[Col("label", t("Product", "الصنف"), "text"),
                     Col("qty", t("Units", "الكمية"), "qty"),
                     Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                     Col("cogs", t("Cost of goods", "تكلفة البضاعة"), "money"),
                     Col("profit", t("Gross profit", "إجمالي الربح"), "money"),
                     Col("margin", t("Margin", "الهامش"), "pct")],
            rows=_bilingual_rows(prods), total=n_prods, page=page, page_size=PAGE_SIZE)))

    if cats:
        d.sections.append(Section(
            "by_category", t("Profit by category", "ربحية الفئات"),
            chart=Chart("hbar", x=[_name(c) for c in cats[:12]],
                        series=[{"name": t("Gross profit", "إجمالي الربح"),
                                 "data": [c["profit"] for c in cats[:12]], "format": "money"}]),
            table=Table(columns=[Col("label", t("Category", "الفئة"), "text"),
                                 Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                                 Col("cogs", t("Cost of goods", "تكلفة البضاعة"), "money"),
                                 Col("profit", t("Gross profit", "إجمالي الربح"), "money"),
                                 Col("margin", t("Margin", "الهامش"), "pct")],
                        rows=_bilingual_rows(cats))))

    if brs and not f.branch_id:
        for b in brs:
            b["margin"] = N.margin_pct(b["profit"], b["costed"])
        d.sections.append(Section(
            "by_branch", t("Profit by branch", "ربحية الفروع"),
            table=Table(columns=[Col("label", t("Branch", "الفرع"), "text"),
                                 Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                                 Col("profit", t("Gross profit", "إجمالي الربح"), "money"),
                                 Col("margin", t("Margin", "الهامش"), "pct")],
                        rows=_bilingual_rows(brs))))

    if under:
        loss = sum(u["loss"] or 0 for u in under)
        d.sections.append(Section(
            "below_cost", t("Sold below cost", "مباع بأقل من التكلفة"),
            note=t(f"{len(under)} products sold under their recorded cost in this period, "
                   f"a shortfall of JD {loss:,.0f}.",
                   f"{len(under)} صنفاً بيع بأقل من تكلفته المسجّلة في هذه الفترة، بفارق {loss:,.0f} د.أ."),
            table=Table(columns=[Col("label", t("Product", "الصنف"), "text"),
                                 Col("qty", t("Units", "الكمية"), "qty"),
                                 Col("avg_price", t("Avg price before tax", "متوسط السعر قبل الضريبة"), "money3"),
                                 Col("avg_cost", t("Avg cost", "متوسط التكلفة"), "money3"),
                                 Col("loss", t("Shortfall", "الفارق"), "money")],
                        rows=_bilingual_rows(under))))

    incomplete = _cost_coverage_note(cur)
    if _nothing_sold(cur):
        d.summary = [_no_sales_line(f)]
    elif cogs is None or cur["margin"] is None:
        d.summary = [incomplete or t("Profit cannot be worked out for this period.",
                                     "لا يمكن حساب الربح لهذه الفترة.")]
    else:
        base = cur["costed_revenue"]
        part_en = " with a recorded cost" if incomplete else ""
        part_ar = " التي لها تكلفة مسجّلة" if incomplete else ""
        d.summary = [
            t(f"Net sales of JD {base:,.0f}{part_en} less cost of goods JD {cogs:,.0f} "
              f"leave a gross profit of JD {cur['profit']:,.0f}, a {cur['margin']:.1f}% margin.",
              f"صافي المبيعات{part_ar} {base:,.0f} د.أ ناقص تكلفة البضاعة {cogs:,.0f} د.أ "
              f"= إجمالي ربح {cur['profit']:,.0f} د.أ بهامش {cur['margin']:.1f}%.")]

    d.notes = [NET_SALES_NOTE, GROSS_PROFIT_NOTE, HISTORICAL_COST_NOTE, RETURNS_NOTE]
    if incomplete:
        d.notes.append(incomplete)
    d.add_unavailable(t("Operating expenses and net profit", "المصاريف التشغيلية وصافي الربح"),
                      t("Rent, wages, utilities and tax are not recorded in IDRAK, so a net "
                        "accounting profit cannot be produced from this data.",
                        "الإيجار والرواتب والمصاريف والضرائب غير مسجّلة في إدراك، فلا يمكن استخراج "
                        "صافي ربح محاسبي من هذه البيانات."))
    return d.prune()


# ── 4. Inventory (a snapshot of now, never of a past date) ───────────────────

async def inventory(org_id: str, f: Filters, stock_view: str = "all", page: int = 1, **_) -> Document:
    org = await _org_row(org_id)
    d = _doc("inventory", org, f)
    d.data_range = await _data_range(org_id)
    view = stock_view if stock_view in ("all", "low", "out", "value") else "all"
    off = max(0, (page - 1) * PAGE_SIZE)

    summary, lines, n_lines, dead, reo, has_exp = await asyncio.gather(
        Q.inventory_summary(org_id, f.branch_id),
        Q.inventory_lines(org_id, f.branch_id, view, PAGE_SIZE, off),
        Q.inventory_count(org_id, f.branch_id, view),
        Q.slow_movers(org_id, await I.data_end(org_id), f.branch_id),
        I.reorder(org_id, 14, f.branch_id),
        Q.has_expiry_data(org_id),
    )
    d.filters["stock_view"] = view

    dead_value = sum(s["value"] or 0 for s in dead)

    d.kpis = [
        Kpi("units", t("Units on hand", "الكميات المتوفرة"), summary["units"], "qty"),
        Kpi("value", t("Stock value at cost", "قيمة المخزون بالتكلفة"), summary["value"], "money",
            note=(t("Quantity on hand × the product's current cost",
                    "الكمية المتوفرة × تكلفة الصنف الحالية") if not summary.get("uncosted_units") else
                  t(f"{summary['uncosted_units']:,.0f} units have no recorded cost and are not in this value",
                    f"{summary['uncosted_units']:,.0f} قطعة بلا تكلفة مسجّلة وغير داخلة في هذه القيمة"))),
        Kpi("lines_out", t("Out of stock", "أصناف نافدة"), summary["lines_out"], "int", inverse=True),
        Kpi("lines_low", t("Low stock", "أصناف منخفضة"), summary["lines_low"], "int", inverse=True),
        Kpi("dead_value", t("Tied up in slow movers", "رأس مال في مخزون راكد"), round(dead_value, 3), "money",
            inverse=True),
        Kpi("reorder_total", t("Suggested reorder value", "قيمة إعادة الطلب المقترحة"), reo["total"], "money"),
    ]

    d.sections.append(Section(
        "stock", {"all": t("Stock on hand", "الرصيد المتوفر"), "low": t("Low stock", "مخزون منخفض"),
                  "out": t("Out of stock", "أصناف نافدة"), "value": t("Stock by value", "المخزون حسب القيمة")}[view],
        table=Table(
            columns=[Col("label", t("Product", "الصنف"), "text"),
                     Col("branch_label", t("Branch", "الفرع"), "text"),
                     Col("quantity", t("On hand", "المتوفر"), "qty"),
                     Col("reorder_level", t("Reorder level", "حد إعادة الطلب"), "qty"),
                     Col("cost", t("Unit cost", "تكلفة الوحدة"), "money3"),
                     Col("value", t("Value at cost", "القيمة بالتكلفة"), "money")],
            rows=[{**r, "branch_label": _name(r, "branch", "branch_ar")} for r in _bilingual_rows(lines)],
            total=n_lines, page=page, page_size=PAGE_SIZE)))

    if dead:
        d.sections.append(Section(
            "slow", t("Slow-moving stock", "المخزون الراكد"),
            note=t("Stock older than 60 days that sold 3 units or less, or under 5% of what is on the shelf, "
                   "in the last 60 days.",
                   "مخزون أقدم من 60 يوماً بيع منه 3 قطع أو أقل، أو أقل من 5% من الموجود، خلال آخر 60 يوماً."),
            table=Table(columns=[Col("label", t("Product", "الصنف"), "text"),
                                 Col("stock", t("On hand", "المتوفر"), "qty"),
                                 Col("sold", t("Sold in 60 days", "المباع بـ60 يوم"), "qty"),
                                 Col("value", t("Value at cost", "القيمة بالتكلفة"), "money")],
                        rows=_bilingual_rows(dead[:40]))))

    if has_exp:
        exp = await Q.expiring_batches(org_id, I.today(), 30, f.branch_id)
        d.sections.append(Section(
            "expiring", t("Approaching expiry", "قريبة من انتهاء الصلاحية"),
            note=t("Batches expiring within 30 days.", "دفعات تنتهي صلاحيتها خلال 30 يوماً."),
            table=Table(columns=[Col("label", t("Product", "الصنف"), "text"),
                                 Col("branch_label", t("Branch", "الفرع"), "text"),
                                 Col("quantity", t("Quantity", "الكمية"), "qty"),
                                 Col("expiry_date", t("Expires", "تنتهي"), "date"),
                                 Col("value", t("Value at cost", "القيمة بالتكلفة"), "money")],
                        rows=[{**r, "branch_label": _name(r, "branch", "branch_ar")}
                              for r in _bilingual_rows(exp)])))
    else:
        d.add_unavailable(t("Expiry tracking", "تتبع الصلاحية"),
                          t("No expiry dates have been recorded against stock batches.",
                            "لا توجد تواريخ صلاحية مسجّلة على دفعات المخزون."))

    if reo["groups"]:
        rows = [{"label": {"en": g["supplier"] or "—", "ar": g["supplier_ar"] or g["supplier"] or "—"},
                 "lines": len(g["lines"]), "critical": g["critical"], "total": g["total"]}
                for g in reo["groups"][:25]]
        d.sections.append(Section(
            "reorder", t("Reorder suggestions", "توصيات إعادة الطلب"),
            note=(t("Based on the last 28 days of sales and 14 days of cover.",
                    "محسوبة على مبيعات آخر 28 يوماً وتغطية 14 يوماً.") if reo.get("sufficient", True) else
                  t(f"An early estimate: only {reo['history_days']} days of sales are on record, and the "
                    f"pace is normally read from {reo['min_history_days']}.",
                    f"تقدير أولي: المسجّل مبيعات {reo['history_days']} يوماً فقط، والمعدّل يُقرأ عادة من "
                    f"{reo['min_history_days']} يوماً.")),
            table=Table(columns=[Col("label", t("Supplier", "المورد"), "text"),
                                 Col("lines", t("Items", "الأصناف"), "int"),
                                 Col("critical", t("Critical", "عاجلة"), "int"),
                                 Col("total", t("Value at cost", "القيمة بالتكلفة"), "money")],
                        rows=rows)))

    if not (summary or {}).get("products"):
        d.summary = [t("No products are on record for this business yet, so there is no stock to value.",
                       "لا توجد أصناف مسجّلة لهذه المؤسسة بعد، فلا يوجد مخزون ليُقيَّم.")]
    else:
        d.summary = [t(f"JD {_n(summary['value']):,.0f} of stock is on the shelf across "
                       f"{int(_n(summary['products'])):,} products, with "
                       f"{int(_n(summary['lines_out'])):,} lines out of stock and "
                       f"{int(_n(summary['lines_low'])):,} low.",
                       f"{_n(summary['value']):,.0f} د.أ مخزون متوفر على "
                       f"{int(_n(summary['products'])):,} صنفاً، منها "
                       f"{int(_n(summary['lines_out'])):,} نافد و{int(_n(summary['lines_low'])):,} منخفض.")]
    d.notes = [
        t("These figures are the stock balance RIGHT NOW. IDRAK stores one undated balance per "
          "branch and product, so a stock level on a past date cannot be reconstructed — the period "
          "filter does not change the stock figures on this report.",
          "هذه الأرقام رصيد المخزون الآن. إدراك يخزّن رصيداً واحداً بلا تاريخ لكل (فرع، صنف)، فلا يمكن "
          "استخراج رصيد في تاريخ سابق — فلتر الفترة لا يغيّر أرقام المخزون في هذا التقرير."),
        t("Stock value uses the product's current cost, which a purchase import rewrites.",
          "قيمة المخزون محسوبة بتكلفة الصنف الحالية، والتي يعيد استيراد المشتريات كتابتها."),
    ]
    d.add_unavailable(t("Historical stock levels", "أرصدة المخزون التاريخية"),
                      t("No dated stock counts are stored, so stock as at a past date is not available.",
                        "لا توجد سجلات جرد مؤرّخة، فرصيد المخزون في تاريخ سابق غير متوفر."))
    return d.prune()


# ── 5. Customers ─────────────────────────────────────────────────────────────

async def customers(org_id: str, f: Filters, page: int = 1, **_) -> Document:
    org = await _org_row(org_id)
    d = _doc("customers", org, f)
    d.data_range = await _data_range(org_id)

    totals, prev_totals, tops, rfm = await asyncio.gather(
        Q.customer_totals(org_id, f.period.start, f.period.end, f.branch_id),
        Q.customer_totals(org_id, f.prev.start, f.prev.end, f.branch_id) if f.prev else _none_headline(),
        Q.customers(org_id, f.period.start, f.period.end, f.branch_id, limit=PAGE_SIZE),
        I.rfm(org_id),
    )
    known_tx = totals["known_tx"] or 0
    anon_tx = totals["anon_tx"] or 0
    all_tx = known_tx + anon_tx
    freq = (known_tx / totals["known"]) if totals["known"] else None
    avg_spend = (totals["known_revenue"] / totals["known"]) if totals["known"] else None
    prev_freq = (prev_totals.get("known_tx") / prev_totals["known"]) if prev_totals.get("known") else None
    prev_spend = (prev_totals.get("known_revenue") / prev_totals["known"]) if prev_totals.get("known") else None

    d.kpis = [
        _kpi("known", t("Known customers", "عملاء معروفون"), totals["known"], prev_totals.get("known"), fmt="int"),
        _kpi("new_customers", t("New customers", "عملاء جدد"), totals["new_customers"],
             prev_totals.get("new_customers"), fmt="int"),
        _kpi("repeat_customers", t("Repeat customers", "عملاء متكررون"), totals["repeat_customers"],
             prev_totals.get("repeat_customers"), fmt="int"),
        _kpi("frequency", t("Purchases per customer", "تكرار الشراء"), freq, prev_freq, fmt="num"),
        _kpi("avg_spend", t("Average spend per customer", "متوسط إنفاق العميل"), avg_spend, prev_spend),
        Kpi("anon_share", t("Sales with no customer recorded", "مبيعات مجهولة العميل"),
            round(100 * anon_tx / all_tx, 1) if all_tx else None, "pct", inverse=True,
            note=t("Share of receipts", "من عدد الفواتير")),
    ]

    d.sections.append(Section(
        "identification", t("Known customers against anonymous sales", "العملاء المعروفون مقابل المبيعات مجهولة العميل"),
        note=t("A receipt with no customer attached is not an anonymous customer — it is a sale that "
               "cannot be attributed to anyone, and it is counted on its own line.",
               "الفاتورة بلا عميل ليست عميلاً مجهولاً — هي بيعة لا يمكن نسبها لأحد، وتُحتسب في سطر مستقل."),
        table=Table(columns=[Col("label", t("Group", "المجموعة"), "text"),
                             Col("tx", t("Receipts", "الفواتير"), "int"),
                             Col("revenue", t("Net sales", "صافي المبيعات"), "money")],
                    rows=[{"label": t("Attached to a known customer", "مرتبطة بعميل معروف"),
                           "tx": known_tx, "revenue": totals["known_revenue"]},
                          {"label": t("No customer recorded", "بدون عميل مسجّل"),
                           "tx": anon_tx, "revenue": totals["anon_revenue"]}])))

    if tops:
        d.sections.append(Section(
            "top", t("Top customers by spend", "أفضل العملاء حسب الإنفاق"),
            note=t("Names come from the business's own customer records.",
                   "الأسماء من سجلات العملاء الخاصة بالمؤسسة."),
            table=Table(columns=[Col("label", t("Customer", "العميل"), "text"),
                                 Col("orders", t("Purchases", "عدد المشتريات"), "int"),
                                 Col("spend", t("Net spend", "صافي الإنفاق"), "money"),
                                 Col("last_in_period", t("Last purchase", "آخر شراء"), "date")],
                        rows=_bilingual_rows(tops, ("name", "name_ar")))))

    cov = rfm.get("coverage") or {}
    if rfm.get("segments") and cov.get("qualifies_for_segments"):
        d.sections.append(Section(
            "segments", t("Customer segments", "شرائح العملاء"),
            note=t("Segments are computed over the whole customer history, not the selected period.",
                   "الشرائح محسوبة على كامل تاريخ العملاء، لا على الفترة المحددة."),
            chart=Chart("donut", x=[t(s["en"], s["ar"]) for s in rfm["segments"]],
                        series=[{"name": t("Customers", "العملاء"),
                                 "data": [s["count"] for s in rfm["segments"]], "format": "int"}]),
            table=Table(columns=[Col("label", t("Segment", "الشريحة"), "text"),
                                 Col("count", t("Customers", "العملاء"), "int"),
                                 Col("revenue", t("Spend in last 90 days", "الإنفاق بآخر 90 يوم"), "money")],
                        rows=[{"label": t(s["en"], s["ar"]), "count": s["count"], "revenue": s["revenue"]}
                              for s in rfm["segments"]])))
    else:
        d.add_unavailable(
            t("Customer segments and retention", "شرائح العملاء وتحليلات الاحتفاظ"),
            t(f"Segmentation needs at least {cov.get('min_customers_for_segments', 20)} customers with a "
              f"recorded purchase; this business has {cov.get('active', 0)}.",
              f"التجزئة تحتاج {cov.get('min_customers_for_segments', 20)} عميلاً على الأقل لهم شراء مسجّل؛ "
              f"لدى هذه المؤسسة {cov.get('active', 0)}."))

    d.summary = [t(f"{int(totals['known'] or 0):,} known customers bought in this period, "
                   f"{int(totals['new_customers'] or 0):,} of them for the first time. "
                   f"{100 * anon_tx / all_tx:.0f}% of receipts carry no customer." if all_tx else
                   "No sales in this period.",
                   f"{int(totals['known'] or 0):,} عميلاً معروفاً اشترى في هذه الفترة، منهم "
                   f"{int(totals['new_customers'] or 0):,} لأول مرة. "
                   f"{100 * anon_tx / all_tx:.0f}% من الفواتير بلا عميل مسجّل." if all_tx else
                   "لا توجد مبيعات في هذه الفترة.")]
    d.notes = [t("A customer counts as new when their first recorded purchase falls inside the period.",
                 "يُعدّ العميل جديداً عندما تقع أول عملية شراء مسجّلة له داخل الفترة.")]
    return d.prune()


# ── 6. Branch Performance ────────────────────────────────────────────────────

async def branch_performance(org_id: str, f: Filters, **_) -> Document:
    org = await _org_row(org_id)
    d = _doc("branch_performance", org, f)
    d.data_range = await _data_range(org_id)

    brs, prev_brs, cur, prev = await asyncio.gather(
        Q.branches(org_id, f.period.start, f.period.end),
        Q.branches(org_id, f.prev.start, f.prev.end) if f.prev else _empty_list(),
        I.headline(org_id, f.period.start, f.period.end, None),
        I.headline(org_id, f.prev.start, f.prev.end, None) if f.prev else _none_headline(),
    )
    prev_by = {str(b["id"]): b for b in prev_brs}
    _share(brs)
    for b in brs:
        p = prev_by.get(str(b["id"]))
        b["basket"] = (b["gross_sales"] / b["tx"]) if b["tx"] else None
        b["margin"] = N.margin_pct(b["profit"], b["costed"])
        b["change"] = delta_pct(b["revenue"], p["revenue"]) if p else None

    d.kpis = [
        _kpi("net_sales", t("Net sales, all branches", "صافي المبيعات لكل الفروع"), cur["revenue"], prev.get("revenue")),
        _kpi("gross_profit", t("Gross profit", "الربح الإجمالي"), cur["profit"], prev.get("profit")),
        _kpi("tx", t("Receipts", "عدد الفواتير"), cur["tx"], prev.get("tx"), fmt="int"),
        _kpi("basket", t("Average basket", "متوسط السلة"), cur["basket"], prev.get("basket"), fmt="money3"),
        Kpi("branches", t("Branches selling", "فروع لديها مبيعات"),
            sum(1 for b in brs if b["tx"]), "int"),
        _kpi("returns_value", t("Returns", "المرتجعات"), cur["returns_value"], prev.get("returns_value"), inverse=True),
    ]

    d.sections.append(Section(
        "compare", t("Branch comparison", "مقارنة الفروع"),
        chart=Chart("hbar", x=[_name(b) for b in brs],
                    series=[{"name": t("Net sales", "صافي المبيعات"),
                             "data": [b["revenue"] for b in brs], "format": "money"}]),
        table=Table(columns=[Col("label", t("Branch", "الفرع"), "text"),
                             Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                             Col("share", t("Share of the business", "مساهمة الفرع"), "pct"),
                             Col("change", t("Change", "التغير"), "pct"),
                             Col("profit", t("Gross profit", "الربح الإجمالي"), "money"),
                             Col("margin", t("Margin", "الهامش"), "pct"),
                             Col("tx", t("Receipts", "الفواتير"), "int"),
                             Col("basket", t("Basket", "السلة"), "money3"),
                             Col("returns_value", t("Returns", "المرتجعات"), "money")],
                    rows=_bilingual_rows(brs))))

    selling = [b for b in brs if b["tx"]]
    if selling:
        best, worst = selling[0], selling[-1]
        d.summary = [t(f"{len(selling)} of {len(brs)} branches recorded sales. {best['name']} led with "
                       f"JD {best['revenue']:,.0f} ({best['share']:.0f}% of the business).",
                       f"{len(selling)} من {len(brs)} فرعاً سجّلت مبيعات. تصدّر "
                       f"{best.get('name_ar') or best['name']} بـ {best['revenue']:,.0f} د.أ "
                       f"({best['share']:.0f}% من المؤسسة).")]
        if len(selling) > 1:
            d.summary.append(t(f"{worst['name']} was lowest at JD {_n(worst['revenue']):,.0f}.",
                               f"أدنى الفروع {worst.get('name_ar') or worst['name']} بـ "
                               f"{_n(worst['revenue']):,.0f} د.أ."))
    else:
        d.summary = [_no_sales_line(f)]
    idle = [b for b in brs if not b["tx"]]
    if idle:
        d.notes.append(t(f"{len(idle)} branch(es) recorded no sales in this period and show as zero, "
                         f"which is a real count of zero receipts, not missing data.",
                         f"{len(idle)} فرعاً لم تسجّل أي مبيعات في هذه الفترة وتظهر بصفر، وهو عدد فواتير "
                         f"صفري حقيقي وليس بيانات ناقصة."))
    d.notes += [NET_SALES_NOTE, RETURNS_NOTE, GROSS_PROFIT_NOTE, HISTORICAL_COST_NOTE]
    nocost = _cost_coverage_note(cur)
    if nocost:
        d.notes.append(nocost)
    return d.prune()


async def _empty_list() -> list:
    return []


# ── 7. Employee Performance ──────────────────────────────────────────────────

async def employee_performance(org_id: str, f: Filters, **_) -> Document:
    org = await _org_row(org_id)
    d = _doc("employee_performance", org, f)
    d.data_range = await _data_range(org_id)

    emps, prev_emps, unattr, cur = await asyncio.gather(
        Q.employees(org_id, f.period.start, f.period.end, f.branch_id),
        Q.employees(org_id, f.prev.start, f.prev.end, f.branch_id) if f.prev else _empty_list(),
        Q.unattributed_sales(org_id, f.period.start, f.period.end, f.branch_id),
        I.headline(org_id, f.period.start, f.period.end, f.branch_id),
    )
    prev_by = {str(e["id"]): e for e in prev_emps}
    for e in emps:
        p = prev_by.get(str(e["id"]))
        e["basket"] = (e["gross_sales"] / e["tx"]) if e["tx"] else None
        e["discount_rate"] = (100 * e["discounts"] / e["gross_sales"]) if e["gross_sales"] else None
        e["change"] = delta_pct(e["revenue"], p["revenue"]) if p else None
        e["branch_label"] = _name(e, "branch", "branch_ar")

    attributed = sum(e["tx"] or 0 for e in emps)
    d.kpis = [
        Kpi("employees", t("Employees with sales", "موظفون لديهم مبيعات"),
            sum(1 for e in emps if e["tx"]), "int"),
        Kpi("attributed_tx", t("Receipts attributed", "فواتير منسوبة لموظف"), attributed, "int"),
        Kpi("unattributed_tx", t("Receipts with no employee", "فواتير بلا موظف"), unattr["tx"], "int",
            note=t("Not spread over the named employees", "غير موزّعة على الموظفين المذكورين")),
        Kpi("revenue", t("Net sales in the period", "صافي المبيعات بالفترة"), cur["revenue"], "money"),
        Kpi("basket", t("Average basket", "متوسط السلة"), cur["basket"], "money3"),
    ]

    d.sections.append(Section(
        "employees", t("Sales by employee", "المبيعات حسب الموظف"),
        table=Table(columns=[Col("label", t("Employee", "الموظف"), "text"),
                             Col("branch_label", t("Branch", "الفرع"), "text"),
                             Col("tx", t("Receipts", "الفواتير"), "int"),
                             Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                             Col("change", t("Change", "التغير"), "pct"),
                             Col("basket", t("Basket", "السلة"), "money3"),
                             Col("discounts", t("Discounts", "الخصومات"), "money"),
                             Col("discount_rate", t("Discount rate", "نسبة الخصم"), "pct"),
                             Col("returns_value", t("Returns", "المرتجعات"), "money"),
                             Col("voids", t("Voided", "ملغية"), "int")],
                    rows=_bilingual_rows(emps, ("name", "name_ar")))))

    if unattr["tx"]:
        d.sections.append(Section(
            "unattributed", t("Sales with no employee recorded", "مبيعات بلا موظف مسجّل"),
            note=t("These receipts carry no employee, usually because the source file or POS feed did "
                   "not record one. They are shown apart so no employee's figures absorb them.",
                   "هذه الفواتير بلا موظف، غالباً لأن الملف أو نظام الكاشير لم يسجّل واحداً. تُعرض منفصلة "
                   "حتى لا تُضاف لأرقام أي موظف."),
            table=Table(columns=[Col("label", t("Group", "المجموعة"), "text"),
                                 Col("tx", t("Receipts", "الفواتير"), "int"),
                                 Col("revenue", t("Net sales", "صافي المبيعات"), "money")],
                        rows=[{"label": t("No employee recorded", "بلا موظف مسجّل"),
                               "tx": unattr["tx"], "revenue": unattr["revenue"]}])))

    d.summary = [t(f"{attributed:,} of {attributed + (unattr['tx'] or 0):,} receipts in this period are "
                   f"attached to a named employee.",
                   f"{attributed:,} من {attributed + (unattr['tx'] or 0):,} فاتورة في هذه الفترة مرتبطة "
                   f"بموظف محدد.")]
    d.notes = [
        t("These are sales recorded against each employee, not a measure of their work. A cashier on a "
          "busy shift rings more receipts than one on a quiet shift, and nothing here accounts for "
          "hours, role or the branch's traffic. Treat a discount or void rate as a question to ask, "
          "never as a finding about conduct or productivity.",
          "هذه مبيعات مسجّلة على كل موظف، وليست قياساً لعمله. الكاشير في وردية مزدحمة يسجّل فواتير أكثر من "
          "زميله في وردية هادئة، ولا شيء هنا يأخذ ساعات العمل أو الدور أو حركة الفرع بالحسبان. تعامل مع "
          "نسبة الخصم أو الإلغاء كسؤال تسأله، لا كنتيجة عن سلوك أو إنتاجية."),
        RETURNS_NOTE,
    ]
    return d.prune()


# ── 8. Suppliers ─────────────────────────────────────────────────────────────

async def suppliers(org_id: str, f: Filters, **_) -> Document:
    org = await _org_row(org_id)
    d = _doc("suppliers", org, f)
    d.data_range = await _data_range(org_id)

    sups, prev_sups, trend = await asyncio.gather(
        Q.suppliers_purchases(org_id, f.period.start, f.period.end, f.branch_id),
        Q.suppliers_purchases(org_id, f.prev.start, f.prev.end, f.branch_id) if f.prev else _empty_list(),
        Q.supplier_cost_trend(org_id, f.period.start, f.period.end),
    )
    prev_by = {str(s["id"]): s for s in prev_sups}
    _share(sups, "spend")
    for s in sups:
        p = prev_by.get(str(s["id"]))
        s["change"] = delta_pct(s["spend"], p["spend"]) if p else None

    total_spend = sum(s["spend"] or 0 for s in sups)
    top3 = sum(s["spend"] or 0 for s in sups[:3])
    concentration = round(100 * top3 / total_spend, 1) if total_spend else None
    prev_total = sum(s["spend"] or 0 for s in prev_sups) if prev_sups else None

    d.kpis = [
        _kpi("spend", t("Purchases in the period", "المشتريات بالفترة"), total_spend, prev_total),
        Kpi("suppliers", t("Suppliers bought from", "موردون تم الشراء منهم"), len(sups), "int"),
        Kpi("orders", t("Purchase orders", "عدد طلبيات الشراء"), sum(s["orders"] or 0 for s in sups), "int"),
        Kpi("concentration", t("Share of the top 3 suppliers", "حصة أكبر 3 موردين"), concentration, "pct",
            note=t("Concentration of spend", "تركّز المشتريات")),
    ]

    if sups:
        d.sections.append(Section(
            "suppliers", t("Purchases by supplier", "المشتريات حسب المورد"),
            table=Table(columns=[Col("label", t("Supplier", "المورد"), "text"),
                                 Col("orders", t("Orders", "الطلبيات"), "int"),
                                 Col("products", t("Products", "الأصناف"), "int"),
                                 Col("units", t("Units", "الكميات"), "qty"),
                                 Col("spend", t("Purchases", "المشتريات"), "money"),
                                 Col("share", t("Share", "الحصة"), "pct"),
                                 Col("change", t("Change", "التغير"), "pct")],
                        rows=_bilingual_rows(sups))))

    if trend and len(trend) > 1:
        d.sections.append(Section(
            "trend", t("Purchase cost trend", "اتجاه تكاليف الشراء"),
            chart=Chart("line", x=[r["d"] for r in trend],
                        series=[{"name": t("Purchases", "المشتريات"),
                                 "data": [r["spend"] for r in trend], "format": "money"}])))

    d.summary = [t(f"JD {total_spend:,.0f} was purchased from {len(sups)} supplier(s) on "
                   f"{sum(s['orders'] or 0 for s in sups):,} orders."
                   + (f" The top three account for {concentration:.0f}% of that." if concentration else ""),
                   f"تم شراء ما قيمته {total_spend:,.0f} د.أ من {len(sups)} مورداً عبر "
                   f"{sum(s['orders'] or 0 for s in sups):,} طلبية."
                   + (f" أكبر ثلاثة موردين يشكّلون {concentration:.0f}% منها." if concentration else ""))]
    d.notes = [t("Purchases are counted from purchase orders marked received or sent, by order date.",
                 "المشتريات محسوبة من طلبيات الشراء بحالة مستلمة أو مرسلة، حسب تاريخ الطلب.")]
    d.add_unavailable(t("Amounts owed to suppliers", "الأرصدة المستحقة للموردين"),
                      t("IDRAK records purchases, not payments, so no balance can be stated.",
                        "إدراك يسجّل المشتريات لا المدفوعات، فلا يمكن ذكر أي رصيد مستحق."))
    d.add_unavailable(t("Returns to suppliers", "المرتجعات للموردين"),
                      t("Supplier returns are not recorded as a separate document.",
                        "مرتجعات الموردين غير مسجّلة كمستند مستقل."))
    d.add_unavailable(t("Delivery reliability", "الالتزام بالتوريد"),
                      t("Only an order date and a received date exist, with no promised date to "
                        "measure against.",
                        "يتوفر تاريخ الطلب وتاريخ الاستلام فقط، بلا تاريخ موعود يُقاس عليه."))
    return d.prune()


# ── 9. Money Leaks (the existing engine, presented without mixing figures) ───

async def money_leaks(org_id: str, f: Filters, **_) -> Document:
    org = await _org_row(org_id)
    d = _doc("money_leaks", org, f)
    d.data_range = await _data_range(org_id)

    items = await I.leaks(org_id)
    TIED = ("dead_stock", "expiring")
    # `shrinkage` is off at the engine (SHRINKAGE_ENABLED is False) and is a
    # measured past loss even when on — never a monthly rate, never tied-up
    # capital. It is kept out of both totals here for the same reason.
    MEASURED = ("shrinkage",)
    monthly = [i for i in items if i["kind"] not in TIED + MEASURED]
    tied = [i for i in items if i["kind"] in TIED]
    measured = [i for i in items if i["kind"] in MEASURED]

    monthly_total = round(sum(i["amount_jod"] or 0 for i in monthly), 2)
    tied_total = round(sum(i["amount_jod"] or 0 for i in tied), 2)
    measured_total = round(sum(i["amount_jod"] or 0 for i in measured), 2)

    d.kpis = [
        Kpi("measured", t("Losses measured from the data", "خسائر مقاسة فعلياً"),
            measured_total if measured else None, "money", inverse=True,
            unavailable=None if measured else
            t("No past loss can be measured: IDRAK stores one undated stock balance per branch and "
              "product, so there is no second count to compare against.",
              "لا يمكن قياس خسارة ماضية: إدراك يخزّن رصيد مخزون واحداً بلا تاريخ لكل (فرع، صنف)، فلا "
              "يوجد جرد ثانٍ للمقارنة.")),
        Kpi("monthly", t("Estimated monthly loss rate", "معدل الخسائر الشهري"), monthly_total, "money",
            inverse=True, note=t("A rate, estimated from the last 90 days", "معدّل مقدّر من آخر 90 يوماً")),
        Kpi("annual", t("Estimated over a year", "التقدير السنوي"), round(monthly_total * 12, 2), "money",
            inverse=True,
            note=t("The monthly rate × 12 — an estimate, not a recorded figure",
                   "المعدل الشهري × 12 — تقدير وليس رقماً مسجّلاً")),
        Kpi("tied_up", t("Capital tied up in stock", "رأس المال المرتبط بالمخزون"), tied_total, "money",
            note=t("Money sitting in slow or expiring stock. It is NOT a loss and is never added to "
                   "the figures above.",
                   "أموال عالقة في مخزون راكد أو قارب على الانتهاء. ليست خسارة ولا تُجمع أبداً مع الأرقام "
                   "أعلاه.")),
    ]

    def _findings(group, basis):
        return [{"title_i18n": t(i["title"], i["title_ar"]), "body": t(i["body"], i["body_ar"]),
                 "amount": i["amount_jod"], "basis": basis, "tone": i["severity"], "kind": i["kind"],
                 "link": i["link"]} for i in group]

    if monthly:
        d.sections.append(Section(
            "monthly", t("Where money is leaking", "مصادر التسرب"),
            note=t("Each amount is a monthly rate estimated from this business's own last 90 days.",
                   "كل مبلغ معدّل شهري مقدّر من بيانات آخر 90 يوماً لهذه المؤسسة."),
            findings=_findings(monthly, t("per month, estimated", "بالشهر، تقديري"))))
    if tied:
        d.sections.append(Section(
            "tied", t("Capital tied up in stock", "رأس المال المرتبط بالمخزون"),
            note=t("Stock you have already paid for that is not selling. Freeing it returns cash; it "
                   "is not money lost.",
                   "بضاعة دفعت ثمنها ولا تنباع. تحريرها يعيد لك سيولة؛ وهي ليست أموالاً خسرتها."),
            findings=_findings(tied, t("capital tied up", "رأس مال عالق"))))

    for group in (monthly, tied):
        for i in group:
            if i.get("items"):
                d.sections.append(Section(
                    f"detail_{i['kind']}", t(i["title"], i["title_ar"]),
                    table=_leak_table(i)))

    if not items and not (d.data_range or {}).get("first_day"):
        d.summary = [t("There is nothing to check for leaks yet: no sales are recorded. The figures below are "
                       "empty because there is nothing to measure, not because no money is leaking.",
                       "لا يوجد ما يُفحص بعد: لا توجد مبيعات مسجّلة. الأرقام أدناه فارغة لأنه لا يوجد ما يُقاس، لا لأنه "
                       "لا يوجد تسرّب.")]
        return d.prune()
    d.summary = [t(f"An estimated JD {monthly_total:,.0f} a month is leaking, and JD {tied_total:,.0f} of "
                   f"capital is tied up in stock that is not moving.",
                   f"يُقدَّر تسرّب {monthly_total:,.0f} د.أ شهرياً، و{tied_total:,.0f} د.أ رأس مال عالق في "
                   f"مخزون لا يتحرك.")]
    d.notes = [
        t("Monthly figures are rates estimated from recent behaviour, not amounts already lost. "
          "Tied-up capital is a balance, not a loss, and the two are never added together.",
          "الأرقام الشهرية معدلات مقدّرة من السلوك الأخير، وليست مبالغ خُسرت فعلاً. ورأس المال العالق "
          "رصيد وليس خسارة، والرقمان لا يُجمعان أبداً."),
        t("This report reads the whole business and is not narrowed by the period or branch filter.",
          "هذا التقرير يقرأ المؤسسة كاملة ولا يتأثر بفلتر الفترة أو الفرع."),
    ]
    return d.prune()


# What a finding's rows are about, when that is not a product.
LEAK_SUBJECTS = {"cashier_anomaly": t("Employee", "الموظف"), "supplier_price": t("Supplier", "المورد")}


def _leak_table(item: dict) -> Table:
    rows = item["items"]
    keys = [k for k in rows[0].keys() if k not in ("id", "employee_id", "supplier_id", "name_ar", "branch_ar")]
    labels = {
        "name": LEAK_SUBJECTS.get(item.get("kind"), t("Product", "الصنف")), "branch": t("Branch", "الفرع"), "stock": t("On hand", "المتوفر"),
        "value": t("Value at cost", "القيمة بالتكلفة"), "sold60": t("Sold in 60 days", "المباع بـ60 يوم"),
        "cost": t("Cost", "التكلفة"), "price": t("Price", "السعر"), "loss_90d": t("Shortfall, 90 days", "الفارق بـ90 يوم"),
        "since": t("Since", "منذ"), "quantity": t("Quantity", "الكمية"), "expiry_date": t("Expires", "تنتهي"),
        "daily_sales": t("Daily sales", "مبيعات يومية"), "pct": t("Increase", "نسبة الزيادة"),
        "extra_45d": t("Extra cost, 45 days", "تكلفة إضافية بـ45 يوم"),
        "discount_rate": t("Discount rate", "نسبة الخصم"), "peer_rate": t("Peer rate", "نسبة الزملاء"),
        "voids": t("Voided", "ملغية"), "void_rate": t("Void rate", "نسبة الإلغاء"),
        "excess_90d": t("Excess, 90 days", "الزائد بـ90 يوم"),
        "qty": t("Returned", "المرتجع"), "refunded": t("Refunded", "المبلغ المرجوع"),
        "profit_lost": t("Profit lost", "الربح الضائع"),
    }
    fmts = {"value": "money", "cost": "money3", "price": "money3", "loss_90d": "money", "extra_45d": "money",
            "excess_90d": "money", "stock": "qty", "sold60": "qty", "quantity": "qty", "daily_sales": "money3",
            "pct": "pct", "discount_rate": "pct", "peer_rate": "pct", "void_rate": "pct", "voids": "int", "qty": "qty", "refunded": "money", "profit_lost": "money",
            "since": "date", "expiry_date": "date"}
    cols = []
    for k in keys:
        if k == "name":
            cols.append(Col("label", labels["name"], "text"))
        else:
            cols.append(Col(k, labels.get(k, t(k, k)), fmts.get(k, "text")))
    out_rows = []
    for r in rows:
        d = {k: v for k, v in r.items() if k in keys}
        if "name" in r:
            d["label"] = _name(r)
        if r.get("branch"):
            d["branch"] = _name(r, "branch", "branch_ar")
        out_rows.append(d)
    return Table(columns=cols, rows=out_rows)


# ── 10. Sales Channels ───────────────────────────────────────────────────────

CHANNEL_LABELS = {
    "in_store": t("In store", "داخل المحل"),
    "online": t("Online store", "متجر إلكتروني"),
    "other": t("Other channel", "قناة أخرى"),
    "direct": t("Not classified", "غير مصنّفة"),
    "unknown": t("Not classified", "غير مصنّفة"),
}
SOURCE_LABELS = {
    "pos": t("POS connection", "اتصال نقطة بيع"),
    "import": t("Imported from a file", "مستوردة من ملف"),
    "manual": t("Entered directly", "مُدخلة مباشرة"),
}


async def sales_channels(org_id: str, f: Filters, **_) -> Document:
    org = await _org_row(org_id)
    d = _doc("sales_channels", org, f)
    d.data_range = await _data_range(org_id)

    chans, prev_chans, srcs, cur = await asyncio.gather(
        Q.channels(org_id, f.period.start, f.period.end, f.branch_id),
        Q.channels(org_id, f.prev.start, f.prev.end, f.branch_id) if f.prev else _empty_list(),
        Q.sources(org_id, f.period.start, f.period.end, f.branch_id),
        I.headline(org_id, f.period.start, f.period.end, f.branch_id),
    )
    prev_by = {c["channel"]: c for c in prev_chans}
    _share(chans)
    for c in chans:
        c["label"] = CHANNEL_LABELS.get(c["channel"], t(c["channel"], c["channel"]))
        c["margin"] = N.margin_pct(c["profit"], c["costed"])
        p = prev_by.get(c["channel"])
        c["change"] = delta_pct(c["revenue"], p["revenue"]) if p else None
    _share(srcs)
    for s in srcs:
        base = SOURCE_LABELS.get(s["source"], t(s["source"], s["source"]))
        s["label"] = ({"en": f"{base['en']} — {s['provider']}", "ar": f"{base['ar']} — {s['provider']}"}
                      if s["provider"] else base)

    unclassified = next((c for c in chans if c["channel"] in ("direct", "unknown")), None)
    classified_rev = sum(c["revenue"] or 0 for c in chans if c["channel"] not in ("direct", "unknown"))
    # The denominator is the channel rows' OWN total, not the headline figure.
    # Every counted sale appears in exactly one of these rows, so the share is a
    # share of something by construction and can never read above 100%.
    channel_rev = sum(c["revenue"] or 0 for c in chans)

    d.kpis = [
        Kpi("net_sales", t("Net sales", "صافي المبيعات"), cur["revenue"], "money"),
        Kpi("channels", t("Channels recorded", "قنوات مسجّلة"),
            sum(1 for c in chans if c["channel"] not in ("direct", "unknown")), "int"),
        Kpi("classified", t("Sales with a channel recorded", "مبيعات لها قناة مسجّلة"),
            round(100 * classified_rev / channel_rev, 1) if channel_rev else None, "pct"),
        Kpi("unclassified", t("Sales with no channel", "مبيعات بلا قناة"),
            (unclassified or {}).get("revenue"), "money", inverse=True),
    ]

    d.sections.append(Section(
        "channels", t("Sales by channel", "المبيعات حسب القناة"),
        note=t("Each completed sale belongs to exactly one channel, so these rows add up to net sales "
               "with nothing counted twice. A sale is only placed in a channel when the source "
               "recorded one — nothing is inferred.",
               "كل فاتورة مكتملة تنتمي لقناة واحدة فقط، فمجموع هذه السطور = صافي المبيعات بلا ازدواج. "
               "ولا تُنسب البيعة لقناة إلا إذا سجّلها المصدر — لا يوجد أي استنتاج."),
        chart=Chart("donut", x=[c["label"] for c in chans],
                    series=[{"name": t("Net sales", "صافي المبيعات"),
                             "data": [c["revenue"] for c in chans], "format": "money"}]),
        table=Table(columns=[Col("label", t("Channel", "القناة"), "text"),
                             Col("tx", t("Receipts", "الفواتير"), "int"),
                             Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                             Col("share", t("Share", "المساهمة"), "pct"),
                             Col("change", t("Change", "التغير"), "pct"),
                             Col("profit", t("Gross profit", "الربح الإجمالي"), "money"),
                             Col("margin", t("Margin", "الهامش"), "pct")],
                    rows=chans)))

    d.sections.append(Section(
        "sources", t("How the data reached IDRAK", "كيف وصلت البيانات إلى إدراك"),
        note=t("This is provenance, NOT a sales channel. A spreadsheet is a way of getting data in; it "
               "is not a place customers buy from, and several files can describe the very same shop.",
               "هذا مصدر وصول البيانات، وليس قناة بيع. ملف الإكسل طريقة لإدخال البيانات، لا مكاناً يشتري "
               "منه الزبائن، وقد تصف عدة ملفات المحل نفسه."),
        table=Table(columns=[Col("label", t("Source", "المصدر"), "text"),
                             Col("tx", t("Receipts", "الفواتير"), "int"),
                             Col("revenue", t("Net sales", "صافي المبيعات"), "money"),
                             Col("share", t("Share", "المساهمة"), "pct"),
                             Col("profit", t("Gross profit", "الربح الإجمالي"), "money")],
                    rows=srcs)))

    if unclassified and unclassified.get("revenue"):
        d.notes.append(t(f"JD {unclassified['revenue']:,.0f} of net sales carry no channel. They are "
                         f"shown as 'Not classified' rather than assigned to a channel on a guess.",
                         f"{unclassified['revenue']:,.0f} د.أ من صافي المبيعات بلا قناة مسجّلة. تظهر "
                         f"كـ«غير مصنّفة» بدل نسبها لقناة بالتخمين."))
    if not any(c["channel"] == "online" for c in chans):
        d.add_unavailable(t("E-commerce channel", "قناة المتجر الإلكتروني"),
                          t("No sale in this period arrived on an online channel. An e-commerce "
                            "integration would be needed to report one.",
                            "لم تصل أي بيعة في هذه الفترة عبر قناة إلكترونية. يلزم تكامل متجر إلكتروني "
                            "لعرضها."))
    d.summary = [t(f"{(100 * classified_rev / cur['revenue']) if cur['revenue'] else 0:.0f}% of net sales "
                   f"carry a recorded channel.",
                   f"{(100 * classified_rev / cur['revenue']) if cur['revenue'] else 0:.0f}% من صافي "
                   f"المبيعات لها قناة مسجّلة.")]
    return d.prune()


BUILDERS = {
    "business_overview": business_overview,
    "sales_performance": sales_performance,
    "profitability": profitability,
    "inventory": inventory,
    "customers": customers,
    "branch_performance": branch_performance,
    "employee_performance": employee_performance,
    "suppliers": suppliers,
    "money_leaks": money_leaks,
    "sales_channels": sales_channels,
}
