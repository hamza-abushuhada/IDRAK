from __future__ import annotations

import asyncio
import calendar
import datetime as dt
import math
import statistics
from collections import defaultdict

from .. import db
from . import salesnet as N

RAMADAN = [(dt.date(2025, 3, 1), dt.date(2025, 3, 29)), (dt.date(2026, 2, 18), dt.date(2026, 3, 19)), (dt.date(2027, 2, 8), dt.date(2027, 3, 9)),
           (dt.date(2028, 1, 28), dt.date(2028, 2, 26))]
EVENTS = [
    (dt.date(2026, 11, 14), "National Day weekend", "عطلة نهاية الأسبوع"),
    (dt.date(2026, 12, 25), "Christmas & New Year season", "موسم الأعياد ورأس السنة"),
    (dt.date(2027, 1, 30), "Mid-year school break", "عطلة منتصف العام الدراسي"),
    (dt.date(2027, 2, 8), "Ramadan begins (expected)", "بداية رمضان (متوقع)"),
    (dt.date(2027, 3, 10), "Eid al-Fitr (expected)", "عيد الفطر (متوقع)"),
    (dt.date(2027, 5, 16), "Eid al-Adha (expected)", "عيد الأضحى (متوقع)"),
]


def in_ramadan(d: dt.date) -> bool:
    return any(a <= d <= b for a, b in RAMADAN)


def ramadan_in_days(t: dt.date) -> int | None:
    """Days until Ramadan starts, 0 while it lasts."""
    return next((max(0, (a - t).days) for a, b in RAMADAN if b >= t), None)


def today() -> dt.date:
    return (dt.datetime.now(dt.timezone(dt.timedelta(hours=3)))).date()


# Share of net revenue coming back before returns are worth a merchant's attention.
RETURNS_FLOOR = 0.05


def _growth(now: float | None, before: float | None) -> float | None:
    """Percentage change, or None when there is nothing honest to compare with.

    A previous period of zero has no percentage, and that part was always right.
    But a previous period that is a rounding error beside the current one is no
    better: a business whose first days happen to fall inside the comparison
    window reports "+21,730%", which tells a merchant nothing and reads like an
    alarm. Past a hundredfold the figure has stopped being growth and started
    being an artefact of an almost empty window, so the answer is the same as
    for zero — unavailable, not a number.

    A negative base is refused for the same reason: "profit rose 400%" from a
    loss is a sentence with no meaning.

    This changes no money. Every total, cost and margin is computed exactly as
    before; only the comparison label is withheld when it would mislead.
    """
    if not before or before <= 0 or now is None:
        return None
    if now > 0 and before < now / 100:
        return None
    return round(100 * (now - before) / before, 1)



# How far back the latest sale may be for a business to count as "live". A business
# whose only data is an older import keeps its windows anchored to that data.
ACTIVE_DAYS = 90


# "بضاعة مفقودة" (shrinkage) في كاشف التسريب: مُطفأ، ولا يُعرض لأي تاجر.
#
# المعادلة تقارن (كل المستلم − كل المباع) بـ inventory_levels، وهي لقطة جرد
# واحدة. ثلاثة أمور تجعل الناتج بلا معنى على بيانات مستوردة:
#   • ملف المخزون هو الرصيد الافتتاحي نفسه، والمعادلة تفترضه صفراً — فكل قطعة
#     كان التاجر يملكها أصلاً تُحتسب مسروقة.
#   • inventory_levels لا يتحرّك مع بيع أو شراء مستورد من ملف (data.py هو
#     الكاتب الوحيد على ذلك المسار)، فـ"الموجود" هو نفسه الرقم الذي كتبه
#     الاستيراد: لا يوجد جرد ثانٍ يُقارَن به أصلاً.
#   • قياس الفاقد يحتاج جردين في لحظتين. المخطط يخزّن رصيداً واحداً لكل
#     (فرع، صنف) بلا تاريخ، فلا يمكن قياسه بعد.
#
# إعادته تحتاج سجلّ جرد مؤرّخاً (stock_counts) تُقاس الحركة بعده، لا تعديل
# هذا الاستعلام. seed/fix_stock_consistency.py يعيد كتابة تاريخ المشتريات
# ليجعل (المستلم − المباع) = الموجود في البيانات التجريبية، وهو الدليل على أن
# الاستعلام كُتب لعالم يتحقّق فيه هذا التطابق — ولا يتحقّق إلا هناك.
SHRINKAGE_ENABLED = False


async def window_end(org_id: str) -> dt.date:
    """End of the "last N days" windows the user sees (Dashboard, goals, products, branches).

    Live business (any sale in the last ACTIVE_DAYS, or none at all): TODAY in Amman time,
    so today's sales count even if there were none yesterday. Historical-only data: its
    last day with sales, so an old import isn't shown as an empty window. Never later than
    today (future-dated imports don't stretch the window). Custom ranges bypass this.
    """
    c = db.cache_get(("window_end", org_id), 60)
    if c:
        return c
    t = today()
    v = await db.fetchval("select max(amman_date(sold_at)) from sales where org_id=$1 and amman_date(sold_at) <= amman_date(now())", org_id)
    last = dt.date.fromisoformat(v) if isinstance(v, str) else v
    end = t if last is None or last >= t - dt.timedelta(days=ACTIVE_DAYS) else last
    return db.cache_set(("window_end", org_id), end)


async def data_end(org_id: str) -> dt.date:
    """Last COMPLETE day with sales (before today). For forecasts, alerts, reorder and
    other models that must not read a partial day; not for user-facing windows."""
    c = db.cache_get(("data_end", org_id), 120)
    if c:
        return c
    v = await db.fetchval("select max(amman_date(sold_at)) from sales where org_id=$1 and amman_date(sold_at) < amman_date(now())", org_id)
    return db.cache_set(("data_end", org_id), dt.date.fromisoformat(v) if v else today())


def month_pace(actual: float, today_so_far: float, end: dt.date) -> float:
    """Where a month's sales land if its finished days are a guide.

    Today is left out until it is over: half a day counted as a whole one makes every
    morning look like a bad month. One rule, for the dashboard and the Goals screen."""
    whole = calendar.monthrange(end.year, end.month)[1]
    if end < today():
        return actual / end.day * whole
    if end.day == 1:
        return actual * whole
    return max(actual, (actual - today_so_far) / (end.day - 1) * whole)


def _r(x, n=3):
    return None if x is None else round(float(x), n)


def _branch_filter(branch_id, idx):
    return (f" and s.branch_id = ${idx}", [branch_id]) if branch_id else ("", [])


async def headline(org_id: str, start: dt.date, end: dt.date, branch_id: str | None = None) -> dict:
    """The headline money figures of one window: the Dashboard's own numbers.

    Lifted out of `dashboard()` unchanged so the Reports Centre can ask for the
    very same figures instead of writing its own sums. Two readings of "net
    sales for September" cannot disagree if only one query computes it.

    Every figure of sales is BEFORE tax, whichever way the source stored it;
    `tax`, `shipping` and `collected` (all the shopper paid) stand beside them.
    Profit and margin cover the sales whose cost is known and are None when none
    is: a missing cost is not a margin of 100%.

    Keys: gross_sales, returns_value, revenue (= net sales), tax, shipping, fees,
    collected, tx, discounts, voids, returns, customers, gross_profit, profit (net
    of returns), units, net_sales, returns_profit, basket, margin,
    gross_margin_before_returns, units_per_tx, and the cost coverage beside them:
    costed_revenue, lines_without_cost, cost_lines, revenue_without_cost,
    cost_coverage_pct, profit_incomplete.
    """
    bf, bargs = _branch_filter(branch_id, 4)
    r = await db.fetchrow(f"""
        with s as (select s.*, {N.SIGN} sg, {N.LAB_FLIP} lab_flip
                   from sales s where s.org_id=$1 and amman_date(s.sold_at) between $2 and $3 {bf}),
             m as (select s.status, s.sg, s.customer_id, (s.status='completed' or s.lab_flip) sold,
                          {N.NET_SALE} net, s.tax + s.charges_tax tax, s.shipping, s.fees, {N.COLLECTED} collected,
                          sm.units, sm.lines, sm.uncosted_lines, sm.known, sm.discount disc, sm.costed, sm.profit
                   from s cross join lateral {N.SALE_MONEY})
        select coalesce(sum(net) filter (where sold),0) gross_sales,
               coalesce(sum(net) filter (where status='returned'),0) returns_value,
               coalesce(sum(net*sg),0) revenue,
               coalesce(sum(tax*sg),0) tax,
               coalesce(sum(shipping*sg),0) shipping,
               coalesce(sum(fees*sg),0) fees,
               coalesce(sum(collected*sg),0) collected,
               count(*) filter (where status='completed') tx,
               coalesce(sum(disc) filter (where status='completed'),0) discounts,
               count(*) filter (where status='void') voids,
               count(*) filter (where status='returned') returns,
               count(distinct customer_id) filter (where status='completed') customers,
               case when bool_or(known) then sum(profit) filter (where sold) end gross_profit,
               case when bool_or(known) then sum(profit*sg) end profit,
               coalesce(sum(costed) filter (where sold),0) gross_costed,
               coalesce(sum(costed*sg),0) costed_revenue,
               coalesce(sum(units*sg),0) units,
               coalesce(sum(uncosted_lines) filter (where sold),0) lines_without_cost,
               coalesce(sum(lines) filter (where sold),0) cost_lines,
               coalesce(sum(net-costed) filter (where sold),0) revenue_without_cost
        from m""", org_id, start, end, *bargs)
    # revenue = NET sales (after returns); basket = average ticket of completed sales.
    r["net_sales"] = r["revenue"]
    if not r["tx"] and not r["returns"]:
        # Nothing was sold, so there is no cost to be missing: a plain zero.
        r["profit"], r["gross_profit"] = r["profit"] or 0, r["gross_profit"] or 0
    r["returns_profit"] = None if r["gross_profit"] is None or r["profit"] is None else r["gross_profit"] - r["profit"]
    r["basket"] = r["gross_sales"] / r["tx"] if r["tx"] else 0
    r["margin"] = N.margin_pct(r["profit"], r["costed_revenue"])
    r["gross_margin_before_returns"] = N.margin_pct(r["gross_profit"], r["gross_costed"])
    r["units_per_tx"] = r["units"] / r["tx"] if r["tx"] else 0
    # Sales, revenue and quantities stand on their own; profit and margin depend on
    # a cost somebody recorded. Where part of the window has none, say so next to
    # the number instead of leaving the reader to assume it is complete.
    lines, without = int(r["cost_lines"] or 0), int(r["lines_without_cost"] or 0)
    r["cost_lines"], r["lines_without_cost"] = lines, without
    r["profit_incomplete"] = bool(without)
    r["cost_coverage_pct"] = round(100 * (lines - without) / lines, 1) if lines else None
    return r


@db.cached(180)
async def dashboard(org_id: str, days: int = 30, branch_id: str | None = None,
                    start: dt.date | None = None, end: dt.date | None = None) -> dict:
    # نطاق صريح يغلب "آخر N يوم": المالك بيسأل "شو صار بين ١ و ١٥ أيلول؟"
    # ومو لازم نجيبره على 7/30/90. لو انعطى طرف واحد نكمّل الثاني منه.
    if end is None:
        end = await window_end(org_id)
    if start is None:
        start = end - dt.timedelta(days=days - 1)
    if start > end:
        start, end = end, start
    span = (end - start).days + 1
    days = max(1, span)
    pstart, pend = start - dt.timedelta(days=span), start - dt.timedelta(days=1)
    bf, bargs = _branch_filter(branch_id, 4)

    async def kpis(a, b):
        return await headline(org_id, a, b, branch_id)


    q_series = db.fetch(f"""
        select amman_date(s.sold_at) d, sum({N.NET_SALE}*{N.SIGN}) revenue, count(*) filter (where s.status='completed') tx,
               {N.GROUP_PROFIT} profit, {N.GROUP_COSTED} costed
        from sales s cross join lateral {N.SALE_MONEY} where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1 order by 1""", org_id, start, end, *bargs)
    # Added up by product first, named after. Joined before the grouping, a year of
    # one supermarket had every line read again for each of its products.
    q_top = db.fetch(f"""
        select p.id, p.name, p.name_ar, t.qty, t.revenue, t.profit, t.margin
        from (select si.product_id, sum(si.quantity*{N.SIGN}) qty, sum({N.NET_LINE}*{N.SIGN}) revenue,
                     sum({N.LINE_PROFIT}*{N.SIGN}) profit, {N.LINE_MARGIN} margin
              from sale_items si join sales s on s.id=si.sale_id
              join {N.line_gross()} lg on lg.sale_id=si.sale_id
              where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
              group by 1) t join products p on p.id=t.product_id
        order by t.revenue desc limit 10""", org_id, start, end, *bargs)
    q_cats = db.fetch(f"""
        select coalesce(c.name,'Uncategorised') name, case when c.id is null then 'بلا فئة' else c.name_ar end name_ar,
               sum({N.NET_LINE}*{N.SIGN}) revenue, sum({N.LINE_PROFIT}*{N.SIGN}) profit, {N.LINE_MARGIN} margin
        from sale_items si join sales s on s.id=si.sale_id join products p on p.id=si.product_id left join categories c on c.id=p.category_id
        join {N.line_gross()} lg on lg.sale_id=si.sale_id
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1,2
        union all
        -- A refund given as an amount names no product, so it belongs to no category.
        -- It is its own line, or the categories would add up to more than net sales.
        select 'Refunds without a product', 'مرتجعات بمبلغ بلا صنف', sum({N.NET_SALE}*{N.SIGN}), null, null
        from sales s where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
          and not exists (select 1 from sale_items si where si.sale_id=s.id) having sum({N.NET_SALE}*{N.SIGN}) <> 0
        order by revenue desc""", org_id, start, end, *bargs)
    q_heat = db.fetch(f"""
        select extract(isodow from s.sold_at at time zone 'Asia/Amman')::int dow, extract(hour from s.sold_at at time zone 'Asia/Amman')::int h, count(*) n
        from sales s where s.org_id=$1 and s.status='completed' and amman_date(s.sold_at) between $2 and $3 {bf} group by 1,2""", org_id, start, end, *bargs)
    q_pay = db.fetch(f"""select payment_method m, count(*) filter (where s.status='completed') n, sum({N.NET_SALE}*{N.SIGN}) revenue from sales s
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf} group by 1 order by 2 desc""", org_id, start, end, *bargs)
    # توحيد القنوات: كل فاتورة مكتملة في قناة واحدة، فمجموع القنوات = الإجمالي (بلا ازدواج).
    # القيم: in_store (كاشير)، online (متجر)، other (مصدر آخر)، direct (إدخال/استيراد مباشر).
    q_channels = db.fetch(f"""select coalesce(s.channel,'direct') channel, count(*) filter (where s.status='completed') tx, sum({N.NET_SALE}*{N.SIGN}) revenue,
            {N.GROUP_PROFIT} profit, {N.GROUP_COSTED} costed
        from sales s cross join lateral {N.SALE_MONEY} where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {bf}
        group by 1 order by revenue desc""", org_id, start, end, *bargs)
    q_branches = db.fetch(f"""
        select b.id, b.name, b.name_ar,
          coalesce(sum({N.NET_SALE}*{N.SIGN}) filter (where amman_date(s.sold_at) between $2 and $3),0) revenue,
          coalesce(sum({N.NET_SALE}) filter (where s.status='completed' and amman_date(s.sold_at) between $2 and $3),0) gross_sales,
          count(*) filter (where s.status='completed' and amman_date(s.sold_at) between $2 and $3) tx,
          coalesce(sum({N.NET_SALE}*{N.SIGN}) filter (where amman_date(s.sold_at) between $4 and $5),0) prev_revenue
        from branches b left join sales s on s.branch_id=b.id and {N.COUNTED} and amman_date(s.sold_at) between $4 and $3
        where b.org_id=$1 group by 1,2,3 order by revenue desc""", org_id, start, end, pstart, pend)
    month = end.replace(day=1)
    q_goals = db.fetch(f"""
        select g.branch_id, b.name, b.name_ar, g.target,
          (select coalesce(sum({N.NET_SALE}*{N.SIGN}),0) from sales s where s.branch_id=g.branch_id and s.org_id=g.org_id and {N.COUNTED}
             and amman_date(s.sold_at) between $2 and $3) actual,
          (select coalesce(sum({N.NET_SALE}*{N.SIGN}),0) from sales s where s.branch_id=g.branch_id and s.org_id=g.org_id and {N.COUNTED}
             and amman_date(s.sold_at) = amman_date(now())) today_so_far
        from goals g join branches b on b.id=g.branch_id and b.org_id=g.org_id where g.org_id=$1 and g.period_month=$2""", org_id, month, end)
    cur, prev, series, top, cats, heat, pay, branches, goals, channels = await asyncio.gather(
        kpis(start, end), kpis(pstart, pend), q_series, q_top, q_cats, q_heat, q_pay, q_branches, q_goals, q_channels)
    for b in branches:
        b["basket"] = b["gross_sales"] / b["tx"] if b["tx"] else 0   # the average ticket, as in headline()
        b["growth"] = _growth(b["revenue"], b["prev_revenue"])

    def delta(k):
        return _growth(cur[k], prev[k])
    for g in goals:
        g["pace"] = month_pace(g["actual"], g.pop("today_so_far"), end)
    return {
        "range": {"start": start.isoformat(), "end": end.isoformat(), "days": days},
        "kpis": {k: _r(v) for k, v in cur.items()},
        "deltas": {k: delta(k) for k in ("revenue", "profit", "tx", "basket", "margin", "customers", "discounts", "gross_sales", "returns_value")},
        "series": series, "top_products": top, "categories": cats, "heatmap": heat, "payments": pay,
        "branches": branches, "goals": goals, "channels": channels,
    }


@db.cached(300)
async def leaks(org_id: str) -> list[dict]:
    end = await data_end(org_id)
    out: list[dict] = []
    ret = f"(s.status='returned' and not {N.LAB_FLIP})"
    # Read together: none needs another's answer, and one after another they were
    # the slowest wait in the app.
    dead, bc, emp, exp, sup, so, r = await asyncio.gather(
        db.fetch(f"""
        select p.id, p.name, p.name_ar, sum(il.quantity) stock, sum(il.quantity*p.cost) value,
          coalesce((select sum(si.quantity*{N.SIGN}) from sale_items si join sales s on s.id=si.sale_id
                    where si.product_id=p.id and {N.COUNTED} and amman_date(s.sold_at) > $2::date - 60),0) sold60
        from inventory_levels il join products p on p.id=il.product_id
        where il.org_id=$1 and il.quantity > 0
          -- On the shelf for 60 days: known to IDRAK that long, or bought or sold that long
          -- ago. The day the file was imported says nothing about how old the stock is.
          and (amman_date(p.created_at) <= $2::date - 60
               or exists (select 1 from purchase_items pi join purchases pu on pu.id=pi.purchase_id
                          where pi.product_id=p.id and pu.org_id=$1 and amman_date(pu.ordered_at) <= $2::date - 60)
               or exists (select 1 from sale_items si join sales s on s.id=si.sale_id
                          where si.product_id=p.id and s.org_id=$1 and amman_date(s.sold_at) <= $2::date - 60))
        group by 1,2,3 having sum(il.quantity*p.cost) > 5""", org_id, end),
        db.fetch(f"""
        select p.id, p.name, p.name_ar, sum((si.unit_cost - {N.UNIT_NET})*si.quantity) loss, sum(si.quantity) qty,
               max(si.unit_cost) cost, max({N.UNIT_NET}) price, min(amman_date(s.sold_at)) since
        from sale_items si join sales s on s.id=si.sale_id join products p on p.id=si.product_id
        where si.org_id=$1 and s.status='completed' and {N.SOLD_BELOW_COST} and amman_date(s.sold_at) > $2::date - 90
        group by 1,2,3 order by loss desc""", org_id, end),
        db.fetch(f"""
        select e.id, e.full_name, e.full_name_ar, b.name branch, b.name_ar branch_ar, count(*) filter (where s.status='completed') tx,
               coalesce(sum({N.SALE_DISCOUNT}) filter (where s.status='completed'),0) disc, coalesce(sum(s.subtotal) filter (where s.status='completed'),0) sub,
               count(*) filter (where s.status='void') voids, coalesce(sum(s.total) filter (where s.status='void'),0) void_value,
               count(*) filter (where {N.SALE_DISCOUNT} > 0 and s.status='completed') disc_tx
        from sales s join employees e on e.id=s.employee_id left join branches b on b.id=e.branch_id
        where s.org_id=$1 and amman_date(s.sold_at) > $2::date - 90 group by 1,2,3,4,5 having count(*) > 50""", org_id, end),
        db.fetch("""
        select p.id, p.name, p.name_ar, b.name branch, b.name_ar branch_ar, ib.quantity, ib.expiry_date, ib.quantity*p.cost value
        from inventory_batches ib join products p on p.id=ib.product_id join branches b on b.id=ib.branch_id
        where ib.org_id=$1 and ib.quantity>0 and ib.expiry_date <= $2::date + 14 order by ib.expiry_date""", org_id, today()),
        db.fetch("""
        with x as (select pu.supplier_id, pi.product_id,
                     avg(pi.unit_cost) filter (where amman_date(pu.ordered_at) >= $2::date - 45) new_c,
                     avg(pi.unit_cost) filter (where amman_date(pu.ordered_at) < $2::date - 60 and amman_date(pu.ordered_at) >= $2::date - 150) old_c,
                     sum(pi.quantity) filter (where amman_date(pu.ordered_at) >= $2::date - 45) q
                   from purchase_items pi join purchases pu on pu.id=pi.purchase_id where pu.org_id=$1 group by 1,2)
        select su.id, su.name, su.name_ar, count(*) items, avg((new_c-old_c)/old_c)*100 pct, sum((new_c-old_c)*q) extra
        from x join suppliers su on su.id=x.supplier_id where old_c > 0 and new_c > old_c * 1.04 group by 1,2,3 order by extra desc""", org_id, end),
        db.fetch(f"""
        with v as (select si.product_id, s.branch_id, sum({N.NET_LINE}*{N.SIGN})/28.0 daily from sale_items si join sales s on s.id=si.sale_id
                   join {N.line_gross()} lg on lg.sale_id=si.sale_id
                   where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) > $2::date - 28 group by 1,2)
        select p.id, p.name, p.name_ar, b.name branch, b.name_ar branch_ar, v.daily, il.quantity from v join inventory_levels il on il.product_id=v.product_id and il.branch_id=v.branch_id
        join products p on p.id=v.product_id join branches b on b.id=v.branch_id where il.quantity <= 0 and v.daily > 1.5 order by v.daily desc""", org_id, end),
        db.fetchrow(f"""
        select coalesce(sum({N.NET_SALE}) filter (where s.status='completed'),0) sold,
               coalesce(sum({N.NET_SALE}) filter (where {ret}),0) refunded,
               coalesce(sum({N.SALE_COGS}) filter (where {ret}),0) recovered,
               -- only over refunds whose cost is known: the rest could be all stock back
               coalesce(sum(sm.profit) filter (where {ret} and sm.known),0) profit_lost,
               count(*) filter (where s.status='completed') tx,
               count(*) filter (where {ret}) ret_tx
        from sales s cross join lateral {N.SALE_MONEY} where s.org_id=$1 and {N.COUNTED}
          and amman_date(s.sold_at) > $2::date - 90""", org_id, end))

    # المخزون الراكد. ثلاثة شروط مطلقة:
    # 1. المنتج موجود في الكاتالوج منذ ≥ 60 يوماً — منتج أدخلته أمس ليس
    #    "راكداً" مهما بلغ رصيده.
    # 2. قيمة المخزون > 5 د.أ — نتجاهل الأصناف الرخيصة جداً.
    # 3. مبيعات آخر 60 يوماً ≤ 5% من الرصيد أو ≤ 3 قطع. الشرط الثاني
    #    يمسك المنتج بالرصيد الضخم الذي باع صفراً حتى لو 5% = 50 قطعة.
    dead = [d for d in dead if d["sold60"] <= max(1, d["stock"] * 0.05) or d["sold60"] <= 3]
    if dead:
        val = sum(d["value"] for d in dead)
        dead.sort(key=lambda d: -d["value"])
        out.append(_finding("dead_stock", "high" if val > 500 else "medium", val,
                            f"JD {val:,.0f} is stuck in {len(dead)} items that barely sell",
                            f"{val:,.0f} د.أ عالقة في {len(dead)} أصناف ما بتنباع تقريباً",
                            "These items sold almost nothing in the last 60 days. Run a clearance bundle, return them to the supplier, or stop re-ordering.",
                            "هالأصناف ما انباع منها إشي تقريباً آخر 60 يوم. اعمل عرض تصفية، أو رجّعها للمورد، أو وقّف طلبها.",
                            "/app/products?filter=dead", [{"id": d["id"], "name": d["name"], "name_ar": d["name_ar"], "stock": d["stock"], "value": _r(d["value"]), "sold60": d["sold60"]} for d in dead[:15]]))

    if bc:
        loss = sum(x["loss"] for x in bc)
        monthly = loss / 3
        out.append(_finding("below_cost", "high", monthly,
                            f"{len(bc)} products are sold below cost — about JD {monthly:,.0f} lost every month",
                            f"{len(bc)} أصناف عم تنباع بأقل من سعر التكلفة — خسارة تقريباً {monthly:,.0f} د.أ كل شهر",
                            "Once sales tax is taken out, the price doesn't cover what the product costs you. Raise the selling price or renegotiate the cost.",
                            "بعد ما تطلع ضريبة المبيعات، السعر ما بيغطي تكلفة الصنف عليك. ارفع سعر البيع أو فاوض المورد على التكلفة.",
                            "/app/products?filter=below_cost",
                            [{"id": x["id"], "name": x["name"], "name_ar": x["name_ar"], "cost": _r(x["cost"]), "price": _r(x["price"]), "loss_90d": _r(x["loss"]), "since": x["since"]} for x in bc]))

    if len(emp) >= 3:
        rates = [x["disc"] / x["sub"] for x in emp if x["sub"]] or [0]
        vrates = [x["voids"] / (x["tx"] + x["voids"]) for x in emp]
        med, vmed = statistics.median(rates), statistics.median(vrates)
        for x in emp:
            rate = x["disc"] / x["sub"] if x["sub"] else 0
            vr = x["voids"] / (x["tx"] + x["voids"])
            if rate > max(med * 3, 0.02) or vr > max(vmed * 3, 0.015):
                excess = (rate - med) * x["sub"] + max(0, (vr - vmed)) * (x["tx"] + x["voids"]) * (x["void_value"] / max(1, x["voids"]))
                monthly = excess / 3
                out.append(_finding("cashier_anomaly", "high", monthly,
                                    f"{x['full_name']} ({x['branch']}) gives {rate * 100:.1f}% discounts vs {med * 100:.1f}% for others",
                                    f"{x['full_name_ar'] or x['full_name']} ({x['branch_ar'] or x['branch']}) بيعطي خصومات {rate * 100:.1f}% مقابل {med * 100:.1f}% لباقي الكاشيرية",
                                    f"{x['disc_tx']} discounted sales and {x['voids']} voided receipts in 90 days ({vr * 100:.1f}% void rate). Review the receipts and set a discount approval limit.",
                                    f"{x['disc_tx']} عملية بخصم و {x['voids']} فاتورة ملغية خلال 90 يوم (نسبة إلغاء {vr * 100:.1f}%). راجع الفواتير وحط حد للخصم بموافقة المدير.",
                                    f"/app/employees?highlight={x['id']}",
                                    [{"employee_id": x["id"], "name": x["full_name"], "discount_rate": round(rate * 100, 2), "peer_rate": round(med * 100, 2),
                                      "voids": x["voids"], "void_rate": round(vr * 100, 2), "excess_90d": _r(excess)}]))

    # مُطفأ: انظر SHRINKAGE_ENABLED أعلاه. الاستعلام نفسه لا يُنفَّذ.
    shr = [] if not SHRINKAGE_ENABLED else await db.fetch(f"""
        with recv as (select pu.branch_id, pi.product_id, sum(pi.quantity) q from purchase_items pi join purchases pu on pu.id=pi.purchase_id
                      where pu.org_id=$1 and pu.status='received' group by 1,2),
             sold as (select s.branch_id, si.product_id, sum(si.quantity*{N.SIGN}) q from sale_items si join sales s on s.id=si.sale_id
                      where s.org_id=$1 and {N.COUNTED} group by 1,2)
        select b.id branch_id, b.name branch, b.name_ar branch_ar, p.name, p.name_ar, c.name category, c.name_ar category_ar,
               (r.q - coalesce(sd.q,0)) expected, il.quantity actual, ((r.q - coalesce(sd.q,0)) - il.quantity) * p.cost loss
        from recv r join inventory_levels il on il.branch_id=r.branch_id and il.product_id=r.product_id
        left join sold sd on sd.branch_id=r.branch_id and sd.product_id=r.product_id
        join products p on p.id=r.product_id join branches b on b.id=r.branch_id left join categories c on c.id=p.category_id
        where (r.q - coalesce(sd.q,0)) - il.quantity >= 2""", org_id)
    by_b = defaultdict(list)
    for x in shr:
        by_b[(x["branch_id"], x["branch"], x["branch_ar"])].append(x)
    for (bid, bname, bname_ar), xs in by_b.items():
        loss = sum(x["loss"] for x in xs)
        if loss < 50:
            continue
        cats = defaultdict(float)
        cat_ar = {}
        for x in xs:
            cats[x["category"]] += x["loss"]
            cat_ar[x["category"]] = x.get("category_ar") or x["category"]
        topcat = max(cats, key=cats.get)
        # المبلغ هو الخسارة المقاسة كما هي: الخدمة كانت تقسمها على 12 والصفحة
        # تضربها بـ12، فيُعاد تقديم رقم تراكمي كمعدّل سنوي. الراوتر يستثنيه من
        # المجموع الشهري ومن "العالق" معاً — خسارة ماضية مقاسة ليست أيّاً منهما.
        out.append(_finding("shrinkage", "high" if loss > 300 else "medium", loss,
                            f"JD {loss:,.0f} of stock is missing at {bname} — mostly {topcat}",
                            f"{loss:,.0f} د.أ بضاعة مفقودة بفرع {bname_ar} — أغلبها {cat_ar[topcat]}",
                            f"Counted stock is lower than (received − sold) for {len(xs)} items. Typical causes: theft of small high-value items, unrecorded damage, receiving errors. Do a spot count and move these items near the cashier.",
                            f"الجرد الفعلي أقل من (المستلم − المباع) لـ {len(xs)} صنف. الأسباب المعتادة: سرقة أصناف صغيرة وغالية، تالف ما انسجّل، أو أخطاء استلام. اعمل جرد سريع وانقل هالأصناف جنب الكاشير.",
                            f"/app/branches?highlight={bid}",
                            [{"name": x["name"], "name_ar": x["name_ar"], "category": x["category"], "expected": x["expected"], "actual": x["actual"], "loss": _r(x["loss"])}
                             for x in sorted(xs, key=lambda x: -x["loss"])[:12]]))

    if exp:
        val = sum(x["value"] for x in exp)
        expired = sum(1 for x in exp if x["expiry_date"] < today().isoformat())
        out.append(_finding("expiring", "medium" if val < 300 else "high", val,
                            f"{len(exp)} batches expire within 14 days (JD {val:,.0f} at cost)",
                            f"{len(exp)} دفعة بتنتهي صلاحيتها خلال 14 يوم ({val:,.0f} د.أ بسعر التكلفة)",
                            f"{expired} are already past their date. Move them to the front, bundle them, or ask the supplier for a swap.",
                            f"منها {expired} منتهية فعلاً. قدّمها عالرف، اعمل عليها عرض، أو اطلب من المورد يبدّلها.",
                            "/app/products?filter=expiring",
                            [{"id": x["id"], "name": x["name"], "name_ar": x["name_ar"], "branch": x["branch"], "branch_ar": x["branch_ar"], "quantity": x["quantity"], "expiry_date": x["expiry_date"], "value": _r(x["value"])} for x in exp[:20]]))

    for s in sup[:3]:
        monthly = s["extra"] / 1.5
        out.append(_finding("supplier_price", "medium", monthly,
                            f"{s['name']} raised prices {s['pct']:.0f}% on {s['items']} item{'' if s['items'] == 1 else 's'}",
                            f"{s['name_ar'] or s['name']} رفع الأسعار {s['pct']:.0f}% على {'صنف واحد' if s['items'] == 1 else 'صنفين' if s['items'] == 2 else str(s['items']) + (' أصناف' if s['items'] <= 10 else ' صنف')}",
                            "Compare with another distributor or negotiate a volume discount before the next order.",
                            "قارن مع موزع ثاني أو فاوض على خصم كمية قبل الطلبية الجاية.",
                            f"/app/suppliers?highlight={s['id']}", [{"supplier_id": s["id"], "name": s["name"], "pct": _r(s["pct"], 1), "extra_45d": _r(s["extra"])}]))

    if so:
        lost = sum(x["daily"] for x in so) * 7
        out.append(_finding("stockout", "high" if lost > 200 else "medium", lost * 30 / 7,
                            f"{len(so)} best sellers are out of stock — about JD {lost:,.0f} of sales lost per week",
                            f"{len(so)} من أكثر الأصناف مبيعاً خلصت — خسارة مبيعات تقريباً {lost:,.0f} د.أ بالأسبوع",
                            "Open the reorder planner to send purchase orders now.", "افتح مخطط إعادة الطلب وابعث الطلبيات هلأ.",
                            "/app/insights/reorder", [{"id": x["id"], "name": x["name"], "name_ar": x["name_ar"], "branch": x["branch"], "branch_ar": x["branch_ar"], "daily_sales": _r(x["daily"])} for x in so[:15]]))
    # المرتجعات. المرتجع مش خسارة كاملة: الفلوس بترجع للزبون، بس البضاعة
    # كمان بترجع وبتنباع مرة ثانية. اللي بيضيع فعلياً هو الربح اللي كانت
    # حاملته الفاتورة.
    #
    # A return is not a loss of the whole sale. The cash goes back, but so does
    # the item, and it can be sold again. What the business actually loses is
    # the profit that sale was carrying. So the headline figure is reversed
    # PROFIT, and the refund and the recovered stock are both shown beside it,
    # because a merchant told "JD 34,000 of returns" will price for a disaster
    # that did not happen.
    #
    # The floor is deliberately a plain percentage of net revenue rather than a
    # per-sector norm: a grocer at 5% and a clothes shop at 5% are both worth a
    # look, and IDRAK does not know enough about either to set a cleverer line.
    rate = (r["refunded"] / r["sold"]) if r and r["sold"] > 0 else 0
    # Five returns is not a pattern. Below that the rate is noise, whatever it says.
    if rate >= RETURNS_FLOOR and r["ret_tx"] >= 5:
        profit_lost = r["profit_lost"]
        monthly = profit_lost / 3
        prods = await db.fetch(f"""
            select p.id, p.name, p.name_ar, sum(si.quantity) qty,
                   sum({N.NET_LINE}) refunded, sum({N.LINE_PROFIT}) profit
            from sale_items si join sales s on s.id=si.sale_id join products p on p.id=si.product_id
            join {N.line_gross()} lg on lg.sale_id=si.sale_id
            where s.org_id=$1 and {ret} and amman_date(s.sold_at) > $2::date - 90
            group by 1,2,3 order by profit desc nulls last limit 15""", org_id, end)
        brs = await db.fetch(f"""
            select b.name, b.name_ar,
                   coalesce(sum({N.NET_SALE}) filter (where s.status='completed'),0) sold,
                   coalesce(sum({N.NET_SALE}) filter (where {ret}),0) refunded
            from sales s join branches b on b.id=s.branch_id
            where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) > $2::date - 90
            group by 1,2 having coalesce(sum({N.NET_SALE}) filter (where s.status='completed'),0) > 0
            order by 4 desc""", org_id, end)
        worst = max(brs, key=lambda b: b["refunded"] / b["sold"], default=None) if brs else None
        top = prods[0] if prods else None
        where_en = ""
        where_ar = ""
        if worst and len(brs) > 1 and worst["refunded"] / worst["sold"] > rate * 1.3:
            wr = worst["refunded"] / worst["sold"]
            where_en = f" {worst['name']} is the worst branch at {wr:.0%}."
            where_ar = f" أعلى فرع {worst['name_ar'] or worst['name']} بنسبة {wr:.0%}."
        what_en = f" {top['name']} comes back more than anything else." if top else ""
        what_ar = f" أكثر صنف بيرجع: {top['name_ar'] or top['name']}." if top else ""
        out.append(_finding("returns", "high" if monthly > 300 else "medium", monthly,
                            f"{rate:.0%} of sales come back — about JD {monthly:,.0f} of profit a month",
                            f"{rate:.0%} من المبيعات بترجع — تقريباً {monthly:,.0f} د.أ ربح بالشهر",
                            f"Over 90 days JD {r['refunded']:,.0f} was refunded, but JD {r['recovered']:,.0f} of that "
                            f"came back as stock you can sell again — so the real hit is JD {profit_lost:,.0f} of profit, "
                            f"not the refund."
                            f"{what_en}{where_en} Check sizing, product photos and what staff promise at the counter.",
                            f"خلال 90 يوم رجعت {r['refunded']:,.0f} د.أ، بس {r['recovered']:,.0f} د.أ منها رجعت بضاعة "
                            f"بتقدر تبيعها مرة ثانية — يعني الخسارة الحقيقية {profit_lost:,.0f} د.أ ربح، مش قيمة المرتجع."
                            f"{what_ar}{where_ar} راجع المقاسات وصور المنتجات وشو بيوعد فيه الموظفين عند الكاشير.",
                            "/app/sales?status=returned",
                            [{"id": x["id"], "name": x["name"], "name_ar": x["name_ar"], "qty": _r(x["qty"]),
                              "refunded": _r(x["refunded"]), "profit_lost": _r(x["profit"])} for x in prods]))

    out.sort(key=lambda f: -(f["amount_jod"] or 0))
    return out


def _finding(kind, severity, amount, title, title_ar, body, body_ar, link, items):
    return {"kind": kind, "severity": severity, "amount_jod": _r(amount, 2), "title": title, "title_ar": title_ar,
            "body": body, "body_ar": body_ar, "link": link, "items": items}


# What a forecast needs before it is worth reading. Four weeks, because the model
# learns a shape for each day of the week from the last 28 days; a week's worth of
# selling days, because fewer than that is a handful of events, not a rate. Below
# it the average of two busy days was multiplied by thirty and shown as a plan:
# production told a shop it would sell 360 bags of coffee on the strength of 24.
MIN_HISTORY_DAYS = 28
MIN_SELLING_DAYS = 7


@db.cached(300)
async def forecast(org_id: str, product_id: str | None = None, category_id: str | None = None, horizon: int = 90, branch_id: str | None = None) -> dict:
    end = await data_end(org_id)
    start = end - dt.timedelta(days=400)
    where, args = "", [org_id, start, end]
    if product_id:
        where += f" and si.product_id = ${len(args) + 1}"
        args.append(product_id)
    if category_id:
        where += f" and p.category_id = ${len(args) + 1}"
        args.append(category_id)
    if branch_id:
        where += f" and s.branch_id = ${len(args) + 1}"
        args.append(branch_id)
    rows = await db.fetch(f"""
        select amman_date(s.sold_at) d, sum(si.quantity*{N.SIGN}) q, sum({N.NET_LINE}*{N.SIGN}) rev
        from sale_items si join sales s on s.id=si.sale_id join products p on p.id=si.product_id
        join {N.line_gross()} lg on lg.sale_id=si.sale_id
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3 {where} group by 1 order by 1""", *args)
    hist = {dt.date.fromisoformat(r["d"]): (r["q"], r["rev"] or 0) for r in rows}
    first = min(hist) if hist else end
    days = [first + dt.timedelta(days=i) for i in range((end - first).days + 1)]
    q = [hist.get(d, (0, 0))[0] for d in days]
    rev = [hist.get(d, (0, 0))[1] for d in days]
    price = (sum(rev) / sum(q)) if sum(q) else 0
    basis = {"history_days": len(days) if hist else 0, "selling_days": sum(1 for v in q if v > 0),
             "units": round(sum(q), 2), "min_history_days": MIN_HISTORY_DAYS, "min_selling_days": MIN_SELLING_DAYS}
    enough = basis["history_days"] >= MIN_HISTORY_DAYS and basis["selling_days"] >= MIN_SELLING_DAYS
    normal = [(d, v) for d, v in zip(days, q) if not in_ramadan(d)]
    recent = [v for d, v in normal[-28:]] or [0]
    # More came back than was sold: nothing is selling, not less than nothing.
    base = max(0.0, statistics.mean(recent))
    wk = defaultdict(list)
    for d, v in normal[-84:]:
        wk[d.weekday()].append(v)
    allv = [v for d, v in normal[-84:]] or [1]
    m_all = statistics.mean(allv) or 1
    wf = {k: (statistics.mean(v) / m_all if m_all else 1) for k, v in wk.items()}
    mo = defaultdict(list)
    for d, v in normal:
        mo[d.month].append(v)
    m_year = statistics.mean([v for _, v in normal]) if normal else 1
    mf = {k: (statistics.mean(v) / m_year if m_year else 1) for k, v in mo.items()}
    cur_mf = mf.get(end.month, 1) or 1
    ram = [v for d, v in zip(days, q) if in_ramadan(d)]
    # Only the run-up to a Ramadan this shop has traded through: the weeks before the next
    # one have no Ramadan to be compared with yet, and would dilute the last one's.
    lived = [(a, b) for a, b in RAMADAN if days and a <= days[-1] and b >= days[0]]
    pre = [v for d, v in zip(days, q) if any(a - dt.timedelta(days=60) <= d < a for a, b in lived)]
    uplift = (statistics.mean(ram) / statistics.mean(pre)) if ram and pre and statistics.mean(pre) > 0 else 1.0
    resid = [v - base * wf.get(d.weekday(), 1) for d, v in normal[-56:]]
    sd = statistics.pstdev(resid) if len(resid) > 2 else base * 0.3
    # The model learns up to the last day with sales; the calendar runs from today, so an
    # old import doesn't shift "in N days" or count past days as "the next 30".
    now = max(today(), end)
    fc = []
    for i in range(1, (now - end).days + horizon + 1):
        d = end + dt.timedelta(days=i)
        f = base * wf.get(d.weekday(), 1) * ((mf.get(d.month, cur_mf) / cur_mf) if len(mo) >= 10 else 1)
        if in_ramadan(d):
            f *= uplift
        f = max(0.0, f)
        band = 1.28 * sd * math.sqrt(1 + i / 30)
        fc.append({"d": d.isoformat(), "q": round(f, 2), "low": round(max(0, f - band), 2), "high": round(f + band, 2), "ramadan": in_ramadan(d)})
    actual = [{"d": d.isoformat(), "q": v, "ramadan": in_ramadan(d)} for d, v in zip(days[-120:], q[-120:])]
    if not enough:
        # What was sold is a fact and stays; what would be sold is not known yet.
        return {"sufficient": False, "basis": basis, "actual": actual, "forecast": [], "uplift_ramadan": None,
                "avg_daily": None, "next30_qty": None, "next30_revenue": None, "unit_price": round(price, 3) or None,
                "events": [{"d": e[0].isoformat(), "en": e[1], "ar": e[2], "in_days": (e[0] - now).days}
                           for e in EVENTS if 0 <= (e[0] - now).days <= horizon],
                "ramadan_in_days": ramadan_in_days(now), "today": now.isoformat(), "data_end": end.isoformat()}
    next30 = sum(x["q"] for x in [x for x in fc if x["d"] > now.isoformat()][:30])
    events = [{"d": e[0].isoformat(), "en": e[1], "ar": e[2], "in_days": (e[0] - now).days} for e in EVENTS if 0 <= (e[0] - now).days <= horizon]
    return {"sufficient": True, "basis": basis, "actual": actual, "forecast": fc, "uplift_ramadan": round(uplift, 2), "avg_daily": round(base, 2), "next30_qty": round(next30, 1),
            "next30_revenue": round(next30 * price, 2), "unit_price": round(price, 3), "events": events,
            "ramadan_in_days": ramadan_in_days(now), "today": now.isoformat(), "data_end": end.isoformat()}


@db.cached(900)
async def ramadan_movers(org_id: str) -> list[dict]:
    rows = await db.fetch(f"""
        with r as (select si.product_id, sum(si.quantity*{N.SIGN})/30.0 q from sale_items si join sales s on s.id=si.sale_id
                   where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between '2026-02-18' and '2026-03-19' group by 1),
             b as (select si.product_id, sum(si.quantity*{N.SIGN})/60.0 q from sale_items si join sales s on s.id=si.sale_id
                   where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between '2025-12-19' and '2026-02-17' group by 1)
        select p.id, p.name, p.name_ar, r.q ram_daily, b.q base_daily, r.q/nullif(b.q,0) uplift
        from r join b on b.product_id=r.product_id join products p on p.id=r.product_id
        where b.q > 0.05 order by uplift desc limit 12""", org_id)
    return [{**x, "uplift": _r(x["uplift"], 2), "ram_daily": _r(x["ram_daily"], 2), "base_daily": _r(x["base_daily"], 2)} for x in rows]


@db.cached(180)
async def reorder(org_id: str, cover_days: int = 14, branch_id: str | None = None) -> dict:
    end = await data_end(org_id)
    bf = " and il.branch_id = $3" if branch_id else ""
    args = [org_id, end] + ([branch_id] if branch_id else [])
    rows = await db.fetch(f"""
        with v as (select si.product_id, s.branch_id, sum(si.quantity*{N.SIGN})/28.0 daily from sale_items si join sales s on s.id=si.sale_id
                   where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) > $2::date - 28 group by 1,2),
             onorder as (select pu.branch_id, pi.product_id, sum(pi.quantity) q from purchase_items pi join purchases pu on pu.id=pi.purchase_id
                   where pu.org_id=$1 and pu.status in ('sent','draft') group by 1,2)
        select p.id product_id, p.name, p.name_ar, p.cost, p.price, p.reorder_level, b.id branch_id, b.name branch, b.name_ar branch_ar,
               su.id supplier_id, su.name supplier, su.name_ar supplier_ar, su.email supplier_email, su.payment_terms_days,
               il.quantity stock, coalesce(v.daily,0) daily, coalesce(o.q,0) on_order,
               (select sum(greatest(x.daily,0)) from v x where x.product_id=il.product_id) daily_all
        from inventory_levels il join products p on p.id=il.product_id join branches b on b.id=il.branch_id
        left join suppliers su on su.id=p.supplier_id
        left join v on v.product_id=il.product_id and v.branch_id=il.branch_id
        left join onorder o on o.product_id=il.product_id and o.branch_id=il.branch_id
        where il.org_id=$1 and p.is_active {bf}""", *args)
    first = await db.fetchval("select min(amman_date(sold_at)) from sales where org_id=$1 and status='completed'", org_id)
    first = dt.date.fromisoformat(first) if isinstance(first, str) else first
    history = max(0, (end - first).days + 1) if first else 0
    end_ram = ramadan_in_days(today())
    end_ram = 999 if end_ram is None else end_ram
    lines = []
    for r in rows:
        daily = r["daily"]
        need = daily * (cover_days + 2)
        cover = r["stock"] / daily if daily > 0 else None
        # The reorder level is the whole shop's: a branch answers for the part of it
        # that matches its part of the sales, not for all of it again.
        everywhere = r.pop("daily_all", None)
        level = r["reorder_level"] * float(daily / everywhere) if daily > 0 and everywhere else 0
        if (r["stock"] + r["on_order"] < max(need, level if daily > 0.2 else 0)) and daily > 0.05:
            qty = math.ceil(max(need, level * 1.5) - r["stock"] - r["on_order"])
            if qty <= 0:
                continue
            urgency = "critical" if (cover is not None and cover < 2) or r["stock"] <= 0 else "soon" if cover is not None and cover < 6 else "planned"
            lines.append({**r, "suggested_qty": qty, "cover_days": None if cover is None else round(cover, 1), "urgency": urgency,
                          "amount": round(qty * r["cost"], 3), "daily": round(daily, 2), "cost_known": bool(r["cost"])})
    by_sup = defaultdict(list)
    for l in lines:
        by_sup[(l["supplier_id"], l["supplier"], l["supplier_ar"], l["supplier_email"])].append(l)
    groups = []
    for (sid, name, name_ar, email), ls in by_sup.items():
        ls.sort(key=lambda x: {"critical": 0, "soon": 1, "planned": 2}[x["urgency"]])
        groups.append({"supplier_id": sid, "supplier": name, "supplier_ar": name_ar, "email": email, "lines": ls,
                       "total": round(sum(x["amount"] for x in ls), 3), "critical": sum(1 for x in ls if x["urgency"] == "critical")})
    groups.sort(key=lambda g: (-g["critical"], -g["total"]))
    return {"groups": groups, "total": round(sum(g["total"] for g in groups), 3), "lines": len(lines),
            "critical": sum(1 for l in lines if l["urgency"] == "critical"), "ramadan_in_days": end_ram,
            # The value covers only the items with a recorded cost, and the pace is
            # read from 28 days of sales: both are said beside the figures.
            "lines_without_cost": sum(1 for l in lines if not l["cost_known"]),
            "history_days": history, "min_history_days": MIN_HISTORY_DAYS, "sufficient": history >= MIN_HISTORY_DAYS}


# الحدّ الأدنى لتفعيل التجزئة. Said on the screen even before the first customer.
MIN_FOR_SEGMENTS = 20


@db.cached(300)
async def rfm(org_id: str) -> dict:
    end = await data_end(org_id)
    # LEFT JOIN عشان الزبائن المسجّلين اللي ما اشتروا بعد يظهروا — كانوا
    # يختفون كلياً مع JOIN العادي. "جديد" يعني أول شراء قريب، مش تاريخ
    # إضافته للنظام: استيراد سنة مبيعات بيضيف كل الزبائن اليوم. المبيعات المُلغاة
    # (void) تُستبعد من lifetime_tx و lifetime لأن الزبون الذي ألغى
    # ليس زبوناً.
    # الإنفاق صافٍ: قبل الضريبة وبعد المرتجعات، بنفس تعريف التقارير.
    rows = await db.fetch(f"""
        select c.id, c.full_name, c.full_name_ar, c.phone, c.area, c.loyalty_points,
               c.created_at, b.first_visit, b.last_visit, coalesce(b.freq_90,0) freq_90,
               coalesce(b.monetary_90,0) monetary_90, coalesce(b.lifetime_tx,0) lifetime_tx,
               coalesce(b.lifetime,0) lifetime
        from customers c left join (
            -- Grouped before the join, and from this business's sales only: joining
            -- first walked every business's sales to find one's.
            select s.customer_id,
                   min(amman_date(s.sold_at)) filter (where s.status='completed') first_visit,
                   max(amman_date(s.sold_at)) filter (where s.status='completed') last_visit,
                   count(*) filter (where s.status='completed' and amman_date(s.sold_at) > $2::date - 90) freq_90,
                   sum({N.NET_SALE}*{N.SIGN}) filter (where {N.COUNTED} and amman_date(s.sold_at) > $2::date - 90) monetary_90,
                   count(*) filter (where s.status='completed') lifetime_tx,
                   sum({N.NET_SALE}*{N.SIGN}) filter (where {N.COUNTED}) lifetime
              from sales s where s.org_id=$1 and s.customer_id is not null group by 1) b on b.customer_id=c.id
        where c.org_id=$1""", org_id, end)
    if not rows:
        return {"segments": [], "customers": [], "at_risk": [], "coverage": {"total": 0, "active": 0, "qualifies_for_segments": False,
                                         "min_customers_for_segments": MIN_FOR_SEGMENTS}}

    # الحدّ الأدنى لتفعيل التجزئة. تحت 20 زبون، نسبة واحد غلط تقلب الأرقام.
    # نُرجع الزبائن كقائمة مسطّحة بدل محاولة تقسيمهم.
    active = sum(1 for r in rows if r["last_visit"] is not None)

    seg_names = {
        "champions": ("Champions", "الأبطال"),
        "loyal": ("Loyal", "الأوفياء"),
        "at_risk": ("At risk", "معرّضين للخسارة"),
        "new": ("New", "جداد"),
        "awaiting": ("Awaiting first visit", "بانتظار أول شراء"),
        "lost": ("Lost", "خسرناهم"),
        "regular": ("Regular", "عاديين"),
    }
    # عتبات مطلقة، معايَرة لمتجر أردني صغير (ميني ماركت/صيدلية/كافيه).
    # ليست نسبية إلى بقية الزبائن — نفس السلوك يعطي نفس التصنيف في أي محل.
    out = []
    for r in rows:
        last = r["last_visit"]
        rd = (end - dt.date.fromisoformat(last)).days if last else None
        # From the first purchase, not created_at: importing a year of sales adds
        # every customer today, and an old customer is not a new one.
        acquired_days = (end - dt.date.fromisoformat(r["first_visit"])).days if r["first_visit"] else None
        if last is None:
            seg = "awaiting"  # registered, never bought
        elif rd > 90:
            seg = "lost"
        elif rd > 30 and r["lifetime_tx"] >= 5:
            # اعتاد يجي وغاب شهر — تحذير قبل أن يصير "خسران".
            seg = "at_risk"
        elif r["freq_90"] >= 8 or float(r["monetary_90"] or 0) >= 150:
            # زيارة بالأسبوع على الأقل، أو إنفاق ≥ 150 د.أ في 90 يوم.
            seg = "champions"
        elif r["freq_90"] >= 4:
            seg = "loyal"
        elif acquired_days is not None and acquired_days <= 30 and r["lifetime_tx"] <= 3:
            seg = "new"
        elif r["freq_90"] >= 2:
            seg = "regular"
        else:
            seg = "regular"
        out.append({
            **{k: v for k, v in r.items() if k not in ("created_at", "first_visit")},
            "recency_days": rd,
            "acquired_days": acquired_days,
            "freq": r["freq_90"],
            "monetary": _r(r["monetary_90"]),
            "lifetime": _r(r["lifetime"]),
            "segment": seg,
        })

    segs = defaultdict(lambda: {"count": 0, "revenue": 0.0})
    for c in out:
        segs[c["segment"]]["count"] += 1
        segs[c["segment"]]["revenue"] += c["monetary"] or 0
    segments = [{"key": k, "en": seg_names[k][0], "ar": seg_names[k][1],
                 "count": v["count"], "revenue": round(v["revenue"], 2)}
                for k, v in segs.items()]
    at_risk = sorted([c for c in out if c["segment"] == "at_risk"],
                     key=lambda c: -(c["lifetime"] or 0))

    coverage = {
        "total": len(rows),
        "active": active,
        "qualifies_for_segments": active >= MIN_FOR_SEGMENTS,
        "min_customers_for_segments": MIN_FOR_SEGMENTS,
    }
    return {"segments": sorted(segments, key=lambda s: -s["revenue"]),
            "customers": sorted(out, key=lambda c: -(c["monetary"] or 0)),
            "at_risk": at_risk[:30],
            "coverage": coverage}


@db.cached(600)
async def basket(org_id: str, days: int = 60) -> dict:
    end = await data_end(org_id)
    # عتبة مرنة حسب حجم المحل. الثابت ≥ 25 كان يخلي أي محل بأقل من 500
    # فاتورة يعرض شاشة فارغة. نقرأ عدد الفواتير أولاً ونعيّر العتبة:
    # - أقلّ من 100 فاتورة: بيانات غير كافية.
    # - 100-500:  threshold = 5
    # - > 500:    1% من الفواتير، بين 10 و 25. بلا سقف كان المحل الأكبر يحتاج
    #   عدداً أكبر كل ما كبر، فتختفي أزواج واضحة وتطويل الفترة ما بيفيد.
    n_sales = await db.fetchval("""
        select count(*) from sales where org_id=$1 and status='completed'
          and amman_date(sold_at) > $2::date - $3::int""", org_id, end, days)
    if (n_sales or 0) < 100:
        return {"pairs": [], "coverage": {"sales": n_sales or 0, "min_sales": 100,
                                          "qualifies": False}}
    threshold = 5 if n_sales < 500 else min(25, max(10, int(n_sales * 0.01)))
    rows = await db.fetch("""
        with s as (select id from sales where org_id=$1 and status='completed' and amman_date(sold_at) > $2::date - $3::int),
             it as (select distinct si.sale_id, si.product_id from sale_items si join s on s.id=si.sale_id),
             n as (select count(*)::float n from s),
             pc as (select product_id, count(*) c from it group by 1),
             pairs as (select a.product_id a, b.product_id b, count(*) ab from it a join it b on a.sale_id=b.sale_id and a.product_id < b.product_id group by 1,2 having count(*) >= $4)
        select pa.name a_name, pa.name_ar a_name_ar, pb.name b_name, pb.name_ar b_name_ar, pairs.ab together,
               pairs.ab / n.n support, pairs.ab::float / pca.c conf_ab, (pairs.ab * n.n) / (pca.c * pcb.c) lift
        from pairs cross join n join pc pca on pca.product_id=pairs.a join pc pcb on pcb.product_id=pairs.b
        join products pa on pa.id=pairs.a join products pb on pb.id=pairs.b
        where pairs.ab * n.n > pca.c * pcb.c  -- together more often than chance
        order by lift desc limit 20""", org_id, end, days, threshold)
    return {
        "pairs": [{**r, "support": _r(r["support"] * 100, 2),
                   "conf_ab": _r(r["conf_ab"] * 100, 1),
                   "lift": _r(r["lift"], 2)} for r in rows],
        "coverage": {"sales": n_sales, "min_sales": 100,
                     "threshold": threshold, "qualifies": True},
    }


async def simulate(org_id: str, product_ids: list[str] | None, category_id: str | None, price_pct: float, cost_pct: float, discount_pct: float, elasticity: float = -1.3) -> dict:
    end = await data_end(org_id)
    where, args = "", [org_id, end]
    if product_ids:
        where = " and si.product_id = any($3::uuid[])"
        args.append(product_ids)
    elif category_id:
        where = " and p.category_id = $3"
        args.append(category_id)
    r = await db.fetchrow(f"""select coalesce(sum(si.quantity*{N.SIGN}),0) q, coalesce(sum({N.NET_LINE}*{N.SIGN}),0) rev,
        coalesce(sum({N.LINE_COSTED}*{N.SIGN}),0) costed, sum({N.LINE_PROFIT}*{N.SIGN}) profit
        from sale_items si join sales s on s.id=si.sale_id join products p on p.id=si.product_id
        join {N.line_gross()} lg on lg.sale_id=si.sale_id
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) > $2::date - 30 {where}""", *args)
    q0, rev0, costed0 = r["q"], r["rev"], r["costed"]
    # Profit only over what has a recorded cost, in both columns, so the two compare.
    cost0 = None if r["profit"] is None else costed0 - r["profit"]
    eff_price = (1 + price_pct / 100) * (1 - discount_pct / 100)
    pace = eff_price ** elasticity
    q1 = q0 * pace if q0 else 0
    rev1, costed1 = rev0 * pace * eff_price, costed0 * pace * eff_price
    cost1 = None if cost0 is None else cost0 * pace * (1 + cost_pct / 100)

    def column(q, rev, costed, cost):
        profit = None if cost is None else costed - cost
        return {"qty": _r(q, 1), "revenue": _r(rev, 2), "profit": _r(profit, 2), "margin": _r(N.margin_pct(profit, costed), 1)}
    return {"baseline": column(q0, rev0, costed0, cost0), "scenario": column(q1, rev1, costed1, cost1),
            "cost_coverage_pct": round(100 * costed0 / rev0, 1) if rev0 > 0 else None,
            "elasticity": elasticity, "period_days": 30}


@db.cached(300)
async def compliance(org_id: str, days: int = 90) -> dict:
    end = await data_end(org_id)
    org = await db.fetchrow("select tax_number, name from organizations where id=$1", org_id)
    rows = await db.fetch("""select s.id, s.invoice_number, s.branch_id, b.name branch, s.sold_at, s.total, s.tax, s.status, s.pos_connection_id,
            -- Lines keep tax inside the price or beside it (see salesnet). A connected
            -- system works out its own tax and never tells IDRAK the rate it used, so
            -- there is nothing here to check it against.
            case when s.pos_connection_id is not null then 0
                 when s.tax <> 0 and abs(s.total - (s.subtotal - s.discount + s.tax)) < 0.005 then
            (select coalesce(sum(si.line_total*p.tax_rate/100),0)*(s.subtotal - s.discount)/nullif(s.subtotal,0)
               from sale_items si join products p on p.id=si.product_id where si.sale_id=s.id) else
            (select coalesce(sum(si.line_total - si.line_total/(1+p.tax_rate/100)),0) from sale_items si join products p on p.id=si.product_id where si.sale_id=s.id) end expected_tax
        from sales s join branches b on b.id=s.branch_id where s.org_id=$1 and amman_date(s.sold_at) > $2::date - $3::int""", org_id, end, days)
    issues = []
    dup_count = defaultdict(list)
    seqs = defaultdict(list)
    tax_bad = []
    for r in rows:
        # Two shops may each have an order 25; one shop may not have two.
        dup_count[(r["pos_connection_id"], r["invoice_number"])].append(r)
        try:
            pre, yr, n = r["invoice_number"].rsplit("-", 2)
            seqs[(r["branch"], pre, yr)].append(int(n))
        except (ValueError, AttributeError):
            pass
        if r["status"] == "completed" and r["expected_tax"] and abs(r["tax"] - r["expected_tax"] * (r["total"] / max(r["total"], 0.001))) > 0.05 and abs(r["tax"] - r["expected_tax"]) > 0.05 * max(r["expected_tax"], 0.01):
            if r["tax"] == 0 or abs(r["tax"] - r["expected_tax"]) / max(r["expected_tax"], 0.01) > 0.3:
                tax_bad.append(r)
    dups = [v for v in dup_count.values() if len(v) > 1]
    gaps = []
    for (branch, pre, yr), ns in seqs.items():
        ns = sorted(ns)
        core = [n for n in ns if n < 800000]
        jumps = [n for n in ns if n >= 800000]
        s = set(core)
        if core:
            missing = [n for n in range(core[0], core[-1]) if n not in s]
            if missing:
                gaps.append({"branch": branch, "prefix": f"{pre}-{yr}", "missing": len(missing), "examples": missing[:5]})
        if jumps:
            gaps.append({"branch": branch, "prefix": f"{pre}-{yr}", "missing": 0, "out_of_sequence": len(jumps), "examples": jumps[:5]})
    score = 100.0
    if not org["tax_number"]:
        score -= 25
        issues.append({"key": "no_tax_number", "severity": "high", "en": "Your business tax number is missing", "ar": "الرقم الضريبي للمنشأة غير مُدخل", "count": 1, "link": "/app/settings"})
    if tax_bad:
        score -= min(25, 3 + len(tax_bad))
        issues.append({"key": "tax_mismatch", "severity": "high", "en": "Invoices where sales tax doesn't add up", "ar": "فواتير ضريبة المبيعات فيها مش مظبوطة",
                       "count": len(tax_bad), "items": [{"invoice": x["invoice_number"], "branch": x["branch"], "total": _r(x["total"]), "tax": _r(x["tax"]), "expected": _r(x["expected_tax"])} for x in tax_bad[:20]]})
    if dups:
        score -= min(20, 4 * len(dups))
        issues.append({"key": "duplicate_numbers", "severity": "high", "en": "Duplicate invoice numbers", "ar": "أرقام فواتير مكررة", "count": len(dups),
                       "items": [{"invoice": d[0]["invoice_number"], "branch": d[0]["branch"], "times": len(d)} for d in dups[:20]]})
    gap_total = sum(g.get("missing", 0) + g.get("out_of_sequence", 0) for g in gaps)
    if gap_total:
        score -= min(20, 2 + gap_total)
        issues.append({"key": "sequence_gaps", "severity": "medium", "en": "Gaps or jumps in invoice numbering", "ar": "فجوات أو قفزات بترقيم الفواتير", "count": gap_total, "items": gaps})
    voids = sum(1 for r in rows if r["status"] == "void")
    if rows and voids / len(rows) > 0.01:
        score -= 5
        issues.append({"key": "voids", "severity": "low", "en": "High share of voided invoices — keep a reason for each void", "ar": "نسبة عالية من الفواتير الملغية — سجّل سبب لكل إلغاء", "count": voids})
    return {"score": max(0, round(score, 1)), "invoices_checked": len(rows), "days": days, "issues": issues, "tax_number": org["tax_number"],
            "checklist": [
                {"en": "Business registered on the national e-invoicing portal", "ar": "تسجيل المنشأة على نظام الفوترة الوطني", "ok": bool(org["tax_number"])},
                {"en": "Every invoice has a unique sequential number", "ar": "كل فاتورة إلها رقم متسلسل فريد", "ok": not dups and not gap_total},
                {"en": "Sales tax calculated correctly per line", "ar": "ضريبة المبيعات محسوبة صح لكل سطر", "ok": not tax_bad},
                {"en": "Voids and returns documented", "ar": "الإلغاءات والمرتجعات موثّقة", "ok": not (rows and voids / len(rows) > 0.01)},
            ]}


@db.cached(300)
async def employees_perf(org_id: str, days: int = 30) -> list[dict]:
    end = await window_end(org_id)   # same days as the Branches tab beside it
    rows = await db.fetch(f"""
        select e.id, e.full_name, e.full_name_ar, e.job_title, e.phone, e.hired_at, e.monthly_salary, b.name branch, b.name_ar branch_ar,
          count(s.*) filter (where s.status='completed') tx, coalesce(sum({N.NET_SALE}) filter (where s.status='completed'),0) revenue,
          coalesce(sum({N.SALE_DISCOUNT}) filter (where s.status='completed'),0) discounts, coalesce(sum(s.subtotal) filter (where s.status='completed'),0) subtotal,
          count(s.*) filter (where s.status='void') voids
        from employees e left join branches b on b.id=e.branch_id
        left join sales s on s.employee_id=e.id and amman_date(s.sold_at) > $2::date - $3::int
        where e.org_id=$1 group by e.id, b.name, b.name_ar order by revenue desc""", org_id, end, days)
    for r in rows:
        r["basket"] = _r(r["revenue"] / r["tx"]) if r["tx"] else None
        r["discount_rate"] = _r(100 * r["discounts"] / r["subtotal"], 2) if r["subtotal"] else 0
        r["void_rate"] = _r(100 * r["voids"] / (r["tx"] + r["voids"]), 2) if (r["tx"] + r["voids"]) else 0
    rates = [r["discount_rate"] for r in rows if r["tx"]]
    med = statistics.median(rates) if rates else 0
    for r in rows:
        r["flag"] = bool(r["tx"]) and (r["discount_rate"] > max(3 * med, 2) or r["void_rate"] > 1.5)
    return rows


# ── Sector attributes (size, colour, batch, order type...) kept at import (cleaning/fields.py) ──
# Whitelisted: the key is spliced into SQL as a column expression, values are always bound.
LINE_ATTR_KEYS = ("size", "color", "season", "batch_number", "strength", "expiry_date")
SALE_ATTR_KEYS = ("order_type", "table_number", "insurance")


@db.cached(180)
async def attribute_breakdown(org_id: str, key: str, days: int = 30, branch_id: str | None = None,
                              start: dt.date | None = None, end: dt.date | None = None,
                              where_key: str | None = None, where_value: str | None = None) -> dict:
    """Net sales, units and profit grouped by one attribute, optionally within another.

    "Which size sells most", "which colour in the winter coats", "revenue by insurer".
    """
    if key not in LINE_ATTR_KEYS + SALE_ATTR_KEYS or (where_key and where_key not in LINE_ATTR_KEYS + SALE_ATTR_KEYS):
        raise ValueError("unknown attribute")
    end = end or await window_end(org_id)
    start = start or end - dt.timedelta(days=days - 1)
    if start > end:
        start, end = end, start
    col = lambda k: "s.attributes" if k in SALE_ATTR_KEYS else "si.attributes"
    args: list = [org_id, start, end, key]
    extra = ""
    if where_key and where_value is not None:
        args += [where_key, where_value]
        extra += f" and {col(where_key)}->>$5 = $6"
    if branch_id:
        args.append(branch_id)
        extra += f" and s.branch_id = ${len(args)}"
    base = f"""from sale_items si join sales s on s.id=si.sale_id
               where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3{extra}"""
    # الإيراد والربح بعقد salesnet نفسه — الخصم بينزل مرة وحدة — فمقام
    # التوزيع لازم ينضمّ هون كمان. استعلام التغطية تحت بيعدّ أسطر بس، فما
    # بده المقام ولا بصير ينضاف إله (بيضاعف العدّ).
    money_base = f"""from sale_items si join sales s on s.id=si.sale_id
               join {N.line_gross()} lg on lg.sale_id=si.sale_id
               where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) between $2 and $3{extra}"""
    rows = await db.fetch(f"""select {col(key)}->>$4 value, count(*) lines, sum(si.quantity*{N.SIGN}) qty,
            sum({N.NET_LINE}*{N.SIGN}) revenue, sum({N.LINE_PROFIT}*{N.SIGN}) profit
        {money_base} and {col(key)}->>$4 is not null group by 1 order by revenue desc limit 60""", *args)
    cov = await db.fetchrow(f"select count(*) lines, count(*) filter (where {col(key)} ? $4) with_value {base}", *args)
    return {"key": key, "range": {"start": start.isoformat(), "end": end.isoformat()},
            "items": [{"value": r["value"], "lines": r["lines"], "qty": _r(r["qty"], 1), "revenue": _r(r["revenue"], 2),
                       "profit": _r(r["profit"], 2)} for r in rows],
            "coverage": {"lines": cov["lines"], "with_value": cov["with_value"]},
            "keys": {"line": list(LINE_ATTR_KEYS), "sale": list(SALE_ATTR_KEYS)}}
