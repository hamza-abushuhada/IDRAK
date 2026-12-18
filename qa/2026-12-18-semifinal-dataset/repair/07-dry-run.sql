-- 07-dry-run.sql — READ ONLY. Changes nothing. Run it whole, as one statement.
--
-- Rebuilds each sale line's TRUE historical cost from the original file rows
-- stored in upload_data.raw_rows, compares it with the stored sale_items.unit_cost,
-- and reports both how many rows would change and what the totals would become.
--
-- Nothing here writes. Guard metrics 10-14 must all read 0 before 08-backfill.sql
-- is run; if any is non-zero, stop and report it.
--
-- Expected (computed independently from the CSVs):
--   40 rows_to_repair            3854
--   52 projected_net_sales       483400.550   (unchanged)
--   53 projected_gp_before_ret   118667.158
--   54 projected_gp_net          117348.015
with scope as (
    select id as org_id from organizations where slug = 'semifinal' or name = 'semifinal'
),
up as (
    select u.id, u.columns, u.mapping
    from uploads u join scope on u.org_id = scope.org_id
    where u.entity = 'sales'
),
-- field -> 0-based position in each upload's own column list
colidx as (
    select up.id as upload_id,
           max(case when (up.mapping -> c.col) ->> 'field' = 'invoice_number' then c.ord - 1 end) as i_inv,
           max(case when (up.mapping -> c.col) ->> 'field' = 'sku'            then c.ord - 1 end) as i_sku,
           max(case when (up.mapping -> c.col) ->> 'field' = 'cost'           then c.ord - 1 end) as i_cost
    from up cross join lateral jsonb_array_elements_text(up.columns) with ordinality as c(col, ord)
    group by up.id
),
fr as (
    select d.upload_id,
           btrim(r.jr ->> ci.i_inv)  as invoice_number,
           btrim(r.jr ->> ci.i_sku)  as sku,
           btrim(r.jr ->> ci.i_cost) as cost_text
    from upload_data d
    join colidx ci on ci.upload_id = d.upload_id
    cross join lateral jsonb_array_elements(d.raw_rows) with ordinality as r(jr, ord)
    where ci.i_cost is not null and ci.i_inv is not null and ci.i_sku is not null
),
-- A2's rule: a readable, non-negative row cost wins; anything else keeps what is stored.
frv as (
    select upload_id, invoice_number, sku, round(cost_text::numeric, 3) as file_cost
    from fr
    where cost_text is not null and cost_text <> ''
      and cost_text ~ '^[0-9]+(\.[0-9]+)?$'
),
frk as (
    select upload_id, invoice_number, sku,
           min(file_cost) as file_cost, count(distinct file_cost) as distinct_costs
    from frv group by 1, 2, 3
),
-- an invoice number that names more than one sale inside one upload is not safely matchable
dup_sale as (
    select s.upload_id, s.invoice_number
    from sales s join scope on s.org_id = scope.org_id
    where s.upload_id is not null
    group by 1, 2 having count(*) > 1
),
item as (
    select si.id as item_id, si.unit_cost as stored_cost, si.quantity,
           s.status, s.subtotal, s.discount, s.id as sale_id,
           frk.file_cost, frk.distinct_costs,
           (dup_sale.invoice_number is not null) as ambiguous_sale
    from scope
    join sales s        on s.org_id = scope.org_id
    join sale_items si  on si.sale_id = s.id
    left join products p on p.id = si.product_id
    left join frk       on frk.upload_id = s.upload_id
                       and frk.invoice_number = s.invoice_number
                       and frk.sku = p.sku
    left join dup_sale  on dup_sale.upload_id = s.upload_id
                       and dup_sale.invoice_number = s.invoice_number
),
-- the cost each line would carry after the repair
eff as (
    select item.*,
           case when file_cost is not null and distinct_costs = 1 and not ambiguous_sale
                then file_cost else stored_cost end as new_cost
    from item
),
sale_money as (
    select s.id, s.status,
           (s.subtotal - s.discount) as net,
           (case when s.status = 'completed' then 1 when s.status = 'returned' then -1 else 0 end) as sign
    from sales s join scope on s.org_id = scope.org_id
    where s.status in ('completed', 'returned')
),
tot as (
    select
      sum(sm.net * sm.sign)                                                   as net_sales,
      sum(case when sm.status = 'completed' then sm.net else 0 end)           as rev_completed,
      sum(case when sm.status = 'returned'  then sm.net else 0 end)           as rev_returned
    from sale_money sm
),
cogs as (
    select
      sum(case when sm.status = 'completed' then e.stored_cost * e.quantity else 0 end) as cogs_now_c,
      sum(case when sm.status = 'returned'  then e.stored_cost * e.quantity else 0 end) as cogs_now_r,
      sum(case when sm.status = 'completed' then e.new_cost    * e.quantity else 0 end) as cogs_new_c,
      sum(case when sm.status = 'returned'  then e.new_cost    * e.quantity else 0 end) as cogs_new_r
    from eff e join sale_money sm on sm.id = e.sale_id
)
select ord, metric, value from (
  select  1 ord, 'orgs_named_semifinal'        metric, (select count(*)::text from scope) value
  union all select  2, 'sales_uploads',          (select count(*)::text from up)
  union all select  3, 'uploads_mapping_cost',   (select count(*)::text from colidx where i_cost is not null)
  union all select  4, 'file_rows_with_cost',    (select count(*)::text from fr)

  -- guards: every one of these must be 0
  union all select 10, 'GUARD_cleaning_changes', (select count(*)::text from cleaning_changes cc
                                                   join cleaning_runs cr on cr.id = cc.run_id
                                                   join up on up.id = cr.upload_id
                                                   where cc.status <> 'rejected')
  union all select 11, 'GUARD_pos_sales',        (select count(*)::text from sales s join scope on s.org_id = scope.org_id
                                                   where s.pos_connection_id is not null)
  union all select 12, 'GUARD_ambiguous_sales',  (select count(*)::text from dup_sale)
  union all select 13, 'GUARD_sku_two_costs',    (select count(*)::text from frk where distinct_costs > 1)
  union all select 14, 'GUARD_items_unmatched',  (select count(*)::text from item where file_cost is null)

  -- the repair set
  union all select 40, 'rows_to_repair',         (select count(*)::text from eff where new_cost is distinct from stored_cost)
  union all select 41, 'rows_already_correct',   (select count(*)::text from eff where new_cost = stored_cost)
  union all select 42, 'repair_completed_lines', (select count(*)::text from eff e join sale_money sm on sm.id = e.sale_id
                                                   where sm.status = 'completed' and e.new_cost is distinct from e.stored_cost)
  union all select 43, 'repair_returned_lines',  (select count(*)::text from eff e join sale_money sm on sm.id = e.sale_id
                                                   where sm.status = 'returned' and e.new_cost is distinct from e.stored_cost)

  -- money now
  union all select 50, 'current_net_sales',      (select to_char(net_sales, 'FM9999999990.000') from tot)
  union all select 51, 'current_gp_before_ret',  (select to_char(t.rev_completed - c.cogs_now_c, 'FM9999999990.000') from tot t, cogs c)
  union all select 52, 'current_gp_net',         (select to_char((t.rev_completed - c.cogs_now_c) - (t.rev_returned - c.cogs_now_r), 'FM9999999990.000') from tot t, cogs c)

  -- money after the repair  (net sales must not move)
  union all select 60, 'projected_net_sales',    (select to_char(net_sales, 'FM9999999990.000') from tot)
  union all select 61, 'projected_gp_before_ret',(select to_char(t.rev_completed - c.cogs_new_c, 'FM9999999990.000') from tot t, cogs c)
  union all select 62, 'projected_gp_net',       (select to_char((t.rev_completed - c.cogs_new_c) - (t.rev_returned - c.cogs_new_r), 'FM9999999990.000') from tot t, cogs c)
  union all select 63, 'cogs_reduction',         (select to_char(c.cogs_now_c - c.cogs_new_c, 'FM9999999990.000') from cogs c)
) z order by ord;
