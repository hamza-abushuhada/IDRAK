-- 08-backfill.sql — THE ONLY WRITING SCRIPT. Run it only after 07-dry-run.sql
-- has been read and every GUARD_* metric is 0 and rows_to_repair is 3854.
--
-- It writes ONE column: sale_items.unit_cost, and only on rows whose stored cost
-- disagrees with the cost their own file row carried. No sale, customer, product,
-- inventory row or any other organization is read for writing or touched.
--
-- Run the three steps in order, each on its own. Step 2 is a single UPDATE, so it
-- is atomic by itself: it either applies to all 3854 rows or to none.

-- ===========================================================================
-- STEP 1 — the backup. Run this alone and confirm it reports 3854 rows.
-- ===========================================================================
create table if not exists sale_items_unit_cost_backup (
    item_id      uuid primary key,
    org_id       uuid not null,
    old_cost     numeric not null,
    new_cost     numeric not null,
    backed_up_at timestamptz not null default now(),
    note         text
);

insert into sale_items_unit_cost_backup (item_id, org_id, old_cost, new_cost, note)
with scope as (
    select id as org_id from organizations where slug = 'semifinal' or name = 'semifinal'
),
up as (
    select u.id, u.columns, u.mapping
    from uploads u join scope on u.org_id = scope.org_id
    where u.entity = 'sales'
),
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
dup_sale as (
    select s.upload_id, s.invoice_number
    from sales s join scope on s.org_id = scope.org_id
    where s.upload_id is not null
    group by 1, 2 having count(*) > 1
)
select si.id, si.org_id, si.unit_cost, frk.file_cost, 'A2 historical cost repair'
from scope
join sales s       on s.org_id = scope.org_id
join sale_items si on si.sale_id = s.id
join products p    on p.id = si.product_id
join frk           on frk.upload_id = s.upload_id
                  and frk.invoice_number = s.invoice_number
                  and frk.sku = p.sku
where frk.distinct_costs = 1
  and not exists (select 1 from dup_sale d
                  where d.upload_id = s.upload_id and d.invoice_number = s.invoice_number)
  and si.unit_cost is distinct from frk.file_cost
on conflict (item_id) do nothing;

-- ===========================================================================
-- STEP 2 — the repair. Reads only the backup table, so it can never write a
-- value that was not recorded first. Must report 3854 rows.
-- ===========================================================================
update sale_items si
   set unit_cost = b.new_cost
  from sale_items_unit_cost_backup b
 where b.item_id = si.id
   and si.org_id = b.org_id
   and si.unit_cost is distinct from b.new_cost;

-- ===========================================================================
-- STEP 3 — verify. Re-run 07-dry-run.sql. It must now report
--   40 rows_to_repair          0
--   50 current_net_sales       483400.550
--   51 current_gp_before_ret   118667.158
--   52 current_gp_net          117348.015
-- ===========================================================================
