
LAB_FLIP = """(s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed'))"""

SIGN = f"(case when s.status='completed' then 1 when s.status='returned' and not {LAB_FLIP} then -1 else 0 end)"

ON_SHELF_60_DAYS = """(amman_date(p.created_at) <= $2::date - 60
       or exists (select 1 from purchase_items api join purchases apu on apu.id=api.purchase_id
                  where api.product_id=p.id and apu.org_id=$1 and amman_date(apu.ordered_at) <= $2::date - 60)
       or exists (select 1 from sale_items asi join sales asa on asa.id=asi.sale_id
                  where asi.product_id=p.id and asa.org_id=$1 and amman_date(asa.sold_at) <= $2::date - 60))"""

AT_REORDER_LEVEL = """(select sum(x.quantity) from inventory_levels x
                        where x.org_id=il.org_id and x.product_id=il.product_id) <= p.reorder_level"""

BATCH_LEFT = """least(ib.quantity, coalesce((select greatest(x.quantity, 0) from inventory_levels x
                        where x.org_id=ib.org_id and x.branch_id=ib.branch_id and x.product_id=ib.product_id), ib.quantity))"""

COUNTED = "s.status in ('completed','returned')"


NET_SALE = "s.total"

COLLECTED = "(s.total + s.shipping + s.fees)"

SALE_DISCOUNT = """(s.discount + case when s.pos_connection_id is null then 0 else
  (select coalesce(sum(si.discount),0) from sale_items si where si.sale_id=s.id) end)"""

UNIT_NET = f"(si.unit_price * coalesce({NET_SALE}/nullif(s.subtotal - s.discount,0), 1))"

KNOWN_COST = "(si.cost_known and si.unit_cost <> 0)"

SOLD_BELOW_COST = f"({KNOWN_COST} and si.unit_cost - {UNIT_NET} > 0.001)"

SALE_COGS = "(select coalesce(sum(si.unit_cost*si.quantity),0) from sale_items si where si.sale_id=s.id)"

_COSTED_SHARE = f"""(case when count(*)=0 then (case when s.status='returned' then 1 else 0 end)
  when sum(si.line_total)=0 then (case when bool_or({KNOWN_COST}) then 1 else 0 end)
  else coalesce(sum(si.line_total) filter (where {KNOWN_COST}),0)/sum(si.line_total) end)"""

SALE_MONEY = f"""(select coalesce(sum(si.quantity),0) units,
  case when count(*)=0 and s.status<>'returned' then 1 else count(*) end lines,
  case when count(*)=0 and s.status<>'returned' then 1 else count(*) filter (where not {KNOWN_COST}) end uncosted_lines,
  coalesce(bool_or({KNOWN_COST}),false) known,
  s.discount + case when s.pos_connection_id is null then 0 else coalesce(sum(si.discount),0) end discount,
  {NET_SALE}*{_COSTED_SHARE} costed,
  case when bool_or({KNOWN_COST}) or (count(*)=0 and s.status='returned')
       then {NET_SALE}*{_COSTED_SHARE} - coalesce(sum(si.unit_cost*si.quantity) filter (where {KNOWN_COST}),0) end profit
  from sale_items si where si.sale_id=s.id) sm"""

GROUP_PROFIT = f"(case when bool_or(sm.known) then sum({SIGN}*sm.profit) end)"
GROUP_COSTED = f"coalesce(sum({SIGN}*sm.costed),0)"


# Looked up sale by sale. Grouped over the whole period instead, it is recomputed for every line when the
# database misjudges how many sales a newly imported shop has, and the page never finishes loading.
SALE_GROSS = "(select sum(si2.line_total) g from sale_items si2 where si2.sale_id=si.sale_id)"


NET_LINE = f"(si.line_total * {NET_SALE} / nullif(lg.g,0))"

LINE_PROFIT = f"(case when {KNOWN_COST} then {NET_LINE} - si.unit_cost*si.quantity end)"

LINE_COSTED = f"(case when {KNOWN_COST} then {NET_LINE} end)"

LINE_MARGIN = f"""(case when sum({LINE_COSTED}*{SIGN}) > 0
  then 100*sum({LINE_PROFIT}*{SIGN})/sum({LINE_COSTED}*{SIGN}) end)"""


def sold_lines(where: str, extra: str = "") -> str:
    """Every line of the chosen sales with its share of what was paid, read in one pass. For whole-shop figures.
    `where` may only choose sales: leaving a line out would change what the others are shares of. Filter by product
    or join products after grouping, not here."""
    return f"""(select si.product_id, s.sold_at, s.branch_id, s.status, si.quantity, si.unit_cost, {KNOWN_COST} known, {SIGN} sg,
      (si.line_total * {NET_SALE} / nullif(sum(si.line_total) over (partition by si.sale_id),0)) net{extra}
      from sales s join sale_items si on si.sale_id=s.id where {where}) l"""


LINES_QTY = "sum(l.quantity*l.sg)"

LINES_REVENUE = "sum(l.net*l.sg)"

LINES_COST = "sum(l.unit_cost*l.quantity*l.sg) filter (where l.known)"

LINES_PROFIT = "sum((case when l.known then l.net - l.unit_cost*l.quantity end)*l.sg)"

LINES_COSTED = "sum((case when l.known then l.net end)*l.sg)"

LINES_MARGIN = f"(case when {LINES_COSTED} > 0 then 100*{LINES_PROFIT}/{LINES_COSTED} end)"


def margin_pct(profit, costed_revenue):
    if profit is None or not costed_revenue or costed_revenue <= 0:
        return None
    return 100 * profit / costed_revenue
