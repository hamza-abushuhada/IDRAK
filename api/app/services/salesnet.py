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

# On the shelf for 60 days before $2: known to IDRAK that long, or bought or sold that long
# ago. The day the file was imported says nothing about how old the stock is. The leak
# finding and the inventory report both use it ($1 = business, p = products).
ON_SHELF_60_DAYS = """(amman_date(p.created_at) <= $2::date - 60
       or exists (select 1 from purchase_items api join purchases apu on apu.id=api.purchase_id
                  where api.product_id=p.id and apu.org_id=$1 and amman_date(apu.ordered_at) <= $2::date - 60)
       or exists (select 1 from sale_items asi join sales asa on asa.id=asi.sale_id
                  where asi.product_id=p.id and asa.org_id=$1 and amman_date(asa.sold_at) <= $2::date - 60))"""

# A product's reorder level is one number for the whole business: that is how it is
# asked for and shown. Needs `il` (inventory_levels) and `p` (products). Comparing
# it with a single branch's shelf made the same shop "low" on one page and not on
# another, and had the planner order the full amount once per branch.
AT_REORDER_LEVEL = """(select sum(x.quantity) from inventory_levels x
                        where x.org_id=il.org_id and x.product_id=il.product_id) <= p.reorder_level"""

# What can still expire of a dated batch. A batch keeps the count it was delivered
# with, while a connected till, a later count or an adjustment lowers the shelf: the
# units already sold were reported as about to expire. Which batch a sale came from is
# not recorded, so this only refuses more than the branch still holds. A product nobody
# counted keeps the batch as stated. Needs `ib` (inventory_batches).
BATCH_LEFT = """least(ib.quantity, coalesce((select greatest(x.quantity, 0) from inventory_levels x
                        where x.org_id=ib.org_id and x.branch_id=ib.branch_id and x.product_id=ib.product_id), ib.quantity))"""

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
# Tax is stored in two conventions as well. A file import and a POS sale keep it
# beside the price (total = subtotal - discount + tax); older rows keep it inside
# (total = subtotal - discount, with tax stating how much of that is tax). What
# holds in every source and every tax mode is the sale-level identity:
#
#       net revenue of a sale, before tax  =  sales.total - sales.tax
#
# Sales tax is collected for the state, so it is never revenue, never part of a
# margin, and never part of a basket. It is reported on its own, and so is what
# the shopper also paid for delivery and fees (sales.shipping, fees, charges_tax),
# which sits outside sales.total. Everything the shop collected is:
#
#       collected  =  sales.total + shipping + fees + charges_tax
#
# That identity is the contract. A line's revenue is an allocation of it, in
# proportion to the line's stored line_total, so the discount comes off exactly
# once however many lines the sale has and whichever writer produced them. On a
# POS sale the allocation is a no-op: the line discounts are already inside
# line_total and sales.discount is 0, so the ratio is 1.
#
# Join SALE_MONEY and use GROUP_PROFIT where the query walks `sales s`; use NET_LINE / LINE_PROFIT where the query groups lines by product,
# category or branch, and join line_gross() as `lg`.

# Net revenue of one sale, before tax. The same in every source.
NET_SALE = "(s.total - s.tax)"

# Everything the shopper handed over: goods, delivery and fees, and all the tax.
COLLECTED = "(s.total + s.shipping + s.fees + s.charges_tax)"

# Every discount given on a sale. A POS source keeps them on the lines and leaves
# the header at zero; a file import repeats the header's discount on its lines, so
# there only the header counts. Reading the header alone showed a connected shop
# that it had never given a discount.
SALE_DISCOUNT = """(s.discount + case when s.pos_connection_id is null then 0 else
  (select coalesce(sum(si.discount),0) from sale_items si where si.sale_id=s.id) end)"""

# What one unit sold for before tax. A shelf price carries its sales tax and a cost
# does not, so the two can't be compared until the tax is out: a phone at 339 that
# cost 315 looked fine and lost 23 on every sale. Where the tax is kept beside the
# price already, the ratio is 1.
UNIT_NET = f"(si.unit_price * coalesce({NET_SALE}/nullif(s.subtotal - s.discount,0), 1))"

# The same for a product's price on the price list.
PRICE_NET = "(p.price/(1 + coalesce(p.tax_rate,0)/100))"

# Did anybody record what this line's goods cost? A cost of zero is how a source
# that keeps none has always looked, so it is unknown, not free.
KNOWN_COST = "(si.cost_known and si.unit_cost <> 0)"

# Sold for less than it cost, by more than rounding.
SOLD_BELOW_COST = f"({KNOWN_COST} and si.unit_cost - {UNIT_NET} > 0.001)"

# Cost of the goods on one sale's lines.
SALE_COGS = "(select coalesce(sum(si.unit_cost*si.quantity),0) from sale_items si where si.sale_id=s.id)"

# --- profit is only ever stated for sales whose cost is known ----------------
# Subtracting a cost nobody recorded from a sale leaves the whole sale, and that
# was shown as a 100% margin. Such a line now has no profit at all: NULL, which
# sum() passes over, so a total is the profit of what can be costed and a group
# with nothing costed says "unknown". A margin divides by the revenue of those
# same lines (`costed`), never by all of it. Where every line has a cost these are
# the figures they always were.

# The share of a sale's goods whose cost is known. A refund stated only as an
# amount has no goods: the money went back all the same, so all of it counts. A
# sale with no lines has no known cost.
_COSTED_SHARE = f"""(case when count(*)=0 then (case when s.status='returned' then 1 else 0 end)
  when sum(si.line_total)=0 then (case when bool_or({KNOWN_COST}) then 1 else 0 end)
  else coalesce(sum(si.line_total) filter (where {KNOWN_COST}),0)/sum(si.line_total) end)"""

# Everything a query over `sales s` needs from the lines, read once per sale. Join
# it with `cross join lateral` (or `left join lateral ... on true`) as `sm`.
SALE_MONEY = f"""(select coalesce(sum(si.quantity),0) units,
  case when count(*)=0 and s.status<>'returned' then 1 else count(*) end lines,
  case when count(*)=0 and s.status<>'returned' then 1 else count(*) filter (where not {KNOWN_COST}) end uncosted_lines,
  coalesce(bool_or({KNOWN_COST}),false) known,
  s.discount + case when s.pos_connection_id is null then 0 else coalesce(sum(si.discount),0) end discount,
  {NET_SALE}*{_COSTED_SHARE} costed,
  case when bool_or({KNOWN_COST}) or (count(*)=0 and s.status='returned')
       then {NET_SALE}*{_COSTED_SHARE} - coalesce(sum(si.unit_cost*si.quantity) filter (where {KNOWN_COST}),0) end profit
  from sale_items si where si.sale_id=s.id) sm"""

# Gross profit of a group of sales, and the net revenue it was made on. NULL when
# the group holds no costed goods, however many amount-only refunds it has.
GROUP_PROFIT = f"(case when bool_or(sm.known) then sum({SIGN}*sm.profit) end)"
GROUP_COSTED = f"coalesce(sum({SIGN}*sm.costed),0)"


def line_gross(org: str = "$1") -> str:
    """Each sale's sum of stored line totals — the denominator for allocation.

    `org` is the placeholder holding org_id in the query it is pasted into, so
    the scan stays inside one organization. Join it as `lg` on lg.sale_id.
    """
    return f"(select si2.sale_id, sum(si2.line_total) g from sale_items si2 where si2.org_id={org} group by 1)"


# One line's share of its sale's net revenue. Needs line_gross() joined as `lg`.
NET_LINE = f"(si.line_total * {NET_SALE} / nullif(lg.g,0))"

# One line's gross profit, on the same basis.
LINE_PROFIT = f"(case when {KNOWN_COST} then {NET_LINE} - si.unit_cost*si.quantity end)"

# The same line's revenue when its cost is known: what LINE_PROFIT's margin is of.
LINE_COSTED = f"(case when {KNOWN_COST} then {NET_LINE} end)"

# Margin of a group of lines, or NULL when none of what it sold can be costed.
LINE_MARGIN = f"""(case when sum({LINE_COSTED}*{SIGN}) > 0
  then 100*sum({LINE_PROFIT}*{SIGN})/sum({LINE_COSTED}*{SIGN}) end)"""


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


def margin_pct(profit, costed_revenue):
    """Gross margin over what can be costed, or None. Never 0, never 100 by default."""
    if profit is None or not costed_revenue or costed_revenue <= 0:
        return None
    return 100 * profit / costed_revenue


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
