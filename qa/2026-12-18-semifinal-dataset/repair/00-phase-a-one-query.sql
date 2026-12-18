-- PHASE A — one read-only query. Paste into the Supabase SQL editor and run.
-- Returns one labelled table. Copy the whole result back.
--
-- READ ONLY: a single SELECT. No UPDATE, INSERT, DELETE, DDL or migration.
-- Nothing here names an organization or a person; values are counts and sums only.

with
org_scope as (
  select o.id, o.name,
         count(*) filter (where s.upload_id is not null)         file_sales,
         count(*) filter (where s.pos_connection_id is not null) pos_sales
  from organizations o left join sales s on s.org_id = o.id
  group by 1,2
),
file_orgs as (select * from org_scope where file_sales > 0),
sales_uploads as (
  select u.id, u.org_id, u.file_name, u.mapping,
         (d.upload_id is not null) has_rows,
         exists (select 1 from jsonb_each(coalesce(u.mapping,'{}'::jsonb)) m
                 where m.value->>'field' in ('cost','profit')) maps_cost,
         exists (select 1 from cleaning_runs r
                 where r.upload_id = u.id and r.imported_at is not null
                   and r.reverted_at is null) live_import
  from uploads u
  left join upload_data d on d.upload_id = u.id
  where u.entity = 'sales'
),
file_lines as (
  select si.id, si.org_id, si.unit_cost, si.quantity, si.product_id,
         s.status, s.upload_id, su.maps_cost, p.cost catalogue_cost
  from sale_items si
  join sales s on s.id = si.sale_id
  join sales_uploads su on su.id = s.upload_id
  left join products p on p.id = si.product_id
  where s.upload_id is not null
),
dupes as (
  select s.org_id, s.upload_id, s.invoice_number, s.status, count(*) n
  from sales s
  where s.invoice_number is not null
  group by 1,2,3,4 having count(*) > 1
),
ambiguous as (
  select sale_id from (
    select si.sale_id, si.product_id
    from sale_items si join sales s on s.id = si.sale_id
    where s.upload_id is not null and si.product_id is not null
    group by 1,2 having count(*) > 1
  ) d group by sale_id
)
select * from (
  -- 1. scope
  select  1 ord, 'organizations in the database'            metric, count(*)::text val from organizations
  union all select 2, 'organizations with file-imported sales', count(*)::text from file_orgs
  union all select 3, 'organizations with POS sales',          count(*)::text from org_scope where pos_sales > 0
  union all select 4, 'organizations with both',               count(*)::text from org_scope where pos_sales > 0 and file_sales > 0

  -- 2. volume
  union all select 10, 'sales rows total',                     count(*)::text from sales
  union all select 11, 'sales from file imports',              count(*)::text from sales where upload_id is not null
  union all select 12, 'sales from POS',                       count(*)::text from sales where pos_connection_id is not null
  union all select 13, 'sale_items total',                     count(*)::text from sale_items
  union all select 14, 'sale_items from file imports',         count(*)::text from file_lines

  -- 3. import batches and uploads
  union all select 20, 'import_batches total',                 count(*)::text from import_batches
  union all select 21, 'import_batches imported',              count(*)::text from import_batches where status = 'imported'
  union all select 22, 'uploads total',                        count(*)::text from uploads
  union all select 23, 'sales uploads',                        count(*)::text from sales_uploads
  union all select 24, 'sales uploads live (imported, not reverted)', count(*)::text from sales_uploads where live_import
  union all select 25, 'sales uploads WITH raw rows kept',      count(*)::text from sales_uploads where has_rows
  union all select 26, 'sales uploads WITHOUT raw rows (unrepairable)', count(*)::text from sales_uploads where not has_rows
  union all select 27, 'sales uploads whose mapping carries cost/profit', count(*)::text from sales_uploads where maps_cost
  union all select 28, 'cleaning_runs imported and not reverted', count(*)::text from cleaning_runs where imported_at is not null and reverted_at is null
  union all select 29, 'cleaning_runs reverted',                count(*)::text from cleaning_runs where reverted_at is not null

  -- 4. A2 candidate set
  union all select 40, 'file lines whose upload maps a cost',   count(*)::text from file_lines where maps_cost
  union all select 41, 'file lines unit_cost = products.cost',  count(*)::text from file_lines where unit_cost = catalogue_cost
  union all select 42, 'file lines unit_cost <> products.cost', count(*)::text from file_lines where unit_cost <> catalogue_cost
  union all select 43, 'file lines with unit_cost = 0',          count(*)::text from file_lines where unit_cost = 0
  union all select 44, 'file lines with unit_cost < 0',          count(*)::text from file_lines where unit_cost < 0
  union all select 45, 'products whose cost a run overwrote (old_costs recorded)', count(*)::text
            from cleaning_runs r, lateral jsonb_array_elements(
                   case when jsonb_typeof(r.stats->'old_costs') = 'array'
                        then r.stats->'old_costs' else '[]'::jsonb end)
            where r.imported_at is not null and r.reverted_at is null

  -- 5. money now, from file-imported sales only
  union all select 50, 'COGS now, file sales (completed)',       coalesce(round(sum(unit_cost*quantity),3),0)::text from file_lines where status='completed'
  union all select 51, 'COGS now, file sales (returned)',        coalesce(round(sum(unit_cost*quantity),3),0)::text from file_lines where status='returned'
  union all select 52, 'net revenue, file sales (completed)',    coalesce(round(sum(s.subtotal-s.discount),3),0)::text from sales s where s.upload_id is not null and s.status='completed'
  union all select 53, 'net revenue, file sales (returned)',     coalesce(round(sum(s.subtotal-s.discount),3),0)::text from sales s where s.upload_id is not null and s.status='returned'
  union all select 54, 'tax recorded, all sales',                coalesce(round(sum(tax),3),0)::text from sales

  -- 6. duplicates (BUG-UNDO-002 exposure)
  union all select 60, 'duplicate (upload, invoice, status) groups', count(*)::text from dupes
  union all select 61, 'extra rows from those duplicates',       coalesce(sum(n-1),0)::text from dupes
  union all select 62, 'invoice_numbers repeated across uploads in one org', count(*)::text from (
              select org_id, invoice_number from sales where invoice_number is not null and upload_id is not null
              group by 1,2 having count(distinct upload_id) > 1) x

  -- 7. customer linkage (BUG-UNDO-001 exposure)
  union all select 70, 'customers total',                        count(*)::text from customers
  union all select 71, 'customers created by an upload',         count(*)::text from customers where upload_id is not null
  union all select 72, 'file sales WITH a customer',             count(*)::text from sales where upload_id is not null and customer_id is not null
  union all select 73, 'file sales WITHOUT a customer',          count(*)::text from sales where upload_id is not null and customer_id is null
  union all select 74, 'POS sales WITHOUT a customer',           count(*)::text from sales where pos_connection_id is not null and customer_id is null
  union all select 75, 'sale_items with NO product (orphaned)',  count(*)::text from sale_items where product_id is null
  union all select 76, 'sales with NO branch',                   count(*)::text from sales where branch_id is null
  union all select 77, 'sales with NO employee',                 count(*)::text from sales where employee_id is null
  union all select 78, 'sales whose upload row is gone (upload_id null, not POS)', count(*)::text
            from sales where upload_id is null and pos_connection_id is null

  -- 8. matching safety
  union all select 80, 'invoices repeating a product (ambiguous)', count(*)::text from ambiguous
) z order by ord;
