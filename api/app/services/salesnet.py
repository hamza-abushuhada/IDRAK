"""Net-of-returns accounting, shared by every report (SQL fragments over a `sales s` alias).

Data model (all sources): a sale with status 'returned' is a RETURN DOCUMENT, separate
from the original sale, which stays 'completed' (file imports: negative lines; Demo POS;
Loyverse REFUND receipts; Lab refunds from now on). Therefore:

    gross sales  = completed totals
    refunds      = returned totals
    net sales    = gross - refunds          (what reports show as "sales"/"revenue")
    net profit   = profit of completed lines - profit of returned lines
    net units    = completed quantities - returned quantities

Legacy exception: older Lab refunds switched the ORIGINAL invoice itself to 'returned'
(whole order, no completed twin). Such a row is both the sale and its refund: it counts
once in gross and once in refunds, so its net effect is zero (never deducted twice).
Void sales never count. Transaction counts, discounts and customers stay on completed
sales (they describe customer operations, not money kept).
"""

from decimal import Decimal, ROUND_HALF_UP

# A whole-order Lab refund recorded on the original invoice (no completed twin).
LAB_FLIP = """(s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed'))"""

# +1 sale, -1 return document, 0 void / legacy Lab whole-order refund.
SIGN = f"(case when s.status='completed' then 1 when s.status='returned' and not {LAB_FLIP} then -1 else 0 end)"

# Rows that take part in money/quantity totals.
COUNTED = "s.status in ('completed','returned')"


# ---------------------------------------------------------------------------
# The money contract. Read this before writing any revenue or profit sum.
# ---------------------------------------------------------------------------
# Line money is stored in two different conventions, and each is right for the
# writer that produced it:
#
#   file import  (routers/data.py — sales.pos_connection_id is null)
#       sale_items.line_total = quantity x unit_price                 GROSS
#       sale_items.discount   = the line's own discount when the file gives a
#                               percentage, but the INVOICE discount repeated
#                               on every line when the file gives an amount
#       sales.subtotal        = sum of those gross line totals
#       sales.discount        = the invoice discount, counted once
#
#   POS sync     (services/pos/pipeline.py — pos_connection_id is not null)
#       sale_items.line_total = quantity x unit_price - line discount  NET
#       sale_items.discount   = that line discount, ALREADY off line_total
#       sales.subtotal        = sum of those net line totals
#       sales.discount        = any further invoice-level discount (Loyverse
#                               folds receipt discounts into the lines and
#                               leaves this 0)
#
# So sale_items.discount has no single meaning across sources and must never be
# summed or subtracted in analytics: on a file import with amount discounts it
# would be taken once per line, and on a POS sale it would be taken twice.
#
# What holds in every source and every tax mode is the sale-level identity:
#
#       net revenue of a sale, before tax  =  sales.subtotal - sales.discount
#
# (file import and POS both also set sales.total = subtotal - discount + tax.)
#
# That identity is the contract. A line's revenue is an allocation of it, in
# proportion to the line's stored line_total, so the discount comes off exactly
# once however many lines the sale has and whichever writer produced them. On a
# POS sale the allocation is a no-op: the line discounts are already inside
# line_total and sales.discount is 0, so the ratio is 1.
#
# Use SALE_PROFIT where the query walks `sales s` and can reach its lines by a
# subquery; use NET_LINE / LINE_PROFIT where the query groups lines by product,
# category or branch, and join line_gross() as `lg`.

# Net revenue of one sale, before tax. The same in every source.
NET_SALE = "(s.subtotal - s.discount)"

# Cost of the goods on one sale's lines.
SALE_COGS = "(select coalesce(sum(si.unit_cost*si.quantity),0) from sale_items si where si.sale_id=s.id)"

# Gross profit of one sale. No allocation needed: nothing here is per-line.
SALE_PROFIT = f"({NET_SALE} - {SALE_COGS})"


def line_gross(org: str = "$1") -> str:
    """Each sale's sum of stored line totals — the denominator for allocation.

    `org` is the placeholder holding org_id in the query it is pasted into, so
    the scan stays inside one organization. Join it as `lg` on lg.sale_id.
    """
    return f"(select si2.sale_id, sum(si2.line_total) g from sale_items si2 where si2.org_id={org} group by 1)"


# One line's share of its sale's net revenue. Needs line_gross() joined as `lg`.
NET_LINE = f"(si.line_total * {NET_SALE} / nullif(lg.g,0))"

# One line's gross profit, on the same basis.
LINE_PROFIT = f"({NET_LINE} - si.unit_cost*si.quantity)"


# --- the same contract in Python, for tests and for anything not in SQL ------

def sale_net_revenue(subtotal, discount):
    """Net revenue of a sale, before tax, from its stored header figures."""
    return _q3(Decimal(str(subtotal)) - Decimal(str(discount)))


def line_net_revenue(line_total, subtotal, discount, sale_line_gross, places: int | None = None):
    """A line's share of its sale's net revenue, before tax.

    sale_line_gross is the sum of line_total over the whole sale.

    Full precision by default, and that matters: a share is a ratio, so rounding
    each line to fils and then adding can miss the sale's net revenue by up to a
    fils per line (100.000 over seven lines comes back as 93.002, not 93.000).
    Sum first and round the total — which is what the SQL does, since
    sum(NET_LINE) adds exact numerics and only the report rounds. Pass places=3
    when showing one line on its own.
    """
    g = Decimal(str(sale_line_gross))
    if g == 0:
        return Decimal("0.000")
    net = Decimal(str(subtotal)) - Decimal(str(discount))
    share = Decimal(str(line_total)) * net / g
    return _q3(share) if places == 3 else share


def realised_margin_pct(profit, revenue):
    """الهامش المحقّق: من ربح وإيراد البيع الفعليّين، لا من أسعار الكتالوج.

    None لمّا ما في إيراد صافي موجب بالنافذة — صنف ما باع ما إله هامش محقّق،
    وصفر مش جواب: إحكِ "ما في" وخلّي اللي فوقك يرجع لسعر الكتالوج. الإيراد
    السالب (مرتجعات أكلت البيع) نفس الإشي: ما بتحمل نسبة.
    """
    rev = Decimal(str(revenue if revenue is not None else 0))
    if rev <= 0:
        return None
    pf = Decimal(str(profit if profit is not None else 0))
    return (pf / rev * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def catalogue_margin_pct(price, cost):
    """هامش مخطَّط من الكتالوج: سعر اليوم وكلفة اليوم.

    ما بيوصف أي بيعة صارت — كلفة الصنف بيعيد الاستيراد كتابتها كل ما ملف
    مشتريات ينزل. صالح فقط كبديل لصنف ما باع بعد، ولازم يتعلّم إنه بديل.
    """
    p = Decimal(str(price if price is not None else 0))
    if p <= 0:
        return None
    c = Decimal(str(cost if cost is not None else 0))
    return ((p - c) / p * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def _q3(x: "Decimal") -> "Decimal":
    return x.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
