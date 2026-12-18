-- 05 — PHASE A FOLLOW-UPS.  READ ONLY: a single SELECT.
-- Four questions the Phase A numbers raised but could not settle. Paste into the
-- Supabase SQL editor, run, paste the result back. Counts only; no names.

with
demo_sales as (
  select count(*) n
  from sales s join organizations o on o.id = s.org_id
  where s.upload_id is null and s.pos_connection_id is null and o.is_demo
),
nondemo_sales as (
  select count(*) n
  from sales s join organizations o on o.id = s.org_id
  where s.upload_id is null and s.pos_connection_id is null and not o.is_demo
),
-- The 8 duplicate groups: are they explained by date or branch?
dup_groups as (
  select s.org_id, s.upload_id, s.invoice_number, s.status,
         count(*) copies,
         count(distinct (s.sold_at at time zone 'Asia/Amman')::date) days,
         count(distinct coalesce(s.branch_id::text,'-')) branches
  from sales s
  where s.invoice_number is not null
  group by 1,2,3,4 having count(*) > 1
)
select * from (
  -- Q1. Are the unprovenanced sales all demo?
  select 1 ord, 'unprovenanced sales in is_demo orgs'      metric, (select n from demo_sales)::text val
  union all select 2, 'unprovenanced sales in REAL orgs (must be 0)', (select n from nondemo_sales)::text

  -- Q2. Are the 8 duplicate groups explained by the importer's own grouping key?
  union all select 10, 'duplicate groups total',            count(*)::text from dup_groups
  union all select 11, 'explained by different days',       count(*)::text from dup_groups where days > 1
  union all select 12, 'explained by different branches',   count(*)::text from dup_groups where branches > 1
  union all select 13, 'explained by day OR branch',        count(*)::text from dup_groups where days > 1 or branches > 1
  union all select 14, 'UNEXPLAINED - same day, same branch (real duplicates)', count(*)::text
            from dup_groups where days = 1 and branches = 1

  -- Q3. The one reverted cleaning run: what was it, and did it unlink customers?
  union all select 20, 'reverted runs',                     count(*)::text from cleaning_runs where reverted_at is not null
  union all select 21, 'reverted runs whose upload was CUSTOMERS', count(*)::text
            from cleaning_runs r join uploads u on u.id = r.upload_id
            where r.reverted_at is not null and u.entity = 'customers'
  union all select 22, 'reverted runs whose upload was SALES', count(*)::text
            from cleaning_runs r join uploads u on u.id = r.upload_id
            where r.reverted_at is not null and u.entity = 'sales'

  -- Q4. The 4,125 customerless file sales: missing column, or lost link?
  -- A file whose mapping has no customer field never had a link to lose.
  union all select 30, 'customerless file sales whose upload maps NO customer field (expected)', count(*)::text
            from sales s join uploads u on u.id = s.upload_id
            where s.customer_id is null and s.upload_id is not null
              and not exists (select 1 from jsonb_each(coalesce(u.mapping,'{}'::jsonb)) m
                              where m.value->>'field' in ('customer_name','phone'))
  union all select 31, 'customerless file sales whose upload DOES map a customer field (suspicious)', count(*)::text
            from sales s join uploads u on u.id = s.upload_id
            where s.customer_id is null and s.upload_id is not null
              and exists (select 1 from jsonb_each(coalesce(u.mapping,'{}'::jsonb)) m
                          where m.value->>'field' in ('customer_name','phone'))

  -- Q5. The 350 zero-cost file lines: new products created with no cost?
  union all select 40, 'file lines with unit_cost = 0',      count(*)::text
            from sale_items si join sales s on s.id = si.sale_id
            where s.upload_id is not null and si.unit_cost = 0
  union all select 41, 'of those, whose product also has cost 0', count(*)::text
            from sale_items si join sales s on s.id = si.sale_id join products p on p.id = si.product_id
            where s.upload_id is not null and si.unit_cost = 0 and p.cost = 0
  union all select 42, 'revenue booked as pure profit by those lines', coalesce(round(sum(si.line_total),3),0)::text
            from sale_items si join sales s on s.id = si.sale_id
            where s.upload_id is not null and si.unit_cost = 0 and s.status = 'completed'

  -- Q6. The sales upload with no raw rows: does it map a cost (would it matter)?
  union all select 50, 'sales uploads with no raw rows',     count(*)::text
            from uploads u where u.entity='sales' and not exists (select 1 from upload_data d where d.upload_id=u.id)
  union all select 51, 'of those, mapping a cost (would block repair)', count(*)::text
            from uploads u where u.entity='sales'
              and not exists (select 1 from upload_data d where d.upload_id=u.id)
              and exists (select 1 from jsonb_each(coalesce(u.mapping,'{}'::jsonb)) m
                          where m.value->>'field' in ('cost','profit'))
  union all select 52, 'of those, with sales still stored',  count(*)::text
            from uploads u where u.entity='sales'
              and not exists (select 1 from upload_data d where d.upload_id=u.id)
              and exists (select 1 from sales s where s.upload_id = u.id)
) z order by ord;
