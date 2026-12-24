"""A synthetic business, for rendering reports without a database.

Nothing here touches a real organisation. It stands in for the query layer with
invented rows, so the REAL builders and the REAL renderers run end to end — the
code under test is the shipped code, and only the figures are made up.

Two jobs:
  * the renderer tests (`test_render.py`) check that a PDF, a workbook and a
    CSV come out of each of the ten reports, in both languages;
  * `tools/report_preview.py` uses it to produce the sample files and to feed a
    local preview of the web app.

Accuracy of the FIGURES is not proved here and this module never claims to —
that is what the real-PostgreSQL suite in `test_reports_integration.py` is for.
"""

from __future__ import annotations

import datetime as dt
import random
from contextlib import contextmanager
from unittest import mock

PRODUCTS = [
    ("Full-fat milk 1L", "حليب كامل الدسم 1 لتر", "Dairy", "ألبان"),
    ("Arabic bread, large", "خبز عربي كبير", "Bakery", "مخابز"),
    ("Chicken breast 1kg", "صدور دجاج 1 كغ", "Meat", "لحوم"),
    ("Olive oil 1L", "زيت زيتون 1 لتر", "Pantry", "مؤن"),
    ("Tomatoes 1kg", "بندورة 1 كغ", "Produce", "خضار"),
    ("Basmati rice 5kg", "أرز بسمتي 5 كغ", "Pantry", "مؤن"),
    ("Laundry detergent 3L", "منظف غسيل 3 لتر", "Household", "منزلية"),
    ("Mineral water 6×1.5L", "مياه معدنية 6×1.5 لتر", "Beverages", "مشروبات"),
    ("Labneh 500g", "لبنة 500 غرام", "Dairy", "ألبان"),
    ("Paracetamol 500mg", "باراسيتامول 500 ملغ", "Pharmacy", "صيدلية"),
    ("Toothpaste 100ml", "معجون أسنان 100 مل", "Household", "منزلية"),
    ("Instant coffee 200g", "قهوة سريعة التحضير 200 غ", "Beverages", "مشروبات"),
]
BRANCHES = [("Downtown", "وسط البلد", "Amman"), ("Sweifieh", "الصويفية", "Amman"),
            ("Irbid Centre", "إربد المركز", "Irbid")]
EMPLOYEES = [("Lama Haddad", "لمى حداد"), ("Omar Qasem", "عمر قاسم"),
             ("Rania Suleiman", "رانيا سليمان"), ("Yousef Barakat", "يوسف بركات")]
CUSTOMERS = [("Hala Nasser", "هالة ناصر"), ("Tareq Odeh", "طارق عودة"),
             ("Nadia Ismail", "نادية إسماعيل"), ("Samer Khoury", "سامر خوري"),
             ("Dina Marar", "دينا مرار")]
SUPPLIERS = [("Jordan Dairy Co.", "شركة الألبان الأردنية"), ("Levant Foods", "أغذية الشام"),
             ("Petra Distribution", "البتراء للتوزيع"), ("Amman Household", "عمّان للمنزليات")]

ORG = {"name": "Al Nashama Market", "name_ar": "سوق النشامى", "city": "Amman",
       "tax_number": "100200300", "currency": "JOD"}


def _rng(seed: int = 20261220) -> random.Random:
    return random.Random(seed)


def _products_rows(n: int = 12, scale: float = 1.0) -> list[dict]:
    r = _rng(11)
    out = []
    for i, (en, ar, cat_en, cat_ar) in enumerate(PRODUCTS[:n]):
        qty = round(r.uniform(40, 900) * scale, 0)
        price = round(r.uniform(0.5, 12.0), 3)
        revenue = round(qty * price, 3)
        cogs = round(revenue * r.uniform(0.55, 0.92), 3)
        profit = round(revenue - cogs, 3)
        out.append({"id": f"p{i}", "name": en, "name_ar": ar, "category": cat_en,
                    "category_ar": cat_ar, "qty": qty, "revenue": revenue, "cogs": cogs,
                    "profit": profit,
                    "margin": round(100 * profit / revenue, 1) if revenue else None,
                    "below_cost_lines": 1 if i == 6 else 0})
    out.sort(key=lambda x: -x["revenue"])
    return out


def _category_rows() -> list[dict]:
    agg: dict[str, dict] = {}
    for p in _products_rows():
        k = p["category"]
        a = agg.setdefault(k, {"name": k, "name_ar": p["category_ar"], "qty": 0.0,
                               "revenue": 0.0, "cogs": 0.0, "profit": 0.0})
        for f in ("qty", "revenue", "cogs", "profit"):
            a[f] += p[f]
    rows = sorted(agg.values(), key=lambda x: -x["revenue"])
    for a in rows:
        a["margin"] = round(100 * a["profit"] / a["revenue"], 1) if a["revenue"] else None
    return rows


def _branch_rows(scale: float = 1.0) -> list[dict]:
    r = _rng(7)
    out = []
    for i, (en, ar, city) in enumerate(BRANCHES):
        gross = round(r.uniform(9000, 31000) * scale, 3)
        returns = round(gross * r.uniform(0.005, 0.03), 3)
        tx = int(r.uniform(400, 1800) * scale)
        profit = round((gross - returns) * r.uniform(0.17, 0.3), 3)
        out.append({"id": f"b{i}", "name": en, "name_ar": ar, "city": city,
                    "revenue": round(gross - returns, 3), "profit": profit, "tx": tx,
                    "costed": round(gross - returns, 3),
                    "returns_value": returns, "returns": int(tx * 0.01),
                    "discounts": round(gross * 0.02, 3), "gross_sales": gross})
    # One branch opened this period and has sold nothing yet: a real zero.
    out.append({"id": "b9", "name": "Zarqa (new)", "name_ar": "الزرقاء (جديد)", "city": "Zarqa",
                "revenue": 0, "profit": 0, "costed": 0, "tx": 0, "returns_value": 0, "returns": 0,
                "discounts": 0, "gross_sales": 0})
    out.sort(key=lambda x: -x["revenue"])
    return out


def _headline(scale: float = 1.0) -> dict:
    brs = _branch_rows(scale)
    gross = sum(b["gross_sales"] for b in brs)
    returns = sum(b["returns_value"] for b in brs)
    rev = gross - returns
    tx = sum(b["tx"] for b in brs)
    profit = sum(b["profit"] for b in brs)
    gross_profit = round(profit * 1.04, 3)
    return {
        "gross_sales": round(gross, 3), "returns_value": round(returns, 3),
        "revenue": round(rev, 3), "net_sales": round(rev, 3), "tx": tx,
        "discounts": round(sum(b["discounts"] for b in brs), 3),
        "voids": int(tx * 0.004), "returns": sum(b["returns"] for b in brs),
        "customers": int(tx * 0.31), "gross_profit": gross_profit, "profit": profit,
        "returns_profit": round(gross_profit - profit, 3),
        "units": round(tx * 3.4, 1),
        "basket": round(gross / tx, 3) if tx else 0,
        "margin": round(100 * profit / rev, 2) if rev else 0,
        "gross_margin_before_returns": round(100 * gross_profit / gross, 2) if gross else 0,
        "tax": round(rev * 0.16, 3), "shipping": 0.0, "fees": 0.0, "collected": round(rev * 1.16, 3),
        "costed_revenue": round(rev, 3), "lines_without_cost": 0, "cost_lines": tx * 3,
        "revenue_without_cost": 0.0, "cost_coverage_pct": 100.0, "profit_incomplete": False,
        "units_per_tx": 3.4,
    }


def _series(start: dt.date, end: dt.date) -> list[dict]:
    r = _rng(3)
    out, d = [], start
    while d <= end:
        rev = round(r.uniform(700, 2100), 3)
        out.append({"d": d.isoformat(), "revenue": rev, "tx": int(rev / 4.2),
                    "profit": round(rev * r.uniform(0.17, 0.3), 3),
                    "returns_value": round(rev * 0.012, 3),
                    "discounts": round(rev * 0.02, 3)})
        d += dt.timedelta(days=1)
    return out


def _monthly(start: dt.date, end: dt.date) -> list[dict]:
    r = _rng(4)
    out, d = [], start.replace(day=1)
    while d <= end:
        rev = round(r.uniform(22000, 48000), 3)
        out.append({"d": d.strftime("%Y-%m"), "revenue": rev, "tx": int(rev / 4.2),
                    "profit": round(rev * r.uniform(0.18, 0.28), 3),
                    "returns_value": round(rev * 0.012, 3),
                    "discounts": round(rev * 0.02, 3)})
        d = (d.replace(day=28) + dt.timedelta(days=5)).replace(day=1)
    return out


def _employee_rows(scale: float = 1.0) -> list[dict]:
    r = _rng(9)
    out = []
    for i, (en, ar) in enumerate(EMPLOYEES):
        gross = round(r.uniform(4000, 16000) * scale, 3)
        tx = int(r.uniform(300, 1100) * scale)
        out.append({"id": f"e{i}", "name": en, "name_ar": ar, "job_title": "cashier",
                    "branch": BRANCHES[i % len(BRANCHES)][0],
                    "branch_ar": BRANCHES[i % len(BRANCHES)][1],
                    "tx": tx, "revenue": round(gross * 0.985, 3), "gross_sales": gross,
                    "discounts": round(gross * r.uniform(0.005, 0.06), 3),
                    "returns": int(tx * 0.012), "returns_value": round(gross * 0.015, 3),
                    "voids": int(tx * r.uniform(0.002, 0.02))})
    out.sort(key=lambda x: -x["revenue"])
    return out


def _customer_rows() -> list[dict]:
    r = _rng(13)
    out = []
    for i, (en, ar) in enumerate(CUSTOMERS):
        orders = r.randint(2, 19)
        spend = round(orders * r.uniform(8, 60), 3)
        out.append({"id": f"c{i}", "name": en, "name_ar": ar, "city": "Amman",
                    "first_seen": "2026-02-11", "orders": orders, "spend": spend,
                    "profit": round(spend * 0.24, 3),
                    "first_in_period": "2026-11-22", "last_in_period": "2026-12-16"})
    out.sort(key=lambda x: -x["spend"])
    return out


def _supplier_rows(scale: float = 1.0) -> list[dict]:
    r = _rng(17)
    out = []
    for i, (en, ar) in enumerate(SUPPLIERS):
        orders = r.randint(2, 14)
        out.append({"id": f"s{i}", "name": en, "name_ar": ar, "category": "grocery",
                    "payment_terms_days": 30, "orders": orders,
                    "spend": round(orders * r.uniform(400, 2600) * scale, 3),
                    "units": round(orders * r.uniform(50, 400), 1),
                    "products": r.randint(3, 22),
                    "first_order": "2026-11-21", "last_order": "2026-12-18"})
    out.sort(key=lambda x: -x["spend"])
    return out


def _leaks() -> list[dict]:
    return [
        {"kind": "below_cost", "severity": "high", "amount_jod": 412.5,
         "title": "3 products are sold below cost — about JD 413 lost every month",
         "title_ar": "3 أصناف عم تنباع بأقل من سعر التكلفة — خسارة تقريباً 413 د.أ كل شهر",
         "body": "The supplier raised the cost but the shelf price was never updated.",
         "body_ar": "المورد رفع السعر وسعر البيع ما تعدّل.",
         "link": "/app/products?filter=below_cost",
         "items": [{"id": "p6", "name": "Laundry detergent 3L", "name_ar": "منظف غسيل 3 لتر",
                    "cost": 4.1, "price": 3.85, "loss_90d": 1237.5, "since": "2026-10-02"}]},
        {"kind": "stockout", "severity": "high", "amount_jod": 980.0,
         "title": "4 best sellers are out of stock",
         "title_ar": "4 من أكثر الأصناف مبيعاً خلصت",
         "body": "Open the reorder planner to send purchase orders now.",
         "body_ar": "افتح مخطط إعادة الطلب وابعث الطلبيات هلأ.",
         "link": "/app/insights/reorder",
         "items": [{"id": "p1", "name": "Arabic bread, large", "name_ar": "خبز عربي كبير",
                    "branch": "Downtown", "branch_ar": "وسط البلد", "daily_sales": 18.4}]},
        {"kind": "dead_stock", "severity": "medium", "amount_jod": 2140.0,
         "title": "JD 2,140 is stuck in 23 items that barely sell",
         "title_ar": "2,140 د.أ عالقة في 23 صنفاً ما بتنباع تقريباً",
         "body": "These items sold almost nothing in the last 60 days.",
         "body_ar": "هالأصناف ما انباع منها إشي تقريباً آخر 60 يوم.",
         "link": "/app/products?filter=dead",
         "items": [{"id": "p9", "name": "Paracetamol 500mg", "name_ar": "باراسيتامول 500 ملغ",
                    "stock": 140, "value": 322.0, "sold60": 2}]},
        {"kind": "expiring", "severity": "medium", "amount_jod": 318.0,
         "title": "9 batches expire within 14 days (JD 318 at cost)",
         "title_ar": "9 دفعات بتنتهي صلاحيتها خلال 14 يوم (318 د.أ بسعر التكلفة)",
         "body": "Move them to the front, bundle them, or ask the supplier for a swap.",
         "body_ar": "قدّمها عالرف، اعمل عليها عرض، أو اطلب من المورد يبدّلها.",
         "link": "/app/products?filter=expiring",
         "items": [{"id": "p8", "name": "Labneh 500g", "name_ar": "لبنة 500 غرام",
                    "branch": "Sweifieh", "branch_ar": "الصويفية", "quantity": 40, "expiry_date": "2026-12-27",
                    "value": 86.0}]},
    ]


def _split(head: dict, key: str, shares: list[tuple[str, float]],
           providers: dict[str, str] | None = None) -> list[dict]:
    """Divide one headline between channels or sources, losing nothing.

    The last slice takes the remainder, so the rows always add back up to the
    headline exactly — the property the real queries have and the reports rely
    on when they call a row's share a share of net sales.
    """
    rev, tx = head["revenue"] or 0, head["tx"] or 0
    profit, rets = head["profit"] or 0, head["returns"] or 0
    out, used_rev, used_tx, used_profit, used_rets = [], 0.0, 0, 0.0, 0
    for i, (name, share) in enumerate(shares):
        last = i == len(shares) - 1
        r = round(rev - used_rev, 3) if last else round(rev * share, 3)
        n = tx - used_tx if last else int(tx * share)
        pf = round(profit - used_profit, 3) if last else round(profit * share, 3)
        rt = rets - used_rets if last else int(rets * share)
        used_rev += r
        used_tx += n
        used_profit += pf
        used_rets += rt
        row = {key: name, "tx": n, "revenue": r, "profit": pf, "costed": r, "returns": rt}
        if providers is not None:
            row["provider"] = providers.get(name, "")
        out.append(row)
    return out


# ── the stand-in itself ──────────────────────────────────────────────────────

@contextmanager
def synthetic_business():
    """Replace the reports' data sources with the invented business above.

    Everything else — the filter resolution, the ten builders, the document
    shape and all three renderers — is the shipped code, unmodified.
    """
    from .. import insights as I
    from . import builders as B
    from . import queries as Q

    async def a(v):
        return v

    anchor = dt.date(2026, 12, 18)

    async def headline(org_id, start, end, branch_id=None):
        span = (end - start).days + 1
        # The comparison window has to differ from the current one, or every
        # change reads 0.0% and the samples prove nothing about deltas.
        drift = 1.0 + ((start.toordinal() % 17) - 8) / 100.0
        scale = max(0.15, span / 30.0) * (0.42 if branch_id else 1.0) * drift
        return _headline(scale)

    async def channels(org_id, start, end, branch_id=None):
        return _split(await headline(org_id, start, end, branch_id), "channel",
                      [("in_store", 0.858), ("online", 0.087), ("direct", 0.055)])

    async def sources(org_id, start, end, branch_id=None):
        return _split(await headline(org_id, start, end, branch_id), "source",
                      [("pos", 0.858), ("import", 0.087), ("manual", 0.055)],
                      providers={"pos": "loyverse"})

    patches = [
        mock.patch.object(I, "window_end", lambda org_id: a(anchor)),
        mock.patch.object(I, "data_end", lambda org_id: a(anchor - dt.timedelta(days=1))),
        mock.patch.object(I, "headline", headline),
        mock.patch.object(I, "leaks", lambda org_id: a(_leaks())),
        mock.patch.object(I, "rfm", lambda org_id: a({
            "segments": [{"key": "champions", "en": "Champions", "ar": "الأبطال", "count": 24, "revenue": 4120.0},
                         {"key": "loyal", "en": "Loyal", "ar": "الأوفياء", "count": 58, "revenue": 6310.0},
                         {"key": "at_risk", "en": "At risk", "ar": "معرّضين للخسارة", "count": 31, "revenue": 1890.0},
                         {"key": "new", "en": "New", "ar": "جداد", "count": 44, "revenue": 1210.0}],
            "customers": [], "at_risk": [],
            "coverage": {"total": 203, "active": 157, "qualifies_for_segments": True,
                         "min_customers_for_segments": 20}})),
        mock.patch.object(I, "reorder", lambda org_id, cover=14, branch_id=None: a({
            "groups": [{"supplier_id": "s0", "supplier": s["name"], "supplier_ar": s["name_ar"],
                        "email": None, "lines": [{}] * (i + 2), "total": round(s["spend"] * 0.21, 3),
                        "critical": i} for i, s in enumerate(_supplier_rows())],
            "total": 3120.5, "lines": 27, "critical": 6, "ramadan_in_days": 62})),
        mock.patch.object(B, "_org_row", lambda org_id: a(dict(ORG))),
        mock.patch.object(B, "_data_range", lambda org_id: a({"first_day": "2026-01-02",
                                                              "last_day": anchor.isoformat()})),
        mock.patch.object(Q, "daily_series", lambda o, s, e, b=None: a(_series(s, e))),
        mock.patch.object(Q, "monthly_series", lambda o, s, e, b=None: a(_monthly(s, e))),
        mock.patch.object(Q, "products", lambda o, s, e, b=None, limit=100, offset=0, order="revenue":
                          a(_products_rows()[offset:offset + limit])),
        mock.patch.object(Q, "products_count", lambda o, s, e, b=None: a(len(PRODUCTS))),
        mock.patch.object(Q, "categories", lambda o, s, e, b=None: a(_category_rows())),
        mock.patch.object(Q, "branches", lambda o, s, e: a(_branch_rows((e - s).days / 30 + 0.1))),
        mock.patch.object(Q, "employees", lambda o, s, e, b=None: a(_employee_rows())),
        mock.patch.object(Q, "unattributed_sales", lambda o, s, e, b=None:
                          a({"tx": 214, "revenue": 1840.25})),
        mock.patch.object(Q, "customers", lambda o, s, e, b=None, limit=50: a(_customer_rows()[:limit])),
        mock.patch.object(Q, "customer_totals", lambda o, s, e, b=None: a({
            "known": 157, "known_tx": 612, "known_revenue": 18420.5,
            "anon_tx": 2104, "anon_revenue": 41280.75,
            "new_customers": 23, "repeat_customers": 96})),
        mock.patch.object(Q, "suppliers_purchases", lambda o, s, e, b=None: a(_supplier_rows())),
        mock.patch.object(Q, "supplier_cost_trend", lambda o, s, e: a(
            [{"d": m, "spend": v, "orders": n} for m, v, n in
             [("2026-08", 8200.0, 7), ("2026-09", 9100.0, 8), ("2026-10", 8750.0, 7),
              ("2026-11", 10400.0, 9), ("2026-12", 6300.0, 5)]])),
        # Split from the same headline the rest of the reports read, because in
        # the real query every counted sale lands in exactly one channel and in
        # exactly one source — so these rows have to add back up to net sales.
        mock.patch.object(Q, "channels", channels),
        mock.patch.object(Q, "sources", sources),
        mock.patch.object(Q, "payment_methods", lambda o, s, e, b=None: a([
            {"method": "cash", "tx": 1890, "revenue": 38110.0},
            {"method": "card", "tx": 702, "revenue": 18420.75},
            {"method": "cliq", "tx": 124, "revenue": 3170.0}])),
        mock.patch.object(Q, "below_cost", lambda o, s, e, b=None, limit=50: a([
            {"id": "p6", "name": "Laundry detergent 3L", "name_ar": "منظف غسيل 3 لتر",
             "qty": 310, "avg_price": 3.85, "avg_cost": 4.1, "loss": 77.5},
            {"id": "p11", "name": "Instant coffee 200g", "name_ar": "قهوة سريعة التحضير 200 غ",
             "qty": 88, "avg_price": 5.2, "avg_cost": 5.35, "loss": 13.2}])),
        mock.patch.object(Q, "inventory_summary", lambda o, b=None: a({
            "units": 18420.0, "value": 42180.75, "lines_in_stock": 806, "lines_out": 37,
            "lines_low": 64, "products": 843, "uncosted_units": 0})),
        mock.patch.object(Q, "inventory_lines", lambda o, b=None, kind="all", limit=100, offset=0: a([
            {"id": p["id"], "name": p["name"], "name_ar": p["name_ar"], "sku": f"SKU-{i:04d}",
             "category": p["category"], "category_ar": p["category_ar"],
             "branch": BRANCHES[i % 3][0], "branch_ar": BRANCHES[i % 3][1],
             "quantity": 10 + i * 7, "cost": round(1.2 + i * 0.4, 3), "price": round(1.8 + i * 0.5, 3),
             "reorder_level": 10, "value": round((10 + i * 7) * (1.2 + i * 0.4), 3)}
            for i, p in enumerate(_products_rows())][offset:offset + limit])),
        mock.patch.object(Q, "inventory_count", lambda o, b=None, kind="all": a(843)),
        mock.patch.object(Q, "has_expiry_data", lambda o: a(True)),
        mock.patch.object(Q, "expiring_batches", lambda o, anchor_, within=30, b=None: a([
            {"name": "Labneh 500g", "name_ar": "لبنة 500 غرام", "branch": "Sweifieh",
             "branch_ar": "الصويفية", "quantity": 40, "expiry_date": "2026-12-27", "value": 86.0},
            {"name": "Full-fat milk 1L", "name_ar": "حليب كامل الدسم 1 لتر", "branch": "Downtown",
             "branch_ar": "وسط البلد", "quantity": 72, "expiry_date": "2027-01-04", "value": 64.8}])),
        mock.patch.object(Q, "slow_movers", lambda o, anchor_, b=None, days=60, limit=50: a([
            {"id": "p9", "name": "Paracetamol 500mg", "name_ar": "باراسيتامول 500 ملغ",
             "stock": 140, "value": 322.0, "sold": 2},
            {"id": "p10", "name": "Toothpaste 100ml", "name_ar": "معجون أسنان 100 مل",
             "stock": 96, "value": 211.2, "sold": 1}])),
    ]
    for p in patches:
        p.start()
    try:
        yield anchor
    finally:
        for p in reversed(patches):
            p.stop()


# ── the same business, with nothing in it ────────────────────────────────────

def _hollow(v):
    """What a query returns for a business with no data.

    PostgreSQL does not drop the columns of an aggregate when no rows match: it
    returns one row with every key present and NULL in it. A report has to read
    that and print "no data", not crash and not print a confident zero — so the
    hollow shape keeps the keys and empties the values.
    """
    if isinstance(v, list):
        return []
    if isinstance(v, dict):
        return {k: _hollow(x) for k, x in v.items()}
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return None
    return v


@contextmanager
def empty_business():
    """A brand-new shop: a name, a currency, and not one sale.

    Built by hollowing out the synthetic business, so it stays in step with it
    automatically — a source added to one is a source emptied in the other.
    """
    from .. import insights as I
    from . import builders as B
    from . import queries as Q

    with synthetic_business() as anchor:
        async def hollow_call(fn, *a, **k):
            return _hollow(await fn(*a, **k))

        def wrap(fn):
            def go(*a, **k):
                return hollow_call(fn, *a, **k)
            return go

        async def none(*a, **k):
            return None

        async def zero(*a, **k):
            return 0

        async def false(*a, **k):
            return False

        keep = {"window_end", "_org_row"}
        extra = [
            mock.patch.object(I, "data_end", none),
            mock.patch.object(B, "_data_range",
                              lambda o: _ready({"first_day": None, "last_day": None})),
            mock.patch.object(Q, "has_expiry_data", false),
        ]
        for mod in (I, Q):
            for name in dir(mod):
                fn = getattr(mod, name)
                if name.startswith("_") or name in keep or not callable(fn):
                    continue
                if not getattr(fn, "__module__", "").startswith("app."):
                    continue
                if name.endswith("_count"):
                    extra.append(mock.patch.object(mod, name, zero))
                elif any(p.attribute == name for p in extra):
                    continue
                else:
                    extra.append(mock.patch.object(mod, name, wrap(fn)))
        for p in extra:
            p.start()
        try:
            yield anchor
        finally:
            for p in reversed(extra):
                p.stop()


async def _ready(v):
    return v
