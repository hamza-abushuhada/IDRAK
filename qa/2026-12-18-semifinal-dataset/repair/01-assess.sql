\echo '=== 1. Which organizations have file-imported sales at all? ==='
select o.id, o.name,
       count(distinct s.id)                                     sales,
       count(distinct s.upload_id)                              uploads,
       min(s.sold_at)::date                                     first_sale,
       max(s.sold_at)::date                                     last_sale
from organizations o
join sales s on s.org_id = o.id and s.upload_id is not null
group by 1,2
order by sales desc;

\echo '=== 2. POS sales are NOT affected. This is the split per org. ==='
select o.name,
       count(*) filter (where s.upload_id is not null)                       from_files,
       count(*) filter (where s.pos_connection_id is not null)               from_pos,
       count(*) filter (where s.upload_id is null
                          and s.pos_connection_id is null)                   other
from organizations o join sales s on s.org_id = o.id
group by 1 order by 2 desc;

\echo '=== 3. Imported sales uploads whose rows are still available to repair ==='
select o.name                              org,
       u.id                                upload_id,
       u.file_name,
       u.row_count,
       (d.upload_id is not null)           has_rows,
       r.id                                run_id,
       r.imported_at,
       r.reverted_at,
       count(s.id)                         sales_rows
from uploads u
join organizations o   on o.id = u.org_id
left join upload_data d on d.upload_id = u.id
left join cleaning_runs r on r.upload_id = u.id and r.imported_at is not null
left join sales s       on s.upload_id = u.id
where u.entity = 'sales'
group by 1,2,3,4,5,6,7,8
order by o.name, r.imported_at;

\echo '=== 4. Does the mapping even carry a cost? Files without one are not affected ==='
select o.name org, u.file_name,
       exists (select 1 from jsonb_each(u.mapping) m
               where m.value->>'field' in ('cost','profit'))  maps_cost_or_profit
from uploads u join organizations o on o.id = u.org_id
where u.entity = 'sales'
order by 1,2;

\echo '=== 5. Size of the job: lines that could move ==='
select o.name org,
       count(*)                                                     sale_item_rows,
       count(*) filter (where si.unit_cost = p.cost)                equal_to_catalogue,
       count(*) filter (where si.unit_cost <> p.cost)               already_differ,
       round(sum(si.unit_cost * si.quantity), 3)                    cogs_now
from sale_items si
join sales s    on s.id = si.sale_id
join products p on p.id = si.product_id
join organizations o on o.id = si.org_id
where s.upload_id is not null
group by 1 order by 2 desc;

\echo '=== 6. Products whose catalogue cost has been rewritten by a purchases import ==='
select o.name org, count(*) products_with_recorded_old_cost
from cleaning_runs r
join organizations o on o.id = r.org_id,
     lateral jsonb_array_elements(coalesce(r.stats->'old_costs','[]'::jsonb)) oc
where r.imported_at is not null and r.reverted_at is null
group by 1 order by 2 desc;

\echo '=== 7. Anything that would make line matching ambiguous ==='
select o.name org, count(*) invoices_with_a_repeated_product
from (
  select si.sale_id, si.product_id
  from sale_items si join sales s on s.id = si.sale_id
  where s.upload_id is not null
  group by 1,2 having count(*) > 1
) dup
join sales s2 on s2.id = dup.sale_id
join organizations o on o.id = s2.org_id
group by 1;
