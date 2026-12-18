-- 02 — PRE-REPAIR FINANCIAL RECONCILIATION.  READ ONLY.
-- Run this BEFORE any repair and keep the output. 03-validate-after.sql
-- compares against it. Set :org to the organization being repaired.
--    psql -v org="'<uuid>'" -f 02-reconcile-before.sql
--
-- These use the A1 contract (net revenue = subtotal - discount), so they are the
-- figures the fixed code will show. Run them on a build that includes A1.

\echo '=== headline, whole history ==='
select
  count(*) filter (where s.status='completed')                               sales,
  count(*) filter (where s.status='returned')                                returns,
  count(*) filter (where s.status='void')                                    voids,
  round(sum((s.subtotal - s.discount) filter (where s.status='completed')),3) gross_net_of_discount,
  round(sum(s.discount) filter (where s.status='completed'),3)               discounts,
  round(sum((s.subtotal - s.discount) filter (where s.status='returned')),3)  returns_value,
  round(sum(s.tax),3)                                                        tax_recorded
from sales s where s.org_id = :org;

\echo '=== cost of goods and gross profit, by source ==='
select case when s.upload_id is not null then 'file import'
            when s.pos_connection_id is not null then 'POS'
            else 'other' end                                                 source,
       count(distinct s.id)                                                  sales,
       count(si.id)                                                          lines,
       round(sum(si.unit_cost * si.quantity),3)                              cogs,
       round(sum(si.unit_cost * si.quantity)
             filter (where s.status='returned'),3)                           cogs_returned
from sales s join sale_items si on si.sale_id = s.id
where s.org_id = :org and s.status in ('completed','returned')
group by 1 order by 1;

\echo '=== per upload: what each file contributes (the repair unit) ==='
select u.file_name,
       count(distinct s.id)                        sales,
       count(si.id)                                lines,
       round(sum(si.unit_cost * si.quantity),3)    cogs,
       round(sum(s.subtotal - s.discount),3)       net_revenue
from sales s
join sale_items si on si.sale_id = s.id
join uploads u     on u.id = s.upload_id
where s.org_id = :org and s.status in ('completed','returned')
group by 1 order by 1;

\echo '=== relationships that must survive the repair, counted now ==='
select
  (select count(*) from sales        where org_id = :org)                          sales,
  (select count(*) from sale_items   where org_id = :org)                          sale_items,
  (select count(*) from sales        where org_id = :org and customer_id is not null) sales_with_customer,
  (select count(*) from sales        where org_id = :org and employee_id is not null) sales_with_employee,
  (select count(*) from sales        where org_id = :org and branch_id   is not null) sales_with_branch,
  (select count(*) from sale_items   where org_id = :org and product_id  is not null) items_with_product,
  (select count(*) from customers    where org_id = :org)                          customers,
  (select count(*) from products     where org_id = :org)                          products,
  (select count(*) from inventory_levels where org_id = :org)                      inventory_rows,
  (select count(*) from purchases    where org_id = :org)                          purchases,
  (select count(*) from audit_log    where org_id = :org)                          audit_rows;

\echo '=== duplicate-invoice baseline (nothing enforces this in the schema) ==='
select s.upload_id, s.invoice_number, s.status, count(*) copies
from sales s where s.org_id = :org
group by 1,2,3 having count(*) > 1
order by copies desc limit 50;
