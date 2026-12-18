-- Does PostgreSQL resolve every rewritten query against the real schema?
--
-- Read-only. EXPLAIN plans a statement without running it: if a column, alias,
-- join or type were wrong, planning fails and names the problem. Nothing is
-- read, written or locked beyond the catalog.
--
-- Generated from the SQL the endpoints actually build (A1 + A2 + A3), with the
-- $n parameters replaced by a placeholder org id and dates. Paste the whole
-- file into the Supabase SQL editor and run it. Every statement should return
-- a QUERY PLAN; any error names the statement that failed.
--
-- To plan against a real organization instead of an empty one, replace
-- 00000000-0000-0000-0000-000000000000 throughout with its id first.


-- ======================================================================
-- insights.dashboard  — KPIs, trend, products, categories, channels, branches
-- ======================================================================

explain
with s as (select s.*, (case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end) sg, (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) lab_flip
                       from sales s where s.org_id='00000000-0000-0000-0000-000000000000' and amman_date(s.sold_at) between '2026-01-01'::date and '2026-01-31'::date )
            select (select coalesce(sum(total),0) from s where status='completed' or lab_flip) gross_sales,
                   (select coalesce(sum(total),0) from s where status='returned') returns_value,
                   (select coalesce(sum(total*sg),0) from s) revenue,
                   (select count(*) from s where status='completed') tx,
                   (select coalesce(sum(discount),0) from s where status='completed') discounts,
                   (select count(*) from s where status='void') voids,
                   (select count(*) from s where status='returned') returns,
                   (select count(distinct customer_id) from s where status='completed') customers,
                   ((select coalesce(sum(s.subtotal - s.discount),0) from s where s.status='completed' or s.lab_flip)
                    - (select coalesce(sum(si.unit_cost*si.quantity),0) from sale_items si join s on s.id=si.sale_id where s.status='completed' or s.lab_flip)) gross_profit,
                   ((select coalesce(sum((s.subtotal - s.discount)*s.sg),0) from s)
                    - (select coalesce(sum(si.unit_cost*si.quantity*s.sg),0) from sale_items si join s on s.id=si.sale_id)) profit,
                   (select coalesce(sum(si.quantity*s.sg),0) from sale_items si join s on s.id=si.sale_id) units;

explain
select amman_date(s.sold_at) d, sum(s.total*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) revenue, count(*) filter (where s.status='completed') tx,
               sum((case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)*((s.subtotal - s.discount) - (select coalesce(sum(si.unit_cost*si.quantity),0) from sale_items si where si.sale_id=s.id))) profit
        from sales s where s.org_id='00000000-0000-0000-0000-000000000000' and s.status in ('completed','returned') and amman_date(s.sold_at) between '2026-01-01'::date and '2026-01-31'::date 
        group by 1 order by 1;

explain
select p.id, p.name, p.name_ar, sum(si.quantity*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) qty, sum((si.line_total * (s.subtotal - s.discount) / nullif(lg.g,0))*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) revenue,
               sum(((si.line_total * (s.subtotal - s.discount) / nullif(lg.g,0)) - si.unit_cost*si.quantity)*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) profit
        from sale_items si join sales s on s.id=si.sale_id join products p on p.id=si.product_id
        join (select si2.sale_id, sum(si2.line_total) g from sale_items si2 where si2.org_id='00000000-0000-0000-0000-000000000000' group by 1) lg on lg.sale_id=si.sale_id
        where s.org_id='00000000-0000-0000-0000-000000000000' and s.status in ('completed','returned') and amman_date(s.sold_at) between '2026-01-01'::date and '2026-01-31'::date 
        group by 1,2,3 order by revenue desc limit 10;

explain
select c.name, c.name_ar, sum((si.line_total * (s.subtotal - s.discount) / nullif(lg.g,0))*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) revenue, sum(((si.line_total * (s.subtotal - s.discount) / nullif(lg.g,0)) - si.unit_cost*si.quantity)*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) profit
        from sale_items si join sales s on s.id=si.sale_id join products p on p.id=si.product_id join categories c on c.id=p.category_id
        join (select si2.sale_id, sum(si2.line_total) g from sale_items si2 where si2.org_id='00000000-0000-0000-0000-000000000000' group by 1) lg on lg.sale_id=si.sale_id
        where s.org_id='00000000-0000-0000-0000-000000000000' and s.status in ('completed','returned') and amman_date(s.sold_at) between '2026-01-01'::date and '2026-01-31'::date 
        group by 1,2 order by revenue desc;

explain
select extract(isodow from s.sold_at at time zone 'Asia/Amman')::int dow, extract(hour from s.sold_at at time zone 'Asia/Amman')::int h, count(*) n
        from sales s where s.org_id='00000000-0000-0000-0000-000000000000' and s.status='completed' and amman_date(s.sold_at) between '2026-01-01'::date and '2026-01-31'::date  group by 1,2;

explain
select payment_method m, count(*) filter (where s.status='completed') n, sum(total*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) revenue from sales s
        where s.org_id='00000000-0000-0000-0000-000000000000' and s.status in ('completed','returned') and amman_date(s.sold_at) between '2026-01-01'::date and '2026-01-31'::date  group by 1 order by 2 desc;

explain
select b.id, b.name, b.name_ar,
          coalesce(sum(s.total*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) filter (where amman_date(s.sold_at) between '2026-01-01'::date and '2026-01-31'::date),0) revenue,
          count(*) filter (where s.status='completed' and amman_date(s.sold_at) between '2026-01-01'::date and '2026-01-31'::date) tx,
          coalesce(sum(s.total*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) filter (where amman_date(s.sold_at) between '2025-12-01'::date and '2025-12-31'::date),0) prev_revenue
        from branches b left join sales s on s.branch_id=b.id and s.status in ('completed','returned') and amman_date(s.sold_at) between '2025-12-01'::date and '2026-01-31'::date
        where b.org_id='00000000-0000-0000-0000-000000000000' group by 1,2,3 order by revenue desc;

explain
select g.branch_id, b.name, b.name_ar, g.target,
          (select coalesce(sum(s.total*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)),0) from sales s where s.branch_id=g.branch_id and s.org_id=g.org_id and s.status in ('completed','returned')
             and amman_date(s.sold_at) between '2026-01-01'::date and '2026-01-31'::date) actual
        from goals g join branches b on b.id=g.branch_id and b.org_id=g.org_id where g.org_id='00000000-0000-0000-0000-000000000000' and g.period_month='2026-01-01'::date;

explain
select coalesce(s.channel,'direct') channel, count(*) filter (where s.status='completed') tx, sum(s.total*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) revenue,
            sum((case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)*((s.subtotal - s.discount) - (select coalesce(sum(si.unit_cost*si.quantity),0) from sale_items si where si.sale_id=s.id))) profit
        from sales s where s.org_id='00000000-0000-0000-0000-000000000000' and s.status in ('completed','returned') and amman_date(s.sold_at) between '2026-01-01'::date and '2026-01-31'::date 
        group by 1 order by revenue desc;

-- ======================================================================
-- workspace.products  — A1 allocation + A3 realised margin
-- ======================================================================

explain
select max(amman_date(sold_at)) from sales where org_id='00000000-0000-0000-0000-000000000000' and amman_date(sold_at) <= amman_date(now());

explain
with sold as (select si.product_id, sum(si.quantity*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) q30, sum((si.line_total * (s.subtotal - s.discount) / nullif(lg.g,0))*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) rev30,
                             sum(((si.line_total * (s.subtotal - s.discount) / nullif(lg.g,0)) - si.unit_cost*si.quantity)*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) gp30
                      from sale_items si join sales s on s.id=si.sale_id
                      join (select si2.sale_id, sum(si2.line_total) g from sale_items si2 where si2.org_id='00000000-0000-0000-0000-000000000000' group by 1) lg on lg.sale_id=si.sale_id
                      where s.org_id='00000000-0000-0000-0000-000000000000' and s.status in ('completed','returned') and amman_date(s.sold_at) > '2026-12-18'::date::date - 30 group by 1),
             st as (select product_id, sum(quantity) stock from inventory_levels where org_id='00000000-0000-0000-0000-000000000000' group by 1),
             ex as (select product_id, min(expiry_date) next_expiry from inventory_batches where org_id='00000000-0000-0000-0000-000000000000' and quantity > 0 group by 1)
        select p.id, p.sku, p.barcode, p.name, p.name_ar, p.brand, p.size, p.cost, p.price, p.tax_rate, p.reorder_level, p.is_perishable, p.is_active,
               c.id category_id, c.name category, c.name_ar category_ar, su.name supplier, su.name_ar supplier_ar,
               coalesce(st.stock,0) stock, st.product_id is not null stock_known, coalesce(sold.q30,0) sold30, coalesce(sold.rev30,0) revenue30, coalesce(sold.gp30,0) profit30, ex.next_expiry,
               -- الهامش المحقّق أولاً (salesnet.realised_margin_pct): ربح وإيراد
               -- البيع الفعليّين بعد A1/A2. هامش الكتالوج بديل للأصناف اللي ما
               -- باعت بالنافذة — سعر اليوم وكلفة اليوم، فما بيوصف بيعة صارت،
               -- ومشان هيك margin_realised بتقول أي واحد رجع.
               case when coalesce(sold.rev30,0) > 0 then round(sold.gp30/sold.rev30*100, 1)
                    when p.price > 0 then round((p.price - p.cost)/p.price*100, 1) end margin,
               coalesce(sold.rev30,0) > 0 margin_realised
        from products p left join categories c on c.id=p.category_id left join suppliers su on su.id=p.supplier_id
        left join sold on sold.product_id=p.id left join st on st.product_id=p.id left join ex on ex.product_id=p.id
        where p.org_id='00000000-0000-0000-0000-000000000000' order by revenue30 desc;

explain
select id, name, name_ar from categories where org_id='00000000-0000-0000-0000-000000000000' order by name;

-- ======================================================================
-- workspace.branches  — branch margin, org as $3
-- ======================================================================

explain
select b.id, b.name, b.name_ar, b.city, b.area, b.lat, b.lng, b.opened_at,
          coalesce(sum(s.total*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) filter (where amman_date(s.sold_at) > '2026-12-18'::date::date - 30),0) revenue30,
          count(s.*) filter (where s.status='completed' and amman_date(s.sold_at) > '2026-12-18'::date::date - 30) tx30,
          coalesce(sum(s.total*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) filter (where amman_date(s.sold_at) between '2026-12-18'::date::date - 60 and '2026-12-18'::date::date - 31),0) prev30,
          coalesce(sum(s.discount) filter (where s.status='completed' and amman_date(s.sold_at) > '2026-12-18'::date::date - 30),0) disc30,
          (select count(*) from employees e where e.branch_id=b.id) staff,
          (select coalesce(sum(il.quantity*p.cost),0) from inventory_levels il join products p on p.id=il.product_id where il.branch_id=b.id) stock_value
        from branches b left join sales s on s.branch_id=b.id and s.status in ('completed','returned') and amman_date(s.sold_at) > '2026-12-18'::date::date - 60
        where b.org_id='00000000-0000-0000-0000-000000000000' group by b.id order by revenue30 desc;

explain
select b.name, date_trunc('week', amman_date(s.sold_at))::date w, sum(s.total*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) rev from sales s join branches b on b.id=s.branch_id
        where s.org_id='00000000-0000-0000-0000-000000000000' and s.status in ('completed','returned') and amman_date(s.sold_at) > '2026-12-18'::date::date - 120 group by 1,2 order by 2;

-- ======================================================================
-- insights.leaks      — every finding still enabled
-- ======================================================================

explain
select max(amman_date(sold_at)) from sales where org_id='00000000-0000-0000-0000-000000000000' and amman_date(sold_at) < amman_date(now());

explain
select p.id, p.name, p.name_ar, sum(il.quantity) stock, sum(il.quantity*p.cost) value,
          coalesce((select sum(si.quantity*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)) from sale_items si join sales s on s.id=si.sale_id
                    where si.product_id=p.id and s.status in ('completed','returned') and amman_date(s.sold_at) > '2026-12-18'::date::date - 60),0) sold60
        from inventory_levels il join products p on p.id=il.product_id
        where il.org_id='00000000-0000-0000-0000-000000000000' and il.quantity > 0 and p.created_at < now() - interval '60 days'
        group by 1,2,3 having sum(il.quantity*p.cost) > 5;

explain
select p.id, p.name, p.name_ar, sum((si.unit_cost - si.unit_price)*si.quantity) loss, sum(si.quantity) qty,
               max(si.unit_cost) cost, max(si.unit_price) price, min(amman_date(s.sold_at)) since
        from sale_items si join sales s on s.id=si.sale_id join products p on p.id=si.product_id
        where si.org_id='00000000-0000-0000-0000-000000000000' and s.status='completed' and si.unit_cost > si.unit_price and amman_date(s.sold_at) > '2026-12-18'::date::date - 90
        group by 1,2,3 order by loss desc;

explain
select e.id, e.full_name, e.full_name_ar, b.name branch, b.name_ar branch_ar, count(*) filter (where s.status='completed') tx,
               coalesce(sum(s.discount) filter (where s.status='completed'),0) disc, coalesce(sum(s.subtotal) filter (where s.status='completed'),0) sub,
               count(*) filter (where s.status='void') voids, coalesce(sum(s.total) filter (where s.status='void'),0) void_value,
               count(*) filter (where s.discount > 0 and s.status='completed') disc_tx
        from sales s join employees e on e.id=s.employee_id left join branches b on b.id=e.branch_id
        where s.org_id='00000000-0000-0000-0000-000000000000' and amman_date(s.sold_at) > '2026-12-18'::date::date - 90 group by 1,2,3,4,5 having count(*) > 50;

explain
select p.id, p.name, p.name_ar, b.name branch, ib.quantity, ib.expiry_date, ib.quantity*p.cost value
        from inventory_batches ib join products p on p.id=ib.product_id join branches b on b.id=ib.branch_id
        where ib.org_id='00000000-0000-0000-0000-000000000000' and ib.quantity>0 and ib.expiry_date <= '2026-12-18'::date::date + 14 order by ib.expiry_date;

explain
with x as (select pu.supplier_id, pi.product_id,
                     avg(pi.unit_cost) filter (where pu.ordered_at >= ('2026-12-18'::date::date - 45)) new_c,
                     avg(pi.unit_cost) filter (where pu.ordered_at < ('2026-12-18'::date::date - 60) and pu.ordered_at >= ('2026-12-18'::date::date - 150)) old_c,
                     sum(pi.quantity) filter (where pu.ordered_at >= ('2026-12-18'::date::date - 45)) q
                   from purchase_items pi join purchases pu on pu.id=pi.purchase_id where pu.org_id='00000000-0000-0000-0000-000000000000' group by 1,2)
        select su.id, su.name, su.name_ar, count(*) items, avg((new_c-old_c)/old_c)*100 pct, sum((new_c-old_c)*q) extra
        from x join suppliers su on su.id=x.supplier_id where old_c > 0 and new_c > old_c * 1.04 group by 1,2,3 order by extra desc;

explain
with v as (select si.product_id, s.branch_id, sum(si.line_total*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end))/28.0 daily from sale_items si join sales s on s.id=si.sale_id
                   where s.org_id='00000000-0000-0000-0000-000000000000' and s.status in ('completed','returned') and amman_date(s.sold_at) > '2026-12-18'::date::date - 28 group by 1,2)
        select p.id, p.name, p.name_ar, b.name branch, v.daily, il.quantity from v join inventory_levels il on il.product_id=v.product_id and il.branch_id=v.branch_id
        join products p on p.id=v.product_id join branches b on b.id=v.branch_id where il.quantity <= 0 and v.daily > 1.5 order by v.daily desc;


-- ======================================================================
-- workspace.branches — the per-branch margin (A1)
--
-- Runs once per branch, so it is not reachable from an empty capture, and it
-- is the one statement that passes the org as $3 instead of $1: the allocation
-- denominator is keyed on branch_id, so it needs the org on its own.
-- ======================================================================

explain
select round(sum(((si.line_total * (s.subtotal - s.discount) / nullif(lg.g,0)) - si.unit_cost*si.quantity)*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end))/nullif(sum((si.line_total * (s.subtotal - s.discount) / nullif(lg.g,0))*(case when s.status='completed' then 1 when s.status='returned' and not (s.status='returned' and s.pos_connection_id is not null
  and exists (select 1 from pos_connections pc where pc.id=s.pos_connection_id and pc.provider_code in ('lab_pos','lab_web'))
  and not exists (select 1 from sales o where o.org_id=s.org_id and o.invoice_number is not distinct from s.invoice_number and o.status='completed')) then -1 else 0 end)),0)*100,1) from sale_items si
    join sales s on s.id=si.sale_id join (select si2.sale_id, sum(si2.line_total) g from sale_items si2 where si2.org_id='00000000-0000-0000-0000-000000000000' group by 1) lg on lg.sale_id=si.sale_id
    where s.branch_id='00000000-0000-0000-0000-000000000000' and s.status in ('completed','returned') and amman_date(s.sold_at) > '2026-12-18'::date::date - 30;
