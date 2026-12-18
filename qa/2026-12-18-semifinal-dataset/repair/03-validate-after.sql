-- 03 — POST-REPAIR VALIDATION.  READ ONLY.
-- Run after the backfill, with the same :org, and compare to 02's output.
--    psql -v org="'<uuid>'" -f 03-validate-after.sql

\echo '=== A. nothing but unit_cost may have moved ==='
-- Re-run 02''s relationship counts. Every number must be IDENTICAL to before.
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
  (select count(*) from purchases    where org_id = :org)                          purchases;

\echo '=== B. revenue must not have moved at all ==='
-- The repair touches cost only. If any of these differ from 02, stop and roll back.
select
  count(*) filter (where s.status='completed')                                sales,
  count(*) filter (where s.status='returned')                                 returns,
  round(sum((s.subtotal - s.discount) filter (where s.status='completed')),3) gross_net_of_discount,
  round(sum(s.discount) filter (where s.status='completed'),3)                discounts,
  round(sum((s.subtotal - s.discount) filter (where s.status='returned')),3)  returns_value
from sales s where s.org_id = :org;

\echo '=== C. what actually changed, from the backup table ==='
select count(*)                                            lines_changed,
       round(sum((b.old_unit_cost - si.unit_cost) * si.quantity), 3) cogs_reduction,
       min(si.unit_cost) min_new_cost, max(si.unit_cost) max_new_cost
from sale_items_unit_cost_backup b
join sale_items si on si.id = b.sale_item_id
where si.org_id = :org and b.old_unit_cost <> si.unit_cost;

\echo '=== D. no cost may be negative, and none may be silently zeroed ==='
select count(*) filter (where si.unit_cost < 0)                               negative_costs,
       count(*) filter (where si.unit_cost = 0)                               zero_costs,
       count(*) filter (where si.unit_cost = 0
                          and exists (select 1 from sale_items_unit_cost_backup b
                                      where b.sale_item_id = si.id and b.old_unit_cost > 0)) newly_zeroed
from sale_items si join sales s on s.id = si.sale_id
where si.org_id = :org and s.upload_id is not null;

\echo '=== E. POS lines must be untouched ==='
select count(*) pos_lines_in_backup
from sale_items_unit_cost_backup b
join sale_items si on si.id = b.sale_item_id
join sales s on s.id = si.sale_id
where s.pos_connection_id is not null;      -- must be 0

\echo '=== F. the figures the dashboard will now show ==='
select round(sum((s.subtotal - s.discount)
              * case when s.status='completed' then 1 else -1 end),3)  net_sales,
       round(sum(si_cost.c
              * case when s.status='completed' then 1 else -1 end),3)  cogs_net,
       round(sum(((s.subtotal - s.discount) - si_cost.c)
              * case when s.status='completed' then 1 else -1 end),3)  gross_profit_net
from sales s
join lateral (select coalesce(sum(si.unit_cost*si.quantity),0) c
              from sale_items si where si.sale_id = s.id) si_cost on true
where s.org_id = :org and s.status in ('completed','returned');

\echo '=== G. no duplicate invoices were created ==='
select s.upload_id, s.invoice_number, s.status, count(*) copies
from sales s where s.org_id = :org
group by 1,2,3 having count(*) > 1 order by copies desc limit 50;
