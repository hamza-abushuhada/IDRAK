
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


NET_SALE = "(s.total - s.tax)"

COLLECTED = "(s.total + s.shipping + s.fees + s.charges_tax)"

SALE_DISCOUNT = """(s.discount + case when s.pos_connection_id is null then 0 else
  (select coalesce(sum(si.discount),0) from sale_items si where si.sale_id=s.id) end)"""

UNIT_NET = f"(si.unit_price * coalesce({NET_SALE}/nullif(s.subtotal - s.discount,0), 1))"

PRICE_NET = "(p.price/(1 + coalesce(p.tax_rate,0)/100))"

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


def line_gross(org: str = "$1", within: str = "") -> str:
    if not within:
        return f"(select si2.sale_id, sum(si2.line_total) g from sale_items si2 where si2.org_id={org} group by 1)"
    return (f"(select si2.sale_id, sum(si2.line_total) g from sales gs join sale_items si2 on si2.sale_id=gs.id"
            f" where gs.org_id={org} and si2.org_id={org} and {within} group by 1)")


NET_LINE = f"(si.line_total * {NET_SALE} / nullif(lg.g,0))"

LINE_PROFIT = f"(case when {KNOWN_COST} then {NET_LINE} - si.unit_cost*si.quantity end)"

LINE_COSTED = f"(case when {KNOWN_COST} then {NET_LINE} end)"

LINE_MARGIN = f"""(case when sum({LINE_COSTED}*{SIGN}) > 0
  then 100*sum({LINE_PROFIT}*{SIGN})/sum({LINE_COSTED}*{SIGN}) end)"""


def margin_pct(profit, costed_revenue):
    if profit is None or not costed_revenue or costed_revenue <= 0:
        return None
    return 100 * profit / costed_revenue
